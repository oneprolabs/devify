from django.db import transaction
from django.utils import timezone

from chat_analysis.completion_evidence import evidence_clause
from chat_analysis.event_resolution import (
    Proof,
    apply_resolution,
    assess_resolution,
    assignment_rows,
    check_action,
    read_compound_step,
    read_proof,
    retained_sources,
    source_texts,
)
from chat_analysis.keys import (
    canonical_entity_key,
    canonical_event_key,
    entity_from_text,
)
from chat_analysis.models import (
    Event,
    EventEvidence,
    EventNote,
    EventParticipantEvidence,
    EventSuggestion,
    EventTag,
    EventTagAssignment,
)
from chat_analysis.services import ensure_can_contribute, refresh_event_window
from chat_domain.models import Message
from spaces.services import audit_space_action


def _apply_tags(*, actor, event, tags):
    """Attach proposed labels to the Event, reusing space-level tags."""
    applied = []
    for label in tags or []:
        text = str(label or "").strip()
        if not text:
            continue
        tag_key = canonical_entity_key(text)
        if not tag_key:
            continue
        tag, _ = EventTag.objects.get_or_create(
            space=event.space,
            tag_key=tag_key,
            defaults={"created_by": actor, "label": text[:120]},
        )
        EventTagAssignment.objects.get_or_create(
            event=event,
            tag=tag,
            defaults={"created_by": actor},
        )
        applied.append(tag)
    return applied


@transaction.atomic
def create_event_suggestion(
    *,
    actor,
    note,
    analysis_job,
    title,
    summary,
    event_key,
    entity_key="",
    status="",
    tags=None,
    source_seqs=None,
    participant_evidence=None,
    deferred=False,
    resolution=None,
):
    ensure_can_contribute(actor, note.space)
    canonical_key = canonical_event_key(event_key, title=title)
    if not canonical_key:
        canonical_key = canonical_event_key(
            f"{analysis_job.uuid}:{note.pk}:{title}", title=title
        )
    suggestion, created = EventSuggestion.objects.get_or_create(
        space=note.space,
        analysis_job=analysis_job,
        note=note,
        event_key=canonical_key,
        defaults={
            "created_by": actor,
            "title": title,
            "summary": summary,
            "entity_key": canonical_entity_key(
                entity_key if deferred
                else entity_key or entity_from_text(title, canonical_key)
            ),
            "proposed_status": status or "",
            "proposed_tags": list(tags or []),
            "source_seqs": list(source_seqs or []),
            "resolution": resolution,
            "status": (
                EventSuggestion.Status.DEFERRED if deferred
                else EventSuggestion.Status.PENDING
            ),
        },
    )
    if created and participant_evidence:
        EventParticipantEvidence.objects.bulk_create(
            [
                EventParticipantEvidence(suggestion=suggestion, **entry)
                for entry in participant_evidence
            ]
        )
    return suggestion


def _resolve_source_messages(suggestion):
    """Load the messages an accepted suggestion cited, in seq order."""
    seqs = [
        int(value)
        for value in suggestion.source_seqs or []
        if str(value).isdigit()
    ]
    if not seqs:
        return []
    job = suggestion.analysis_job
    if not job.conversation_id:
        return []
    return list(
        Message.objects.filter(
            conversation_id=job.conversation_id,
            ingest_seq__in=seqs,
        ).order_by("ingest_seq")
    )


def _decision(suggestion, sources):
    proposed = suggestion.resolution
    if proposed is None and suggestion.proposed_status == Event.Status.DONE:
        # Pre-upgrade pending rows have a status but no explicit proof record.
        proposed = {"kind": "complete"}
    return read_proof(sources, proposed)


