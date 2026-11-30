# Docker Compose deployment

The Compose project uses one local image and four default services: synchronization, Gigaset HTTP/XML, Polycom provisioning and administration. LDAP remains available as an optional profile. They share a private SQLite database. Only listeners publish host ports. Each service receives a separate configuration directory, read-only by default; the original console password file is available only to the sync container. With explicit opt-in, the admin service can also manage private per-service override files; only admin's own config and the managed settings mount need write access.

## Preparation

Use Docker Engine with Docker Compose v2 (or a compatible Container Manager installation). The image uses Python 3.12 slim and IANA time zone data. The initial integration target is Linux amd64; other architectures and NAS-specific behavior require testing.

Clone the repository and copy `.env.example` to a private `.env` (or pass an external file with `--env-file`). Set absolute paths for `BRIDGE_DATA_DIR` and `BRIDGE_CONFIG_DIR`. Create these directories outside the checkout:

```text
private-directory/
  data/
  config/
    talk/password
    ldap/password (optional LDAP profile)
    gigaset/password
    admin/password
    polycom/password
```

Create each required password file locally with a different strong password, without a trailing newline if possible. The Talk password must belong to the local Talk View Only service account. Do not use example passwords for deployment. Ensure the chosen numeric UID/GID owns and can read these files and write to the data directory; restrict directories to mode 0700 and files to 0600. Configure BRIDGE_UID and BRIDGE_GID accordingly. On NAS systems use the applicable permissions/ACLs for bind mounts; do not make the directory world-readable or run the containers as root.

Set TALK_URL to the local console HTTPS origin and TALK_USERNAME to the local account. For a private CA, place the CA certificate in config/talk/ca.pem and set TALK_CA_FILE=/run/config/ca.pem. The console certificate must match the hostname in TALK_URL; verification is not disabled.

LDAP_AUTH_REQUIRED and GIGASET_AUTH_REQUIRED default to 1. If explicitly set to 0, the corresponding password file is optional (keep its configuration directory for the bind mount). Admin and Talk authentication remain mandatory. Anonymous readers have access to all contacts; allow only trusted clients using effective firewall restrictions.

## Listener security

Host port bindings default to 127.0.0.1. For each listener, either configure its TLS certificate/key pair or explicitly opt in to plaintext. The configuration intentionally fails closed when neither is provided. For TLS, put the certificate and private key in that service's config directory and set the respective TLS variables to /run/config/cert.pem and /run/config/key.pem (or the names actually used).

For a loopback-only test, plaintext opt-in may be set to 1 for each listener. For real phones, use TLS where supported. Older phones may need isolated cleartext LDAP/HTTP: credentials and contacts are visible on the network, so restrict the host bind address and firewall to trusted phone clients. Keep the admin listener behind trusted HTTPS; use a separate administrative network or local TLS reverse proxy. Do not expose any listener publicly. Docker port publishing may bypass some host firewall frontends: verify effective network restrictions.

## Build and run

```sh
docker compose config --quiet
docker compose build sync
docker compose up -d --no-build
docker compose ps
```

For older NAS Compose versions, the commands may use the `docker-compose` executable; verify compatibility before deployment. The other services use the locally built image. The default published ports are Gigaset 8080, admin 8081 and Polycom 8082; optional LDAP uses 1389; host ports are configurable without changing internal ports. Use the chosen local HTTPS admin address, for example https://directory.example.test:8081/.

The first automatic synchronization initializes an empty cache immediately. The default schedule is daily at midnight UTC. Choose your own IANA time zone and schedule in the administration UI. Manual mode never initiates upstream requests until requested.

Use `docker compose exec sync python -m bridge.sync --status` to inspect local readiness, last result and schedule, or `docker compose logs --tail 50 sync` for sanitized sync logs. The other services intentionally do not log contact queries. Docker health checks test listener TCP reachability and worker heartbeat (not live upstream connectivity). An upstream outage does not make the worker unhealthy while it continues operating. Docker restart policies restart exited processes, not merely unhealthy containers; inspect persistent unhealthy status manually.

The administration dashboard includes TCP reachability checks for Gigaset and Polycom; LDAP is shown as not configured unless LDAP_HEALTH_HOST=ldap is set. Neither TCP checks nor a green Docker health status prove a valid authenticated directory response. The integration CI checks actual LDAP and HTTP requests using only synthetic data.

## Update and backup

```sh
git pull --ff-only
docker compose build sync
docker compose up -d --no-build
```

Before updates, stop the project and back up the private data directory and configuration securely. A stopped SQLite database can be copied consistently, including any journal files. Do not commit backups or private configuration. The cache and plan survive container replacement and `docker compose down` because they live in the host data directory.

The v1.0.0 general release is not a universal hardware certification; check the qualification matrix for pending device checks. Verify permissions, TLS, ports, network reachability and actual phone behavior before using it in production.

