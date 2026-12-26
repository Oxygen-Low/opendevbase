# Install OpenDevBase on a dedicated Ubuntu origin

Read this first. These are operator steps for **fresh, backed-up hosts**, not commands to run on the development workstation. Maintaining a public DNS service and granting Linux root access are consequential operations. Keep a separate authenticated Ubuntu console open while testing SSH. Use real addresses from your own infrastructure. Never copy customer credentials into the source tree.

## Inventory before install

- A supported Node LTS installed at `/usr/bin/node` on the hosting origin that satisfies Fastify 5 (Node ≥20); use a Node.js that satisfies Angular 22 for Angular builds (22.22.3+, 24.15.0+, or 26+). Build once from the repo root (`pnpm install --frozen-lockfile && pnpm run build`). Do not run the Angular dev server publicly.
- An operator-owned DNS suffix outside the domains customers can add, e.g. `edge.operator.example`. In its **existing authoritative DNS** publish `panel.edge.operator.example A <ORIGIN>`, `*.a.edge.operator.example A <NS1>`, and `*.b.edge.operator.example A <NS2>`. Use independent publicly reachable DNS servers with separate IPs and private management APIs.
- For each supported registry suffix, record actual authoritative **parent** IPs. Parent referrals, not a recursive cache or a saved draft zone, are used to prove which tenant controls the domain. Support direct children only. Put the management hostname inside the reserved suffix, never under a customer domain.
- Allow TCP/UDP 53 on both authorities, TCP 80/443 on the hosting IP, and SSH from management/client ingress as appropriate. Restrict PowerDNS API access to the origin over an authenticated private network. Protect management ingress from request floods; do not expose Fastify, the Caddy admin socket, or build environments to the Internet. Caddy must reach the public Internet on TCP 80 and 443 to answer the ACME (HTTP-01 / TLS-ALPN-01) challenge for each tenant domain, so leave both open and never front them with a cache; an operator-owned ACME contact address (`ODB_ACME_EMAIL`) is required.

## 1. Authoritative DNS lab setup

Files on **each dedicated DNS host**: `/etc/powerdns/pdns.d/odb.conf`, `/var/lib/powerdns/odb.sqlite3`. Use Ubuntu packages `pdns-server` and `pdns-backend-sqlite3`. Install from Ubuntu repositories on clean hosts, not a machine already serving zones. Each endpoint has its own long random API key. Publish only authoritative TCP/UDP 53. Keep API traffic on loopback or an authenticated encrypted private link (e.g. WireGuard); do not open 8081 on public interfaces. If a DNS provider supplies these two PowerDNS endpoints, skip provisioning but still run the readback gates.

```bash
sudo apt-get update && sudo apt-get install -y pdns-server pdns-backend-sqlite3 sqlite3 dnsutils
# Root shell on the DNS host; supply real private interface and public DNS addresses.
: "${VPN_IP:?private address on this DNS host}" "${ORIGIN_VPN_IP:?origin private IP}" "${AUTH_IP:?public authoritative address}"
test ! -e /var/lib/powerdns/odb.sqlite3
schema=/usr/share/pdns-backend-sqlite3/schema/schema.sqlite3.sql; test -s "$schema"
sqlite3 /var/lib/powerdns/odb.sqlite3 < "$schema"
chown pdns:pdns /var/lib/powerdns/odb.sqlite3; chmod 640 /var/lib/powerdns/odb.sqlite3
umask 077
api_key=$(openssl rand -hex 32)
printf '%s\n' 'launch=gsqlite3' 'gsqlite3-database=/var/lib/powerdns/odb.sqlite3' "local-address=$AUTH_IP" 'api=yes' "api-key=$api_key" 'webserver=yes' "webserver-address=$VPN_IP" 'webserver-port=8081' "webserver-allow-from=$ORIGIN_VPN_IP/32,127.0.0.1" > /etc/powerdns/pdns.d/odb.conf
chown root:pdns /etc/powerdns/pdns.d/odb.conf; chmod 640 /etc/powerdns/pdns.d/odb.conf
unset api_key
pdns_server --config=check && systemctl restart pdns && systemctl is-active pdns
```

