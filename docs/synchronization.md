# Synchronization service

The synchronization worker reuses an authenticated UniFi OS session and reads the contacts endpoint only. It starts immediately and refreshes the SQLite snapshot transactionally. Run one worker per cache; LDAP and HTTP/XML services may read the cache concurrently.

Install the root requirements. Use the configuration documented in the README, then run:

```sh
python -m bridge.sync
```

Use `python -m bridge.sync --once` for a single refresh, or `python -m bridge.sync --status` to print sanitized status (no names, numbers, credentials or tokens).

| Variable | Default | Description |
| --- | --- | --- |
| SYNC_INTERVAL_SECONDS | 300 | Delay after a successful attempt (10–86400 seconds) |
| SYNC_MAX_RETRY_SECONDS | max(interval, 900) | Maximum failure backoff |
| SYNC_STALE_AFTER_SECONDS | max(3 × interval, 900) | Age threshold for stale status |
| TALK_TIMEOUT_SECONDS | 15 | Per-request network timeout (1–120 seconds) |
| SYNC_ALLOW_EMPTY | 0 | Set to 1 to permit replacing a populated cache with an empty contact list |

An unsuccessful attempt preserves the last successful snapshot. Consecutive failures double the delay from the configured interval up to the retry cap. The delay resets after recovery. A 401 triggers one reauthentication attempt in the Talk client. No repeated immediate retries are performed.

An empty response is valid on first startup but does not erase an existing populated cache unless explicitly enabled. A nonempty, structurally valid but incomplete upstream response cannot currently be distinguished reliably from legitimate deletions.

Status persists in SQLite. A stale snapshot remains readable. Before a first successful synchronization, the directory has no usable snapshot. The status command reports both readiness and staleness, and exits successfully when it can read the local database; it is not yet a Docker health check.

Stop the worker with SIGTERM or SIGINT. Scheduled waits are interruptible; an in-progress network request may still need to complete. Error logging and persisted error categories exclude contact payloads, URLs and credentials.

The worker does not provide an administration or manual-refresh HTTP endpoint yet. Do not run a separate one-shot refresh concurrently with the periodic worker.