def resolve_suggestion(event, suggestion, sources, *, actor, origin):
    """Use the same evidence rules for live, deferred and reviewed results."""
    from chat_analysis.followups import reply_targets

    rows = suggestion.eventparticipantevidence_set
    proof = _decision(suggestion, sources)
    updates = list(rows.filter(state__in=("done", "cancelled")))
    proposed_kind = (suggestion.resolution or {}).get("kind")
    recover_step = (
        event.status != Event.Status.DONE and sources
        and (proof is None or proof.kind == "waiting")
        and proposed_kind in (None, "waiting", "complete")
    )
    if proof is None and not updates and not recover_step:
        return "insufficient", False
    replies = reply_targets(event.space_id, sources)
    if recover_step:
        proof = read_compound_step(sources, replies) or proof
    if proof is None and not updates:
        return "insufficient", False
    by_id = {source.pk: source for source in sources}
    assignments = list(assignment_rows(event).prefetch_related(
        "message__parts",
    ))
    resolved = {}
    for row in updates:
        source = by_id.get(row.message_id)
        kind = "cancel" if row.state == "cancelled" else "complete"
        original = [
            entry for entry in assignments if entry.reference == row.reference
        ]
        clause = (
            evidence_clause(
                source_texts(source), kind, row.quote or "",
                action=original[0].action if len(original) == 1 else "",
            )
            if source is not None else ""
        )
        entry = check_action(
            event, Proof(kind, source, clause), replies, assignments,
            row.reference,
        ) if clause and row.reference else None
        if entry is None:
            if suggestion.status != EventSuggestion.Status.ACCEPTED:
                rows.filter(pk=row.pk).update(state="related", reference="")
            continue
        resolved[entry.pk] = (entry, source, row.state)
        conversation_id = (
            entry.message.conversation_id
            if entry.message.conversation_id != source.conversation_id
            else None
        )
        if row.assignment_conversation_id != conversation_id:
            rows.filter(pk=row.pk).update(
                assignment_conversation_id=conversation_id,
            )

    plan = {}
    outcome, inferred = assess_resolution(
        event, proof, replies, assignments, resolved, plan=plan,
    )
    if outcome == "complete" and rows.filter(
        state="open", kind=EventParticipantEvidence.Kind.ACTION,
    ).exists():
        outcome = "partial"
    for entry in inferred:
        if entry.pk in resolved:
            continue
        state = (
            "cancelled" if outcome in ("cancel", "action_cancel") else "done"
        )
        resolved[entry.pk] = (entry, proof.message, state)
        conversation_id = entry.message.conversation_id
        rows.get_or_create(
            message=proof.message, reference=entry.reference,
            sender_key=entry.sender_key, state=state,
            defaults={
                "sender_name": entry.sender_name,
                "assignment_conversation_id": (
                    conversation_id
                    if conversation_id != proof.message.conversation_id
                    else None
                ),
            },
        )
    for entry, source, state in resolved.values():
        if entry.action_status == "done":
            continue
        audit_space_action(
            actor=None if origin == "review" else actor, space=event.space,
            action="chat.event_action_resolved",
            resource_type="event", resource_id=event.pk,
            metadata={
                "reference": entry.reference, "before": "open", "after": state,
                "source": origin,
                "analysis_job_id": suggestion.analysis_job_id,
                "message_id": source.pk, "at": source.occurred_at.isoformat(),
            },
        )
    changed = proof is not None and apply_resolution(
        event, proof, outcome, actor=actor,
        suggestion=suggestion, origin=origin, plan=plan,
    )
    return outcome, changed


@transaction.atomic
def review_event_suggestion(
    *, actor, suggestion, decision,
    source_messages=None, target_event_key=None,
    origin="automatic",
):
    ensure_can_contribute(actor, suggestion.space)
    canonical_key = canonical_event_key(
        target_event_key or suggestion.event_key, title=suggestion.title,
    )
    proposed_target = (suggestion.resolution or {}).get("target")
    if decision == EventSuggestion.Status.ACCEPTED and (
        proposed_target and proposed_target != canonical_key
    ):
        return suggestion
    event = None
    if decision == EventSuggestion.Status.ACCEPTED:
        event = Event.objects.select_for_update().filter(
            space_id=suggestion.space_id, event_key=canonical_key,
        ).first()
    suggestion = EventSuggestion.objects.select_for_update().get(
        pk=suggestion.pk
    )
    if suggestion.status != EventSuggestion.Status.PENDING:
        return suggestion
    suggestion.reviewed_by = actor
    suggestion.reviewed_at = timezone.now()
    if decision == EventSuggestion.Status.ACCEPTED:
        if source_messages is None:
            source_messages = _resolve_source_messages(suggestion)
        source_messages = retained_sources(suggestion, source_messages)
        if event is None:
            proposed = suggestion.resolution or {}
            if proposed.get("target"):
                # An attach cannot resurrect a deleted event or follow a
                # different reducer destination.
                return suggestion
            event, _ = Event.objects.select_for_update().get_or_create(
                space=suggestion.space,
                event_key=canonical_key,
                defaults={
                    "created_by": actor,
                    "title": suggestion.title,
                    "content": suggestion.summary,
                    "status": Event.Status.OPEN,
                    "entity_key": suggestion.entity_key,
                },
            )
        resolve_suggestion(
            event, suggestion, source_messages, actor=actor, origin=origin,
        )
        if (
            event.status == Event.Status.OPEN and not event.status_resolution
            and source_messages
            and suggestion.proposed_status == Event.Status.IN_PROGRESS
        ):
            event.status = Event.Status.IN_PROGRESS
            event.save(update_fields=("status", "updated_at"))
        EventNote.objects.get_or_create(
            event=event,
            note=suggestion.note,
            defaults={"created_by": actor},
        )
        _apply_tags(actor=actor, event=event, tags=suggestion.proposed_tags)
        if source_messages:
            EventEvidence.objects.bulk_create(
                [
                    EventEvidence(
                        event=event,
                        message=message,
                        created_by=actor,
                    )
                    for message in source_messages
                ],
                ignore_conflicts=True,
            )
            refresh_event_window(event, messages=source_messages)
        suggestion.event = event
    suggestion.status = decision
    suggestion.save(
        update_fields=(
            "status",
            "reviewed_by",
            "reviewed_at",
            "event",
            "updated_at",
        )
    )
    return suggestion