Expected: configuration validates and `active`. Inspect the package’s enabled `launch`/SQLite snippets first; there must be one effective `gsqlite3` backend pointed at the intended DB, not two. Store keys securely in the origin configuration; do not paste them into Git, tickets or terminal transcripts. `dig @"$AUTH_IP" example.org A +norecurse` must not recursively resolve an unrelated zone. Repeat TCP with `+tcp`.

## 2. Prepare the Ubuntu origin

Start from a dedicated, clean host/VM with a separate ext4 filesystem mounted **at `/srv/opendevbase`** with user quotas enabled, cgroups v2/eBPF filtering supported, `UsePAM yes` in sshd, and a maintained Ubuntu-packaged or operator-supported Node runtime at `/usr/bin/node` compatible with the **server** manifest. Angular builds may be copied from the development host. Use a supported Node LTS in the site runtime image; if the Ubuntu `nodejs` version does not meet the chosen site’s `engines`, install and verify the operator’s signed LTS distribution **inside the image** before accepting that site. Do not run unverified bootstrap scripts as root.

```bash
# On the disposable origin, as root, from the reviewed release checkout:
set -euo pipefail
apt-get update && apt-get install -y caddy curl dnsutils debootstrap python3-dnspython git quota openssh-server openssh-sftp-server sudo
mountpoint -q /srv/opendevbase && quotaon -p -u /srv/opendevbase
# EXPECT: user quota is ON. Stop if not: shared-disk exhaustion is a tenant escape from availability limits.
getent group odb-members >/dev/null || groupadd --system odb-members
id odb-panel >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin odb-panel
id odb-buildroot >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin odb-buildroot
install -d -m 0755 /opt/opendevbase/{ops,server} /etc/opendevbase /etc/ssh/odb-keys /var/empty /etc/caddy/odb-sites /etc/systemd/system/caddy.service.d /var/www/opendevbase
install -d -m 0700 /var/lib/opendevbase /var/lib/opendevbase/mounts /srv/opendevbase/users
setquota -u odb-buildroot 0 1048576 0 65536 /srv/opendevbase
# Build a CLEAN rootfs: never copy the origin's /etc, host keys, sockets or /home into it.
R=/opt/opendevbase/runtime; test ! -d "$R/etc"
debootstrap --variant=minbase --include=ca-certificates,git,nodejs,npm,openssh-sftp-server noble "$R" http://archive.ubuntu.com/ubuntu/
install -d -m 0755 "$R/app" "$R/sites"
# The build namespace blocks loopback/private DNS. Use an operator-approved PUBLIC recursive resolver here.
: "${BUILD_DNS_IPV4:?public recursive resolver}"; rm -f "$R/etc/resolv.conf"; printf 'nameserver %s\n' "$BUILD_DNS_IPV4" > "$R/etc/resolv.conf"
chroot "$R" /usr/bin/node --version; chroot "$R" /usr/bin/npm --version
/usr/bin/node --version; test -x /usr/lib/systemd/systemd-socket-proxyd
```

Expected: real Node/npm versions from the isolated image, executable socket proxy, no secrets in the image. `quotaon -p` **reports**, it does not enable quotas. Gate on actual output. On ARM replace the debootstrap mirror with the Ubuntu ports mirror. Refresh/security-patch the runtime image independently of the host. Before enabling tenant builds, use a disposable systemd unit with the properties in `ops/deploy.py` and confirm it **cannot** connect to an operator-owned private HTTP canary that is reachable from the host outside the sandbox. Check `journalctl -b` for BPF enforcement warnings; a directive merely appearing in `systemctl show` does not prove enforcement. Stop if the canary is reachable or quotas are not enforced.

## 3. Configure and stage the release

