# Gigaset online directory adapter (development preview)

This service implements the custom-provider HTTP/XML protocol used by Gigaset IP base stations. It reads only the local SQLite contact snapshot; it does not contact any public phonebook service.

## Configuration

Install the root requirements and set these variables locally:

| Variable | Description |
| --- | --- |
| DIRECTORY_DB | Existing private cache file |
| DIRECTORY_REGION | Optional ISO telephone region |
| GIGASET_AUTH_REQUIRED | 1 by default; 0 explicitly enables anonymous reads |
| GIGASET_USERNAME | Dedicated directory reader login |
| GIGASET_PASSWORD_FILE | Path to private reader password file |
| GIGASET_LISTEN | Listen address (default loopback) |
| GIGASET_PORT | Port (default 8080) |
| GIGASET_TLS_CERT / GIGASET_TLS_KEY | Optional PEM certificate and private key |
| GIGASET_ALLOW_PLAINTEXT | Explicit opt-in (1) for non-loopback cleartext HTTP |

Run `python -m bridge.gigaset_service`. Configure the base station in Settings > Directories > Online Directory > Additional Provider. Use a generic provider name such as "Contact Directory", your local server URL (example: `https://directory.example.test:8080/gigaset/search`), the dedicated reader login and password if authentication is enabled, and enable White Pages. Leave Yellow Pages disabled. Leave automatic caller-name lookup disabled if the PBX already supplies caller names.

HTTP Basic authentication is required by default. Set GIGASET_AUTH_REQUIRED=0 to allow anonymous reads without a username or password file; leave both authentication fields blank on the base station. All reachable clients can read the directory in this mode, so restrict network access. HTTPS is preferred; older firmware may not support modern TLS or the authentication flow. If cleartext is explicitly enabled, isolate the service and restrict access to trusted phone networks; credentials and contacts are not encrypted. Do not expose the service to the Internet. Do not reuse the UniFi account password.

## Protocol

The adapter accepts GET requests with `command=get_list&type=pb`. Supported search fields include `ln` (last name), `fn` (first name), `cpn` (company), and `hm` (exact reverse lookup). A wildcard or omitted name allows browsing; unsupported address constraints return no records. Paging uses one-based first/last, count and limit. The server caps pages at 100 entries and result sets at 2048 entries.

Responses include a `list` element with `response`, `type`, `total`, and, for nonempty pages, `first` and `last` attributes. Entries contain `ln`, `fn`, `hm` (other numbers) and `mb` (mobile). Additional numbers are represented by additional entries rather than discarded. A reverse search returns entries with the matched number.

The server does not log queries or credentials. Only synthetic fixtures are used in tests.

## Compatibility

Protocol mapping is based on publicly available implementations:
- [bseibold/gigaset-online-directory](https://github.com/bseibold/gigaset-online-directory)
- [tigerxy/OnlineTelefonbuch](https://github.com/tigerxy/OnlineTelefonbuch)
- [Gigaset online directory protocol reference](https://teamwork.gigaset.com/gigawiki/display/GPPPO/Online+directory)

This adapter is independently implemented. The reference implementations differ in pagination details; the bridge uses total matched entries and one-based positions. A C530 IP base has successfully performed reverse number queries against a local deployment in anonymous HTTP mode, each returning one matching entry. Caller-name display on both handsets has subsequently been confirmed by the deployment operator. Manual search, paging, directory dialing, authenticated mode and HTTPS remain to be independently verified on actual hardware.
