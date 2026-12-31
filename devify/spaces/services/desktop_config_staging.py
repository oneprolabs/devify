"""Versioned, bounded desktop configuration staging.

Only the final compare-and-swap writes the completed/draft configuration;
individual validated parts and their exact wire digests are immutable.
"""

import hashlib
import json
import logging
import re
from datetime import timedelta

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework import serializers

from spaces.models import (
    DesktopConfigPart,
    DesktopConfigReceipt,
    DesktopConfigUpload,
)
from spaces.serializers.desktop_backup import SaveSerializer, SessionSerializer
from spaces.services.desktop_backup import (
    ConfigConflict,
    IdempotencyKeyReused,
    check_version,
    config_for,
    lock_scope,
    persist_config,
    receipt_for,
    target_key,
)

logger = logging.getLogger(__name__)

BODY_BYTES = 2 * 1024 * 1024
# Bounded temporary work, not a limit on the number of selected conversations.
STAGING_BYTES = 64 * 1024 * 1024
MAX_PARTS = 1024
MAX_UPLOADS = 4
RETRY_AFTER_SECONDS = 30
STAGING_TTL = timedelta(hours=24)
DIGEST = re.compile(r"[0-9a-f]{64}")
WHITESPACE = re.compile(r"[ \n\r\t]*")


class UploadNotFound(Exception):
    pass


class UploadLimit(Exception):
    pass


class BodyLimit(Exception):
    pass


class ConfigTooLarge(Exception):
    pass


def _invalid(message):
    raise serializers.ValidationError(message)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key.")
        result[key] = value
    return result


def _constant(_value):
    raise ValueError("Non-finite JSON value.")


def strict_json(text):
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)


def valid_digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def part_data(raw):
    """Read the exact UTF-8 byte range of the top-level sessions array."""
    try:
        text = raw.decode("utf-8")
        decoder = json.JSONDecoder(
            object_pairs_hook=_pairs, parse_constant=_constant
        )

        # Parse both top-level fields while retaining their raw offsets.
        def skip(offset):
            return WHITESPACE.match(text, offset).end()

        i = skip(0)
        if text[i] != "{":
            raise ValueError()
        i = skip(i + 1)
        body = {}
        sessions_wire = None
        while text[i] != "}":
            key, i = decoder.raw_decode(text, i)
            i = skip(i)
            if not isinstance(key, str) or key in body or text[i] != ":":
                raise ValueError()
            start = skip(i + 1)
            value, end = decoder.raw_decode(text, start)
            body[key] = value
            if key == "sessions":
                sessions_wire = text[start:end].encode("utf-8")
            i = skip(end)
            if text[i] == "}":
                break
            if text[i] != ",":
                raise ValueError()
            i = skip(i + 1)
            if text[i] == "}":
                raise ValueError()
        if skip(i + 1) != len(text) or set(body) != {"sha256", "sessions"}:
            raise ValueError()
        digest = body["sha256"]
        if (
            not valid_digest(digest)
            or not isinstance(body["sessions"], list)
            or not body["sessions"]
        ):
            raise ValueError()
    except (ValueError, UnicodeError, IndexError, RecursionError):
        _invalid("Invalid configuration part.")
    if hashlib.sha256(sessions_wire).hexdigest() != digest:
        raise ConfigConflict("PART_CONFLICT")
    serializer = SessionSerializer(data=body["sessions"], many=True)
    serializer.is_valid(raise_exception=True)
    sessions = serializer.validated_data
    if len({item["username"] for item in sessions}) != len(sessions):
        raise ConfigConflict("PART_CONFLICT")
    return digest, sessions


def _header(header_json, target, device_id, mutation_id, base_revision):
    try:
        header = strict_json(header_json)
        payload = header["payload"]
        if (
            not isinstance(payload, dict)
            or "usernames" in payload
            or "initial_ranges" in payload
            or "base_revision" in header
        ):
            raise ValueError()
        payload["usernames"] = []
        payload["initial_ranges"] = {}
        header["base_revision"] = base_revision
    except (TypeError, ValueError, KeyError, RecursionError):
        _invalid("Invalid configuration manifest header.")
    serializer = SaveSerializer(data=header)
    serializer.is_valid(raise_exception=True)
    values = serializer.validated_data
    if (
        values["device_id"] != device_id
        or values["mutation_id"] != mutation_id
        or values["target"] != target
    ):
        _invalid("Configuration manifest scope does not match.")
    return values


def _target_from_upload(upload):
    platform, source = upload.target.split(":", 1)
    return {"platform": platform, "source_account_id": source}


def _terminal(upload):
    """Keep a small tombstone; an expired mutation cannot be resurrected."""
    result = {"code": "UPLOAD_EXPIRED", "target": _target_from_upload(upload)}
    DesktopConfigReceipt.objects.create(
        user=upload.user,
        space=upload.space,
        device_id=upload.device_id,
        mutation_id=upload.mutation_id,
        digest=upload.digest,
        result=result,
    )
    upload.delete()
    return result


