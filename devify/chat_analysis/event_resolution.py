"""Ground event state changes in retained messages and original assignments."""

import re
from dataclasses import dataclass
from datetime import datetime

from django.db.models import Q
from django.utils import timezone

from chat_analysis.completion_evidence import (
    artifacts_from_text,
    completed_action_kinds,
    evidence_clause,
    has_conflicting_scope,
    required_action_kinds,
    scope_matches,
)
from chat_analysis.event_relevance import (
    cited_participant_evidence,
    visible_event_evidence,
)
from chat_analysis.event_relevance_queries import action_rows
from chat_analysis.keys import entities_from_text, entity_lookup_keys
from chat_analysis.models import (
    Event,
    EventActionOverride,
    EventParticipantEvidence,
    EventRelation,
)
from chat_domain.models import ConversationIdentity, Message, MessagePart
from spaces.models import SpaceAuditLog
from spaces.services import audit_space_action


@dataclass(frozen=True)
class Proof:
    kind: str
    message: Message
    clause: str


def source_texts(message):
    return [
        part.text
        for part in message.parts.all()
        if part.kind == MessagePart.Kind.TEXT and part.text.strip()
    ]


def valid_source(message, space_id, now):
    return bool(
        message.orphaned_at is None
        and message.conversation.space_id == space_id
        and message.record_kind == Message.RecordKind.MESSAGE
        and message.occurred_at
        and message.occurred_at <= now
    )


def retained_sources(suggestion, sources):
    eligible = Message.objects.filter(
        pk__in={source.pk for source in sources},
        conversation_id=suggestion.analysis_job.conversation_id,
        conversation__space_id=suggestion.space_id,
        orphaned_at__isnull=True,
        record_kind=Message.RecordKind.MESSAGE,
    )
    if suggestion.note.generation_version:
        # Manually created legacy notes may not have a chunk evidence set.
        # Automatically generated suggestions may never cite outside it.
        eligible = eligible.filter(pk__in=suggestion.note.evidence.values(
            "message_id",
        ))
    return list(
        eligible.select_related("conversation").prefetch_related("parts")
    )


def read_proof(sources, proposed):
    if not proposed or "kind" not in proposed:
        return None
    matches = []
    for source in sources:
        if proposed.get("seq") not in (None, source.ingest_seq):
            continue
        clause = evidence_clause(
            source_texts(source),
            proposed["kind"],
            proposed.get("quote", ""),
        )
        if clause:
            matches.append(Proof(proposed["kind"], source, clause))
    return matches[0] if len(matches) == 1 else None


def read_compound_step(sources, replies):
    """Recover an observed substep from an exact reply without a claim."""
    matches = []
    for source in sources:
        original = replies.get(source.pk)
        if original is None:
            continue
        action = " ".join(source_texts(original))
        required = required_action_kinds(action)
        if len(required) < 2:
            continue
        clause = evidence_clause(
            source_texts(source), "complete", action=action,
        )
        observed = completed_action_kinds(clause, action=action)
        if observed and observed < required:
            matches.append(Proof("complete", source, clause))
    return matches[0] if len(matches) == 1 else None


def valid_assignee(source, chat_id, sender_key):
    if not source.sender_key or not sender_key:
        return False
    if source.conversation_id == chat_id:
        return source.sender_key == sender_key
    rows = (
        ConversationIdentity.objects.filter(
            conversation_id__in=(source.conversation_id, chat_id),
            conversation__space_id=source.conversation.space_id,
        )
        .filter(
            Q(
                conversation_id=source.conversation_id,
                sender_key=source.sender_key,
            )
            | Q(conversation_id=chat_id, sender_key=sender_key),
        )
        .values_list("conversation_id", "sender_key", "user_id")
    )
    source_users, target_users = set(), set()
    for conversation_id, key, user_id in rows:
        if conversation_id == chat_id and key == sender_key:
            target_users.add(user_id)
        elif (
            conversation_id == source.conversation_id
            and key == source.sender_key
        ):
            source_users.add(user_id)
    return len(source_users) == 1 and source_users == target_users


