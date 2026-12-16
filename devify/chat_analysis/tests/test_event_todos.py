from itertools import count

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient

from chat_analysis.models import (
    Event,
    EventEvidence,
    EventParticipantEvidence,
    EventSuggestion,
    Note,
)
from chat_analysis.services import merge_events
from chat_analysis.tests.test_event_extraction import (
    make_conversation,
    make_job,
    make_space,
)
from chat_analysis.tests.test_event_relevance import add_member, named_message
from chat_analysis.topic_services import question_context
from chat_domain.services import merge_messages
from spaces.models import SpaceAuditLog, SpaceMembership

pytestmark = [pytest.mark.django_db, pytest.mark.integration]


@pytest.fixture
def personal_event():
    owner = User.objects.create_user(username="todo-owner")
    space = make_space(owner, "personal-actions")
    chat = make_conversation(space, "release", "Release")
    alice = add_member(space, chat, "todo-alice", "alice")
    bob = add_member(space, chat, "todo-bob", "bob")
    event = Event.objects.create(
        space=space, created_by=owner, event_key="release", title="Release",
        status=Event.Status.IN_PROGRESS,
    )
    job = make_job(space, owner, chat, 50)
    note = Note.objects.create(
        space=space, created_by=owner, note_key="release", title="Release",
    )
    suggestion = EventSuggestion.objects.create(
        space=space, analysis_job=job, note=note, event=event,
        created_by=owner, event_key=event.event_key, title=event.title,
        status=EventSuggestion.Status.ACCEPTED,
    )
    seq = count(1)

    def add(
        person, reference, action="", *, state="open", source=chat,
        kind="action",
    ):
        message = named_message(source, next(seq), action or state, "Manager")
        link = EventEvidence(event=event, message=message, created_by=owner)
        if source.space_id == space.pk:
            link.save()
        else:
            # Simulate an invalid historical link to the wrong space.
            EventEvidence.objects.bulk_create([link])
        return EventParticipantEvidence.objects.create(
            suggestion=suggestion, message=message, sender_key=person,
            sender_name=person.title(), state=state, reference=reference,
            action=action, kind=kind,
        )

    return event, alice, bob, add


def test_personal_corrections_are_per_action_and_do_not_close_event(
    personal_event,
):
    event, alice, bob, add = personal_event
    add("alice", "deploy", "Deploy release")
    add("alice", "deploy", "Deploy release")
    add("alice", "review", "Remind QA", kind="follow_up")
    add("bob", "test", "Test release")
    other_space = make_space(bob, "other-space-actions")
    other_chat = make_conversation(other_space, "other", "Other")
    add("alice", "deploy", state="done", source=other_chat)
    add("alice", "private", "Private task", source=other_chat)
    client = APIClient()
    client.force_authenticate(user=alice)
    url = f"/api/v1/events/{event.pk}"
    actions = f"{url}/personal-actions"

    def change(reference, operation):
        return client.patch(
            actions, {"reference": reference, "operation": operation},
            format="json",
        )

    def detail():
        return client.get(url).json()["data"]

    assert [row["reference"] for row in detail()["viewer_actions"]] == [
        "deploy", "review",
    ]
    outsider = User.objects.create_user(username="todo-outsider")
    client.force_authenticate(user=outsider)
    assert change("deploy", "complete").status_code == 404
    client.force_authenticate(user=alice)
    assert change("test", "complete").status_code == 400
    assert change("DEPLOY", "complete").status_code == 400
    assert change("review", "complete").status_code == 400
    assert change("deploy", "complete").status_code == 200
    assert [row["reference"] for row in detail()["viewer_actions"]] == [
        "review",
    ]
    assert detail()["viewer_todo_status"] == "unfinished"
    assert change("review", "end_follow_up").status_code == 200
    assert change("review", "end_follow_up").status_code == 200
    assert detail()["viewer_todo_status"] == "done"
    assert detail()["status"] == "in_progress"
    assert not SpaceAuditLog.objects.filter(
        space=event.space, action="chat.event_personal_action_updated",
    ).exists()
    shared = client.get(f"/api/v1/spaces/{event.space_id}/events", {
        "status": "unfinished", "include_relevance_counts": "true",
    }).json()["data"]
    assert [row["id"] for row in shared["list"]] == [event.pk]

    client.force_authenticate(user=bob)
    assert detail()["viewer_todo_status"] == "unfinished"
    assert [row["reference"] for row in detail()["viewer_actions"]] == [
        "test",
    ]
    assert len(detail()["other_actions"]) == 2
    assert change("review", "reopen").status_code == 400
    SpaceMembership.objects.filter(space=event.space, user=bob).update(
        role=SpaceMembership.Role.GUEST,
    )
    assert detail()["can_update_personal_actions"] is False
    assert change("test", "complete").status_code == 403

    client.force_authenticate(user=event.created_by)
    response = client.patch(url, {"status": "done"}, format="json")
    assert response.status_code == 200
    client.force_authenticate(user=alice)
    add("alice", "new-report", "Send release report")
    assert detail()["viewer_todo_status"] == "unfinished"
    assert [row["reference"] for row in detail()["viewer_actions"]] == [
        "new-report",
    ]
    assert change("deploy", "reopen").status_code == 200
    add("alice", "deploy", state="done")
    assert [row["reference"] for row in detail()["viewer_actions"]] == [
        "deploy", "new-report",
    ]
    response = client.get(f"/api/v1/spaces/{event.space_id}/events", {
        "viewer_relevance": "my_todo", "status": "unfinished",
    })
    rows = response.json()["data"]["list"]
    assert [(row["id"], row["status"]) for row in rows] == [(event.pk, "done")]


