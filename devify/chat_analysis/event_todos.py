"""Read and correct personal actions without changing the shared event."""

from django.db import transaction

from chat_analysis.event_relevance import cited_participant_evidence
from chat_analysis.event_relevance_queries import (
    action_rows,
    viewer_evidence,
    with_viewer_todo_status,
)
from chat_analysis.models import (
    Event,
    EventActionOverride,
    EventParticipantEvidence,
)
from chat_analysis.services import ChatAnalysisError, ensure_can_contribute


def _actions(rows):
    actions = {}
    references = set()
    for row in rows.order_by("pk").values(
        "suggestion__event_id", "message__conversation_id", "message_id",
        "sender_key", "sender_name", "reference", "action", "kind",
        "action_status",
    ):
        scope = (
            row["suggestion__event_id"], row["message__conversation_id"],
            row["sender_key"],
        )
        reference = (*scope, row["reference"])
        if reference in references:
            continue
        references.add(reference)
        key = (*scope, row["message_id"], row["action"])
        actions.setdefault(key, {
            "reference": row["reference"],
            "action": row["action"],
            "kind": row["kind"],
            "status": row["action_status"],
            "assignee": row["sender_name"],
            "evidence_message_id": row["message_id"],
        })
    return actions


def viewer_todos(event_ids, user_id, *, detail=False):
    """Project the requested events, using the same rules as SQL filters."""
    event_ids = list(event_ids)
    if not event_ids:
        return {}
    events = with_viewer_todo_status(
        Event.objects.filter(pk__in=event_ids).order_by(), user_id,
    )
    result = {}
    for event_id, status in events.values_list("pk", "viewer_todo_status"):
        result[event_id] = {
            "viewer_todo_status": status,
            "viewer_actions": [],
        }
        if detail:
            result[event_id].update(
                viewer_completed_actions=[], other_actions=[],
            )

    mine = _actions(action_rows(
        viewer_evidence(user_id).filter(suggestion__event_id__in=event_ids),
        viewer_id=user_id,
    ))
    for key, action in mine.items():
        if action["status"] == "open":
            result[key[0]]["viewer_actions"].append(action)
        elif detail:
            result[key[0]]["viewer_completed_actions"].append(action)
    if detail:
        shared = _actions(action_rows(cited_participant_evidence().filter(
            suggestion__event_id__in=event_ids,
        )))
        for key, action in shared.items():
            if key not in mine:
                result[key[0]]["other_actions"].append(action)
    return result


@transaction.atomic
def correct_viewer_action(*, actor, event, reference, operation):
    ensure_can_contribute(actor, event.space)
    if operation not in ("complete", "end_follow_up", "reopen"):
        raise ChatAnalysisError("Invalid personal action operation.")
    if not Event.objects.select_for_update().filter(pk=event.pk).exists():
        raise ChatAnalysisError("No matching personal action.")
    rows = action_rows(viewer_evidence(actor.pk).filter(
        suggestion__event=event, reference=reference,
    ))
    kinds = {
        kind for ref, kind in rows.order_by().values_list("reference", "kind")
        if ref == reference
    }
    if len(kinds) != 1:
        raise ChatAnalysisError("No matching personal action.")
    is_follow_up = kinds == {EventParticipantEvidence.Kind.FOLLOW_UP}
    if (
        operation == "end_follow_up" and not is_follow_up
        or operation == "complete" and is_follow_up
    ):
        raise ChatAnalysisError("Operation does not match the action kind.")
    state = (
        EventActionOverride.State.OPEN if operation == "reopen"
        else EventActionOverride.State.DONE
    )
    EventActionOverride.objects.update_or_create(
        event=event, user=actor, reference=reference,
        defaults={"state": state},
    )
