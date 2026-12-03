# Install the AIMyChats Cloud Skill

Use the current client's file, HTTP, and remote MCP features. The
installation prompt supplies the Skill URL, the Devify MCP URL, the code
exchange URL, and a short-lived, single-use connection code. No additional
runtime or installer is required. Use only tools already available to the
client. If it lacks file, HTTP, or private MCP configuration access, explain
the missing capability before redeeming the code.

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
   body and do not follow a redirect when sending it. Use a built-in HTTP tool or an operating-system HTTP command already
   available. If the response must be saved to a temporary file, restrict it
   to the current user and delete it after configuring the connection.
   Read `data.access_token` and apply it directly in the client's private
   configuration as an `Authorization: Bearer` header. Prefer the client's
   credential store when supported. Keep the HTTP response and credential out
   of replies, logs, URLs, publicly tracked files and the Skill.
4. Reload the connection if needed. Use `list_spaces` to confirm the
   authorized personal space and scopes, then make one narrow authorized
   read. After both calls succeed, briefly confirm that `aimychats-cloud`
   is installed and connected, and list the granted read-only capabilities
   in the user's language. Use the scopes returned by `list_spaces`:
   `todos:read` means chat to-dos, `reports:read` means existing reports,
   and `events:read` means events and evidence. Mention only capabilities
   granted to this connection. Omit verification details, sample results,
   page size, and the internal MCP configuration key. If the code expired
   or was already used and the connection cannot be verified, ask for a
   fresh prompt.

## Client configuration

| Client | Personal Skill directory | Remote MCP configuration |
| --- | --- | --- |
| Codex | `~/.agents/skills` | User `config.toml` under `CODEX_HOME` (default `~/.codex`) |
| Claude Code | `~/.claude/skills` | User-scope remote HTTP server in Claude Code's MCP configuration |
| Cursor | `~/.cursor/skills` | User `~/.cursor/mcp.json` |
| DeepSeek Harness | `$DSH_HOME/skills` (default `~/.dsh/skills`) | The current profile's MCP manager, transport `streamable-http` |
| WorkBuddy desktop | Personal Skills in the current client | Connections → Custom Connectors → Configure MCP (user `~/.workbuddy/mcp.json`) |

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

### WorkBuddy desktop

Use the custom MCP configuration with the same connection code and exchange
URL from the prompt. Confirm you can edit the current user's private MCP
configuration before exchanging the code. Use HTTPS for production.

Merge this server into the existing `mcpServers` map and preserve other
entries. Substitute the exact MCP URL and insert the redeemed credential
directly in the private configuration, never in the conversation.

```json
{
  "mcpServers": {
    "aimychats-cloud-direct": {
      "type": "streamableHttp",
      "url": "<MCP URL from Devify>",
      "headers": {
        "Authorization": "Bearer <private credential>"
      }
    }
  }
}
```

If WorkBuddy asks the user to trust or enable the connection, request only
that in-app confirmation. Reload the connection or start a new conversation
if WorkBuddy requires it, then perform the two verification calls in step 4.
If the current WorkBuddy session cannot write private settings, stop before
redeeming the code and explain which capability is unavailable.

For other clients, look for personal Skill installation and Streamable HTTP
MCP with Bearer headers. If a client cannot load Skills or configure remote
MCP, explain which step is unavailable.

Client references: [Codex](https://developers.openai.com/codex/config-reference),
[Claude Code](https://code.claude.com/docs/en/mcp),
[Cursor](https://cursor.com/docs/mcp),
[DeepSeek Harness](https://deepseek-harness.github.io/deepseek-harness/en/reference/config-catalog),
[WorkBuddy](https://open.workbuddy.cn/docs/connector).
