import base64
import hashlib
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from agent_access.models import McpGrant, McpToken
from agent_access.services.oauth import CLIENT_ID, SCOPES
from chat_analysis.models import (
    AnalysisJob,
    Event,
    EventEvidence,
    EventParticipantEvidence,
    EventSuggestion,
    Note,
    Report,
)
from chat_analysis.tests.test_event_extraction import make_conversation
from chat_domain.models import ConversationIdentity, Message
from spaces.models import Space, SpaceMembership
from spaces.services import SpaceBootstrapService
from threadline.models import EmailMessage

ORIGIN = "http://localhost:18080"
RESOURCE = ORIGIN + "/api/mcp"
API = "/api/v1/agent-access"
REDIRECT = "http://127.0.0.1:55431/callback"
VERIFIER = "v" * 64
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest())
    .rstrip(b"=")
    .decode()
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def access(settings):
    settings.DEVIFY_MCP_ORIGIN = ORIGIN
    user = get_user_model().objects.create_user(username="cloud-user")
    other = get_user_model().objects.create_user(username="cloud-other")
    space = SpaceBootstrapService.ensure_personal_space(user)
    hidden = SpaceBootstrapService.ensure_personal_space(other)
    client = APIClient(HTTP_HOST="localhost:18080")
    return client, user, space, hidden


def begin(client, scopes=SCOPES, **kwargs):
    return client.get(
        f"{API}/authorize",
        {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT,
            "state": "client-state",
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "resource": RESOURCE,
            "scope": " ".join(scopes),
            **kwargs,
        },
    )


def pending(response):
    assert response.status_code == 302, response.content
    assert urlsplit(response["Location"]).path == "/auth/agent/authorize"
    return parse_qs(urlsplit(response["Location"]).query)["request"][0]


def decision(client, request, **kwargs):
    return client.post(
        f"{API}/consent", {"request": request, **kwargs}, format="json"
    )


def callback(response):
    assert response.status_code == 200, response.content
    result = urlsplit(response.json()["data"]["redirect_url"])
    assert result.netloc == urlsplit(REDIRECT).netloc
    assert result.path == "/callback"
    args = parse_qs(result.query)
    assert args["state"] == ["client-state"]
    assert args["iss"] == [ORIGIN]
    return args


def exchange(client, **args):
    return client.post(
        f"{API}/token",
        urlencode(
            {"client_id": CLIENT_ID, "resource": RESOURCE, **args}, doseq=True
        ),
        content_type="application/x-www-form-urlencoded",
    )


def exchange_code(client, code, **overrides):
    return exchange(
        client,
        **{
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": VERIFIER,
            "redirect_uri": REDIRECT,
            **overrides,
        },
    )


def authorize(client, user, space, scopes=SCOPES):
    request = pending(begin(client, scopes))
    client.force_authenticate(user=user)
    code = callback(decision(client, request, allow=True, space_id=space.pk))[
        "code"
    ][0]
    response = exchange_code(client, code)
    assert response.status_code == 200, response.content
    return response.json()


def rpc(
    client, access_token=None, method="tools/list", params=None, **headers
):
    if access_token is not None:
        headers["HTTP_AUTHORIZATION"] = f"Bearer {access_token}"
    return client.post(
        "/api/mcp",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params or {},
        },
        format="json",
        HTTP_ACCEPT="application/json, text/event-stream",
        **headers,
    )


def call(client, token, name, **args):
    response = rpc(
        client, token, "tools/call", {"name": name, "arguments": args}
    )
    assert response.status_code == 200, response.content
    return response.json()["result"]


