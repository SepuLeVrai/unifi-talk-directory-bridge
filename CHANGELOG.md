# Changelog

## v1.0.0

- First general release of UniFi Talk Directory Bridge, promoted from the RC3/RC4 implementation with the project owner's approval.
- Four-service Docker Compose deployment, with LDAP available as an optional fifth service. Synology Container Manager migration, persistent SQLite data, manual Talk synchronization and WebUI password management have been confirmed in an actual deployment.
- Polycom VVX 500 and SoundPoint IP450 directory-only provisioning, HTTP Basic/Digest authentication and configurable polling. Both devices have successfully transferred their directories, including after a soft reset.
- Gigaset C530 IP reverse lookup and caller-name display confirmed in the tested local HTTP deployment.
- Centralized Secrets Management with password generation, rotation, validated Talk connection settings and optional reauthenticated secret reveal.
- French configuration and operations white paper included as Markdown and PDF, updated for v1.0.0.
- Known pending hardware checks: Polycom local directory search and dialing, incoming caller-name display and unattended 24-hour polling. IP650 and other untested firmware/client modes are not certified. These limitations are explicitly retained in the qualification matrix; fixes, if needed, will follow in a patch release.
- No functional runtime changes from RC4. The About version label and documentation have been updated.

## v0.2.0-rc.4

- Documentation-only release: French configuration and operations white paper, with Markdown source and a printable PDF edition attached to the GitHub release. Covers first deployment, Synology migration, credential management, all supported adapters, troubleshooting and rollback.
- No runtime changes from RC3. The four-service deployment, WebUI and Gigaset have been confirmed. Polycom local search, caller-name display and unattended polling remain pending.


- Record RC3 Synology four-container migration, restored hostname mapping, successful WebUI manual sync, administration password change and secret reveal, and Gigaset C530 IP handset caller-name display.
- Document preservation of private Compose extra_hosts and other local overrides on migration/upgrades.
- Record successful Polycom restart-triggered downloads separately from pending local directory search, incoming caller-name display and unattended 24-hour polling. No runtime changes.

## v0.2.0-rc.3

- Optional per-service saved password reveal with fresh administrator password verification, CSRF, POST-only response, no-store headers, and rate limiting.
- Browser hides and clears the revealed field after 30 seconds, on tab changes or on demand. No persistent unlock session; the administrator password is not returned.
- One-time migration helper imports existing private deployment credentials without rotating them or overwriting managed settings.

## v0.2.0-rc.2

- Dedicated Secrets Management UI for administration, Talk, Polycom, Gigaset and optional LDAP.
- Browser-generated 30-character hexadecimal passwords, explicit copy and reveal for new values only; SoundPoint-compatible validation.
- Verified HTTPS Talk connection test and validated save, optional public CA PEM, automatic reload on the next synchronization with cache preservation.
- Live Polycom Basic/Digest, Gigaset and LDAP credential updates; optional anonymous access requires explicit confirmation. LDAP bind changes invalidate the old authenticated connection on its next search.
- Private per-service atomic files, separate read-only service mounts, explicit administrative opt-in, no Docker socket or new containers. Existing deployment credentials remain active until overridden.
- Added synthetic HTTPS and Docker tests for the managed secrets workflow. Physical qualification remains pending.

## v0.2.0-rc.1

- Four default Compose services: sync, admin, Gigaset and Polycom. LDAP remains available through the optional ldap profile.
- Optional persistent administration password rotation from Settings / About, with current-password verification, CSRF protection and atomic private-file replacement.
- Polycom read-only provisioning, per-device registry, XML and directory-only CFG, Basic and Digest authentication, nonce expiry and replay protection.
- Gigaset HTTP/XML directory and reverse lookup, LDAP optional, shared SQLite snapshot and persistent synchronization plan.
- Activity filtering and live refresh, client aliases and authentication challenge diagnostics.
- Documented Synology project migration and observed SoundPoint IP450 31-character password truncation; recommend a generated 30-character hexadecimal provisioning secret.
- Observed successful server-side transfers for VVX 500 and IP450 and Gigaset C530 IP reverse queries. Physical display, local directory use and automatic polling still pending. This is a release candidate, not a stable hardware-qualified release.
