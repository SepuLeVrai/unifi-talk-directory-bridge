# LDAP adapter (development preview)

The LDAPv3 service reads the existing SQLite cache. It never sends writes to the console or changes the cache through LDAP. A fresh snapshot is read for each search.

## Run locally

Install dependencies using the root requirements file. Set the following locally (never commit secrets):

| Variable | Description |
| --- | --- |
| DIRECTORY_DB | Existing cache file |
| DIRECTORY_REGION | Optional telephone region |
| LDAP_AUTH_REQUIRED | 1 by default; 0 explicitly enables anonymous reads |
| LDAP_PASSWORD_FILE | Private file containing a dedicated LDAP reader password |
| LDAP_LISTEN | Listen address; default loopback |
| LDAP_PORT | Default 1389 |
| LDAP_TLS_CERT / LDAP_TLS_KEY | Optional PEM certificate and key for implicit TLS |
| LDAP_ALLOW_PLAINTEXT | Explicit opt-in (1) for non-loopback unencrypted connections |

Run `python -m bridge.ldap_service`. The service uses a fixed, generic naming context `ou=contacts,dc=directory,dc=example` and bind DN `cn=reader,dc=directory,dc=example`. The LDAP password must differ from the UniFi service account password when authentication is enabled. With LDAP_AUTH_REQUIRED=0 no password file is needed: leave the bind DN and password blank on the client. Anonymous bind and unbound search are supported; write operations remain refused.

Anonymous access exposes all directory records to every reachable client. Enable it only with effective network access restrictions; never publish the listener to the Internet. Implicit TLS (LDAPS) is preferred. StartTLS, SASL, LDAP writes, paged-results, and server-side sort controls are not supported. Critical unsupported controls fail. The legacy TCP option transmits credentials and contacts in cleartext; use it only on an isolated trusted network with firewall restrictions. Never publish the port to the Internet. TLS certificate compatibility with old phones must be verified.

## Polycom configuration

Use the device's firmware-specific administrator guide. Start with a minimal import containing only the corporate-directory parameters; do not import a full configuration from a different phone. Back up settings first.

Suggested settings (not yet tested on physical hardware):

- Corporate directory enabled: `feature.corporateDirectory.enabled=1`
- Address: `ldap://directory.example.test` (replace with your directory host)
- Port: 1389, or the chosen LDAPS port
- Transport: TCP for legacy isolated tests; TLS only after validating firmware support
- Base DN and user: use the values above
- Scope: sub
- Domain: `(objectClass=person)`
- Attribute mapping: sn = last_name, givenName = first_name, telephoneNumber = phone_number; mark searchable attributes as searchable.
- Optional mobile and homePhone mappings: phone_number.
- Disable server-side sorting and VLV.

The `telephoneNumber` attribute carries all distinct numbers. Some older clients may display only one value; hardware qualification is required. The adapter exposes person records with numbers only. Search supports equality, presence, AND/OR/NOT and substring filters; results are bounded to 1000. Other LDAP operations and advanced controls are outside this preview.

References: [Poly UC Software 5.4.1 administrator guide](https://h30434.www3.hp.com/psg/attachments/psg/UC_Platforms/4516/1/Admin_Guide_UCS_5_4_1.pdf), [Ldaptor](https://github.com/twisted/ldaptor).

## Optional Compose service

LDAP is no longer started by default. Enable the ldap profile and set LDAP_HEALTH_HOST=ldap if needed. Polycom local provisioning and Gigaset HTTP/XML do not require LDAP. See [Docker deployment](docker.md).
