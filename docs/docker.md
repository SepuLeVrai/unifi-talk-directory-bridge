# Docker Compose deployment (development preview)

The Compose project uses one local image and four services: synchronization, LDAP, Gigaset HTTP/XML and administration. They share a private SQLite database. Only the three listeners publish host ports. Each service receives a separate, read-only configuration directory; the console password is available only to the sync container.

## Preparation

Use Docker Engine with Docker Compose v2 (or a compatible Container Manager installation). The image uses Python 3.12 slim and IANA time zone data. The initial integration target is Linux amd64; other architectures and NAS-specific behavior require testing.

Clone the repository and copy `.env.example` to a private `.env` (or pass an external file with `--env-file`). Set absolute paths for `BRIDGE_DATA_DIR` and `BRIDGE_CONFIG_DIR`. Create these directories outside the checkout:

```text
private-directory/
  data/
  config/
    talk/password
    ldap/password
    gigaset/password
    admin/password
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

For older NAS Compose versions, the commands may use the `docker-compose` executable; verify compatibility before deployment. The other services use the locally built image. The default published ports are LDAP 1389, Gigaset 8080 and admin 8081; host ports are configurable without changing internal ports. Use the chosen local HTTPS admin address, for example https://directory.example.test:8081/.

The first automatic synchronization initializes an empty cache immediately. The default schedule is daily at midnight UTC. Choose your own IANA time zone and schedule in the administration UI. Manual mode never initiates upstream requests until requested.

Use `docker compose exec sync python -m bridge.sync --status` to inspect local readiness, last result and schedule, or `docker compose logs --tail 50 sync` for sanitized sync logs. The other services intentionally do not log contact queries. Docker health checks test listener TCP reachability and worker heartbeat (not live upstream connectivity). An upstream outage does not make the worker unhealthy while it continues operating. Docker restart policies restart exited processes, not merely unhealthy containers; inspect persistent unhealthy status manually.

The administration dashboard includes TCP reachability checks for the two directory listeners. Neither TCP checks nor a green Docker health status prove a valid authenticated directory response. The integration CI checks actual LDAP and HTTP requests using only synthetic data.

## Update and backup

```sh
git pull --ff-only
docker compose build sync
docker compose up -d --no-build
```

Before updates, stop the project and back up the private data directory and configuration securely. A stopped SQLite database can be copied consistently, including any journal files. Do not commit backups or private configuration. The cache and plan survive container replacement and `docker compose down` because they live in the host data directory.

This is a development preview, not a stable hardware-qualified release. Verify permissions, TLS, ports, network reachability and actual phone behavior before using it in production.
