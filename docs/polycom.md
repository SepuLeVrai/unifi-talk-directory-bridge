# Polycom local directory provisioning (preview)

The optional adapter serves a read-only contact directory to a registered MAC address. VVX 500 and SoundPoint IP450/IP650 share the XML format; the two SoundPoint models share a profile. Server-side transfers have been observed on VVX 500 (5.9.8.5760) and SoundPoint IP450 (4.0.15.1047); the operator also confirmed successful provisioning after a phone soft reset. Phone-side contact installation/search, incoming caller-name matching and unattended periodic polling remain to be verified. The adapter does not provide SIP account configuration, firmware, local override uploads or a general-purpose provisioning server.

## Enable the optional service

Create a private polycom configuration directory under BRIDGE_CONFIG_DIR containing a separate password file readable by BRIDGE_UID/GID. Configure POLYCOM_USERNAME, POLYCOM_BIND_ADDRESS and POLYCOM_HOST_PORT in the private environment. HTTPS is preferred; configure POLYCOM_TLS_CERT and POLYCOM_TLS_KEY (container paths under /run/config). If a legacy phone cannot use TLS, explicitly set POLYCOM_ALLOW_PLAINTEXT=1 and restrict the port to trusted phones on a dedicated network. Default publication is loopback-only. A MAC in a URL is not authentication; HTTP Digest (MD5, qop=auth, expiring signed nonce and replay checking) or HTTP Basic credentials are mandatory and shared among registered clients. Digest is offered first for legacy SoundPoint clients. MD5 is retained solely for firmware compatibility; neither scheme encrypts directory contents. Use a strong dedicated password and restrict network access. Do not expose this service to the Internet.

Polycom is now a default service. Run docker compose up -d after rebuilding the shared image. LDAP is optional with the ldap profile.

## Register a phone

In the authenticated administration UI, open Polycom provisioning. Add its MAC, friendly name, profile, maximum entries, dial format and polling period. Entries are distinct dial strings, not people. Default capacity is 500, VVX is capped at 500, and SoundPoint can be set up to 9999 subject to available memory and firmware qualification. The adapter reports omitted duplicate dial strings (the first contact in deterministic directory order is used); it refuses to serve an empty directory, unsupported dial values or a directory exceeding the configured capacity. Names are bounded to 40 UTF-8 bytes. All distinct valid numbers of multi-number contacts are exported separately. The format is international by default; national uses the local directory region for domestic numbers and preserves international numbers for other regions. Verify the dial format against actual SIP caller ID and outbound routing.

The authenticated UI can download XML and directory-settings CFG for inspection even while a phone is disabled. Enable downloads explicitly when ready. The service provides:

- GET /<mac>-directory.xml: current snapshot, generated on request.
- GET /<mac>-directory-settings.cfg: directory-only settings, including local read-only directory, local caller name lookup and relative polling.
- GET /<mac>.cfg: minimal standalone master file, only when separately enabled per phone.
- HEAD is supported; writes are refused. Unregistered and disabled devices receive 404. The adapter does not serve global fallback files or firmware.

## Provisioning integration and qualification

Back up existing local directory, speed dials and all phone settings before changing provisioning. A server directory can replace local contacts and favorites. Never point a production phone already using a provisioning server at this adapter without assessing its existing configuration.

For existing provisioning, keep the current master and its SIP configuration files. Integrate the directory-settings parameters into the existing configuration and use its CONTACTS_DIRECTORY location to reach the authenticated bridge if supported by that firmware. Confirm how the phone supplies HTTP credentials to an alternate directory location. Do not embed credentials in version-controlled configuration.

For a spare phone with independently configured SIP settings, explicitly enable standalone master CFG and configure its provisioning server address and credentials to the bridge. The master references only the directory-settings file and the standard sip.ld name; no firmware binary is served. Back up the phone and verify registration survives applying the master; if it does not, restore its previous provisioning configuration. Do not deploy this mode to an active phone until qualified.

The settings file enables dir.local.readonly=1, up.useDirectoryNames=1 and prov.polling.enabled=1 with relative polling (default 86400 seconds, greater than 3600 seconds). Phone-side polling and actual installation depend on firmware; the server does not push or reboot a phone. A requested file is generated from the latest cached snapshot. Check first boot/manual update, then verify the next automatic fetch and local caller name display using a real incoming call. Caller name matching is local, so no search event is expected when a call arrives. Download events show server-side transfers, not proof of installation. Journal retention is 1000 events shared by all services.

## References

- Polycom UC Software 4.0.5 Administrator's Guide, Local Contact Directory and Calling Party Identification.
- Polycom UC Software 5.4.1 Administrator's Guide, Local Contact Directory Parameters.
- HP Poly support: [Master configuration files](https://h30434.www3.hp.com/t5/Poly-Phones-Knowledge-Base/FAQ-What-is-the-relevance-of-the-000000000000-cfg-or-lt-mac/ta-p/9507580).

Authentication requests without credentials or with an expired valid Digest nonce appear in Activity as auth / started (401). Invalid credentials or replay attempts appear as auth / denied (401). These events are not directory downloads. Actual SoundPoint firmware interoperability remains a hardware qualification item.

## SoundPoint password compatibility

On an actual SoundPoint IP450 running 4.0.15.1047, a 32-character hexadecimal provisioning password produced Digest responses matching only its first 31 characters. A newly generated 30-character hexadecimal password resolved the failure and both the IP450 and VVX 500 successfully downloaded their directories. Use `openssl rand -hex 15` to generate a 30-character dedicated provisioning password for mixed deployments. Do not accept truncated passwords on the server. This is an observed firmware behavior, not a documented limit for every SoundPoint model; IP650 remains untested. The bridge supports both Basic and Digest. Normal auth / started / 401 entries are challenges, not failures; auth / denied is a rejected response. Writes are intentionally rejected with 405. A 200 directory transfer is not proof of local installation.

## Restart versus periodic polling

The physical deployment confirmed a successful directory refresh after a phone soft reset. Do not mark the scheduled polling test as passed on that basis alone. Leave each phone running for its configured relative interval (86400 seconds by default), without a manual refresh or reboot, and verify a new successful directory download for that phone in Activity. If the journal has rotated, repeat the observation within its retention window. Check incoming caller-name display and local directory search separately on the handset.
