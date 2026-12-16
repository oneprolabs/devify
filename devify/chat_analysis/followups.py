"""Resolve completion evidence when the original task is processed later."""

from collections import defaultdict

from django.db import transaction
from django.db.models import CharField, Exists, F, OuterRef, Q
from django.db.models.fields.json import KT
from django.db.models.functions import Cast
from django.utils import timezone

from chat_analysis.models import Event, EventEvidence, EventSuggestion
from chat_domain.models import Message, MessageOrigin
from chat_ingestion.models import UploadBatch
from spaces.services import SpacePermissionService


def _archive_origins():
    return MessageOrigin.objects.alias(
        namespace_text=Cast(
            KT("record_locator__analysis_reference__namespace"), CharField(),
        ),
        message_ref=Cast(
            KT("record_locator__analysis_reference__source_id"), CharField(),
        ),
        reply_ref=Cast(
            KT("record_locator__analysis_reference__reply_id"), CharField(),
        ),
    ).filter(
        message__orphaned_at__isnull=True,
        upload_item__batch__space_id=F("message__conversation__space_id"),
        upload_item__batch__status=UploadBatch.Status.COMPLETED,
    )


def _reply_origins():
    return _archive_origins().filter(reply_ref__isnull=False).exclude(
        reply_ref="",
    )


def archived_reply_with_event(message_id, *, event_id=None):
    """Match replies in the same conversation, uploader and source."""
    targets = _archive_origins().filter(
        message__conversation_id=OuterRef("message__conversation_id"),
        upload_item__batch__uploaded_by_id=OuterRef(
            "upload_item__batch__uploaded_by_id",
        ),
        namespace_text=OuterRef("namespace_text"),
        message_ref=OuterRef("reply_ref"),
    ).exclude(message_id=OuterRef("message_id"))
    links = EventEvidence.objects.filter(
        message_id=OuterRef("message_id"),
        event__space_id=OuterRef("message__conversation__space_id"),
    )
    if event_id is None:
        links = links.filter(
            event__status__in=(Event.Status.OPEN, Event.Status.IN_PROGRESS),
            message__occurred_at__lt=OuterRef(
                OuterRef("message__occurred_at"),
            ),
        )
    else:
        links = links.filter(event_id=event_id)
    return Exists(_reply_origins().filter(
        Exists(targets.filter(Exists(links))),
        message_id=message_id,
    ))


def has_explicit_reply(message):
    return bool(
        message.reply_to_id
        or (
            message.relation_kind == Message.RelationKind.REPLY
            and message.target_source_id
        )
        or _reply_origins().filter(message_id=message.pk).exists()
    )


def reply_targets(space_id, messages):
    """Resolve exact completed-upload refs without guessing local ids."""
    direct = {
        row.pk: row.reply_to for row in messages
        if row.reply_to_id
        and row.reply_to.conversation_id == row.conversation_id
        and row.reply_to.orphaned_at is None
    }
    pending = [row.pk for row in messages if row.pk not in direct]
    if not pending:
        return direct
    origins = _archive_origins().filter(
        message__conversation__space_id=space_id,
    )
    wanted = defaultdict(set)
    scopes = Q()
    for origin in origins.filter(
        message_id__in=pending,
        reply_ref__isnull=False,
    ).exclude(reply_ref="").select_related(
        "message", "upload_item__batch",
    ):
        reference = origin.record_locator["analysis_reference"]
        namespace = reference.get("namespace")
        target = reference.get("reply_id")
        if not namespace or not target:
            continue
        conversation = origin.message.conversation_id
        uploader = origin.upload_item.batch.uploaded_by_id
        key = (conversation, uploader, namespace, target)
        wanted[key].add(origin.message_id)
        scopes |= Q(
            message__conversation_id=conversation,
            upload_item__batch__uploaded_by_id=uploader,
            namespace_text=namespace,
            message_ref=target,
        )
    if not wanted:
        return direct
    matches = defaultdict(dict)
    for origin in origins.filter(scopes).select_related(
        "message", "upload_item__batch",
    ):
        reference = origin.record_locator["analysis_reference"]
        key = (
            origin.message.conversation_id,
            origin.upload_item.batch.uploaded_by_id,
            reference["namespace"],
            reference["source_id"],
        )
        for source in wanted[key]:
            if source != origin.message_id:
                matches[source][origin.message_id] = origin.message
    direct.update({
        source: next(iter(targets.values()))
        for source, targets in matches.items() if len(targets) == 1
    })
    return direct


