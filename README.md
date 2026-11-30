# UniFi Talk Directory Bridge

A self-hosted, read-only contact directory bridge for legacy SIP phones.

**Development status:** v1.0.0 (first general release). The four-service Synology Container Manager migration, manual Talk synchronization, administration password change, secret reveal and Gigaset C530 IP caller-name display have been confirmed by the deployment operator. Polycom VVX 500 and SoundPoint IP450 have successfully downloaded their directories, including after a phone restart. Local directory search, incoming caller-name display and unattended periodic polling on both Polycom models remain open. See the [qualification matrix](docs/qualification.md).

## Configuration white paper

The [French configuration and operations white paper](docs/WHITEPAPER.fr.md) is a complete deployment guide for new installations and migrations, including Synology Container Manager, WebUI secrets, Polycom and Gigaset, optional LDAP, troubleshooting and acceptance tests. The [v1.0.0 release](https://github.com/SepuLeVrai/unifi-talk-directory-bridge/releases/tag/v1.0.0) includes the source Markdown and a PDF edition.

## Intended architecture

UniFi Talk (authoritative contacts) -> HTTPS session -> local SQLite snapshot -> Gigaset HTTP/XML, Polycom directory provisioning and optional LDAP adapters.

- Use a dedicated local UniFi OS account with Talk View Only access.
- Read only `GET /proxy/talk/api/contacts`. The login operation creates a session; no contacts or PBX settings are written.
- Do not query the users endpoint, which may contain SIP credentials.
- Retain the previous snapshot if authentication, network access or data validation fails.
- Keep the gateway's TLS certificate trusted using the system CA bundle or a supplied CA file.
- No installation or modifications on the UniFi console.

## Current foundation

Python 3.12+. Install the pinned dependency and run the unit tests with:

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

A periodic synchronization worker and a one-shot command are available for development testing. Create a private configuration directory outside this repository, restrict its permissions, and provide these environment variables locally:

| Variable | Meaning |
| --- | --- |
| TALK_URL | HTTPS base URL, e.g. https://talk.example.test |
| TALK_USERNAME | Dedicated local read-only service account |
| TALK_PASSWORD_FILE | Path to a private password file |
| TALK_CA_FILE | Optional PEM CA bundle for the console |
| DIRECTORY_DB | Path to the private SQLite database |

```sh
python -m bridge
```

This command is not yet a complete directory service. Do not expose the SQLite file or credentials to clients. Keep runtime files and configuration outside version control.

## Automatic synchronization

Run `python -m bridge.sync` for the worker (default daily at midnight UTC), or `python -m bridge.sync --status` to inspect persisted readiness, schedule and staleness. Calendar, interval and manual-only modes are supported; `--request` queues a manual refresh and `--set-plan` saves settings without a restart. See [synchronization settings](docs/synchronization.md) for bounded retry, empty-snapshot protection and shutdown behavior.

## Shared directory query layer

The protocol-independent `bridge.directory.Directory(cache, region=None)` reads a consistent cached snapshot and supports accent-insensitive name/organization/title search, number prefix lookup, stable ordering and pagination. The optional region is an ISO 3166-1 alpha-2 code (for example `US`); without a region, ambiguous national numbers are not converted. International numbers are normalized using [python-phonenumbers](https://pypi.org/project/phonenumbers/), while the original values and labels remain available. Unknown dial strings and extensions are preserved rather than silently rewritten. Normalization is not a guarantee that a number is assigned or callable. No default country is hard-coded.

## LDAP development preview

See [LDAP setup and Polycom configuration notes](docs/ldap.md). The adapter supports authenticated LDAPv3 search, multiple telephone numbers and optional implicit TLS. Hardware interoperability is not yet confirmed.

## Gigaset adapter

See [Gigaset setup and protocol notes](docs/gigaset.md). The adapter provides authenticated HTTP/XML directory search and exact reverse lookup using the shared cache. C530 IP reverse lookup and caller-name display on both handsets have been confirmed by the deployment operator in a trusted local HTTP deployment; other modes remain unqualified.

## Administration

Run `python -m bridge.admin` (default loopback port 8081) for the authenticated dashboard, searchable contacts, manual synchronization, editable schedule, bounded local diagnostic activity and vCard export. See [administration setup](docs/admin.md). The web service shares the local SQLite cache and never edits Talk contacts.

## Docker Compose deployment

See [Docker deployment and security settings](docs/docker.md) for the shared image, four default services (sync, admin, Gigaset and Polycom), optional LDAP, persistent data and isolated credentials. Build with `docker compose build sync` and start with `docker compose up -d --no-build` after preparing private configuration. The default host bindings are loopback only; TLS or explicit plaintext opt-in is required. LDAP and Gigaset authentication is enabled by default and can be independently disabled for restricted trusted networks. Admin and Talk authentication remain mandatory. See the [qualification matrix](docs/qualification.md) for observed hardware behavior and outstanding checks.

The Talk contacts endpoint is an unofficial interface and may change with software updates. Client protocol behavior and actual hardware compatibility must be verified for each deployment; see the qualification matrix for known pending checks. If a future update changes the response, the bridge should preserve its last valid snapshot rather than publish a partial or invalid directory.

## References

- [Gigaset online directory reference implementation (MIT)](https://github.com/bseibold/gigaset-online-directory)
- [Ldaptor LDAP library documentation](https://ldaptor.readthedocs.io/)

## Privacy

Only fictional examples and synthetic test data belong in this repository. Never commit live contact exports, network configuration, credentials, cookies, private CA keys or database files. The software is intended for local trusted networks; do not expose legacy directory endpoints to the Internet.

Unofficial community project, not affiliated with Ubiquiti, Poly or Gigaset.

The administration UI includes a local activity journal and a Directory clients view for observing directory requests by source address, assigning device labels and distinguishing name and number searches. See [Administration UI](docs/admin.md) for retention and network-observation limits.

Optional Polycom local directory provisioning (VVX and SoundPoint IP450/IP650): see [Polycom provisioning](docs/polycom.md). This adapter is enabled by default and does not provide SIP or firmware provisioning. LDAP remains available with the optional ldap profile.

Synology Container Manager users: see [named project migration](docs/docker.md#synology-container-manager-project) and [release notes](CHANGELOG.md). Administration password rotation is available as an explicit opt-in with a writable admin-only config mount.

The optional [Secrets Management page](docs/secrets.md) centralizes administration password rotation, UniFi Talk service-account configuration and verification, and Polycom, Gigaset and optional LDAP authentication. It generates 30-character phone passwords in the browser, persists private per-service overrides and reloads them without a container restart. Deployment settings remain the fallback until an override is saved.

Optional saved service password reveal requires fresh administrator reauthentication. See [Secrets Management](docs/secrets.md) for the opt-in and one-time migration of existing credentials.
