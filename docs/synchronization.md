# Synchronization service

Run one worker per private SQLite cache. It reuses the UniFi OS session and only reads contacts. LDAP and HTTP/XML services can read the last valid snapshot concurrently.

```sh
python -m bridge.sync
python -m bridge.sync --status
python -m bridge.sync --request
```

The request command queues a manual refresh for the existing worker, even in manual-only mode. Requests coalesce; the worker checks for changes every five seconds. It never runs two synchronizations concurrently. Do not run a separate `--once` process while the worker is running.

## Persistent scheduling

Default: calendar mode, every day at 00:00 UTC. Set a different IANA time zone for local midnight. Days use Monday=0 through Sunday=6. Every selected time applies to every selected day. Up to 48 distinct daily times are accepted.

```sh
python -m bridge.sync --set-plan '{"mode":"calendar","timezone":"America/New_York","days":[0,2,4],"times":["00:00","18:30"],"interval_seconds":300}'
```

Other modes: `interval` (10–86400 seconds after last successful refresh, including manual refresh) and `manual` (no automatic refresh, even on first start). The plan is stored in SQLite and loaded without restarting the worker. The future WebUI will use the same settings store.

Calendar mode never shifts scheduled times after a manual refresh. An empty cache is initialized immediately in automatic modes. After downtime, an overdue occurrence is caught up once if no successful refresh has occurred since that occurrence. Editing a schedule does not replay occurrences preceding the edit. DST nonexistent times are skipped, duplicated times execute at the first occurrence. UTC timestamps are used for internal calculations. The runtime requires IANA zone data (for example the OS tzdata package).

| Variable | Default | Description |
| --- | --- | --- |
| SYNC_INTERVAL_SECONDS | 300 | Retry base delay; explicitly setting this also selects legacy interval mode until a persistent plan is saved |
| SYNC_MAX_RETRY_SECONDS | max(interval, 900) | Maximum failure backoff |
| SYNC_STALE_AFTER_SECONDS | max(3 × interval, 900) | Legacy status threshold (calendar-aware status overrides staleness) |
| TALK_TIMEOUT_SECONDS | 15 | Per-request network timeout (1–120 seconds) |
| SYNC_ALLOW_EMPTY | 0 | Set to 1 to permit replacing a populated cache with an empty contact list |

Failed automatic refreshes retry with bounded exponential backoff independently of the calendar. The backoff resets on restart or plan change. Manual requests bypass the wait; in manual-only mode another request is necessary after failure. A 401 triggers one reauthentication attempt in the Talk client.

Status reports the plan, last attempt, last success, pending manual request and next scheduled or overdue occurrence (not the internal retry timer). Staleness is true if no successful snapshot exists or an automatic occurrence is overdue by at least 15 minutes. In manual mode only missing snapshots are flagged stale; age remains visible. A stale cache remains readable.

An empty response cannot erase an existing populated cache unless explicitly enabled. A nonempty structurally valid partial response cannot reliably be distinguished from legitimate deletions.

Stop with SIGTERM or SIGINT. Polling waits are interruptible; active network requests may need to finish. Logs and persisted errors exclude contact payloads, credentials and tokens. No WebUI is included in this milestone.
