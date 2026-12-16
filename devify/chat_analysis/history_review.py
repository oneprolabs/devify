"""Bounded reuse of analyzed evidence; no model calls or status guesses."""

from copy import copy
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import groupby
from time import monotonic

from django.db import transaction
from django.db.models import Count, Exists, Max, OuterRef, Q

from chat_analysis.completion_evidence import evidence_clauses
from chat_analysis.event_relevance import visible_event_evidence
from chat_analysis.event_resolution import (
    Proof,
    assess_resolution,
    assignment_rows,
    project_resolution,
    source_texts,
)
from chat_analysis.followups import (
    archived_reply_with_event,
    inspect_deferred,
    reconcile_completion,
    reply_targets,
)
from chat_analysis.keys import (
    ENTITY_LEFT,
    ENTITY_RIGHT,
    ENTITY_SEPARATOR,
    entities_from_text,
)
from chat_analysis.models import (
    AnalysisJob,
    Event,
    EventSuggestion,
    NoteEvidence,
)
from chat_analysis.services import readable_text_parts
from chat_analysis.suggestions import (
    create_event_suggestion,
    review_event_suggestion,
)

HISTORY_PAGE_SIZE = 64
DEFAULT_EVENT_REVIEW_SECONDS = 30
REVIEW_OUTCOMES = (
    'complete', 'cancel', 'action_cancel', 'reopen', 'waiting', 'partial',
)


class EvidenceBudgetExhausted(Exception):
    """The scanner stopped before it could plan a complete event review."""


@dataclass(frozen=True)
class Review:
    outcome: str
    proof: Proof | None = None
    citation: NoteEvidence | None = None
    deferred: EventSuggestion | None = None
    references: frozenset[str] = frozenset()
    steps: tuple = ()
    updated_actions: int = 0


def _ordered_reviews(candidates):
    def at(item):
        return item.proof.message.occurred_at

    ordered, conflict, seen = [], False, set()

    def order(item):
        return at(item), bool(item.deferred and item.outcome == "stale")

    for _, group in groupby(sorted(candidates, key=order), key=at):
        unique = []
        for item in group:
            key = (
                item.proof.message.pk, item.proof.kind, item.proof.clause,
            )
            if key not in seen:
                unique.append(item)
                seen.add(key)
        for item in unique:
            if any(
                item.proof.kind != other.proof.kind
                and (
                    not item.references
                    or not other.references
                    or item.references & other.references
                )
                for other in unique
                if other is not item
            ):
                conflict = True
            else:
                ordered.append(item)
    return tuple(ordered), conflict


def _pages(rows, deadline, *, by_message=False):
    last_pk = last_message = 0
    while True:
        if deadline is not None and monotonic() >= deadline:
            raise EvidenceBudgetExhausted
        if by_message:
            remaining = rows.filter(
                Q(message_id__gt=last_message)
                | Q(message_id=last_message, pk__gt=last_pk)
            )
        else:
            remaining = rows.filter(pk__gt=last_pk)
        page = list(remaining[:HISTORY_PAGE_SIZE])
        if not page:
            return
        yield page
        last_pk = page[-1].pk
        if by_message:
            last_message = page[-1].message_id


def _review_sources(event):
    originals = visible_event_evidence().filter(event=event)
    quoted = Q(message__reply_to_id__in=originals.values("message_id"))
    quoted |= Q(
        archived_reply_with_event(
            OuterRef("message_id"),
            event_id=event.pk,
        )
    )
    entity = entities_from_text(event.entity_key)
    if len(entity) == 1:
        # This is only candidate retrieval. Exact namespace, object and
        # participant checks run on the original text below.
        key = next(iter(entity))
        prefix = key.rstrip("0123456789")
        digits = key[len(prefix) :]
        token = f"{prefix}{ENTITY_SEPARATOR}{digits}"
        quoted |= Q(
            Exists(
                readable_text_parts(OuterRef("message_id")).filter(
                    text__iregex=f"{ENTITY_LEFT}{token}{ENTITY_RIGHT}",
                )
            )
        )
    quoted |= Q(note__event_links__event=event)
    return (
        NoteEvidence.objects.filter(
            quoted,
            note__space_id=event.space_id,
            message__conversation__space_id=event.space_id,
            message__orphaned_at__isnull=True,
            note__analysis_job__state=AnalysisJob.State.READY,
            message__occurred_at__gte=event.opened_at,
        )
        .distinct()
        .select_related(
            "message__conversation",
            "message__reply_to",
            "note__analysis_job__created_by",
        )
        .prefetch_related("message__parts")
        .order_by("message_id", "pk")
    )


def inspect_event(event, *, deadline=None):
    """Plan chronology without writing, including independent earlier work."""
    if not event.opened_at:
        return Review("insufficient")
    if deadline is None:
        deadline = monotonic() + DEFAULT_EVENT_REVIEW_SECONDS
    try:
        return _inspect_event(event, deadline)
    except EvidenceBudgetExhausted:
        return Review("citation_limit")