def inspect_deferred(suggestion, *, event=None):
    """Read a deferred candidate without making business writes."""
    from chat_analysis.event_resolution import (
        assess_resolution,
        assignment_rows,
        read_proof,
        retained_sources,
        target_for_proof,
        valid_source,
    )

    if not SpacePermissionService.can_upload(
        suggestion.created_by, suggestion.space,
    ):
        return None, None, "permission"
    citations = list(suggestion.eventparticipantevidence_set.select_related(
        "message",
    ).order_by("pk")[:2])
    if len(citations) != 1:
        return None, None, "insufficient"
    sources = retained_sources(suggestion, [citations[0].message])
    proof = read_proof(sources, suggestion.resolution or {"kind": "complete"})
    if proof is None or not valid_source(
        proof.message, suggestion.space_id, timezone.now(),
    ):
        return None, None, "insufficient"
    replies = reply_targets(suggestion.space_id, sources)
    event_id = target_for_proof(suggestion.space_id, proof, replies)
    if not event_id or (event is not None and event_id != event.pk):
        return None, proof, "conflict"
    event = event or Event.objects.filter(pk=event_id).first()
    if event is None:
        return None, proof, "conflict"
    outcome, _ = assess_resolution(
        event, proof, replies, list(assignment_rows(event).prefetch_related(
            "message__parts",
        )),
    )
    return event, proof, outcome


@transaction.atomic
def reconcile_completion(suggestion, *, event=None, origin="automatic"):
    """Attach uniquely grounded feedback; never create a task from it."""
    from chat_analysis.suggestions import review_event_suggestion

    target, _proof, _outcome = inspect_deferred(suggestion, event=event)
    if target is None:
        return False
    target = Event.objects.select_for_update().filter(pk=target.pk).first()
    if target is None:
        return False
    suggestion = EventSuggestion.objects.select_for_update().get(
        pk=suggestion.pk,
    )
    if suggestion.status != EventSuggestion.Status.DEFERRED:
        return False
    target, proof, outcome = inspect_deferred(suggestion, event=target)
    if target is None or outcome not in (
        "complete", "partial", "cancel", "action_cancel", "reopen",
        "waiting", "unchanged", "stale",
    ):
        return False
    suggestion.status = EventSuggestion.Status.PENDING
    suggestion.save(update_fields=("status",))
    accepted = review_event_suggestion(
        actor=suggestion.created_by, suggestion=suggestion,
        decision=EventSuggestion.Status.ACCEPTED,
        source_messages=[proof.message],
        target_event_key=target.event_key, origin=origin,
    )
    return accepted.status == EventSuggestion.Status.ACCEPTED


def reconsider_after_publication(event):
    evidence = EventEvidence.objects.filter(
        event=event, message__orphaned_at__isnull=True,
    )
    candidates = EventSuggestion.objects.filter(
        space_id=event.space_id,
        status=EventSuggestion.Status.DEFERRED,
        analysis_job__state__in=("running", "queued", "ready", "partial"),
    )
    source_ids = evidence.exclude(message__source_message_id="").values(
        "message__source_message_id",
    )
    targets = Q(
        eventparticipantevidence__message__reply_to_id__in=evidence.values(
            "message_id",
        ),
    ) | Q(
        eventparticipantevidence__message__target_source_id__in=source_ids,
    )
    targets |= Q(archived_reply_with_event(
        OuterRef("eventparticipantevidence__message_id"), event_id=event.pk,
    ))
    if event.entity_key:
        targets |= Q(entity_key=event.entity_key)
    candidates = candidates.filter(targets).distinct().order_by("pk")
    last_pk = 0
    while page := list(candidates.filter(pk__gt=last_pk)[:32]):
        for suggestion in page:
            reconcile_completion(suggestion)
        last_pk = page[-1].pk