1. Create `/etc/opendevbase/config.json`, owner `root:root` mode `0600`. Shape below; replace **every** example. `parents` is an explicit allowlist of registry suffixes; each value is a nonempty list of independently verified, current authoritative **parent** IPv4 addresses from registry inventory, not recursive resolvers. Restrict v1 to direct children of those suffixes (e.g. `example.co.uk` under `co.uk`). Keep the list current. Choose out-of-bailiwick nameservers. Do not take on a zone with a stale DS, existing mail/MX or other records unless the operator has planned a migration: v1 generates apex A, NS and SOA only before an owner provisions a mailbox. Once a domain is delegated and shows **DNS active**, its owner can open **DNS settings → DNS records** and add A, AAAA, CNAME, TXT, MX, SRV or CAA records; the apex A, NS, SOA and any mail records stay managed by OpenDevBase and are re-verified before each change. A published domain is then served over HTTPS with a certificate that Caddy obtains and renews from Let's Encrypt using the `ODB_ACME_EMAIL` contact; **HTTPS** in the panel reports that certificate and can retry issuance. `ops/tlsops.py` reads it from Caddy's data directory (`/var/lib/caddy/.local/share/caddy`, overridable with the optional `caddy_storage` config key) and never contacts the certificate authority itself.

```json
{"suffix":"edge.operator.example","origin":"192.0.2.20","ns_ipv4":["192.0.2.53","198.51.100.53"],"parents":{"com":["192.0.2.1","198.51.100.1"]},"dns":[["http://10.50.0.1:8081","REPLACE_PRIMARY_KEY"],["http://10.50.0.2:8081","REPLACE_SECONDARY_KEY"]],"update_repo":"https://github.com/OWNER/REPO","update_ref":"main"}
```

2. Set environment and install the exact files. This recipe assumes a release checkout that already has the Angular browser build and a root-owned copy of the two server manifests. It is for a **fresh origin only**. Back up any existing configuration separately and stop rather than clobber it. Do not install from a tenant-controlled checkout as root.

```bash
set -euo pipefail
: "${PANEL_HOST:?real fully-qualified hostname}" "${ACME_EMAIL:?operator ACME contact address}"
printf 'ODB_ORIGIN=https://%s\nODB_PANEL_HOST=%s\nODB_ACME_EMAIL=%s\n' "$PANEL_HOST" "$PANEL_HOST" "$ACME_EMAIL" > /etc/opendevbase/panel.env
chmod 0644 /etc/opendevbase/panel.env
install -m 0644 ops/{access,accounts,core,dnsops,dnsrecords,deploy,tlsops}.py /opt/opendevbase/ops/
install -m 0755 ops/autoupdate.py /opt/opendevbase/ops/autoupdate.py
install -m 0755 ops/broker.py /opt/opendevbase/ops/broker.py
install -m 0755 ops/odb-{ssh,login} /usr/local/sbin/
install -m 0440 ops/opendevbase.sudoers /etc/sudoers.d/opendevbase
visudo -cf /etc/sudoers.d/opendevbase
install -m 0644 ops/60-opendevbase.conf /etc/ssh/sshd_config.d/
sshd -t && systemctl reload ssh
install -m 0644 server/{package.json,pnpm-lock.yaml,panel.js,panel-main.js} /opt/opendevbase/server/
npm install -g pnpm@11.18.0
pnpm --dir /opt/opendevbase/server install --prod --frozen-lockfile --ignore-scripts
install -m 0644 ops/{odb-app@.service,odb-web@.socket,odb-web@.service,odb-panel.service,odb-revoke.service,odb-revoke.timer,odb-autoupdate.service,odb-autoupdate.timer} /etc/systemd/system/
install -D -m 0644 ops/odb-tenant-limits.conf /etc/systemd/system/odbtenant-.slice.d/limits.conf
install -m 0644 ops/caddy-override.conf /etc/systemd/system/caddy.service.d/odb.conf
install -m 0644 ops/Caddyfile /etc/caddy/Caddyfile
test -s dist/OpenDevBase/browser/index.html && cp -R dist/OpenDevBase/browser/. /var/www/opendevbase/
# The updater's own reviewed checkout; the timer fast-forwards this and reinstalls.
: "${ODB_UPDATE_REPO:?public github.com HTTPS repository}" "${ODB_UPDATE_REF:=main}"
install -d -m 0700 /var/lib/opendevbase/release
git clone --branch "$ODB_UPDATE_REF" --single-branch "$ODB_UPDATE_REPO" /var/lib/opendevbase/release
```