def test_install_oauth_query_and_revoke(access):
    client, user, space, _ = access
    project = Report.objects.create(
        space=space,
        created_by=user,
        request_key="summary",
        title="Latest report",
        status=Report.Status.PARTIAL,
        body="Partial report content",
    )
    challenge = rpc(client)
    assert challenge.status_code == 401
    assert "resource_metadata=" in challenge["WWW-Authenticate"]
    prm = client.get("/.well-known/oauth-protected-resource/api/mcp").json()
    assert prm["resource"] == RESOURCE
    issuer = client.get("/.well-known/oauth-authorization-server").json()
    assert issuer["issuer"] == ORIGIN
    assert issuer["token_endpoint"] == ORIGIN + API + "/token"

    request = pending(begin(client))
    assert (
        client.get(f"{API}/consent", {"request": request}).status_code == 401
    )
    client.force_authenticate(user=user)
    install = client.get(API).json()["data"]
    assert install["client_id"] == CLIENT_ID
    assert install["grant"] is None
    source = client.get(urlsplit(install["skill_url"]).path)
    assert b"name: aimychats-cloud" in source.content
    status = client.get(f"{API}/consent", {"request": request}).json()["data"]
    assert status["reuse"] is False
    assert status["space"] == {"id": str(space.pk), "name": space.name}
    assert set(status["scopes"]) == set(SCOPES)
    assert callback(decision(client, request, allow=False))["error"] == [
        "access_denied"
    ]
    assert not McpGrant.objects.filter(user=user).exists()
    approval = decision(client, request, allow=True, space_id=space.pk)
    code = callback(approval)["code"][0]
    receipt = approval.json()["data"]["completion"]
    status_url = f"{API}/consent"
    assert not client.get(status_url, {"completion": receipt}).json()["data"][
        "completed"
    ]
    invalid_receipt = client.get(status_url, {"completion": receipt + "x"})
    assert invalid_receipt.status_code == 400
    assert (
        exchange_code(client, code, code_verifier="x" * 64).status_code == 400
    )
    assert (
        exchange_code(
            client, code, redirect_uri=REDIRECT.replace("55431", "55432")
        ).status_code
        == 400
    )
    assert (
        exchange_code(client, code, resource=RESOURCE + "/other").status_code
        == 400
    )
    exchange_response = exchange_code(client, code)
    assert exchange_response.status_code == 200, exchange_response.content
    token = exchange_response.json()["access_token"]
    assert not McpToken.objects.filter(access_digest=token).exists()
    assert exchange_code(client, code).status_code == 400
    assert client.get(status_url, {"completion": receipt}).json()["data"][
        "completed"
    ]

    init = rpc(
        client,
        token,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "1"},
        },
    )
    assert init.json()["result"]["serverInfo"]["name"] == "aimychats-cloud"
    tools = rpc(client, token).json()["result"]["tools"]
    assert {tool["name"] for tool in tools} == {
        "list_spaces",
        "list_todos",
        "list_reports",
        "get_report",
        "list_events",
        "get_event",
    }
    assert all(tool["annotations"]["readOnlyHint"] for tool in tools)
    description = next(
        tool["description"] for tool in tools if tool["name"] == "list_todos"
    )
    assert "chat-derived to-dos assigned to the current user" in description
    assert "Defaults to unfinished" in description
    assert "Email to-dos are not supported" in description
    assert "Use this tool by default for to-do requests" in description
    report = call(
        client,
        token,
        "get_report",
        space_id=str(space.pk),
        report_id=project.pk,
    )
    assert report["structuredContent"]["body"] == "Partial report content"
    assert report["structuredContent"]["status"] == "partial"
    assert report["structuredContent"]["source_url"].endswith(
        f"/reports/{project.pk}"
    )

    install = client.get(API).json()["data"]
    assert install["grant"]["spaces"][0]["id"] == str(space.pk)
    assert (
        client.delete(f"{API}/grants/{install['grant']['id']}").status_code
        == 204
    )
    assert rpc(client, token).status_code == 401
    assert (
        exchange(
            client,
            grant_type="refresh_token",
            refresh_token=exchange_response.json()["refresh_token"],
        ).status_code
        == 400
    )


def test_new_oauth_requests_cannot_grant_email_access(access):
    client, user, _, _ = access
    response = begin(client, ["email:read"])
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_scope"
    assert not McpGrant.objects.filter(user=user).exists()


@pytest.mark.parametrize(
    "overrides",
    [
        {"redirect_uri": "https://example.com/callback"},
        {"redirect_uri": "http://127.0.0.1:55431/other"},
        {"client_id": "desktop-client"},
        {"state": ""},
        {"code_challenge_method": "plain"},
        {"resource": RESOURCE + "/other"},
        {"resource": [RESOURCE + "/other", RESOURCE]},
        {"state": ["first", "second"]},
    ],
)
def test_invalid_authorization_is_not_redirected(access, overrides):
    response = begin(access[0], **overrides)
    assert response.status_code == 400
    assert "Location" not in response


def test_oauth_canonicalizes_repeated_resource_through_token_exchange(access):
    client, user, space, _ = access
    request = pending(begin(client, resource=[RESOURCE, RESOURCE]))
    client.force_authenticate(user=user)
    code = callback(decision(client, request, allow=True, space_id=space.pk))[
        "code"
    ][0]
    denied = exchange_code(
        client, code, resource=[RESOURCE + "/other", RESOURCE]
    )
    assert denied.status_code == 400
    assert denied.json()["error"] == "invalid_target"
    response = exchange_code(client, code, resource=[RESOURCE, RESOURCE])
    assert response.status_code == 200
    assert rpc(client, response.json()["access_token"]).status_code == 200


