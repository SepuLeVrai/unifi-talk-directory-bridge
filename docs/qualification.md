# Qualification and release gates

This project is an unofficial bridge to the private UniFi Talk contacts API. Automated qualification uses only synthetic contacts, dedicated test credentials and temporary certificates; it does not connect to a real console.

## Automated gates

- Unit and protocol integration tests: `python -m unittest discover -s tests -v`.
- Real HTTPS test console: login cookie, CSRF rotation, session reuse, one reauthentication on expiry, rejection of untrusted certificates and redirects.
- End-to-end integration: manual refresh through the authenticated administration UI, contact retrieval over trusted HTTPS, SQLite update, live LDAPS, Gigaset HTTPS/XML and VCF output.
- Failure and recovery: HTTP 503, structurally invalid response and unexpected empty response preserve the prior snapshot; recovery updates all readers and removes obsolete numbers.
- Docker integration: build and run the four default services and optional LDAP, exercise authenticated LDAP, Gigaset and Polycom Basic/Digest requests, restart containers and verify persistent data.

The end-to-end tests require OpenSSL to generate a temporary self-signed test certificate. The Docker smoke test uses explicitly enabled loopback plaintext for the simulated legacy clients; the separate HTTPS integration suite verifies TLS on all adapters. Inspect CI results for the exact commit; the presence of a test is not proof it passed.

## Local deployment checklist

1. Prepare private configuration/data directories and a Talk View Only account. Confirm a trusted TLS certificate with matching hostname for the console.
2. Build and start all four services on a compatible Docker host.
3. Confirm the first synchronization succeeds and the expected contact count is present. Check the schedule and time zone.
4. Confirm authenticated admin access, contact search and VCF export.
5. Limit phone listeners to the required private networks. Verify certificate support, or explicitly opt in to isolated legacy plaintext.
6. Back up each telephone configuration before importing minimal directory settings. Verify name search, multiple numbers, number dialing, and existing SIP calls.
7. Verify Gigaset custom-provider authentication, forward lookup, paging and dialing on the actual base station.
8. Confirm manual refresh, scheduled refresh, service restart and cache continuity without interrupting existing telephony.

## Remaining limitations

A Synology deployment and actual telephone network requests have been observed; the revised four-service project, password editor in DSM and remaining physical telephone interoperability checks must be verified before a stable release. Older firmware may not support the same TLS versions, authentication behavior, LDAP controls or multi-value number display. Do not modify an existing telephone's SIP configuration to qualify the directory.

A structurally valid but incomplete nonempty upstream contact list cannot be distinguished reliably from legitimate deletions. Back up the private cache and never publish real contact payloads, secrets, configuration exports or logs containing personal information.

## Observed hardware qualification (release candidate)

| Device | Observed server-side result | Pending |
| --- | --- | --- |
| VVX 500, UC 5.9.8.5760 | HTTP authentication, configuration and directory transfers | Local installation, caller name, directory dialing, polling |
| SoundPoint IP450, UC 4.0.15.1047 | Digest and configuration/directory transfers after password rotation to 30 characters | Local installation, caller name, directory dialing, polling |
| Gigaset C530 IP | Reverse lookup, HTTP 200 with one matching entry | Handset display, manual lookup and dialing |
| SoundPoint IP650 | Shared profile only | Physical qualification |

No live contact values, private addresses or device identifiers are published. Server-side results are not a claim of end-to-end display or periodic polling.

RC2 additionally requires authenticated and CSRF-protected secret changes, rejected invalid credentials and TLS origins, preservation of the active Talk settings and cache on failure, hot rotation of phone Basic/Digest credentials, authenticated/anonymous Gigaset and LDAP transitions, and rejection of old LDAP credentials on subsequent searches. The revised deployment and UI must still be tested on the actual NAS.

RC3 adds reveal endpoint tests (authentication, CSRF, fresh reauthentication, no-store, anonymous and missing credentials, rate limiting, opt-out), synthetic migration tests and Docker reveal of a managed Polycom credential. Actual browser timing and the NAS migration still require physical deployment verification.