def assignment_rows(event):
    return (
        action_rows(
            cited_participant_evidence().filter(
                suggestion__event=event,
            )
        )
        .select_related("message__conversation")
        .order_by("pk")
    )


def _assignment_identity(row):
    return row.message_id, row.sender_key, row.action


def _anchor_candidates(space_id, clause):
    entities = entities_from_text(clause)
    artifacts = artifacts_from_text(clause)
    terms = Q(entity_key__in=entity_lookup_keys(entities))
    for name in sorted(artifacts):
        terms |= Q(title__icontains=name) | Q(entity_key__icontains=name)
    return Event.objects.filter(terms, space_id=space_id)


_SHORT_COMPLETION = re.compile(
    r"^(?:我)?(?:已(?:经)?发送|已发|发了|已完成|done|sent)"
    r"[。.!！\s]*$",
    re.I,
)


def target_for_proof(space_id, proof, replies, *, preferred=None):
    """Resolve exact replies; never fall back from an unresolved reply."""
    from chat_analysis.followups import has_explicit_reply

    source, clause = proof.message, proof.clause
    reply = replies.get(source.pk)
    visible = visible_event_evidence().filter(event__space_id=space_id)
    if reply is not None:
        if not valid_source(reply, space_id, timezone.now()):
            return None
        destination = visible.filter(message_id=reply.pk).values("event_id")
        candidates = Event.objects.filter(pk__in=destination)
    elif has_explicit_reply(source):
        return None
    else:
        candidates = _anchor_candidates(space_id, clause)
    ids = list(candidates.order_by("pk").values_list("pk", flat=True)[:2])
    if len(ids) > 1 or (
        ids and preferred is not None and ids[0] != preferred.pk
    ):
        return None
    if ids:
        return ids[0]
    # A preferred reducer target is not evidence that a failure or a wait
    # concerns this instance. Require a reply or a unique business anchor.
    if preferred is not None and reply is None and (
        proof.kind == "cancel"
        or (
            proof.kind == "complete"
            and not _SHORT_COMPLETION.fullmatch(clause.strip())
        )
    ):
        return preferred.pk
    return None


def _source_scope(event, proof, replies, assignments, *, reference=""):
    source, clause, kind = proof.message, proof.clause, proof.kind
    if (
        target_for_proof(event.space_id, proof, replies, preferred=event)
        is None
    ):
        return None, []
    other_events = visible_event_evidence().filter(
        event__space_id=event.space_id, message=source,
    ).exclude(event=event).values("event_id")
    if EventRelation.objects.filter(
        Q(left_event=event, right_event_id__in=other_events)
        | Q(right_event=event, left_event_id__in=other_events),
        space_id=event.space_id,
    ).filter(
        Q(decision=EventRelation.Decision.ACCEPTED)
        & ~Q(relation_kind=EventRelation.RelationKind.SAME)
        | Q(decision=EventRelation.Decision.REJECTED,
            relation_kind=EventRelation.RelationKind.SAME),
    ).exists():
        return None, []
    reply = replies.get(source.pk)
    matches = []
    for entry in assignments:
        origin = entry.message
        if (
            (reference and reference != entry.reference)
            or (reply is not None and reply.pk != origin.pk)
            or not origin.occurred_at
            or origin.occurred_at >= source.occurred_at
            or not scope_matches(
                clause, entry.action, exact=bool(reply), kind=kind
            )
            or not valid_assignee(
                source,
                origin.conversation_id,
                origin.sender_key if kind == "cancel" else entry.sender_key,
            )
        ):
            continue
        origin_text = " ".join(source_texts(origin))
        if has_conflicting_scope(clause, origin_text):
            continue
        if origin.conversation_id != source.conversation_id and not (
            entities_from_text(clause) & entities_from_text(origin_text)
            or artifacts_from_text(clause) & artifacts_from_text(origin_text)
        ):
            continue
        matches.append(entry)
    if not reference:
        matches = list(
            {
                _assignment_identity(entry): entry
                for entry in reversed(matches)
            }.values()
        )
    if reference:
        return (
            (matches[0].message, matches) if len(matches) == 1 else (None, [])
        )

    if reply is not None:
        origins = [reply]
    else:
        origins = [
            link.message
            for link in visible_event_evidence()
            .filter(
                event=event,
                message__occurred_at__lt=source.occurred_at,
            )
            .select_related("message__conversation")
            .prefetch_related(
                "message__parts",
            )
            .order_by("message__occurred_at", "pk")[:16]
        ]
    for origin in origins:
        if not valid_source(origin, event.space_id, source.occurred_at):
            continue
        if origin.occurred_at >= source.occurred_at:
            continue
        raw = " ".join(source_texts(origin))
        if (
            not raw
            or has_conflicting_scope(clause, raw)
            or has_conflicting_scope(clause, event.title)
            or not scope_matches(clause, raw, exact=bool(reply), kind=kind)
        ):
            continue
        if kind == "cancel" and not valid_assignee(
            source,
            origin.conversation_id,
            origin.sender_key,
        ):
            continue
        if origin.conversation_id != source.conversation_id and not (
            valid_assignee(source, origin.conversation_id, origin.sender_key)
            and (
                entities_from_text(clause) & entities_from_text(raw)
                or artifacts_from_text(clause) & artifacts_from_text(raw)
            )
        ):
            continue
        if (
            kind in ("complete", "reopen", "waiting")
            and not matches
            and not (
                valid_assignee(
                    source, origin.conversation_id, origin.sender_key
                )
            )
        ):
            continue
        return origin, matches
    # An exact, valid action reference still works if the event has years
    # of message history and its assignment was outside the context window.
    if len(matches) == 1 and kind != "cancel":
        return matches[0].message, matches
    return None, []


