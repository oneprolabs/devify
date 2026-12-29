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
budgets are not selection-count limits.

The complete configuration is not activated until all parts validate.
Existing small v1 requests and historical mutation receipts remain
recoverable. After the first accepted oversized or staged configuration,
unversioned writes to that target are rejected even following a reduction
in selections. This protects against truncation by an older binary. A
configuration selection is not an upload or analysis permission.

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
