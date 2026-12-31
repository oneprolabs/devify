# Explicit desktop WeChat share import (Issue #210)

The desktop action is an explicit user-confirmed submission of the selected
share package, not the background chat backup or hourly chat-event analysis.
The current requirement requests the existing personal Threadline email
conversation summary/todo workflow (rather than creating chat events).

## HTTP contract

`POST /api/v1/threadlines/wechat-share`

Authenticate with the existing desktop user access token. Send
`multipart/form-data` with a content length and these fields:

| Field | Requirement |
| --- | --- |
| `text_content` | UTF-8 original text in share order, preserving internal line breaks. An empty body is allowed only with at least one image. |
| `idempotency_key` | 64 lowercase hexadecimal characters: SHA-256 over the prefix bytes `aimychats-wechat-share-v1\0` (including one NUL), UTF-8 text byte length (unsigned 64-bit big-endian), UTF-8 text bytes, and each sorted image SHA-256 digest as raw 32-byte values. Include multiplicity. |
| `images` | Repeated binary file field, optional. Filename is display-only; actual image encoding is identified and validated by decoding the file. |

Maximum text: 1 MiB; maximum image: 8 MiB; 32 images; combined text/images:
32 MiB; HTTP multipart envelope: 33 MiB. PNG/JPEG/GIF/WebP are supported,
subject to maximum side 8192, 64 frames and 32 Mi pixels across frames of an
image. PNG named .jpg remains PNG. Subscription-specific attachment count
limits may be more restrictive. Unsupported attachments are never dropped
silently by this API.

A new accepted share returns HTTP 201; a retry of exactly the same accepted
content returns HTTP 200 and the original UUID. Both return the standard
envelope with `data`:

```json
{
  "uuid": "existing-threadline-uuid",
  "status": "fetched|processing|success|failed",
  "user_id": 1,
  "message_id": "wechat-share-<idempotency_key>@import.invalid",
  "source": "wechat_share",
  "content_fingerprint": "<idempotency_key>",
  "attachment_count": 1
}
```

The client should not clear its staged ZIP until the receipt identifies the
confirmed content, authenticated account and all expected attachments.
A successfully accepted record may be `fetched` (paused), `processing`,
`success` or `failed` (recoverable through the existing detail/retry flow).
On dispatch failure after commit, the saved complete receipt remains
available; the workflow records failure instead of claiming that an
incomplete record is processing.

Application errors use `error_code`: `invalid_share` (400, 413),
`invalid_image` (400), `idempotency_conflict` (409), `quota` (403),
or `storage_failed` (503). Authentication and parser errors use the
standard platform handling. Authentication is always derived from the
request, never any submitted account ID, sender or filesystem path.

## Persistence and compatibility

Migration Threadline 0046 adds the `WeChatShareReceipt` table with a database
unique constraint on (user, fingerprint). It does not modify existing email
records. The user-row lock serializes concurrent submissions, including
cross-device retries. Same-user legacy text shares with matching content
and no attachments can be recognized as already submitted. A normal JSON
POST to `/api/v1/threadlines` remains unchanged, and old servers can still
accept the older text-only client request. Clients must not silently
downgrade a failed image share to text-only.

The service uses the existing `EmailSaveService` strict attachment persistence,
with a server-generated message UUID directory and random stored filenames
of the real format. It streams to private temporary files, verifies the
persistent originals against SHA-256 before commit, and queues the existing
merge/workflow reservation only after complete database and files commit.
Failure before commit rolls back the record and removes its generated
attachment directory; the existing email queue/recovery handles dispatch
failure after commit. API and worker must mount the same
`EMAIL_ATTACHMENT_DIR` (existing production configuration is
`/opt/email_attachments`); the existing attachment gateway must see it too.
Keep the 33 MiB request limit in the app and configure the external gateway
to accept that bounded request size.

Blue/green deploys apply migrations and wait for the new default
`devify-worker` to respond before exposing the new API. A rollback to an API
that predates WeChat shares retains the running share-compatible Worker.
This lets it finish queued shares and handle retries of existing shares
while the previous API serves traffic.

The record belongs to the authenticated user's existing personal space and
retains a durable source receipt. Synthetic mail addresses only satisfy
legacy Threadline schema; they are not original message authors. The existing
Threadline detail response exposes a read-only `source` based on the receipt
(`wechat_share` or `email`), never an address supplied by a user. The web detail
labels a WeChat record as a WeChat share, gives the original sender as unknown,
and identifies the receipt timestamp as import time, not a message timestamp. Analysis attaches verified
image evidence to the whole share, without guessing which chat line it
belongs to, and avoids using import time as a source deadline. Explicit
shares remain independent of automatic email merging and invoice routing.
The original LLM/image model, quota/credits, summary/todo, task tracking and
configured delivery rules still apply. If any image analysis is incomplete,
the new explicit share fails visibly for retry rather than producing an
apparently complete text-only summary.

No change to chat backup, #221 staging, hourly chat analysis, legacy email
processing or old JSON client API. No new production runtime dependencies.
