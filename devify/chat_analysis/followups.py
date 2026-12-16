"""Resolve completion evidence when the original task is processed later."""

from collections import defaultdict

from django.db import transaction
from django.db.models import CharField, Exists, F, OuterRef, Q
from django.db.models.fields.json import KT
from django.db.models.functions import Cast
from django.utils import timezone

from chat_analysis.models import (
    Event,
    EventEvidence,
    EventParticipantEvidence,
    EventSuggestion,
)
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
            event__last_activity_at__lte=OuterRef(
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


@transaction.atomic
def reconcile_completion(suggestion):
    """Attach only uniquely grounded feedback; never create a task from it."""
    from chat_analysis.suggestions import review_event_suggestion

    if not SpacePermissionService.can_upload(
        suggestion.created_by, suggestion.space,
    ):
        return
    proof = suggestion.eventparticipantevidence_set.filter(
        message__conversation_id=suggestion.analysis_job.conversation_id,
        message__conversation__space_id=suggestion.space_id,
        message__orphaned_at__isnull=True,
    ).select_related("message__reply_to").first()
    if proof is None:
        return
    source = proof.message
    if not source.occurred_at or source.occurred_at > timezone.now():
        return
    target = reply_targets(suggestion.space_id, [source]).get(source.pk)
    events = Event.objects.filter(space_id=suggestion.space_id)
    if target is not None:
        events = events.filter(evidence__message=target)
    elif suggestion.entity_key and not has_explicit_reply(source):
        events = events.filter(
            entity_key=suggestion.entity_key,
            evidence__message__conversation_id=source.conversation_id,
            evidence__message__orphaned_at__isnull=True,
        )
    else:
        return
    ids = list(
        events.order_by("pk").values_list("pk", flat=True).distinct()[:2]
    )
    if len(ids) != 1:
        return

    event = Event.objects.select_for_update().filter(pk=ids[0]).first()
    if (
        not event or not event.opened_at
        or source.occurred_at < event.opened_at
    ):
        return
    suggestion = EventSuggestion.objects.select_for_update().get(
        pk=suggestion.pk,
    )
    if suggestion.status != EventSuggestion.Status.DEFERRED:
        return
    actions = EventParticipantEvidence.objects.filter(
        suggestion__event=event,
        suggestion__status=EventSuggestion.Status.ACCEPTED,
        message__orphaned_at__isnull=True,
    ).exclude(reference="")
    still_open = actions.filter(state="open").exclude(
        reference__in=actions.filter(state="done").values("reference"),
    )
    has_open_action = still_open.exists()
    if (
        not target and not has_open_action
        and event.status != Event.Status.DONE
    ):
        # A matching incident number without a grounded action is not enough.
        return
    status = Event.Status.DONE
    if has_open_action and event.status != Event.Status.DONE:
        matches = still_open.filter(
            sender_key=source.sender_key,
            message__conversation_id=source.conversation_id,
            message__occurred_at__lte=source.occurred_at,
        )
        if target is not None:
            matches = matches.filter(message=target)
        matching = list(matches[:2])
        if len(matching) != 1:
            return
        proof.reference = matching[0].reference
        proof.state = "done"
        proof.save(update_fields=("reference", "state"))
        if still_open.exclude(reference=proof.reference).exists():
            status = Event.Status.IN_PROGRESS

    previous_activity = event.last_activity_at
    suggestion.status = EventSuggestion.Status.PENDING
    suggestion.proposed_status = status
    suggestion.save(update_fields=("status", "proposed_status"))
    review_event_suggestion(
        actor=suggestion.created_by,
        suggestion=suggestion,
        decision=EventSuggestion.Status.ACCEPTED,
        source_messages=[source],
        target_event_key=event.event_key,
    )
    if (
        status == Event.Status.DONE
        and (
            previous_activity is None
            or source.occurred_at > previous_activity
        )
    ):
        Event.objects.filter(pk=event.pk, status=Event.Status.DONE).update(
            content=suggestion.summary, updated_at=timezone.now(),
        )


def reconsider_after_publication(event):
    evidence = EventEvidence.objects.filter(
        event=event, message__orphaned_at__isnull=True,
    )
    candidates = EventSuggestion.objects.filter(
        space_id=event.space_id,
        status=EventSuggestion.Status.DEFERRED,
        analysis_job__conversation_id__in=evidence.values(
            "message__conversation_id",
        ),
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
