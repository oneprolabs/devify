"""Restore exact source references from a selected retained upload archive."""

import hashlib
from pathlib import Path
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import CharField
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast

from chat_domain.models import Message, MessageOrigin
from chat_ingestion.models import UploadBatch
from chat_ingestion.package import MESSAGES_MEMBER, ChatPackage, PackageError
from chat_ingestion.parsing import (
    ArchiveParseError,
    _choice,
    _string,
    _validate_manifest,
)
from chat_ingestion.services import archive_path


def _read_references(path: Path, batch, origins):
    by_line = {}
    for origin in origins:
        line = origin.record_locator.get("line")
        if (
            type(line) is int and line > 0
            and origin.locator_key == f"line:{line}"
        ):
            by_line[line] = origin
    if not by_line:
        return []
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != batch.archive_sha256:
            raise CommandError("The retained archive checksum does not match.")
    references = []
    last_line = max(by_line)
    with ChatPackage(path) as package:
        manifest = _validate_manifest(package, batch)
        for line, record in package.iter_jsonl(MESSAGES_MEMBER):
            if line > last_line:
                break
            if line not in by_line:
                continue
            source_id = _string(
                record, "source_message_id", MESSAGES_MEMBER, max_length=255,
            )
            reply_id = _string(
                record, "target_source_id", MESSAGES_MEMBER, max_length=255,
            )
            relation = _choice(
                record, "relation_kind", MESSAGES_MEMBER,
                Message.RelationKind.choices, "",
            )
            reference = {
                "namespace": manifest.source_namespace,
                "source_id": source_id,
                "reply_id": (
                    reply_id if relation == Message.RelationKind.REPLY else ""
                ),
            }
            if reference["source_id"] or reference["reply_id"]:
                references.append((by_line[line].pk, reference))
    return references


class Command(BaseCommand):
    help = (
        "Recover reply metadata for one retained upload (dry-run by default)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--batch", required=True, type=UUID)
        parser.add_argument("--after-origin", type=int, default=0)
        parser.add_argument("--limit", type=int, default=200)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        if not 1 <= options["limit"] <= 500 or options["after_origin"] < 0:
            raise CommandError(
                "Use a limit between 1 and 500 and a valid cursor."
            )
        batch = UploadBatch.objects.filter(
            uuid=options["batch"], status=UploadBatch.Status.COMPLETED,
        ).first()
        if batch is None or not batch.archive_sha256:
            raise CommandError("A retained, completed upload is required.")
        origins = list(MessageOrigin.objects.alias(
            locator_file=Cast(
                KeyTextTransform("file", "record_locator"), CharField(),
            ),
        ).filter(
            upload_item__batch_id=batch.pk,
            upload_item__path=MESSAGES_MEMBER,
            message__conversation__space_id=batch.space_id,
            locator_file=MESSAGES_MEMBER,
            pk__gt=options["after_origin"],
        ).exclude(record_locator__has_key="analysis_reference").order_by(
            "pk",
        )[:options["limit"]])
        if not origins:
            self.stdout.write("No missing references in this page.")
            return
        try:
            references = _read_references(archive_path(batch), batch, origins)
        except (OSError, PackageError, ArchiveParseError):
            raise CommandError(
                "The retained archive could not be verified."
            ) from None
        written = 0
        if options["apply"]:
            with transaction.atomic():
                unchanged = UploadBatch.objects.select_for_update().filter(
                    pk=batch.pk, status=UploadBatch.Status.COMPLETED,
                    archive_sha256=batch.archive_sha256,
                ).exists()
                if not unchanged:
                    raise CommandError(
                        "The upload changed; rerun the dry-run."
                    )
                for pk, reference in references:
                    origin = MessageOrigin.objects.select_for_update().filter(
                        pk=pk, upload_item__batch_id=batch.pk,
                        message__conversation__space_id=batch.space_id,
                    ).first()
                    if (
                        origin is None
                        or "analysis_reference" in origin.record_locator
                    ):
                        continue
                    origin.record_locator = {
                        **origin.record_locator,
                        "analysis_reference": reference,
                    }
                    origin.save(update_fields=("record_locator",))
                    written += 1
        self.stdout.write(
            f"scanned={len(origins)} recoverable={len(references)} "
            f"written={written} next_after_origin={origins[-1].pk}"
        )
