# Administration UI (development preview)

The administration service is separate from the phone-facing directory listeners. It serves responsive HTML and CSS locally, with automatic light/dark appearance based on browser preferences. No CDN or JavaScript framework is required.

## Start

Install the root requirements and configure the shared private database and synchronization worker. Run the administration service using the same DIRECTORY_DB and DIRECTORY_REGION values as the other services:

| Variable | Description |
| --- | --- |
| ADMIN_USERNAME | Dedicated administrator login |
| ADMIN_PASSWORD_FILE | Private file containing a strong separate password |
| ADMIN_LISTEN | Listen address (default 127.0.0.1) |
| ADMIN_PORT | Port (default 8081) |
| ADMIN_TLS_CERT / ADMIN_TLS_KEY | PEM certificate and private key for HTTPS |
| ADMIN_ALLOW_PLAINTEXT | Explicit opt-in (1) for non-loopback HTTP |
| ADMIN_PASSWORD_CHANGE | Explicit opt-in (1) for persistent password changes |
| ADMIN_CONFIG_MODE | Compose mount mode; rw required for password changes, ro by default |

Run `python -m bridge.admin`. Open the local listener in a browser, for example `https://directory.example.test:8081/` with the appropriate certificate and host configuration. HTTP Basic authentication is required for every page and download. Use HTTPS with a trusted certificate or an appropriately configured local TLS reverse proxy. Never expose cleartext administration beyond a trusted private connection; restrict network access and never reuse Talk or phone credentials. Secrets are not displayed in the UI.

## Features

- Dashboard: contact and number counts, cache availability, last synchronization attempt and success, next scheduled or overdue occurrence, pending manual request and sanitized error category.
- Contacts: read-only search, pagination and full vCard 3.0 export. The download contains personal information; handle it privately.
- Synchronization: manual request and persistent calendar, periodic or manual-only settings. Multiple weekdays and times are supported, with IANA time zones and no restart needed. The worker checks for manual requests every five seconds.
- Directory clients: observed IP addresses by protocol, locally editable labels, last observed connection, bind and search, number-search activity, retained 24-hour and 7-day counts, and per-client history.
- Activity: filters by service and source IP, search type, optional five-second refresh and browser-local timestamps (schedule time zone without JavaScript).
- Settings / About: non-sensitive runtime settings and project information.

The dashboard reports the last synchronization outcome, not a live upstream connection test. With Docker Compose it probes TCP reachability of the Gigaset and Polycom listeners and optional LDAP when configured; this does not prove successful authenticated directory queries. The Activity page shows the latest 100 events, filterable by service. The local SQLite journal retains the latest 1000 events across restarts. It records protocol bind/search outcomes (LDAP Root DSE discovery is labeled separately), source IP as observed by the listener, response codes, returned record counts and synchronization attempts/outcomes. Network address translation may alter the observed source. Accepted non-loopback client connections are recorded even without a valid directory request. Loopback connections and the configured internal dashboard probe host (DIRECTORY_PROBE_HOST, set to admin by Compose) are excluded from connection events, not from actual protocol events. Probe host resolution is cached for up to 30 seconds; unresolved or changed probe addresses may appear temporarily. Connections blocked before reaching the service and failed HTTP TLS handshakes are not visible. Search type is inferred from LDAP filter attributes or Gigaset parameters, without storing their values. A number lookup is not proof of an incoming call. Client statistics cover only the retained journal, and a label is not a verified device identity or online state. It never records search terms, contacts, raw responses or credentials. The optional administration password editor is available in Settings / About. A manual theme switch remains outside this preview. The periodic worker must be running for a queued synchronization request to execute.

All write actions are local schedule updates, queued refresh requests, client labels, Polycom registrations or optional admin password rotation and use a CSRF token; the UI never edits Talk contacts. Contact output is HTML-escaped; request logs are disabled. TLS compatibility and deployment packaging will be qualified separately.

For a generic deployment, use separate credentials for the administration interface, LDAP, Gigaset, and the UniFi service account. Do not publish real configuration, contact exports or screenshots of live data.

## Polycom provisioning

The optional Polycom page manages MAC-address registrations and directory-only exports. See [Polycom provisioning](polycom.md) for network restrictions, polling and hardware qualification. Saving a registration does not configure or reboot a phone.

## Administration password rotation

Enable ADMIN_PASSWORD_CHANGE=1 and a writable admin-only configuration directory (ADMIN_CONFIG_MODE=rw for Compose). Use Settings / About > Administration password. Enter the current password and the new password twice (12-128 characters, at most 512 UTF-8 bytes, no control characters). The server checks the current password and CSRF token, replaces the private password file atomically with mode 0600, updates authentication immediately and rotates the CSRF token. The old password no longer authenticates new requests. A write failure before replacement preserves the previous password. The new password survives a restart. Your browser may prompt again; use a private window if it caches old Basic credentials. The password is not logged or displayed. Use HTTPS or a trusted administrative connection; the existing Basic mechanism does not encrypt credentials. To recover access, stop admin and replace its private password file locally with the correct ownership and permissions before restarting. No phone or Talk password is affected.

## Secrets Management

The dedicated Secrets Management page brings administration password rotation and optional service credential management together. The original administration password form remains available under Settings / About for compatibility. See [Secrets Management](secrets.md) for generation, verification, live reload, storage and migration. Existing credentials are never displayed; copy a newly generated password before saving.

Saved service passwords may optionally be revealed one at a time after re-entering the current administrator password. See [Secrets Management](secrets.md#reveal-saved-passwords-optional). Normal pages never contain saved secret values.

## Observed RC3 deployment

The deployment operator confirmed manual Talk synchronization, administration password change and saved-secret reveal in the migrated four-service Synology project. The admin interface used explicitly enabled local HTTP; no additional web certificate or reverse proxy was required. HTTP does not encrypt credentials or revealed values, so restrict access to the trusted management network. The existing verified HTTPS connection to UniFi OS is independent and remains enabled.