def _expire_for_device(scope):
    uploads = DesktopConfigUpload.objects.select_for_update().filter(
        user=scope["user"],
        device_id=scope["device_id"],
        expires_at__lte=timezone.now(),
    )
    for upload in uploads:
        _terminal(upload)


def purge_expired_uploads():
    """Bound each cleanup run; later runs resume any remaining expired rows."""
    ids = list(
        DesktopConfigUpload.objects.filter(expires_at__lte=timezone.now())
        .order_by("expires_at")
        .values_list("pk", flat=True)[:100]
    )
    count = 0
    for pk in ids:
        with transaction.atomic():
            upload = (
                DesktopConfigUpload.objects.select_for_update()
                .filter(pk=pk, expires_at__lte=timezone.now())
                .first()
            )
            if upload:
                _terminal(upload)
                count += 1
    return count


def _receipt(scope, target, mutation_id, digest=None):
    receipt = receipt_for(scope, mutation_id)
    if receipt is None:
        return None
    if receipt.result.get("target") != target:
        raise UploadNotFound
    if digest is not None and receipt.digest != digest:
        raise ConfigConflict("PART_CONFLICT")
    if not ("sha256" in receipt.result or receipt.result.get("code")):
        raise IdempotencyKeyReused
    logger.info("desktop_config staged receipt_replay")
    return receipt.result


def _locked_upload(scope, target, mutation_id):
    upload = (
        DesktopConfigUpload.objects.select_for_update()
        .filter(**scope, mutation_id=mutation_id)
        .first()
    )
    if upload is not None and (
        upload.target != target_key(target)
        or upload.mutation_id != mutation_id
    ):
        raise UploadNotFound
    return upload


def _state(upload):
    return {
        "upload_id": upload.mutation_id,
        "base_revision": upload.base_revision,
        "sha256": upload.digest,
        "received": {
            str(index): digest
            for index, digest in upload.segments.values_list("index", "digest")
        },
    }


def _staging_budget(scope):
    current = DesktopConfigUpload.objects.filter(
        user=scope["user"],
        device_id=scope["device_id"],
        expires_at__gt=timezone.now(),
    )
    return (
        current.count(),
        current.aggregate(total=Sum("received_bytes"))["total"] or 0,
    )


@transaction.atomic
def capabilities(user, space, device_id, target):
    scope = lock_scope(user, space, device_id)
    config = config_for(scope, target)
    return {
        "protocol": "desktop-sync-config/staged-v1",
        "unlimited_usernames": True,
        "config_revision": config.config_revision if config else 0,
        "requires_revision": bool(config and config.requires_revision),
        "inline_bytes": BODY_BYTES,
        "part_bytes": BODY_BYTES,
        "staging_bytes": STAGING_BYTES,
        "max_parts": MAX_PARTS,
        "max_uploads": MAX_UPLOADS,
        "ttl_seconds": int(STAGING_TTL.total_seconds()),
    }


@transaction.atomic
def status(user, space, device_id, target, mutation_id):
    scope = lock_scope(user, space, device_id)
    receipt = _receipt(scope, target, mutation_id)
    if receipt is not None:
        return receipt
    upload = _locked_upload(scope, target, mutation_id)
    if upload is None:
        raise UploadNotFound
    if upload.expires_at <= timezone.now():
        return _terminal(upload)
    return _state(upload)


def start(user, space, device_id, target, mutation_id, manifest, wire_size):
    if (
        not isinstance(manifest, dict)
        or set(manifest) != {"header_json", "base_revision", "parts", "sha256"}
        or not isinstance(manifest["header_json"], str)
        or type(manifest["base_revision"]) is not int
        or not 0 <= manifest["base_revision"] <= 2**63 - 1
        or type(manifest["parts"]) is not int
        or manifest["parts"] < 1
        or not valid_digest(manifest["sha256"])
    ):
        _invalid("Invalid configuration manifest.")
    if manifest["parts"] > MAX_PARTS or wire_size > STAGING_BYTES:
        raise ConfigTooLarge
    values = _header(
        manifest["header_json"],
        target,
        device_id,
        mutation_id,
        manifest["base_revision"],
    )
    with transaction.atomic():
        scope = lock_scope(user, space, device_id)
        _expire_for_device(scope)
        receipt = _receipt(scope, target, mutation_id, manifest["sha256"])
        if receipt is not None:
            return receipt
        upload = _locked_upload(scope, target, mutation_id)
        if upload:
            if (
                upload.digest != manifest["sha256"]
                or upload.header_json != manifest["header_json"]
                or upload.base_revision != manifest["base_revision"]
                or upload.parts != manifest["parts"]
            ):
                raise ConfigConflict("PART_CONFLICT")
            logger.info("desktop_config manifest_replay bytes=%s", wire_size)
            return _state(upload)
        config = config_for(scope, target)
        check_version(scope, config, values, staged=True)
        count, used = _staging_budget(scope)
        if count >= MAX_UPLOADS or used + wire_size > STAGING_BYTES:
            raise UploadLimit
        upload = DesktopConfigUpload.objects.create(
            **scope,
            mutation_id=mutation_id,
            target=target_key(target),
            header_json=manifest["header_json"],
            base_revision=manifest["base_revision"],
            parts=manifest["parts"],
            digest=manifest["sha256"],
            received_bytes=wire_size,
            expires_at=timezone.now() + STAGING_TTL,
        )
        return _state(upload)