## Optional LDAP

Set LDAP_HEALTH_HOST=ldap in the private environment and use `docker compose --profile ldap up -d --no-build` if LDAP is required. Existing deployments upgrading from the previous default LDAP service must explicitly stop and remove that container if no longer used, or enable the ldap profile. Do not remove its config directory unless you no longer need it. Keep `LDAP_HEALTH_HOST=` when disabled.

## Synology Container Manager project

The existing Compose project is already grouped by Docker project labels, even if it is displayed as separate containers. Container Manager can manage a named project using the same Compose file and its adjacent private .env. Exact UI labels vary by DSM/Container Manager version. Use the existing checkout path and external absolute data/config mounts; never initialize a new empty directory. Do not create a second active project while the old one owns the same host ports.

Before migration, identify the existing project using `docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' <existing-admin-container>`. Record the current image ID, Compose file and private .env, stop the old project, then back up the existing external data/config directories (including any SQLite journal files) securely. Preserve their permissions. Use the old Compose file and old project name to remove the old containers and network with `docker compose -p OLD_PROJECT --profile polycom down` (no -v). Do not remove data or configuration. Install the new source into the existing checkout, keep the private .env, remove any old COMPOSE_PROFILES or COMPOSE_PROJECT_NAME override that conflicts with the new setup, and ensure the Polycom config remains present. Build the new shared image with `docker compose -p unifi-talk-directory-bridge build sync`. In Container Manager > Project > Create, select the project name unifi-talk-directory-bridge and the existing folder containing compose.yaml and .env, and use the existing Compose file. Alternatively start from CLI with `docker compose -p unifi-talk-directory-bridge up -d --no-build`; whether a CLI-created project appears in DSM's Project list depends on Container Manager version. Do not start a duplicate project in the UI. Verify four healthy services, contacts, registrations and retained schedule before retiring the backup. If the UI cannot adopt the folder, use CLI with the fixed project name rather than replacing live mounts.

To enable the WebUI password editor, set ADMIN_PASSWORD_CHANGE=1 and ADMIN_CONFIG_MODE=rw in .env before starting the new project. The admin config directory must be writable by BRIDGE_UID/GID (0700 is recommended) and the password file readable (0600). Other service config mounts remain read-only. Without the opt-in the editor remains disabled. Use HTTPS for administration. On rollback stop the new project, restore the previous source and configuration as needed and start the old project; keep the latest valid admin password file unless deliberately resetting it.

## Optional centralized secrets

To enable the new Secrets Management UI, prepare the four private managed subdirectories and set MANAGED_SECRETS=1 and MANAGED_CONFIG_MODE=rw alongside the admin-password options. Follow [Secrets Management setup](secrets.md) before starting or recreating the named project. Do not mount the original Talk or phone configuration directories into admin. The managed subdirectories are individually mounted read-only into their respective services. This remains a four-container deployment when LDAP is disabled.

For optional saved password reveal set ADMIN_SECRET_REVEAL=1 and follow the one-time [legacy secrets import](secrets.md#reveal-saved-passwords-optional) before starting the named project. The permanent admin container does not mount legacy phone or Talk password directories.

## Preserve local Compose customizations during migration and upgrades

A real Synology RC3 migration exposed a missing local hostname mapping: the previous Compose project could resolve the console through an extra_hosts entry, but the replacement project could not resolve the same hostname using DNS alone. This caused both manual sync and the administration connection test to fail, despite identical credentials and CA material. Restoring the mapping for sync and admin resolved the failure. No application or credential change was required.

Before replacing a Compose file, compare the effective old configuration with the new file and preserve private overrides, including extra_hosts, DNS, network settings, environment and mounts. Use the actual project name with -p when running CLI commands against a DSM-created project. Keep the local settings out of version control. The following example uses fictional values only; replace them with your own existing verified hostname and address.

```yaml
# Private local override, not part of the upstream repository.
services:
  sync:
    extra_hosts:
      - "console.example.test:192.0.2.10"
  admin:
    extra_hosts:
      - "console.example.test:192.0.2.10"
```

Merge this into the active DSM Compose file, or use a private Compose override explicitly loaded on every CLI invocation and by any deployment workflow. Do not assume DSM loads an override automatically. Retain the HTTPS hostname that matches the UniFi certificate; do not replace the URL with a raw IP to bypass name or certificate checks. After editing the active file, validate with `docker compose -p PROJECT config --quiet` and recreate only the affected services with `docker compose -p PROJECT up -d --no-build --no-deps --force-recreate sync admin` (replace PROJECT with the existing name). Verify hostname resolution in both containers, the WebUI connection test and manual sync. Back up the private Compose customization before future source updates. The documented four-service migration is confirmed on a real Synology deployment; stopped legacy containers can be removed after acceptance, without deleting their persistent data or rollback backups.