def _audit(event, before, decision, *, actor, action):
    audit_space_action(
        actor=actor,
        space=event.space,
        action=action,
        resource_type="event",
        resource_id=event.pk,
        metadata={"before": before, "after": event.status, **decision},
    )


def set_manual_status(event, status, actor):
    """The caller holds the event lock; reasserting a status is a decision."""
    before = event.status
    event.status = status
    event.status_resolution = {
        "kind": "manual",
        "source": "manual",
        "at": timezone.now().isoformat(),
        "actor_id": actor.pk,
        "reason": "status_selected",
    }
    event.save(update_fields=("status", "status_resolution", "updated_at"))
    _audit(
        event,
        before,
        event.status_resolution,
        actor=actor,
        action="chat.event_state_changed",
    )


def _prior_decision(event):
    current = event.status_resolution or {}
    if current.get("at"):
        return datetime.fromisoformat(current["at"]), current.get("source")
    # Only explicit status audits are evidence of a manual decision. Old
    # generic PATCH audits also include title and body edits.
    stamp = (
        SpaceAuditLog.objects.filter(
            space_id=event.space_id,
            resource_type="event",
            resource_id=str(event.pk),
            action="chat.event_updated",
            metadata__status_recorded=True,
        )
        .values_list("created_at", flat=True)
        .first()
    )
    if stamp:
        return stamp, "legacy_manual"
    if event.status == Event.Status.DONE:
        return event.last_activity_at, "legacy_terminal"
    return None, None


def _protected(event, proof):
    stamp, authority = _prior_decision(event)
    return stamp and proof.message.occurred_at <= stamp, authority


_WHOLE_GOAL = re.compile(
    r"整个(?:项目|任务|事项|交付)|全部(?:交付|工作|任务)|"
    r"原任务取消|项目终止|所有相关交付|"
    r"\b(?:entire|whole) (?:project|task|event|delivery)\b",
    re.I,
)
_REFERENCED_GOAL = re.compile(
    r"^(?:不用做了|原任务取消)[。.!！\s]*$"
)


