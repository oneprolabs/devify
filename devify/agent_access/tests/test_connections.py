from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from django.db import close_old_connections
from django.utils import timezone
from rest_framework.test import APIClient

from agent_access.models import McpConnectionCode, McpGrant, McpToken
from agent_access.tests import test_cloud_access as oauth_fixtures
from agent_access.tests.test_cloud_access import access  # noqa: F401
from agent_access.tests.test_cloud_access import (
    API,
    authorize,
    call,
    rpc,
)

pytestmark = pytest.mark.django_db(transaction=True)


def issue(client, user, space, scopes=None, days=30, **options):
    client.force_authenticate(user=user)
    return client.post(
        f"{API}/connections",
        {
            "space_id": str(space.pk),
            "days": days,
            "scopes": scopes or ["todos:read"],
            **options,
        },
        format="json",
    )


def exchange(code):
    return APIClient(HTTP_HOST="localhost:18080").post(
        f"{API}/connections/exchange", {"code": code}, format="json"
    )


def test_new_prompt_grants_only_chat_data(access):  # noqa: F811
    client, user, space, _ = access
    scopes = ["todos:read", "reports:read", "events:read"]
    assert issue(client, user, space, ["email:read"]).status_code == 400
    issued = issue(client, user, space, scopes)
    assert issued.status_code == 201
    token = exchange(issued.json()["data"]["code"]).json()["data"][
        "access_token"
    ]
    names = {
        tool["name"] for tool in rpc(client, token).json()["result"]["tools"]
    }
    assert names == {
        "list_spaces",
        "list_todos",
        "list_reports",
        "get_report",
        "list_events",
        "get_event",
    }
    assert not call(client, token, "list_events", space_id=str(space.pk))[
        "isError"
    ]
    assert call(
        client, token, "search_email", space_id=str(space.pk), query="test"
    )["isError"]


def test_native_direct_token_is_scoped_and_revocable(access):  # noqa: F811
    client, user, space, other = access
    denied = issue(client, user, other, direct_token=True)
    assert denied.status_code == 400

    issued = issue(client, user, space, direct_token=True)
    assert issued.status_code == 201
    assert "no-store" in issued.headers["Cache-Control"]
    data = issued.json()["data"]
    token = data["access_token"]
    assert "code" not in data
    assert not McpConnectionCode.objects.filter(grant_id=data["id"]).exists()
    assert not call(client, token, "list_todos", space_id=str(space.pk))[
        "isError"
    ]
    assert call(client, token, "list_todos", space_id=str(other.pk))[
        "isError"
    ]
    assert exchange(token).status_code == 400
    assert token not in client.get(API).content.decode()
    assert client.delete(f"{API}/grants/{data['id']}").status_code == 204
    assert rpc(client, token).status_code == 401


def test_native_code_expiration_and_revocation(access):  # noqa: F811
    client, user, space, _ = access
    expired = issue(client, user, space).json()["data"]
    McpConnectionCode.objects.filter(grant_id=expired["id"]).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert exchange(expired["code"]).status_code == 400
    revoked = issue(client, user, space).json()["data"]
    assert client.delete(f"{API}/grants/{revoked['id']}").status_code == 204
    assert exchange(revoked["code"]).status_code == 400
    assert not McpToken.objects.filter(
        grant_id__in=(expired["id"], revoked["id"])
    ).exists()


def test_nonexpiring_connection_keeps_short_lived_code(access):  # noqa: F811
    client, user, space, _ = access
    before = timezone.now()
    issued = issue(client, user, space, days=0)
    assert issued.status_code == 201
    data = issued.json()["data"]
    assert data["expires_at"] is None
    code = McpConnectionCode.objects.get(grant_id=data["id"])
    assert before < code.expires_at <= timezone.now() + timedelta(minutes=5)

    pending = client.get(API).json()["data"]["connections"][0]
    assert pending["expires_at"] is None
    assert pending["state"] == "pending"

    redeemed = exchange(data["code"])
    assert redeemed.status_code == 200
    credential = redeemed.json()["data"]
    assert credential["expires_at"] is None
    token = credential["access_token"]
    assert exchange(data["code"]).status_code == 400
    assert McpToken.objects.get(grant_id=data["id"]).access_expires_at is None
    assert rpc(client, token).status_code == 200
    assert client.delete(f"{API}/grants/{data['id']}").status_code == 204
    assert rpc(client, token).status_code == 401


def test_native_code_can_be_exchanged_once_concurrently(access):  # noqa: F811
    client, user, space, _ = access
    issued = issue(client, user, space).json()["data"]
    ready = Barrier(2)

    def redeem():
        try:
            ready.wait(timeout=5)
            return exchange(issued["code"])
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as workers:
        attempts = [workers.submit(redeem) for _ in range(2)]
        responses = [attempt.result(timeout=15) for attempt in attempts]
    assert sorted(response.status_code for response in responses) == [200, 400]
    assert McpToken.objects.filter(grant_id=issued["id"]).count() == 1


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
    token = exchange(issued["code"]).json()["data"]["access_token"]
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


