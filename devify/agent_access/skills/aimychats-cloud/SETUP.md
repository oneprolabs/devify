# Install the AIMyChats Cloud Skill

The Devify origin defaults to `https://app.aimychats.com`. For self-hosted
or development instances, pass `--url` with the Devify origin.
Use HTTPS or loopback HTTP. The MCP endpoint is that origin plus `/api/mcp`.

## Connect the current client

First check whether the target client already has a working AIMyChats
connection for this Devify origin. Reuse it if authorized. For a new connection, choose the
setup route by how installation was started.

### Installation prompt with a one-time code

The prompt labels this value “Temporary authorization” (临时授权信息).

If the Devify prompt includes a one-time connection code, use that code
before considering terminal OAuth. Verify the supplied origin is the
intended Devify server. POST the code as the JSON `code` field to
`/api/v1/agent-access/connections/exchange` on that origin, with redirects
disabled. Save the returned `data.access_token` only in the current
client's private MCP configuration using the native setup below. Use the
`aimychats-cloud-direct` connection for the redeemed credential and verify
it with `list_spaces` and one minimal authorized read.

Complete the connection without browser authorization. If the code has
expired or been used, request a fresh prompt from Devify. Never echo a code
or access token in the reply or place one in shell arguments.

### Reauthorize an expired connection

For a renewal prompt, redeem the new connection code even if a configuration
entry for the selected connection already exists. Verify the new credential
on the same Devify origin, then replace the expired credential in the current
client's private MCP settings and reload the connection if needed. Ask before
replacing a connection for a different origin. Keep the installed Skill unless
the user also requests an update.

### Terminal install with Codex native OAuth

Devify provides a pre-registered public OAuth client for Codex. Use its
client ID `devify-codex`. Discovering the server URL alone would make
Codex attempt dynamic client registration, which Devify does not require
for this integration.

For a new Codex connection, run the command below with the actual Devify
MCP URL (the supplied origin plus `/api/mcp`).

```sh
codex mcp add aimychats-cloud --url '<Devify MCP URL>' --oauth-client-id devify-codex
```

If the target Codex configuration already contains an `aimychats-cloud`
entry pointing at the same URL but awaiting login, preserve that entry,
set `oauth.client_id = "devify-codex"` in its TOML table if missing, and
run `codex mcp login aimychats-cloud`. Leave other servers and different
origins untouched. Ask the user to confirm in the browser if prompted.

Install the Skill file from the matching official release or the supplied
Devify installation source. Verify the connection with `list_spaces` and
one minimal authorized read before confirming installation and access.

The npm installer automates this pathway starting with version 0.1.1.
Check that this version or a compatible newer version is published
before running the npm installer. If only an older version is available,
use the native Codex steps above.

Other clients can use their native MCP setup below with an existing
authorized connection or a privately supplied access token. Explicit
configuration paths, `--api-key` and legacy `--connection-code` continue
to select the installer’s existing credential-based paths.

## Install with an access token

1. In Devify's agent integration settings, choose the credential validity
   and generate and copy an access token. Keep it out of chats and logs.
2. Run `npx @oneprolabs/aimychats-cloud install --direct`. Enter the client's personal
   Skill directory, private MCP settings path and format, then paste the
   token into the hidden terminal prompt. Use absolute paths or paths
   starting with `~/`.
3. The installer verifies access and saves the Skill and private MCP
   settings. Reopen or reload the connection in the client. Use
   `--no-auth` for a Skill-only install. For prompts containing a
   one-time connection code, use `--connection-code` with private input.

### Specify paths for non-interactive installation

```sh
npx @oneprolabs/aimychats-cloud install \
  --skill-dir '<personal Skill directory>' \
  --mcp-config '<private MCP configuration file>' \
  --mcp-format '<configuration format>'
```

Supply the access token through private standard input. Use
`--api-key '<access token>'` only where command arguments are private.

Choose the format used by your client's MCP settings.

| Format | MCP configuration |
| --- | --- |
| `toml` | TOML `mcp_servers` table with `url` and `http_headers` |
| `json-http` | JSON `mcpServers` map with `type: "http"`, `url`, and `headers` |
| `json-streamable` | JSON `mcpServers` map with `type: "streamableHttp"`, `url`, and `headers` |
| `json-url` | JSON `mcpServers` map with `url` and `headers`, with no transport field |