def _step_record(event, origin, proof):
    # Only claim evidence already judged against this source span; never
    # translate the full assignment description into completed steps.
    current = event.status_resolution or {}
    previous = current.get("step_evidence") or {}
    if previous.get("origin_id") != origin.pk:
        previous = {}
    observed = completed_action_kinds(
        proof.clause, action=" ".join(source_texts(origin)),
    )
    if not observed:
        return previous
    previous_at = previous.get("at")
    current_at = proof.message.occurred_at
    newer = not previous_at or current_at >= datetime.fromisoformat(
        previous_at,
    )
    return {
        "origin_id": origin.pk,
        "steps": sorted(set(previous.get("steps", ())) | observed),
        "at": current_at.isoformat() if newer else previous_at,
        "message_id": (
            proof.message.pk if newer else previous["message_id"]
        ),
    }


def _covers_assignment(event, entry, proof):
    if proof.kind != "complete":
        return True
    required = required_action_kinds(entry.action)
    if len(required) < 2:
        return True
    observed = completed_action_kinds(
        proof.clause, action=entry.action,
    )
    prior = (event.status_resolution or {}).get("step_evidence") or {}
    if prior.get("origin_id") == entry.message_id:
        observed = observed | set(prior["steps"])
    return required <= observed


def check_action(event, proof, replies, assignments, reference):
    """Revalidate model-selected action references against the locked event."""
    if not valid_source(proof.message, event.space_id, timezone.now()):
        return None
    _, matches = _source_scope(
        event,
        proof,
        replies,
        assignments,
        reference=reference,
    )
    if len(matches) != 1 or not _covers_assignment(event, matches[0], proof):
        return None
    if proof.kind == "cancel":
        # A model reference cannot disambiguate an unscoped cancellation.
        _, scoped = _source_scope(event, proof, replies, assignments)
        if len(scoped) != 1 or _assignment_identity(scoped[0]) != (
            _assignment_identity(matches[0])
        ):
            return None
    return matches[0]


def _cancellation(event, proof, origin, matches, assignments, replies):
    entries = [
        row for row in assignments
        if row.action_status == "open" and row.message.occurred_at
        and row.message.occurred_at < proof.message.occurred_at
    ]
    sole_origin_goal = (
        replies.get(proof.message.pk) == origin
        and _REFERENCED_GOAL.fullmatch(proof.clause)
        and all(row.message_id == origin.pk for row in entries)
        and len({_assignment_identity(row) for row in entries}) <= 1
        and len(required_action_kinds(" ".join(source_texts(origin)))) <= 1
    )
    whole = (
        sole_origin_goal
        or (
            _WHOLE_GOAL.search(proof.clause)
            and target_for_proof(event.space_id, proof, replies) == event.pk
        )
    )
    if whole:
        # Independent follow-ups and explicit viewer corrections are not
        # part of the historical delivery being cancelled.
        if not any(
            row.kind == EventParticipantEvidence.Kind.FOLLOW_UP
            for row in entries
        ) and not EventActionOverride.objects.filter(
            event=event, state=EventActionOverride.State.OPEN,
        ).exists():
            return "cancel", tuple(entries)
    if len(matches) == 1:
        return "action_cancel", tuple(
            row for row in matches if row.action_status == "open"
        )
    return "conflict", ()