def test_partial_legacy_evidence_is_not_completed_or_inferred_as_work(
    personal_event,
):
    event, alice, bob, add = personal_event
    add("alice", "no-assignment", state="done")
    add("bob", "", state="related")
    client = APIClient()
    client.force_authenticate(user=alice)
    path = f"/api/v1/spaces/{event.space_id}/events"
    query = {"viewer_relevance": "my_todo", "page_size": 1}
    for status in ("unfinished", "done"):
        assert client.get(path, {
            **query, "viewer_todo_status": status,
        }).json()["data"]["pagination"]["total"] == 0
    data = client.get(path, {
        **query, "viewer_todo_status": "unknown",
    }).json()["data"]
    assert data["pagination"]["total"] == 1
    assert data["relevance_counts"] == {
        "my_todo": 1, "related": 0, "other": 0,
    }
    assert data["list"][0]["viewer_actions"] == []
    client.force_authenticate(user=bob)
    data = client.get(f"/api/v1/events/{event.pk}").json()["data"]
    assert data["viewer_relevance"] == "related"
    assert data["viewer_todo_status"] is None


def test_sender_keys_do_not_cross_accounts_or_conversations(personal_event):
    event, alice, _, add = personal_event
    another_chat = make_conversation(event.space, "another", "Another")
    add("alice", "different-conversation", "Run QA", source=another_chat)
    add("alice ", "different-account", "Deploy")
    client = APIClient()
    client.force_authenticate(user=alice)
    path = f"/api/v1/spaces/{event.space_id}/events"
    data = client.get(path, {
        "viewer_relevance": "my_todo", "viewer_todo_status": "unfinished",
    }).json()["data"]
    assert data["pagination"]["total"] == 0
    detail = client.get(f"/api/v1/events/{event.pk}").json()["data"]
    assert detail["viewer_todo_status"] is None
    assert detail["viewer_actions"] == []


def test_daily_report_and_question_use_the_requesting_viewers_actions(
    personal_event,
):
    event, alice, bob, add = personal_event
    add("alice", "deploy", "Deploy release")
    add("alice", "deploy", state="done")
    add("bob", "test", "Test release")
    client = APIClient()
    client.force_authenticate(user=alice)
    response = client.post(
        f"/api/v1/spaces/{event.space_id}/reports",
        {"request_key": "daily", "title": "Daily report"}, format="json",
    )
    assert response.status_code == 202
    path = f"/api/v1/reports/{response.json()['data']['id']}"
    for viewer, status, actions in (
        (alice, "done", []),
        (bob, "unfinished", ["Test release"]),
    ):
        client.force_authenticate(user=viewer)
        report = client.get(path).json()["data"]
        question = question_context(space=event.space, viewer_id=viewer.pk)
        for row in (report["viewer_todos"][0], question["events"][0]):
            assert row["id"] == event.pk
            assert row["status"] == "in_progress"
            assert row["viewer_todo_status"] == status
            assert [
                item["action"] for item in row["viewer_actions"]
            ] == actions


def test_merging_events_keeps_personal_corrections_and_report_links(
    personal_event,
):
    event, alice, _, add = personal_event
    add("alice", "deploy", "Deploy release")
    client = APIClient()
    client.force_authenticate(user=alice)
    response = client.patch(f"/api/v1/events/{event.pk}/personal-actions", {
        "reference": "deploy", "operation": "complete",
    }, format="json")
    assert response.status_code == 200
    report = client.post(f"/api/v1/spaces/{event.space_id}/reports", {
        "request_key": "merged", "title": "Daily report",
    }, format="json")
    assert report.status_code == 202
    target = Event.objects.create(
        space=event.space, created_by=event.created_by,
        event_key="canonical", title="Canonical event",
    )
    merge_events(actor=event.created_by, source=event, target=target)
    detail = client.get(f"/api/v1/events/{target.pk}").json()["data"]
    assert detail["viewer_todo_status"] == "done"
    report_id = report.json()["data"]["id"]
    todos = client.get(f"/api/v1/reports/{report_id}").json()["data"][
        "viewer_todos"
    ]
    assert [(row["id"], row["viewer_todo_status"]) for row in todos] == [
        (target.pk, "done"),
    ]


def test_merging_message_copies_does_not_leave_a_duplicate_open(
    personal_event,
):
    event, alice, _, add = personal_event
    first = add("alice", "one", "Deploy release")
    second = add("alice", "two", "Deploy release")
    add("alice", "one", state="done")
    merge_messages(source=first.message, target=second.message)
    client = APIClient()
    client.force_authenticate(user=alice)
    url = f"/api/v1/events/{event.pk}"
    data = client.get(url).json()["data"]
    assert data["viewer_todo_status"] == "done"
    assert len(data["viewer_completed_actions"]) == 1
    assert data["viewer_actions"] == []


def test_older_personal_work_is_available_to_ai_even_with_recent_noise(
    personal_event,
):
    event, alice, _, add = personal_event
    add("alice", "deploy", "Deploy release")
    Event.objects.bulk_create([
        Event(
            space=event.space, created_by=event.created_by,
            event_key=f"unrelated-{index}", title="Unrelated update",
            last_activity_at=timezone.now(),
        )
        for index in range(101)
    ])
    context = question_context(space=event.space, viewer_id=alice.pk)
    assert context["events"][0]["id"] == event.pk
    assert context["events"][0]["viewer_todo_status"] == "unfinished"
    assert context["scope"]["context_truncated"] is True
