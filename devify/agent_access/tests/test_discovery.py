import pytest
from rest_framework.test import APIClient

from agent_access.views.oauth import distribution_url


@pytest.mark.parametrize(
    ("override", "host", "status"),
    [
        (None, "app.aimychats.com", 200),
        (None, "unconfigured.example", 404),
        ("", "app.aimychats.com", 404),
        ("https://mcp.example", "mcp.example", 200),
    ],
)
def test_discovery_origin(settings, override, host, status):
    settings.FRONTEND_URL = "https://app.aimychats.com/"
    settings.DEVIFY_MCP_ORIGIN = override
    client = APIClient(HTTP_HOST=host, HTTP_X_FORWARDED_PROTO="https")
    response = client.get("/.well-known/oauth-protected-resource/api/mcp")
    assert response.status_code == status
    if status == 200:
        assert response.json()["resource"] == f"https://{host}/api/mcp"


def test_same_host_http_proxy_uses_https_frontend(settings):
    settings.FRONTEND_URL = "https://app.aimychats.com"
    settings.DEVIFY_MCP_ORIGIN = None
    client = APIClient(HTTP_HOST="app.aimychats.com")
    response = client.get("/.well-known/oauth-protected-resource/api/mcp")
    assert response.status_code == 200
    assert response.json()["resource"] == "https://app.aimychats.com/api/mcp"


def test_other_host_http_proxy_stays_unavailable(settings):
    settings.FRONTEND_URL = "https://app.aimychats.com"
    settings.DEVIFY_MCP_ORIGIN = None
    client = APIClient(HTTP_HOST="unconfigured.example")
    response = client.get("/.well-known/oauth-protected-resource/api/mcp")
    assert response.status_code == 404


def test_workbuddy_package_uses_served_origin_and_secret_placeholder(settings):
    import json
    from io import BytesIO
    from zipfile import ZipFile

    settings.FRONTEND_URL = "https://app.aimychats.com"
    settings.DEVIFY_MCP_ORIGIN = None
    client = APIClient(
        HTTP_HOST="app.aimychats.com", HTTP_X_FORWARDED_PROTO="https"
    )
    response = client.get("/api/v1/agent-access/workbuddy/connector.zip")
    assert response.status_code == 200
    with ZipFile(BytesIO(response.content)) as archive:
        metadata = json.loads(archive.read("connector-meta.json"))
        assert metadata["auth_mode"] == "token"
        assert metadata["minWorkbuddyVersion"] == "4.23.0"
        schema = json.loads(archive.read("token-schema.json"))
        assert schema["fields"][0]["type"] == "password"
        config = json.loads(archive.read("mcp.json"))
        server = config["mcpServers"]["aimychats-cloud"]
        assert server["type"] == "streamableHttp"
        assert server["url"] == settings.FRONTEND_URL + "/api/mcp"
        key = schema["fields"][0]["key"]
        assert server["headers"]["Authorization"] == "Bearer ${" + key + "}"
        skill = "skills/aimychats-cloud/SKILL.md"
        assert b"name: aimychats-cloud" in archive.read(skill)
        assert archive.read("icon.png").startswith(b"\x89PNG")
    assert client.get(
        "/api/v1/agent-access/workbuddy/connector.zip",
        HTTP_HOST="unconfigured.example",
    ).status_code == 404


def test_downloaded_skill_defaults_to_chat_todos(settings):
    settings.DEVIFY_MCP_ORIGIN = "http://127.0.0.1:18080"
    client = APIClient(HTTP_HOST="127.0.0.1:18080")
    response = client.get(
        "/api/v1/agent-access/skills/aimychats-cloud/SKILL.md"
    )
    assert response.status_code == 200
    text = response.content.decode("utf-8")
    assert "「查待办事件」" in text
    assert "「查事件」" in text
    assert "belongs to the desktop Skill" in text
    assert "search_email" not in text
    assert "get_email" not in text


@pytest.mark.parametrize("revision", ["", "../main", "a" * 40])
@pytest.mark.parametrize(
    ("route", "filename"),
    [("agent-skill", "SKILL.md"), ("agent-setup", "SETUP.md")],
)
def test_markdown_uses_release_revision(settings, revision, route, filename):
    settings.DEVIFY_RELEASE_SHA = revision
    origin = "https://app.aimychats.com"
    path = f"/skills/aimychats-cloud/{filename}"
    expected = (
        "https://raw.githubusercontent.com/oneprolabs/devify/"
        f"{revision}/devify/agent_access{path}"
        if revision == "a" * 40
        else origin + "/api/v1/agent-access" + path
    )
    assert distribution_url(origin, route, filename) == expected


def test_local_setup_guide_uses_native_mcp(settings):
    settings.DEVIFY_MCP_ORIGIN = "http://127.0.0.1:18080"
    client = APIClient(HTTP_HOST="127.0.0.1:18080")
    path = "/api/v1/agent-access/skills/aimychats-cloud/SETUP.md"
    response = client.get(path)
    assert response.status_code == 200
    assert b"Streamable HTTP" in response.content
    assert b"`list_spaces` and make one" in response.content
    assert b"events and evidence (`events:read`)" in response.content
    assert b"granted capabilities" in response.content
    assert b"pagination and internal configuration keys" in response.content
    assert b"standard input" in response.content
    assert b"npx @oneprolabs/aimychats-cloud install" in response.content
    assert b"[mcp_servers.aimychats-cloud-direct]" in response.content
    assert b"[mcp_servers.aimychats-cloud]" not in response.content
    assert b"install.py" not in response.content
    assert b"Python" not in response.content


@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        ("get", "skills/aimychats-cloud/install.py"),
        ("post", "connections/verify"),
    ],
)
def test_retired_installer_routes_return_404(settings, method, suffix):
    settings.DEVIFY_MCP_ORIGIN = "http://127.0.0.1:18080"
    client = APIClient(HTTP_HOST="127.0.0.1:18080")
    response = getattr(client, method)(f"/api/v1/agent-access/{suffix}")
    assert response.status_code == 404


def test_exchange_rejects_malformed_code_without_exposing_it(settings):
    settings.DEVIFY_MCP_ORIGIN = "http://127.0.0.1:18080"
    client = APIClient(HTTP_HOST="127.0.0.1:18080")
    response = client.post(
        "/api/v1/agent-access/connections/exchange",
        {"code": "invalid-value"},
        format="json",
    )
    assert response.status_code == 400
    assert response.json() == {"error": "invalid_connection_code"}
    assert "no-store" in response["Cache-Control"]