def test_direct_credential_expiration_is_enforced(access):  # noqa: F811
    client, user, space, _ = access
    issued = issue(client, user, space, days=7).json()["data"]
    token = exchange(issued["code"]).json()["data"]["access_token"]
    expiry = timezone.now() - timedelta(minutes=1)
    McpGrant.objects.filter(pk=issued["id"]).update(
        expires_at=expiry, created_at=expiry - timedelta(days=7)
    )
    McpToken.objects.filter(grant_id=issued["id"]).update(
        access_expires_at=expiry
    )
    response = rpc(client, token)
    assert response.status_code == 401
    assert response.json()["reason"] == "credential_expired"
    unused = issue(client, user, space, days=7).json()["data"]
    McpConnectionCode.objects.filter(grant_id=unused["id"]).update(
        expires_at=expiry
    )
    rows = client.get(API).json()["data"]["connections"]
    assert [(row["id"], row["state"], row["days"]) for row in rows] == [
        (issued["id"], "expired", 7)
    ]
    assert client.delete(f"{API}/grants/{issued['id']}").status_code == 204
    assert rpc(client, token).json() == {"error": "invalid_token"}
    assert client.get(API).json()["data"]["connections"] == []

    replacement = issue(client, user, space, days=7).json()["data"]
    new_token = exchange(replacement["code"]).json()["data"]["access_token"]
    assert rpc(client, new_token).status_code == 200
    rows = client.get(API).json()["data"]["connections"]
    assert [(row["id"], row["scopes"], row["days"]) for row in rows] == [
        (replacement["id"], ["todos:read"], 7)
    ]


def test_oauth_expiry_uses_refresh_deadline(access):  # noqa: F811
    client, user, space, _ = access
    original = authorize(client, user, space, ["todos:read"])
    oauth = client.get(API).json()["data"]["grant"]
    expiry = timezone.now() - timedelta(seconds=1)
    records = McpToken.objects.filter(grant_id=oauth["id"])
    records.update(access_expires_at=expiry)
    assert rpc(client, original["access_token"]).json() == {
        "error": "invalid_token"
    }
    assert client.get(API).json()["data"]["grant"]["state"] == "oauth"
    response = oauth_fixtures.exchange(
        client, grant_type="refresh_token",
        refresh_token=original["refresh_token"],
    )
    assert response.status_code == 200
    assert rpc(client, response.json()["access_token"]).status_code == 200
    records.filter(rotated_at__isnull=True).update(
        access_expires_at=expiry, refresh_expires_at=expiry
    )
    assert client.get(API).json()["data"]["grant"]["state"] == "oauth_expired"
    refresh = oauth_fixtures.exchange(
        client, grant_type="refresh_token",
        refresh_token=response.json()["refresh_token"],
    )
    assert refresh.status_code == 400
    assert refresh.json()["error"] == "invalid_grant"


@pytest.mark.parametrize(
    ("client_kind", "name"),
    [("workbuddy", "WorkBuddy"), ("native", "Remote MCP")],
)
def test_direct_credential_lifecycle(access, client_kind, name):  # noqa: F811
    client, user, space, hidden = access
    legacy = authorize(client, user, space)["access_token"]
    choices = {"client": client_kind, "days": 7, "scopes": ["todos:read"]}
    endpoint = f"{API}/connections"
    assert client.post(
        endpoint, {**choices, "space_id": str(hidden.pk)}, format="json"
    ).status_code == 400
    issued = client.post(
        endpoint, {**choices, "space_id": str(space.pk)}, format="json"
    )
    assert issued.status_code == 201
    data = issued.json()["data"]
    details = client.get(API).json()["data"]
    assert details["exchange_url"].endswith("/connections/exchange")
    row = details["connections"][0]
    assert row["client_name"] == name
    assert "access_token" not in row
    if client_kind == "native":
        assert row["state"] == "pending"
        assert "access_token" not in data
        assert not McpToken.objects.filter(grant_id=data["id"]).exists()
        code = data["code"]
        assert rpc(client, code).status_code == 401
        assert code.encode() not in client.get(API).content
        response = exchange(code)
        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
        token = response.json()["data"]["access_token"]
        assert token != code
        assert exchange(code).status_code == 400
    else:
        assert row["state"] == "unverified"
        assert "code" not in data
        token = data["access_token"]
    connection = rpc(
        client,
        token,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "connector-test", "version": "1"},
        },
    )
    assert connection.status_code == 200
    server_info = connection.json()["result"]["serverInfo"]
    assert server_info["name"] == "aimychats-cloud"
    names = {
        tool["name"] for tool in rpc(client, token).json()["result"]["tools"]
    }
    assert "list_todos" in names
    assert "list_events" not in names
    assert call(client, token, "list_events", space_id=str(space.pk))[
        "isError"
    ]
    assert call(client, token, "list_todos", space_id=str(hidden.pk))[
        "isError"
    ]
    assert call(client, token, "list_spaces")["structuredContent"][
        "scopes"
    ] == ["todos:read"]
    assert (
        client.get(API).json()["data"]["connections"][0]["state"]
        == "unverified"
    )
    assert not call(
        client, token, "list_todos", space_id=str(space.pk)
    ).get("isError")
    assert (
        client.get(API).json()["data"]["connections"][0]["state"]
        == "connected"
    )
    assert client.delete(f"{API}/grants/{data['id']}").status_code == 204
    assert rpc(client, token).status_code == 401
    assert rpc(client, legacy).status_code == 200
