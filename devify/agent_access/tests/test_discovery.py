import pytest
from rest_framework.test import APIClient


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