3. Activate and probe. Do **not** run `npm run dev` on the origin. Caddy needs its admin socket directory before validation; systemd creates it on service start. Ensure only Caddy can reach it. Do not expose the panel API, Git build network or PowerDNS API to tenants.

```bash
systemctl daemon-reload && systemctl enable --now odb-panel odb-revoke.timer odb-autoupdate.timer && systemctl restart caddy
systemctl is-active odb-panel caddy
curl -fsS "https://$PANEL_HOST/api/health"
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "https://$PANEL_HOST/api/panel" -H 'Content-Type: application/json' -d '{"op":"status"}'
```

Expected: `active` twice; JSON `status:"ok"` with a timestamp; last command `403` (no same-origin header). A health response is **not** evidence that a tenant site deployed.

4. **Automatic control-plane updates.** `odb-autoupdate.timer` runs `ops/autoupdate.py` about every 10 minutes (`OnUnitInactiveSec=10min`). It fetches `update_repo`/`update_ref` into `/var/lib/opendevbase/release` and applies the new commit **only if it is a clean fast-forward**; a dirty, diverged or non-Git checkout is refused with `automated update requires operator review` and nothing is changed. After a fast-forward it reinstalls the control plane (ops modules, panel server, and — when `update_build` is true, the default — a fresh `pnpm install --frozen-lockfile && pnpm run build` browser build), then runs `systemctl daemon-reload`, `restart odb-panel` and `reload caddy`. It never names an `odb-app@*`/`odb-web@*` unit, never rewrites `/etc/caddy/odb-sites/*.caddy`, and never touches `/srv/opendevbase`, so **hosted domains keep serving across an update**. It also deliberately never installs `sudoers`, `sshd` config or the `/usr/local/sbin` helpers: a bad one of those can lock an operator out, so review and install those by hand. Omit `update_repo`, or set `"update_build": false` on an origin that is not a build host (ship a checkout whose `dist/` is present), to change that behaviour. Inspect `journalctl -u odb-autoupdate` and `systemctl list-timers odb-autoupdate.timer`.


## Operator acceptance on your test domain

Optional mail hosting: follow [OpenDevBase webmail operations](webmail.md) on a fresh lab host. Web-only zones still contain only A, NS and SOA; opting into mail adds MX, SPF, DKIM and DMARC.

1. Run `sudo odb-login` on the host and enter the one-use ticket at the HTTPS panel within 60 seconds. Do not enable root password authentication or send the ticket in a URL. Root must appear as `admin` without creating a separate web administrator password.
2. Create `odb-alice` with the type and base64 blob of Alice’s Ed25519 **public** SSH key. Use `ssh odb-alice@HOST odb-login` from Alice’s workstation. Sign in in another browser. Confirm that Alice cannot see or change user roles. As root change Alice’s role to `admin`. Her previous cookie and tickets must no longer work; after a new login she should see Accounts. Admin is **host root-equivalent**, not a site editor.
3. With Alice's admin SSH key, `ssh -t odb-alice@HOST odb-shell` and `id -u` must show `0`; `sftp -s odb-files odb-alice@HOST` can browse the host. Demote Alice with root’s session. Her managed host sessions must close. A fresh shell must show a nonzero UID and `/sites`, and SFTP must not expose other users’ folders. Revocation cannot undo actions already taken as host root. Never promote an untrusted person as a trial.
4. Add a clean test domain and copy the exact nameservers from the panel to the registrar. With no delegation the panel should not activate it. Check `dig @PARENT_IP DOMAIN NS +norecurse`, then select **Check delegation**. Confirm that both authorities return the same NS and origin A and the AA flag over both `+tcp` and `+notcp`. Do not delegate an existing mail or DNSSEC production zone without a separate migration.
5. Use a **public GitHub HTTPS repo** whose root contains a `package.json` with `scripts.start`; bind an HTTP listener on `127.0.0.1:3000` (`PORT` is supplied), serve a successful response at `/`, and include a lockfile when dependencies must be installed. `fixtures/hello/` is a minimal working example. Put those files at the root of your own disposable repo. Deploy; then verify with `curl -fsS https://YOUR_DOMAIN/` from outside the origin. The fixture returns `OpenDevBase site online`. No hosts override or insecure TLS flag. A failed redeploy must leave the previous release serving. Reboot the lab origin and repeat the public fetch. Then open **HTTPS** on that same domain: it must report **Secured** with the issuer and an expiry roughly 60–90 days out. If it reports **No certificate yet**, confirm the apex A record still resolves to the origin and TCP 80/443 are reachable, select **Request certificate**, and refresh.