def test_codex_accepts_only_the_resource_specific_callback_suffix(access):
    client = access[0]
    suffix = base64.urlsafe_b64encode(
        hashlib.sha256(RESOURCE.encode()).digest()
    )[:12].decode()
    assert pending(begin(client, redirect_uri=f"{REDIRECT}/{suffix}"))
    bad = begin(client, redirect_uri=f"{REDIRECT}/x{suffix[1:]}")
    assert bad.status_code == 400
    assert "Location" not in bad


def test_scope_reuse_expansion_and_current_membership(access):
    client, user, space, hidden = access
    credentials = authorize(client, user, space, ["todos:read"])
    token = credentials["access_token"]
    assert call(client, token, "list_reports", space_id=str(space.pk))[
        "isError"
    ]
    assert call(client, token, "list_todos", space_id=str(hidden.pk))[
        "isError"
    ]
    request = pending(begin(client, ["todos:read"]))
    assert client.get(f"{API}/consent", {"request": request}).json()["data"][
        "reuse"
    ]
    assert "code" in callback(decision(client, request, allow=True))
    assert McpGrant.objects.filter(user=user).count() == 1

    expanded = pending(begin(client, ["todos:read", "reports:read"]))
    assert not client.get(f"{API}/consent", {"request": expanded}).json()[
        "data"
    ]["reuse"]
    assert decision(client, expanded, allow=True).status_code == 409
    assert (
        decision(
            client,
            expanded,
            allow=True,
            space_id=hidden.pk,
        ).status_code
        == 400
    )
    assert (
        decision(
            client,
            expanded,
            allow=True,
            space_id=space.pk,
            scopes=["email:read"],
        ).status_code
        == 400
    )
    SpaceMembership.objects.filter(user=user, space=space).update(
        status=SpaceMembership.Status.REMOVED
    )
    assert call(client, token, "list_todos", space_id=str(space.pk))["isError"]
    assert call(client, token, "list_spaces")["isError"]


def test_team_membership_is_not_an_oauth_default_or_legacy_read_grant(access):
    client, user, space, _ = access
    token = authorize(client, user, space)["access_token"]
    team = Space.objects.create(name="Team", slug="cloud-team", kind="team")
    SpaceMembership.objects.create(space=team, user=user, role="user")
    grant = McpGrant.objects.get(user=user)
    grant.spaces.add(team)
    request = pending(begin(client))
    preview = client.get(f"{API}/consent", {"request": request}).json()["data"]
    assert preview["space"]["id"] == str(space.pk)
    assert (
        decision(client, request, allow=True, space_id=team.pk).status_code
        == 400
    )
    assert call(client, token, "list_todos", space_id=str(team.pk))["isError"]
    SpaceMembership.objects.filter(user=user, space=space).update(
        status="removed"
    )
    preview = client.get(f"{API}/consent", {"request": request}).json()["data"]
    assert preview["space"] is None
    assert preview["reuse"] is False


def test_consent_does_not_add_permissions_codex_did_not_request(access):
    client, user, space, _ = access
    request = pending(begin(client, ["todos:read"]))
    client.force_authenticate(user=user)
    result = decision(client, request, allow=True, space_id=space.pk)
    response = exchange_code(client, callback(result)["code"][0])
    assert response.status_code == 200
    assert response.json()["scope"] == "todos:read"
    token = response.json()["access_token"]
    assert call(client, token, "list_reports", space_id=str(space.pk))[
        "isError"
    ]


def test_refresh_rotation_and_web_tokens_are_not_mcp_credentials(access):
    client, user, space, _ = access
    grant = authorize(client, user, space, ["todos:read"])
    refresh = grant["refresh_token"]
    newer = exchange(client, grant_type="refresh_token", refresh_token=refresh)
    assert newer.status_code == 200, newer.content
    token = newer.json()["access_token"]
    assert rpc(client, token).status_code == 200
    assert (
        rpc(client, token, HTTP_ORIGIN="https://other.example").status_code
        == 403
    )
    assert (
        exchange(
            client, grant_type="refresh_token", refresh_token=refresh
        ).status_code
        == 400
    )
    assert rpc(client, token).status_code == 401
    assert rpc(client, "ordinary-web-token").status_code == 401