def _inspect_event(event, deadline):
    candidates = []
    links = visible_event_evidence().filter(event=event).values("message_id")
    relevant = Q(eventparticipantevidence__message__reply_to_id__in=links) | Q(
        archived_reply_with_event(
            OuterRef("eventparticipantevidence__message_id"),
            event_id=event.pk,
        )
    )
    if event.entity_key:
        relevant |= Q(entity_key=event.entity_key)
    deferred = (
        EventSuggestion.objects.filter(
            relevant,
            space_id=event.space_id,
            status=EventSuggestion.Status.DEFERRED,
        )
        .distinct()
        .select_related("space", "created_by", "analysis_job")
        .order_by("pk")
    )
    assignments = list(
        assignment_rows(event).prefetch_related("message__parts")
    )
    replies = {}
    for page in _pages(deferred, deadline):
        messages = []
        for suggestion in page:
            _target, proof, outcome = inspect_deferred(suggestion, event=event)
            if proof:
                candidates.append(Review(outcome, proof, deferred=suggestion))
                messages.append(proof.message)
        replies.update(reply_targets(event.space_id, messages))
    last_message = None
    for page in _pages(_review_sources(event), deadline, by_message=True):
        sources = []
        for row in page:
            # The query groups citations of the same message consecutively.
            if row.message_id != last_message:
                sources.append(row)
                last_message = row.message_id
        relevant_messages = []
        for row in sources:
            texts = source_texts(row.message)
            matched = False
            for kind in ("reopen", "cancel", "complete", "waiting"):
                for clause in evidence_clauses(texts, kind):
                    proof = Proof(kind, row.message, clause)
                    candidates.append(
                        Review("candidate", proof, citation=row)
                    )
                    matched = True
            if matched:
                relevant_messages.append(row.message)
        replies.update(reply_targets(event.space_id, relevant_messages))

    applicable = []
    rejected = []
    for item in candidates:
        if deadline is not None and monotonic() >= deadline:
            raise EvidenceBudgetExhausted
        plan = {}
        outcome, actions = assess_resolution(
            event, item.proof, replies, assignments, plan=plan,
        )
        item = replace(
            item, outcome=outcome,
            references=frozenset(row.reference for row in actions)
            or frozenset(plan.get("scoped_references", ())),
        )
        if outcome in REVIEW_OUTCOMES or actions:
            applicable.append(item)
        else:
            rejected.append(item)
    ordered, conflict = _ordered_reviews(applicable)
    if conflict:
        return Review("conflict")
    if not ordered:
        return rejected[0] if rejected else Review("insufficient")

    projected = copy(event)
    resolved = set()
    steps = []
    for step in ordered:
        if deadline is not None and monotonic() >= deadline:
            raise EvidenceBudgetExhausted
        plan = {}
        outcome, actions = assess_resolution(
            projected, step.proof, replies, assignments,
            resolved=resolved, plan=plan,
        )
        resolved.update(row.pk for row in actions)
        if outcome not in REVIEW_OUTCOMES and not actions:
            continue
        steps.append(replace(step, outcome=outcome))
        if decision := project_resolution(
            projected, step.proof, outcome, origin="review", plan=plan,
        ):
            projected.status, projected.status_resolution = decision
    if not steps:
        return Review("unchanged")
    return replace(steps[-1], steps=tuple(steps))


def _apply_step(event, actor, result):
    if result.deferred:
        reconcile_completion(result.deferred, event=event, origin="review")
        return
    proof = result.proof
    message = proof.message
    citation = result.citation
    claim_key = sha256(proof.clause.encode()).hexdigest()[:16]
    suggestion = create_event_suggestion(
        actor=actor,
        note=citation.note,
        analysis_job=citation.note.analysis_job,
        title=event.title,
        summary=event.content,
        event_key=(
            f"review:{event.pk}:{message.pk}:{proof.kind}:{claim_key}"
        ),
        status=event.status,
        source_seqs=[message.ingest_seq],
        resolution={
            "kind": proof.kind,
            "seq": message.ingest_seq,
            "quote": proof.clause[:280],
            "target": event.event_key,
        },
    )
    if suggestion.status != EventSuggestion.Status.PENDING:
        return
    review_event_suggestion(
        actor=actor,
        suggestion=suggestion,
        decision=EventSuggestion.Status.ACCEPTED,
        source_messages=[message],
        target_event_key=event.event_key,
        origin="review",
    )


def _action_states(event):
    return {row.pk: row.action_status for row in assignment_rows(event)}


def _review_revision(event):
    citations = NoteEvidence.objects.filter(note__space_id=event.space_id)
    suggestions = EventSuggestion.objects.filter(space_id=event.space_id)
    return (
        event.updated_at, event.status_resolution,
        citations.aggregate(total=Count("pk"), latest=Max("pk")),
        suggestions.aggregate(latest=Max("updated_at")),
    )


def apply_review(event, actor, *, deadline=None):
    from chat_analysis.services import ensure_can_contribute

    ensure_can_contribute(actor, event.space)
    revision = _review_revision(event)
    result = inspect_event(event, deadline=deadline)
    if not result.steps:
        return result, False
    with transaction.atomic():
        event = Event.objects.select_for_update().get(
            pk=event.pk, space_id=event.space_id,
        )
        ensure_can_contribute(actor, event.space)
        # The wide scan is not done under the event lock. Fail closed if
        # event decisions or analyzed evidence changed while planning.
        if _review_revision(event) != revision:
            return Review("review_changed"), False
        before = (event.status, event.status_resolution)
        actions_before = _action_states(event)
        for step in result.steps:
            _apply_step(event, actor, step)
            event.refresh_from_db(fields=("status", "status_resolution"))
        actions_changed = sum(
            actions_before.get(pk) != status
            for pk, status in _action_states(event).items()
        )
        event_changed = before != (event.status, event.status_resolution)
        return replace(result, updated_actions=actions_changed), event_changed
