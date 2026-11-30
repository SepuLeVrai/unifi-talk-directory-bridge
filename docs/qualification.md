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

The revised four-service Synology project and administration password change/reveal have been confirmed by the deployment operator. Remaining physical Polycom checks and unattended polling are still open. The project owner approved the v1.0.0 general release with these limitations explicitly documented; this does not convert pending hardware checks into passes. Older firmware may not support the same TLS versions, authentication behavior, LDAP controls or multi-value number display. Do not modify an existing telephone's SIP configuration to qualify the directory.

A structurally valid but incomplete nonempty upstream contact list cannot be distinguished reliably from legitimate deletions. Back up the private cache and never publish real contact payloads, secrets, configuration exports or logs containing personal information.

## Observed deployment qualification (v0.2.0-rc.3, 2026-11-30)

These are operator-reported results from one real installation, not claims of universal hardware compatibility. Automated unit and Docker integration checks passed on the published RC3 commit. No live contact data, private addresses or device identifiers are included.

| Deployment check | Status |
| --- | --- |
| Synology Container Manager named project with four healthy services, LDAP not running in the new project | PASS |
| Existing contact cache and managed credential import | PASS |
| UniFi Talk manual synchronization from WebUI after restoring local hostname mapping | PASS |
| WebUI administration password change and saved-secret reveal | PASS (operator confirmed) |
| Polycom provisioning after soft reset | PASS (operator confirmed) |
| Polycom unattended relative polling (24 hours) | PENDING |

## Observed hardware qualification (carried forward to v1.0.0)

| Device | Observed server-side result | Pending |
| --- | --- | --- |
| VVX 500, UC 5.9.8.5760 | HTTP authentication, configuration and directory transfers, including after restart | Local directory presence/search and dialing, incoming caller-name display, unattended polling |
| SoundPoint IP450, UC 4.0.15.1047 | Digest and configuration/directory transfers after password rotation to 30 characters, including after restart | Local directory presence/search and dialing, incoming caller-name display, unattended polling |
| Gigaset C530 IP | Reverse lookup, HTTP 200 with one matching entry; caller-name display on both handsets confirmed by operator | Manual lookup/dialing and alternate authentication/TLS modes not separately evidenced |
| SoundPoint IP650 | Shared profile only | Physical qualification |

No live contact values, private addresses or device identifiers are published. Successful Polycom transfers do not establish local contact installation or display. A soft reset verifies restart-triggered provisioning, not an unattended timer. To verify the latter, leave each phone running for its configured polling interval and check Activity for a new successful directory download by its registered MAC, without a reboot or manual update.

RC2 additionally requires authenticated and CSRF-protected secret changes, rejected invalid credentials and TLS origins, preservation of the active Talk settings and cache on failure, hot rotation of phone Basic/Digest credentials, authenticated/anonymous Gigaset and LDAP transitions, and rejection of old LDAP credentials on subsequent searches. The revised deployment and WebUI have been tested on the actual NAS as recorded above; the automated tests cover additional protocol and failure cases.

RC3 adds reveal endpoint tests (authentication, CSRF, fresh reauthentication, no-store, anonymous and missing credentials, rate limiting, opt-out), synthetic migration tests and Docker reveal of a managed Polycom credential. The NAS migration and WebUI secret reveal have been confirmed by the operator. Exact browser timeout behavior has not been separately measured in that deployment.

## v1.0.0 release decision

The project owner authorized general release before the outstanding physical Polycom tests. The release includes the same functional implementation as RC3/RC4, with documentation and the About label updated. Unit and Docker integration checks remain required for the exact release commit. Hardware findings are recorded separately and any necessary corrections will be delivered in a patch release. No additional device test is implied by the version number.