def test_cloud_queries_filter_before_paging_and_details_are_space_bound(
    access, monkeypatch
):
    client, user, space, hidden = access
    with monkeypatch.context() as previous_release:
        previous_release.setattr(
            "agent_access.services.oauth.SCOPES", (*SCOPES, "email:read")
        )
        legacy = authorize(client, user, space, [*SCOPES, "email:read"])

    renewed = exchange(
        client,
        grant_type="refresh_token",
        refresh_token=legacy["refresh_token"],
    )
    assert renewed.status_code == 200
    token = renewed.json()["access_token"]
    names = {
        tool["name"] for tool in rpc(client, token).json()["result"]["tools"]
    }
    assert {"search_email", "get_email"} <= names
    now = timezone.now().replace(microsecond=0)
    chat = make_conversation(space, "cloud", "Cloud chat")
    ConversationIdentity.objects.create(
        conversation=chat, user=user, sender_key="me"
    )
    msg = Message.objects.create(
        conversation=chat, message_key="msg", ingest_seq=1, sender_key="me"
    )
    job = AnalysisJob.objects.create(
        space=space,
        created_by=user,
        conversation=chat,
        request_key="job",
        end_seq=1,
        input_version="wechat.v1",
    )
    note = Note.objects.create(
        space=space, created_by=user, note_key="note", title="Note"
    )
    for key, status, at, assigned in (
        ("other", "open", now + timedelta(seconds=1), False),
        ("done", "in_progress", now, True),
        ("wanted", "open", now, True),
        ("old", "open", now - timedelta(days=1), True),
    ):
        event = Event.objects.create(
            space=space,
            created_by=user,
            event_key=key,
            title=key,
            status=status,
            last_activity_at=at,
        )
        if assigned:
            EventEvidence.objects.create(
                event=event, message=msg, created_by=user
            )
            suggestion = EventSuggestion.objects.create(
                space=space,
                analysis_job=job,
                note=note,
                event=event,
                event_key=key,
                title=key,
                status="accepted",
                created_by=user,
            )
            EventParticipantEvidence.objects.create(
                suggestion=suggestion,
                message=msg,
                sender_key="me",
                state="open",
                reference="task",
                action="Send release notes",
            )
            if key == "done":
                EventParticipantEvidence.objects.create(
                    suggestion=suggestion, message=msg, sender_key="me",
                    state="done", reference="task",
                )
    rows = call(
        client,
        token,
        "list_todos",
        space_id=str(space.pk),
        activity_from=now.isoformat(),
        activity_before=(now + timedelta(days=1)).isoformat(),
        page_size=1,
    )
    assert [row["title"] for row in rows["structuredContent"]["items"]] == [
        "wanted"
    ]
    assert rows["structuredContent"]["next_page"] is None
    assert [
        row["action"]
        for row in rows["structuredContent"]["items"][0]["viewer_actions"]
    ] == ["Send release notes"]
    rows = call(
        client, token, "list_todos", space_id=str(space.pk), status="done",
    )["structuredContent"]["items"]
    assert [
        (row["title"], row["status"], row["viewer_todo_status"])
        for row in rows
    ] == [("done", "in_progress", "done")]

    report = Report.objects.create(
        space=hidden,
        created_by=hidden.owner,
        title="Hidden report",
        request_key="hidden",
        body="hidden",
    )
    assert call(
        client,
        token,
        "get_report",
        space_id=str(space.pk),
        report_id=report.pk,
    )["isError"]
    for index, mail_space in enumerate((space, space, hidden)):
        EmailMessage.objects.create(
            user=mail_space.owner,
            space=mail_space,
            message_id=str(index),
            subject="Release notice",
            sender="person@example.com",
            received_at=now + timedelta(seconds=index),
            text_content="Test body",
        )
    matches = call(
        client,
        token,
        "search_email",
        space_id=str(space.pk),
        query="release",
        page_size=1,
    )["structuredContent"]
    assert matches["next_page"] == 2
    first = EmailMessage.objects.get(message_id="1")
    assert matches["items"][0]["id"] == str(first.uuid)
    assert "body" not in matches["items"][0]
    assert (
        call(
            client,
            token,
            "get_email",
            space_id=str(space.pk),
            email_id=str(first.uuid),
        )["structuredContent"]["body"]
        == "Test body"
    )
    foreign = EmailMessage.objects.get(message_id="2")
    assert call(
        client,
        token,
        "get_email",
        space_id=str(space.pk),
        email_id=str(foreign.uuid),
    )["isError"]
