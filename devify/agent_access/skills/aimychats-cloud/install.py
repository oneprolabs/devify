#!/usr/bin/env python3
"""Install the Devify cloud Skill and a local Codex HTTP MCP connection."""

import argparse
import json
import os
import re
import shlex
import sys
import tempfile
import tomllib
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

API = "/api/v1/agent-access"
SKILL = "/skills/aimychats-cloud/SKILL.md"
SERVER = "aimychats-cloud-pair"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
READS = {
    "todos:read": ("list_todos", {}),
    "reports:read": ("list_reports", {}),
    "email:read": (
        "search_email",
        {"query": "Devify connection verification"},
    ),
    "events:read": ("list_events", {}),
}


class InstallError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def origin_for(url):
    parsed = urlsplit(url)
    if (
        parsed.path != "/api/mcp"
        or parsed.query
        or parsed.fragment
        or not parsed.hostname
        or parsed.username is not None
        or not (
            parsed.scheme == "https"
            or (
                parsed.scheme == "http"
                and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            )
        )
    ):
        raise InstallError(
            "Use the official HTTPS Devify MCP address (or local loopback)."
        )
    return f"{parsed.scheme}://{parsed.netloc}"


def request(url, payload=None, token=None, protocol=None):
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if protocol:
        headers["MCP-Protocol-Version"] = protocol
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    try:
        with build_opener(NoRedirect()).open(
            Request(url, body, headers), timeout=15
        ) as response:
            raw = response.read(512 * 1024 + 1)
    except HTTPError as error:
        if url.endswith("/exchange") and error.code == 400:
            raise InstallError(
                "Code expired, was used or revoked. Get a new code in Devify."
            ) from None
        raise InstallError(
            f"Devify rejected a connection step (HTTP {error.code})."
        ) from None
    if len(raw) > 512 * 1024:
        raise InstallError("Devify returned an oversized response.")
    if url.endswith("SKILL.md"):
        return raw
    return json.loads(raw) if raw else None


def verify_queries(url, token):
    def send(method, params, idx=None, protocol=None):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if idx is not None:
            message["id"] = idx
        result = request(url, message, token, protocol)
        if idx is None:
            return None
        if (
            not isinstance(result, dict)
            or "result" not in result
            or result["result"].get("isError")
        ):
            raise InstallError(
                "The MCP verification query failed; check Devify access."
            )
        return result["result"]

    hello = send(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {
                "name": "aimychats-cloud-installer",
                "version": "1",
            },
        },
        1,
    )
    protocol = hello["protocolVersion"]
    send("notifications/initialized", {}, protocol=protocol)
    result = send("tools/call", {"name": "list_spaces"}, 2, protocol)[
        "structuredContent"
    ]
    spaces = result["spaces"]
    choice = next(
        (READS[scope] for scope in result["scopes"] if scope in READS), None
    )
    if len(spaces) != 1 or choice is None:
        raise InstallError(
            "No authorized personal space or read scope is available."
        )
    tool, args = choice
    send(
        "tools/call",
        {
            "name": tool,
            "arguments": {
                **args,
                "space_id": spaces[0]["space_id"],
                "page_size": 1,
            },
        },
        3,
        protocol,
    )


def write_private(path, data):
    if path.is_symlink():
        raise InstallError(
            "Refusing to replace a symbolic link in the installation."
        )
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".aimychats-")
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def install(url, code, codex_home, skills_dir):
    origin = origin_for(url)
    if not TOKEN.fullmatch(code):
        raise InstallError("Generate a fresh connection code in Devify.")
    location = codex_home / "aimychats-cloud"
    skill = skills_dir / "aimychats-cloud" / "SKILL.md"
    config = codex_home / "config.toml"
    if (
        config.is_symlink()
        or location.is_symlink()
        or skill.parent.is_symlink()
    ):
        raise InstallError("Refusing to install through a symbolic link.")
    helper = location / "install.py"
    command = shlex.join([sys.executable, str(helper), "headers"])
    entry = {"url": url, "http_headers_helper": command}
    original = config.read_text() if config.exists() else ""
    existing = tomllib.loads(original).get("mcp_servers", {}).get(SERVER)
    if existing is not None and existing != entry:
        raise InstallError(
            "A different paired MCP configuration already exists. "
            "Preserve it and remove the conflict explicitly."
        )
    extra = (
        ""
        if existing
        else (
            f"\n[mcp_servers.{SERVER}]\n"
            f"url = {json.dumps(url, ensure_ascii=False)}\n"
            "http_headers_helper = "
            f"{json.dumps(command, ensure_ascii=False)}\n"
        )
    )
    tomllib.loads(original + extra)
    skill_body = request(origin + API + SKILL)
    if not skill_body.startswith(b"---\nname: aimychats-cloud\n"):
        raise InstallError("Devify did not serve the expected Skill.")
    credential = request(
        origin + API + "/connections/exchange", {"code": code}
    )["data"]["access_token"]
    if not TOKEN.fullmatch(credential):
        raise InstallError("Devify did not return the expected credential.")
    verify_queries(url, credential)
    if config.exists() and config.read_text() != original:
        raise InstallError(
            "Codex configuration changed during setup. Get a new prompt."
        )
    if skill.is_file() and skill.read_bytes() != skill_body:
        backup = location / "previous-SKILL.md"
        if not backup.exists():
            write_private(backup, skill.read_bytes())
    write_private(skill, skill_body)
    write_private(helper, Path(__file__).read_bytes())
    write_private(location / "credential", credential.encode())
    if extra:
        write_private(config, (original + extra).encode())
    request(origin + API + "/connections/verify", {}, credential)


def main():
    if sys.argv[1:] == ["headers"]:
        path = Path(__file__).with_name("credential")
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise InstallError(
                "The local MCP credential must be user-readable only."
            )
        credential = path.read_text().strip()
        if not TOKEN.fullmatch(credential):
            raise InstallError("The local MCP credential is invalid.")
        print(json.dumps({"Authorization": "Bearer " + credential}))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mcp_url")
    args = parser.parse_args()
    home = (
        Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        .expanduser()
        .resolve()
    )
    install(
        args.mcp_url,
        sys.stdin.readline(256).strip(),
        home,
        Path.home() / ".agents/skills",
    )
    print("Connected / 已连接: personal space and a read query verified.")


if __name__ == "__main__":
    try:
        main()
    except InstallError as exc:
        sys.exit(str(exc))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        sys.exit(
            "Setup could not finish. Check local Codex and Devify, then "
            "generate a new prompt."
        )