def assess_resolution(event, proof, replies, assignments, resolved=(), *,
                      plan=None):
    """Pure with respect to writes. Shared state is not a viewer override."""
    if proof is None or not valid_source(
        proof.message,
        event.space_id,
        timezone.now(),
    ):
        return "insufficient", ()
    if event.opened_at and proof.message.occurred_at < event.opened_at:
        return "insufficient", ()
    origin, matches = _source_scope(event, proof, replies, assignments)
    if origin is None:
        return "conflict", ()
    if plan is not None:
        plan["scoped_references"] = [row.reference for row in matches]
    kind = proof.kind
    open_matching = [
        row for row in matches
        if row.action_status == "open"
        and _covers_assignment(event, row, proof)
    ]
    inferred = (
        tuple(open_matching)
        if (kind == "complete" and len(open_matching) == 1)
        else ()
    )
    protected, authority = _protected(event, proof)
    current = event.status_resolution or {}
    prior = current.get("step_evidence") or {}
    same_progress = (
        kind == "complete" and current.get("kind") == "partial"
        and prior.get("origin_id") == origin.pk
    )
    if protected and not (
        same_progress and authority not in ("manual", "legacy_manual")
    ):
        if authority in ("manual", "legacy_manual"):
            return "manual", ()
        if kind == "cancel":
            outcome, rows = _cancellation(
                event, proof, origin, matches, assignments, replies,
            )
            if outcome == "action_cancel":
                return outcome, rows
        return "stale", inferred
    if kind == "reopen":
        return "reopen", ()
    if event.status == Event.Status.DONE:
        return "unchanged", inferred
    if kind == "cancel":
        return _cancellation(event, proof, origin, matches, assignments,
                             replies)
    if kind == "waiting":
        return "waiting", ()

    original = " ".join(source_texts(origin))
    required = required_action_kinds(original)
    if len(required) > 1:
        steps = _step_record(event, origin, proof)
        if plan is not None and steps:
            plan["step_evidence"] = steps
    else:
        steps = {}
    resolved_ids = set(resolved) | {row.pk for row in inferred}
    resolved_actions = {
        _assignment_identity(row)
        for row in assignments
        if row.pk in resolved_ids
    }
    if any(
        row.action_status == "open"
        and _assignment_identity(row) not in resolved_actions
        and row.kind != EventParticipantEvidence.Kind.FOLLOW_UP
        for row in assignments
    ):
        return "partial", inferred

    if len(required) > 1:
        covered = set(steps.get("steps", ()))
        for row in assignments:
            if row.action_status == "done" or row.pk in resolved_ids:
                atomic = required_action_kinds(row.action)
                if len(atomic) == 1:
                    covered |= atomic
        if not required <= covered:
            return "partial", inferred
    return "complete", inferred


def project_resolution(event, proof, outcome, *, origin, plan=None):
    """The same pure decision projection is used by preview and apply."""
    if outcome not in ("complete", "cancel", "reopen", "waiting", "partial"):
        return None
    source = proof.message
    status = (
        Event.Status.DONE
        if outcome in ("complete", "cancel")
        else Event.Status.IN_PROGRESS
    )
    decision = {
        "kind": outcome,
        "source": origin,
        "at": source.occurred_at.isoformat(),
        "message_id": source.pk,
        "message_key": source.message_key,
        "conversation_id": source.conversation_id,
        "reason": "cited_" + proof.kind,
    }
    if source.sender_key:
        decision["sender_key"] = source.sender_key
    if plan and plan.get("step_evidence"):
        steps = plan["step_evidence"]
        decision["step_evidence"] = steps
        if datetime.fromisoformat(steps["at"]) > source.occurred_at:
            # An older step may fill a gap in an already-grounded partial
            # decision. Keep the newer decision's business time and source.
            old = event.status_resolution or {}
            for field in ("at", "message_id", "message_key",
                          "conversation_id", "sender_key"):
                if field in old:
                    decision[field] = old[field]
                else:
                    decision.pop(field, None)
    elif outcome in ("waiting", "partial"):
        previous = (event.status_resolution or {}).get("step_evidence")
        if previous:
            decision["step_evidence"] = previous
    return status, decision


def apply_resolution(event, proof, outcome, *, actor, suggestion, origin,
                     plan=None):
    projected = project_resolution(
        event, proof, outcome, origin=origin, plan=plan,
    )
    if projected is None:
        return False
    before = event.status
    event.status, decision = projected
    previous = event.status_resolution or {}
    decision["analysis_job_id"] = (
        previous.get("analysis_job_id")
        if decision["message_id"] != proof.message.pk
        else suggestion.analysis_job_id
    )
    if before == event.status and decision == event.status_resolution:
        return False
    event.status_resolution = decision
    fields = ["status", "status_resolution", "updated_at"]
    if outcome in ("complete", "cancel", "reopen"):
        event.content = suggestion.summary
        fields.append("content")
    event.save(update_fields=fields)
    _audit(
        event,
        before,
        decision,
        actor=None if origin == "review" else actor,
        action="chat.event_state_changed",
    )
    return True
