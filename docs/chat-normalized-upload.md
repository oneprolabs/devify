# Portable chat uploads: `chat.v1`

Use the normal space-scoped batch create, archive upload, and completion
endpoints. The batch `source_type` and manifest `platform` must match:
a stable lowercase key (at most 20 characters, starting with a letter and
using letters, digits, hyphens and underscores). Do not use the reserved
`email` ingestion channel. New chat platforms use `schema_version: chat.v1`
without adding a server adapter. Existing `wechat.v1`, `whatsapp.v1` and
`line.v1` uploads still work and retain their keys. The separate upload
`platform` field for the client device (for example macOS) is not the source.
Platform-specific desktop recovery or remote connector features still need
their own adapters.

Supply stable conversation and message identities. Conversation IDs must
be stable and unique within the platform, not per-account local row IDs.
Declare the uploading account's sender key in `self_sender_key`, and attach
media to a stable part key. Each media part references an actual `media/`
member; use normal file extensions so the MIME type can be inferred. The
standard kinds are `text`, `image`, `audio`, `video` and `file`. Leave a
missing/omitted part rather than inventing an asset. Retain message and part
keys when filling a historical gap. A repeat lacking the original file
does not hide media the server already has.

The server returns protected media URLs. Web renders by part kind, not by
platform; use browser-compatible formats for inline playback. Other file
types can be downloaded. “New source” acceptance means importing a new
platform key with all five kinds, not just rendering mocked platform labels.