## Failures and recovery

- A pending host-session revocation blocks re-promotion until the managed systemd slice has stopped. The `odb-revoke.timer` retries on boot and every minute. Inspect `journalctl -u odb-revoke.service` and the account's slice before changing its role again. This cannot reverse changes previously made by a trusted host administrator.
- Pending provisioning reserves the name even if Linux account creation, quota setup or key installation failed. `os_identities.uid IS NULL` means no OS authentication is permitted. Freeze account changes and reconcile the OS UID, quota, key path, database and backups as a set; never bind an orphaned existing identity to a new key just to clear an error. Restore from a known-good snapshot or use a new unused name.

- `invalid ticket` / `sign in again`: generate a **new** ticket over the authenticated OS session. Rotation of a role invalidates every token belonging to that account, including unused tickets. Use `journalctl -t broker.py` or the system journal for role events. Do not log keys, tokens, cookies or full broker input.
- A failed creation after Linux `useradd` can leave a locked, unregistered account. Investigate quotas, UID and key ownership from the Ubuntu console. Do not auto-adopt or delete unknown existing accounts. Existing OS users cannot be promoted just by typing their username.
- Partial DNS publication: repair connectivity and retry activation; matching data should be reused and conflicts need operator review. Use `dig +tcp` **and** UDP at each authority. A registrar update can take time. A stale DS must be addressed via the registrar or validating resolvers will reject the zone.
- For failed deploys check `journalctl -u odb-panel -u caddy` and the `odb-app@<release>` journal, quotas, permitted egress, Node version, `package-lock.json`, and `npm start`. Keep the known-good checkout and vhost while investigating. Manage storage pressure rather than granting root to a build. App processes have no external runtime network; build egress is deliberately constrained. No private-repo keys or arbitrary runtime secrets in v1.
- **No certificate yet** in **HTTPS** means Caddy could not complete the ACME challenge. Confirm the domain's apex A record resolves to the origin, that TCP 80 and 443 are open, and that `ODB_ACME_EMAIL` is set, then read the CA's error in `journalctl -u caddy` and select **Request certificate**. Caddy also retries on its own schedule, so a first failure is not permanent — but a wrong A record or a closed port will never succeed.
- Back up the state DB via SQLite backup, tenant checkouts, root-owned release symlinks/units, SSH key store, both DNS databases and Caddy data together. Store encrypted backups away from the origin. After a crash confirm that the DB's active release, proxy socket and Caddy vhost agree **before** pruning anything. Restore and test a copy. Do not remove live domains or accounts by wildcard.
- Limitations: one hosting origin; no public CDN, DNSSEC signer, transparent migration of existing records, or automatic domain transfer/deletion. Only the assigned zone's apex is created. A hostile-code shared-hosting service needs stronger isolation (e.g. per-tenant VMs), operational monitoring, and an independent security review before open registration.
