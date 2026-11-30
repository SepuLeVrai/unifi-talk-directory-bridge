# UniFi Talk Directory Bridge

A self-hosted, read-only contact directory bridge for legacy SIP phones.

**Development status:** synchronization worker and shared directory query foundation. An authenticated read-only LDAP adapter is available as a development preview; physical phones are not yet qualified. A Gigaset HTTP/XML development preview is also available. An authenticated administration UI is available as a development preview. Docker Compose packaging is available as a development preview; actual NAS deployment remains to be qualified. See [qualification and release gates](docs/qualification.md) for automated and physical-device acceptance criteria.

## Intended architecture

UniFi Talk (authoritative contacts) -> HTTPS session -> local SQLite snapshot -> LDAP and Gigaset HTTP/XML adapters.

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

## Gigaset development preview

See [Gigaset setup and protocol notes](docs/gigaset.md). The adapter provides authenticated HTTP/XML directory search and exact reverse lookup using the shared cache. Hardware interoperability is not yet confirmed.

## Administration development preview

Run `python -m bridge.admin` (default loopback port 8081) for the authenticated dashboard, searchable contacts, manual synchronization, editable schedule, bounded local diagnostic activity and vCard export. See [administration setup](docs/admin.md). The web service shares the local SQLite cache and never edits Talk contacts.

## Docker Compose development preview

See [Docker deployment and security settings](docs/docker.md) for the shared image, four services, persistent data and isolated credentials. Build with `docker compose build sync` and start with `docker compose up -d --no-build` after preparing private configuration. The default host bindings are loopback only; TLS or explicit plaintext opt-in is required. LDAP and Gigaset authentication is enabled by default and can be independently disabled for restricted trusted networks. Admin and Talk authentication remain mandatory. Hardware qualification is pending.

The Talk contacts endpoint is an unofficial interface and may change with software updates. Client protocol behavior and actual hardware compatibility must be tested before a stable release. If a future update changes the response, the bridge should preserve its last valid snapshot rather than publish a partial or invalid directory.

## References

- [Gigaset online directory reference implementation (MIT)](https://github.com/bseibold/gigaset-online-directory)
- [Ldaptor LDAP library documentation](https://ldaptor.readthedocs.io/)

## Privacy

Only fictional examples and synthetic test data belong in this repository. Never commit live contact exports, network configuration, credentials, cookies, private CA keys or database files. The software is intended for local trusted networks; do not expose legacy directory endpoints to the Internet.

Unofficial community project, not affiliated with Ubiquiti, Poly or Gigaset.

The administration UI includes a local activity journal and a Directory clients view for observing directory requests by source address, assigning device labels and distinguishing name and number searches. See [Administration UI](docs/admin.md) for retention and network-observation limits.

Optional Polycom local directory provisioning (VVX and SoundPoint IP450/IP650): see [Polycom provisioning](docs/polycom.md). This adapter is disabled by default and does not provide SIP or firmware provisioning.