def put_part(user, space, device_id, target, mutation_id, index, raw):
    digest, sessions = part_data(raw)
    with transaction.atomic():
        scope = lock_scope(user, space, device_id)
        receipt = _receipt(scope, target, mutation_id)
        if receipt is not None:
            if receipt.get("code"):
                return receipt
            raise ConfigConflict("PART_CONFLICT")
        upload = _locked_upload(scope, target, mutation_id)
        if upload is None:
            raise UploadNotFound
        if upload.expires_at <= timezone.now():
            return _terminal(upload)
        if not 0 <= index < upload.parts:
            _invalid("Invalid configuration part index.")
        existing = upload.segments.filter(index=index).first()
        if existing:
            if existing.digest != digest:
                raise ConfigConflict("PART_CONFLICT")
            logger.info("desktop_config part_replay bytes=%s", len(raw))
        else:
            if upload.received_bytes + len(raw) > STAGING_BYTES:
                raise ConfigTooLarge
            _, used = _staging_budget(scope)
            if used + len(raw) > STAGING_BYTES:
                raise UploadLimit
            DesktopConfigPart.objects.create(
                upload=upload,
                index=index,
                digest=digest,
                sessions=sessions,
                byte_count=len(raw),
            )
            upload.received_bytes += len(raw)
            upload.save(update_fields=["received_bytes"])
        return {"upload_id": mutation_id, "index": index, "sha256": digest}


def _complete_parts(upload, digest):
    """Read and assemble the immutable parts without holding a device lock."""
    values = _header(
        upload.header_json,
        _target_from_upload(upload),
        upload.device_id,
        upload.mutation_id,
        upload.base_revision,
    )
    checksum = hashlib.sha256((upload.header_json + "\n").encode("utf-8"))
    names = values["payload"]["usernames"]
    ranges = values["payload"]["initial_ranges"]
    seen = set()
    n = 0
    for part in upload.segments.order_by("index").iterator(chunk_size=1):
        if part.index != n:
            raise ConfigConflict("PART_CONFLICT")
        n += 1
        checksum.update(part.digest.encode("ascii"))
        for session in part.sessions:
            name = session["username"]
            if name in seen:
                raise ConfigConflict("PART_CONFLICT")
            seen.add(name)
            names.append(name)
            if session["range"] is not None:
                ranges[name] = session["range"]
    if n != upload.parts or checksum.hexdigest() != digest:
        raise ConfigConflict("PART_CONFLICT")
    return values


def commit(user, space, device_id, target, mutation_id, digest):
    if not valid_digest(digest):
        _invalid("Invalid configuration commit digest.")
    with transaction.atomic():
        scope = lock_scope(user, space, device_id)
        receipt = _receipt(scope, target, mutation_id, digest)
        if receipt is not None:
            return receipt
        upload = _locked_upload(scope, target, mutation_id)
        if upload is None:
            raise UploadNotFound
        if upload.expires_at <= timezone.now():
            return _terminal(upload)
        if upload.digest != digest:
            raise ConfigConflict("PART_CONFLICT")
        if upload.segments.count() != upload.parts:
            raise ConfigConflict("PART_CONFLICT")
    try:
        values = _complete_parts(upload, digest)
    except ConfigConflict:
        # An overlapping commit/cleanup can delete immutable parts after our
        # first validation. Recover its receipt before reporting a conflict.
        with transaction.atomic():
            scope = lock_scope(user, space, device_id)
            receipt = _receipt(scope, target, mutation_id, digest)
            if receipt is not None:
                return receipt
        raise
    with transaction.atomic():
        scope = lock_scope(user, space, device_id)
        receipt = _receipt(scope, target, mutation_id, digest)
        if receipt is not None:
            return receipt
        current = _locked_upload(scope, target, mutation_id)
        if current is None:
            raise UploadNotFound
        if current.expires_at <= timezone.now():
            return _terminal(current)
        if current.pk != upload.pk or current.digest != digest:
            raise ConfigConflict("PART_CONFLICT")
        config = config_for(scope, target)
        result = persist_config(scope, config, values, digest, staged=True)
        logger.info(
            "desktop_config commit bytes=%s parts=%s sessions=%s",
            current.received_bytes,
            current.parts,
            len(values["payload"]["usernames"]),
        )
        current.delete()
        return result


@transaction.atomic
def cancel(user, space, device_id, target, mutation_id):
    scope = lock_scope(user, space, device_id)
    receipt = _receipt(scope, target, mutation_id)
    if receipt is not None:
        if receipt.get("code") == "UPLOAD_EXPIRED":
            return {"cancelled": True, "upload_id": mutation_id}
        return receipt
    upload = _locked_upload(scope, target, mutation_id)
    if upload is None:
        raise UploadNotFound
    _terminal(upload)
    return {"cancelled": True, "upload_id": mutation_id}
