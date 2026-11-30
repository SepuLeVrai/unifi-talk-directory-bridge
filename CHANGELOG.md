# Changelog

## v0.2.0-rc.1

- Four default Compose services: sync, admin, Gigaset and Polycom. LDAP remains available through the optional ldap profile.
- Optional persistent administration password rotation from Settings / About, with current-password verification, CSRF protection and atomic private-file replacement.
- Polycom read-only provisioning, per-device registry, XML and directory-only CFG, Basic and Digest authentication, nonce expiry and replay protection.
- Gigaset HTTP/XML directory and reverse lookup, LDAP optional, shared SQLite snapshot and persistent synchronization plan.
- Activity filtering and live refresh, client aliases and authentication challenge diagnostics.
- Documented Synology project migration and observed SoundPoint IP450 31-character password truncation; recommend a generated 30-character hexadecimal provisioning secret.
- Observed successful server-side transfers for VVX 500 and IP450 and Gigaset C530 IP reverse queries. Physical display, local directory use and automatic polling still pending. This is a release candidate, not a stable hardware-qualified release.
