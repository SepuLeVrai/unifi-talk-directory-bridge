# Secrets Management

The authenticated administration UI can optionally manage credentials for the existing services without access to the Docker socket. It does not create, change or remove an account on UniFi OS and never writes to the Talk contacts endpoint.

## One-time deployment preparation

Keep the existing private configuration and data directories and their permissions. With the project stopped, prepare these new directories under the existing BRIDGE_CONFIG_DIR:

```text
managed/
  talk/
  polycom/
  gigaset/
  ldap/
```

All five directories should be owned by BRIDGE_UID:BRIDGE_GID with mode 0700. This can be done in the NAS filesystem administration or during the initial CLI deployment. Do not copy the existing passwords into the managed directories; the current environment and password files remain the fallback until an override is saved. Compose may create missing bind directories as root, so explicitly prepare their ownership before enabling the editor.

Set these private environment values:

```dotenv
ADMIN_PASSWORD_CHANGE=1
ADMIN_CONFIG_MODE=rw
MANAGED_SECRETS=1
MANAGED_CONFIG_MODE=rw
```

Recreate the project once to apply these settings and mounts. The admin service receives the private managed root writable; each service receives only its own managed directory, read-only. Original service config directories remain read-only and separate. The admin service can read and modify managed overrides, which is an intentional increase in administrative privilege. Leave both opt-ins disabled for deployments that require immutable externally managed credentials. Use trusted HTTPS for administration and restrict it to the management network.

## Daily use

Open Secrets Management in the navigation. All forms require authentication and CSRF protection. Existing passwords are not shown in normal page HTML. Optional reauthenticated reveal is described below. The generator uses the browser cryptographic random generator to produce 30 hexadecimal characters (120 bits of entropy); new values can be revealed and copied before saving. Save deliberately; generating alone changes nothing.

- Administration: supply the current password and a new password twice. The original private admin password file is atomically replaced and authentication changes immediately.
- UniFi Talk: enter the HTTPS origin, local View Only service account username and password. If using a private CA, paste the public CA certificate PEM (never the private key). On the first managed save, the certificate may need to be supplied again; the legacy worker continues using its original CA file until then. Test connection reads the contacts endpoint, validates the response structure, does not update SQLite and does not save settings. Save repeats the test before activating. Invalid credentials, invalid TLS, redirects and malformed contact responses do not replace the current settings. The next synchronization reads the new settings and creates a new session. Use Synchronization > Synchronize now for immediate verification. No account is created or modified on the console.
- Polycom: set the username and password (12-30 printable ASCII characters). Copy the password before saving and update the provisioning credentials on all affected phones. The next request uses the new Basic and Digest credentials. Existing Digest nonces become invalid when credentials change, so the phone may need to retry provisioning. The server never accepts truncated passwords.
- Gigaset: set the username and password or explicitly confirm anonymous mode. Update the base station settings to match. Anonymous clients can read the entire directory.
- LDAP: configure the bind DN and password or explicitly confirm anonymous mode. The contact base DN is unchanged. The optional LDAP profile must already be running to serve requests; the page does not start or stop containers. An existing authenticated connection must rebind after credentials change.

For a new managed account or first override, enter a password when authentication is required. Leaving the field blank retains a previously managed password only if the username and, for Talk, HTTPS origin are unchanged. Leaving a password field blank does not reveal the saved value. Do not enter a password for anonymous mode. Copy and save generated credentials securely before navigating away.

## Storage, recovery and limits

Managed settings are stored in private per-service settings.json files with mode 0600, not in SQLite, URLs, request logs, or version control. Files are replaced atomically. Secrets are not encrypted at rest; protect host access, backup encryption and permissions. Invalid or unreadable managed files fail closed rather than silently accepting old credentials. Removing an override locally reverts that service to its legacy deployment settings; disabling MANAGED_SECRETS also reverts all managed overrides. Keep the original credentials until the new setup is qualified. Back up managed settings together with the other private configuration before upgrades. Do not expose the directory services or admin interface to the Internet.

Daily changes do not require shell access or container restarts. Initial deployment, changing listener ports or TLS server key files, enabling the optional LDAP container, and local emergency recovery remain host administration tasks. The UI cannot prove that a new Talk account has View Only permissions; the administrator must enforce that on UniFi OS. The actual phones still need their provisioning/authentication credentials updated manually.

## Reveal saved passwords (optional)

Set ADMIN_SECRET_REVEAL=1 in addition to the existing managed secrets options. Prefer trusted HTTPS; if running the explicitly opted-in plaintext admin listener, credentials and revealed values are visible to anyone able to intercept that connection. Restrict administrative network access.

In Secrets Management > Reveal saved password, select Polycom, Talk, Gigaset or LDAP and re-enter the current administration password. The server requires existing Basic authentication, CSRF, a fresh password and a POST request. Five failed reauthentication attempts temporarily block further reveals for up to one minute. There is no reusable unlock token. The administration password itself is never returned, and anonymous services have no active password to display. The response is not cached; the browser clears the displayed value after 30 seconds, when the tab is hidden or when Hide now is clicked. Clipboard contents are not automatically cleared and browser developer tools may retain responses.

Only active managed passwords can be revealed. To make existing deployment passwords available without resetting the phones or service account, use the following one-time import during the named project migration, after creating the private managed directories and building the new image, and before starting the services. Set CONFIG to the existing absolute BRIDGE_CONFIG_DIR; do not print its contents.

```sh
docker compose -p unifi-talk-directory-bridge run --rm --no-deps \
  -v "$CONFIG:/run/legacy:ro" admin python -m bridge.import_secrets
```

The temporary container reads the original configuration through a read-only mount that is not present in the running admin service. It imports the Talk account and CA, Polycom and Gigaset settings, and LDAP when available. It validates all candidates before writing, skips any existing managed override and never prints credentials. It does not test the live Talk connection; it copies the existing deployment values. If an old Polycom password exceeds 30 characters, the import refuses it rather than silently truncating it. Existing services keep their legacy configuration until a managed file exists. Keep a private backup, and verify synchronization and phone downloads after migration. No additional permanent container is created.
