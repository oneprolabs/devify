"""The local installer is distributed as a standalone Python file."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

INSTALLER = (
    Path(__file__).resolve().parents[1] / "skills/aimychats-cloud/install.py"
)


def test_installer_keeps_oauth_and_hides_credentials(tmp_path, monkeypatch):
    spec = spec_from_file_location("cloud_installer", INSTALLER)
    installer = module_from_spec(spec)
    spec.loader.exec_module(installer)
    home = tmp_path / "codex"
    home.mkdir()
    config = home / "config.toml"
    config.write_text(
        "[mcp_servers.aimychats-cloud]\n"
        'url = "https://legacy.example/api/mcp"\n'
    )
    calls = []

    def request(url, payload=None, token=None, protocol=None):
        calls.append(url)
        if url.endswith("/exchange"):
            return {"data": {"access_token": "x" * 43}}
        if url.endswith("SKILL.md"):
            return b"---\nname: aimychats-cloud\n---\n"
        if url.endswith("/verify"):
            assert config.exists()
            return None
        assert token == "x" * 43
        if payload["method"] == "initialize":
            return {"result": {"protocolVersion": "2025-06-18"}}
        if "id" not in payload:
            return None
        name = payload["params"]["name"]
        return {
            "result": {
                "structuredContent": (
                    {
                        "spaces": [{"space_id": "personal"}],
                        "scopes": ["todos:read"],
                    }
                    if name == "list_spaces"
                    else {"items": []}
                )
            }
        }

    monkeypatch.setattr(installer, "request", request)
    installer.install(
        "http://127.0.0.1:18080/api/mcp", "c" * 43, home, tmp_path / "skills"
    )
    assert [url for url in calls if url.endswith("/api/mcp")] == [
        "http://127.0.0.1:18080/api/mcp"
    ] * 4
    assert calls[-1].endswith("/verify")
    assert "https://legacy.example/api/mcp" in config.read_text()
    assert "http_headers_helper" in config.read_text()
    assert "x" * 43 not in config.read_text()
    assert "c" * 43 not in config.read_text()
    assert (
        home / "aimychats-cloud" / "credential"
    ).stat().st_mode & 0o777 == 0o600


def test_installer_rejects_non_tls_remote_urls():
    spec = spec_from_file_location("cloud_installer", INSTALLER)
    installer = module_from_spec(spec)
    spec.loader.exec_module(installer)
    with pytest.raises(installer.InstallError):
        installer.origin_for("http://devify.example/api/mcp")
