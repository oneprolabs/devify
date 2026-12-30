# Desktop large backup configuration (#221)

## Configuration transport

The existing v1 PUT remains available for small legacy requests. Capable
clients query the configuration capabilities endpoint for the exact device,
space and source target, and submit the complete small configuration with
an optional base revision. Larger configurations use the staged-v1 protocol:
immutable manifest, independently replayable ordinal parts, status,
compare-and-swap commit, cancellation and durable receipt.

Each HTTP body is capped at 2 MiB (including metadata), a selected list has
no fixed count limit, and each opaque conversation identifier is capped at
512 UTF-8 bytes. Duplicate identifiers or ranges not associated with a
selected identifier are rejected. Empty selection is preserved. A device
may have at most four active temporary uploads, 64 MiB combined temporary
wire bytes and 1024 parts per upload; stages expire after 24 hours.
A bounded periodic cleanup removes abandoned stages and records terminal
receipts so an expired mutation cannot be resurrected. These resource
budgets are not selection-count limits. The capability response includes
`staging_bytes`, `max_parts`, `max_uploads`, `ttl_seconds` and the target's
`requires_revision`. HTTP 413/BODY_LIMIT indicates a request is too large;
413/CONFIG_TOO_LARGE indicates one configuration exceeds its total budget;
429/UPLOAD_LIMIT with Retry-After: 30 is temporary combined staging pressure.
Cancel abandoned mutation IDs using DELETE rather than waiting for expiration.
If the device is offline or a late start request races cancellation, TTL
cleanup remains the eventual fallback; an uncommitted stage is never active.

The complete configuration is not activated until all parts validate.
Existing small v1 requests and historical mutation receipts remain
recoverable. After the first accepted oversized or staged configuration,
unversioned writes to that target are rejected even following a reduction
in selections. This protects against truncation by an older binary. A
configuration selection is not an upload or analysis permission.

### Blue/green deployment and image rollback

The additive 0004 migration retains database defaults for the new revision
columns. Follow-up `spaces.0005` reapplies those defaults for databases which
already ran the earlier 0004, and creates a MariaDB BEFORE UPDATE guard. It
requires the migration account's normal schema/trigger DDL privileges. Old API
images can create and update ordinary configurations while the new schema is
live; an old update increments the storage revision and clears the cached
local revision (legacy receipts retain the latter). If a target ever accepted
a large or staged configuration, the database rejects old unversioned UPDATEs
with SQLSTATE 45000. This deliberately fails closed during image rollback: a
protected target cannot be silently reduced by an incompatible writer. The
new server returns its ordinary 409 for unsupported client writes.

Apply both migrations before exposing staged-v1. On operational rollback,
retain the expanded schema and trigger; do not reverse the migrations or
remove the trigger. An old API may surface a failed configuration save for
protected targets until a compatible image is restored; other ordinary
configuration saves remain supported. The trigger covers only configuration
updates, not chat ingestion, message data or analysis.

## Admission and lookup performance (P1)

Scheduled upload creation now checks the existing space admission lock and
returns HTTP 429 / UPLOAD_BACKLOG with Retry-After: 30 when pending work
reaches eight per requesting user in a space or 32 in that space.
Successful idempotency-key lookup precedes the check; existing batch
completion/recovery and explicitly manual submissions are not rejected
by this new admission rule. A pre-parse reservation that has been idle
for 15 minutes no longer occupies a slot; active processing remains
counted until the existing recovery or terminal path. The desktop's
existing durable retry backoff avoids immediate replays.

A local MariaDB 11.8 session used a temporary table cloned from the existing
Conversation schema and entirely synthetic conversations. The same
(space, platform, source_conversation_id) query in a 30,000-row fixture
examined 30,000 rows and 60,106 pages before the new index, versus one row
and 32 pages with the composite index. MariaDB ANALYZE execution time was
88.21 ms versus 0.27 ms for that sample.

Seven samples each, eight matching source lookups per sample, holding the
requested keys constant across baseline and indexed runs:

| Synthetic conversations / active candidates | Before P50/P95 (ms) | After P50/P95 (ms) |
|---|---:|---:|
| 1,000 / 100 | 45.57 / 105.48 | 9.35 / 54.83 |
| 10,000 / 100 | 717.43 / 3269.18 | 25.94 / 64.94 |
| 30,000 / 300 | 747.48 / 1677.67 | 53.69 / 113.69 |

The P95 of seven samples is the maximum. These are synthetic query
microbenchmarks on a local Docker host, with a concurrent isolated
test database migration; they are not claims about production HTTP, ingest,
model latency or throughput. No production data was read or altered.
The existing message-key endpoint retains the eight-query / 1,000-key
limits and existing alias/message uniqueness constraints.

The scheduled analysis implementation already supplies recent/history lanes,
per-user admission and bounded 1000/128-message jobs. This change does not
modify the existing schedule or replay historical analysis. Sustained
large-account history plus small-account live ingestion, resource profiling
(CPU, RSS, lock wait, queue age), multi-device billing/model deduplication
under realistic concurrency, and deployment/proxy verification remain
separate acceptance work.
