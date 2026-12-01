from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from django.db import close_old_connections
from django.utils import timezone
from rest_framework.test import APIClient

from agent_access.tests.test_cloud_access import (
    API,
    authorize,
    call,
    rpc,
)

from agent_access.models import McpConnectionCode, McpToken
from agent_access.tests.test_cloud_access import access  # noqa: F401

pytestmark = pytest.mark.django_db(transaction=True)


def issue(client, user, space, scopes=None):
    client.force_authenticate(user=user)
    return client.post(
        f"{API}/connections",
        {
            "space_id": str(space.pk),
            "days": 30,
            "scopes": scopes or ["todos:read"],
        },
        format="json",
    )


def redeem(client, code):
    return client.post(
        f"{API}/connections/exchange", {"code": code}, format="json"
    )


def test_pairing_keeps_oauth_and_revokes_one_connection(access):  # noqa: F811
    client, user, space, hidden = access
    legacy = authorize(client, user, space)["access_token"]
    assert issue(client, user, hidden).status_code == 400
    response = issue(client, user, space)
    assert response.status_code == 201
    issued = response.json()["data"]
    code = issued["code"]
    exchange = redeem(client, code)
    assert exchange.status_code == 200
    token = exchange.json()["data"]["access_token"]
    assert redeem(client, code).status_code == 400
    assert call(client, token, "list_spaces")["structuredContent"][
        "scopes"
    ] == ["todos:read"]
    assert call(client, token, "list_events", space_id=str(space.pk))[
        "isError"
    ]
    assert call(client, legacy, "list_events", space_id=str(space.pk))[
        "isError"
    ]
    assert (
        client.get(API).json()["data"]["connections"][0]["state"]
        == "unverified"
    )
    assert (
        client.post(
            f"{API}/connections/verify", HTTP_AUTHORIZATION=f"Bearer {token}"
        ).status_code
        == 204
    )
    assert (
        client.get(API).json()["data"]["connections"][0]["state"]
        == "connected"
    )
    assert client.delete(f"{API}/grants/{issued['id']}").status_code == 204
    assert rpc(client, token).status_code == 401
    assert rpc(client, legacy).status_code == 200


def test_pairing_expiry_and_pending_revocation(access):  # noqa: F811
    client, user, space, _ = access
    first = issue(client, user, space).json()["data"]
    McpConnectionCode.objects.filter(grant_id=first["id"]).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    expired = redeem(client, first["code"])
    assert expired.status_code == 400
    assert first["code"].encode() not in expired.content
    second = issue(client, user, space).json()["data"]
    client.delete(f"{API}/grants/{second['id']}")
    assert redeem(client, second["code"]).status_code == 400


def test_pairing_code_can_be_redeemed_once_concurrently(access):  # noqa: F811
    client, user, space, _ = access
    issued = issue(client, user, space).json()["data"]
    ready = Barrier(2)

    def exchange():
        try:
            ready.wait(timeout=5)
            return redeem(
                APIClient(HTTP_HOST="localhost:18080"), issued["code"]
            ).status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(exchange) for _ in range(2)]
        assert sorted(future.result(timeout=15) for future in futures) == [
            200,
            400,
        ]


def test_project_events_filters_and_visible_evidence(access):  # noqa: F811
    from chat_analysis.models import (
        Event,
        EventEvidence,
        EventNote,
        EventRelation,
        Note,
        NoteEvidence,
    )
    from chat_analysis.tests.test_event_extraction import make_conversation
    from chat_domain.models import Message

    client, user, space, hidden = access
    issued = issue(client, user, space, ["events:read"]).json()["data"]
    token = redeem(client, issued["code"]).json()["data"]["access_token"]
    conversation = make_conversation(space, "work", "Project chat")
    other = make_conversation(hidden, "private", "Private chat")
    now = timezone.now()
    events = {}
    for key, title, status, days in (
        ("new", "Project Atlas deploy", "in_progress", 1),
        ("previous", "Project Atlas check", "open", 2),
        ("closed", "Project Atlas close", "done", 1),
        ("old", "Project Atlas old", "open", 20),
        ("unrelated", "Other project", "open", 1),
    ):
        events[key] = Event.objects.create(
            space=space,
            created_by=user,
            event_key=key,
            title=title,
            status=status,
            last_activity_at=now - timedelta(days=days),
        )
    visible = Message.objects.create(
        conversation=conversation,
        message_key="m1",
        ingest_seq=1,
        occurred_at=now,
    )
    invisible = Message.objects.create(
        conversation=conversation,
        message_key="m2",
        ingest_seq=2,
        orphaned_at=now,
    )
    private = Message.objects.create(
        conversation=other, message_key="m3", ingest_seq=1
    )
    for event in events.values():
        EventEvidence.objects.create(
            event=event, message=visible, created_by=user
        )
    EventEvidence.objects.create(
        event=events["new"], message=invisible, created_by=user
    )
    EventEvidence.objects.bulk_create(
        [EventEvidence(event=events["new"], message=private, created_by=user)]
    )
    for key, messages in (
        ("visible", [visible]),
        ("mixed", [visible, invisible]),
    ):
        note = Note.objects.create(
            space=space,
            created_by=user,
            note_key=key,
            title=key,
            content=f"{key} progress",
        )
        EventNote.objects.create(
            event=events["new"], note=note, created_by=user
        )
        for message in messages:
            NoteEvidence.objects.create(note=note, message=message)
    EventRelation.objects.create(
        space=space,
        created_by=user,
        left_event=events["new"],
        right_event=events["previous"],
        relation_kind="related",
        decision="accepted",
    )
    args = {
        "space_id": str(space.pk),
        "query": "Atlas",
        "status": "unfinished",
        "activity_from": (now - timedelta(days=14)).isoformat(),
        "conversation_id": conversation.pk,
        "page_size": 1,
    }
    page = call(client, token, "list_events", **args)["structuredContent"]
    assert [item["id"] for item in page["items"]] == [events["new"].pk]
    second = call(
        client, token, "list_events", **args, page=page["next_page"]
    )["structuredContent"]
    assert [item["id"] for item in second["items"]] == [events["previous"].pk]
    assert second["next_page"] is None
    result = call(
        client,
        token,
        "get_event",
        space_id=str(space.pk),
        event_id=events["new"].pk,
    )["structuredContent"]
    assert result["status"] == "in_progress"
    assert [row["summary"] for row in result["progress"]] == [
        "visible progress"
    ]
    assert [row["id"] for row in result["related_events"]] == [
        events["previous"].pk
    ]
    assert [row["message_id"] for row in result["evidence"]] == [visible.pk]
    assert f"message_id={visible.pk}" in result["evidence"][0]["source_url"]
    assert "text" not in result["evidence"][0]
    assert call(
        client, token, "list_events", **{**args, "conversation_id": other.pk}
    )["isError"]


def test_paired_access_credential_expiration_is_enforced(access):  # noqa: F811
    client, user, space, _ = access
    issued = issue(client, user, space).json()["data"]
    token = redeem(client, issued["code"]).json()["data"]["access_token"]
    McpToken.objects.filter(grant_id=issued["id"]).update(
        access_expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert rpc(client, token).status_code == 401
