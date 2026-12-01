# Install the AIMyChats Cloud Skill

Use the current client's file, HTTP, and remote MCP features. The
installation prompt supplies the Skill URL, the Devify MCP URL, the code
exchange URL, and a short-lived, single-use connection code. No additional
runtime or installer is required.

1. Fetch the supplied `SKILL.md` and save it as
   `aimychats-cloud/SKILL.md` under the current client's personal Skill
   directory. Use the file as supplied and preserve other installed Skills.
2. Locate the current client's private MCP settings before redeeming the code.
   Configure a remote `aimychats-cloud-direct` server using Streamable HTTP
   and the exact MCP URL in the prompt. Preserve the existing
   `aimychats-cloud` entry, including OAuth, even if its URL is identical.
   If `aimychats-cloud-direct` already points to another URL, ask before
   changing it.
3. Send a JSON POST to the exchange URL from the prompt, with a single
   `code` field containing the provided code. Check that the exchange URL
   and the MCP URL have the same origin. Send the code only in the request
   body. Use a built-in HTTP tool or an operating-system HTTP command already
   available. If the response must be saved to a temporary file, restrict it
   to the current user and delete it after configuring the connection.
   Read `data.access_token` and apply it directly in the client's private
   configuration as an `Authorization: Bearer` header. Prefer the client's
   credential store when supported. Keep the HTTP response and credential out
   of replies, logs, URLs, publicly tracked files and the Skill.
4. Reload the connection if needed. Call `list_spaces` to confirm the
   authorized space, then make one narrow authorized read. Report success
   only after both calls succeed. If the code expired or was already used
   and the connection cannot be verified, ask for a fresh prompt.

## Client configuration

| Client | Personal Skill directory | Remote MCP configuration |
| --- | --- | --- |
| Codex | `~/.agents/skills` | User `config.toml` under `CODEX_HOME` (default `~/.codex`) |
| Claude Code | `~/.claude/skills` | User-scope remote HTTP server in Claude Code's MCP configuration |
| Cursor | `~/.cursor/skills` | User `~/.cursor/mcp.json` |
| DeepSeek Harness | `$DSH_HOME/skills` (default `~/.dsh/skills`) | The current profile's MCP manager, transport `streamable-http` |

For Codex, the TOML entry uses the server URL and static header map:

```toml
[mcp_servers.aimychats-cloud-direct]
url = "<MCP URL from Devify>"
http_headers = { Authorization = "Bearer <private credential>" }
```

For Claude Code and Cursor, the server entry belongs under `mcpServers`. Use
`type: "http"` for Claude Code and a remote `url` entry for Cursor. Both accept
a `headers` map with an `Authorization` entry whose value is `Bearer ` followed
by the credential. In DeepSeek Harness, set the same header through the MCP
manager. Use a credential reference when the profile supports one.

For WorkBuddy, use the AIMyChats connector from Devify and enter the
credential in its password field. For other clients, look for personal Skill
installation and Streamable HTTP MCP with Bearer headers. If a client
cannot load Skills or configure remote MCP, explain which step is unavailable.

Client references: [Codex](https://developers.openai.com/codex/config-reference),
[Claude Code](https://code.claude.com/docs/en/mcp),
[Cursor](https://cursor.com/docs/mcp),
[DeepSeek Harness](https://deepseek-harness.github.io/deepseek-harness/en/reference/config-catalog),
[WorkBuddy](https://open.workbuddy.cn/docs/connector).