Use native setup if the client manages its connections through an editor,
a credential store, or another configuration format.

## Native path

1. Confirm that the current client can reach Devify and configure private
   Streamable HTTP settings. Loopback addresses such as `127.0.0.1` only
   reach the caller's network environment. A browser reaching local Devify
   does not guarantee the agent can reach it. Use the origin associated
   with the credential.
2. Fetch the released Skill as described under “Skill files and updates”.
   Save it to the current client's personal Skill directory as
   `aimychats-cloud/SKILL.md`. Keep other Skills and existing MCP entries.
   For the new connection, use the server name `aimychats-cloud-direct`.
   Ask before replacing an existing entry on a different origin.
3. Paste the access token directly into private MCP settings as an
   `Authorization: Bearer` header. When given a one-time connection code,
   first send a JSON POST with a `code` field to
   `/api/v1/agent-access/connections/exchange` on the same origin without
   following redirects. Save the returned `data.access_token` privately.
4. Reload the client connection if needed. Call `list_spaces` and make one
   narrow read in the single authorized personal space. After validation,
   confirm the connection and list only the granted capabilities among
   chat to-dos (`todos:read`), existing reports (`reports:read`), and
   events and evidence (`events:read`). Omit verification steps, sample
   data, pagination and internal configuration keys.

## Skill files and updates

Read `https://registry.npmjs.org/@oneprolabs%2Faimychats-cloud/latest` for
the published version. Through the current client's HTTP tools, read
`https://cdn.jsdelivr.net/npm/@oneprolabs/aimychats-cloud@<version>/SETUP.md`
for this guide and the matching `SKILL.md` from the same version.
Use that exact version, and verify the Skill name and metadata version before
saving. If no npm release is available on first install, fetch the corresponding
`SETUP.md` and `SKILL.md` under
`/api/v1/agent-access/skills/aimychats-cloud/` from the Devify origin.
An update check failure leaves any already installed Skill in place.

When the user requests an update, read the installed Skill's metadata.version
and compare it with the released version. Use
`npx --yes @oneprolabs/aimychats-cloud@<version> update --skill-dir <path>`
or replace the Skill file with the verified versioned download.
Skip replacement if already current. No connection code or credentials are
needed to update the Skill. Existing MCP settings and credentials are reused.

## Client configuration

| Client | Personal Skill directory | Remote MCP configuration |
| --- | --- | --- |
| Codex | `~/.agents/skills` | User `config.toml` under `CODEX_HOME` (default `~/.codex`) |
| Claude Code | `~/.claude/skills` | User-scope remote HTTP server in Claude Code's MCP configuration |
| Cursor | `~/.cursor/skills` | User `~/.cursor/mcp.json` |
| DeepSeek Harness | `$DSH_HOME/skills` (default `~/.dsh/skills`) | The current profile's MCP manager, transport `streamable-http` |
| WorkBuddy desktop | `~/.workbuddy/skills` | Connections → Custom Connectors → Configure MCP (user `~/.workbuddy/mcp.json`) |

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

Use WorkBuddy's custom connector editor and personal Skill installation.
Both use the client's native capabilities. Use the MCP URL from the
authorized Devify origin and save the access token in private MCP settings.
Use HTTPS for production.

Merge this server into the existing `mcpServers` map and preserve other
entries. Substitute the exact MCP URL and insert the access token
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
handling the token and explain which capability is unavailable.

For other clients, look for personal Skill installation and Streamable HTTP
MCP with Bearer headers. If a client cannot load Skills or configure remote
MCP, explain which step is unavailable.

Client references: [Codex](https://developers.openai.com/codex/config-reference),
[Claude Code](https://code.claude.com/docs/en/mcp),
[Cursor](https://cursor.com/docs/mcp),
[DeepSeek Harness](https://deepseek-harness.github.io/deepseek-harness/en/reference/config-catalog),
[WorkBuddy](https://open.workbuddy.cn/docs/connector).
