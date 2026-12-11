# OpenDevBase webmail operations

Optional mail hosting for OpenDevBase. Do this only on a **dedicated, newly provisioned Ubuntu 24.04 origin** with a working OpenDevBase installation and DNS delegation verification. If an MTA, Dovecot or Roundcube instance already exists on the host, stop and plan a migration instead.

Mailbox provisioning is available to an owner only for a domain that has passed OpenDevBase delegation checks and is marked **DNS active**. The panel admin can provision mailboxes only for sites they own themselves.

## Inventory

| Item | Value |
| --- | --- |
| Provider suffix | `SUFFIX` (for example `edge.operator.example`) |
| Mail hostname | `MX` = `mx.$SUFFIX` |
| Webmail hostname | `WEBMAIL` = `webmail.$SUFFIX` |
| Origin IPv4 | `cfg.origin` in `/etc/opendevbase/config.json` |
| Mail TLS | renewable certificate for `MX`, deployed to `/etc/odb-mail/tls/` |
| Mail storage | `/var/vmail` on its own monitored filesystem |

Publish `mx.$SUFFIX A <origin IPv4>` and `webmail.$SUFFIX A <origin IPv4>` in the provider's own DNS. Set the reverse DNS of that IPv4 to `mx.$SUFFIX`. Do not put these names under a customer domain.

Firewall: allow TCP 25 inbound/outbound for mail delivery. Allow TCP 443 for the panel and webmail. Ports 993 and 587 may be limited to the webmail host; if you open them to users, use rate limiting and fail2ban. Never expose LMTP, PHP-FPM, Rspamd or its controller.

If the provider blocks port 25, requires an outbound smarthost, or you cannot control PTR, **stop**: the SPF record in this design assumes direct delivery from the origin address only.

## 1. Packages, accounts and directories

```bash
set -euo pipefail
: "${SUFFIX:?provider suffix}" "${REPO:?reviewed checkout}" "${MX_CERT:?renewable fullchain path}" "${MX_KEY:?renewable private key path}"
[[ "$SUFFIX" =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]] && cd "$REPO"
export MX="mx.$SUFFIX" WEBMAIL="webmail.$SUFFIX"

apt-get update
apt-get install --no-install-recommends postfix postfix-sqlite dovecot-core dovecot-imapd dovecot-lmtpd \
  dovecot-sqlite rspamd redis-server php8.3-fpm php8.3-sqlite3 roundcube-core roundcube-sqlite3 \
  python3-argon2 python3-cryptography swaks openssl dnsutils sqlite3 ca-certificates
postconf -h mail_version; dovecot --version; php -v; dpkg-query -W roundcube-core rspamd
postconf -m | grep -Fx sqlite; doveadm pw -l | grep -w ARGON2ID

# Fresh host: vmail name and numeric ID 5000 must both be unused.
for k in vmail 5000; do ! getent passwd "$k" || exit 1; ! getent group "$k" || exit 1; done
groupadd -g 5000 vmail
useradd -u 5000 -g vmail -d /var/vmail -M -s /usr/sbin/nologin vmail
install -d -o vmail -g vmail -m 0700 /var/vmail

install -d -m 0755 /var/lib/odb-mail /etc/odb-mail /etc/odb-mail/tls
install -d -o root -g postfix -m 0750 /var/lib/odb-mail/routes
install -d -o root -g dovecot -m 0750 /var/lib/odb-mail/auth
install -d -o root -g _rspamd -m 0750 /var/lib/odb-mail/keys
for pair in routes:postfix auth:dovecot; do
  dir=${pair%:*}; grp=${pair#*:}; f=/var/lib/odb-mail/$dir/db.sqlite
  test ! -e "$f"; install -o root -g "$grp" -m 0640 /dev/null "$f"
done

install -m 0644 ops/{mailstore,mailops,maildns,mailkeys,core,dnsops}.py /opt/opendevbase/ops/
install -m 0755 ops/broker.py /opt/opendevbase/ops/broker.py
(cd /opt/opendevbase/ops && /usr/bin/python3 -c 'from mailstore import catalog; from contextlib import ExitStack; s=ExitStack(); s.enter_context(catalog(init=True)); s.close()')

ln -s "$MX_CERT" /etc/odb-mail/tls/fullchain.pem
ln -s "$MX_KEY" /etc/odb-mail/tls/privkey.pem
openssl x509 -in "$MX_CERT" -noout -checkhost "$MX"
openssl x509 -in "$MX_CERT" -noout -checkend 604800
openssl genpkey -genparam -algorithm DH -pkeyopt group:ffdhe2048 -out /etc/odb-mail/tls/dh.pem
```

Expected: compatible package versions, `sqlite` in Postfix maps and `ARGON2ID` in Dovecot schemes, the hostname check and a validity window of at least 7 days. The mail databases are created with rollback journals; the broker requires that.

Renew the mail certificate independently (for example with DNS-01) and deploy it to the paths above. After renewal run `systemctl reload postfix dovecot` and repeat both `openssl` checks.

## 2. Postfix

```bash
install -m 0644 ops/mail/odb-{addresses,domains}.cf /etc/postfix/
export OPS_CONTACT=postmaster@your-monitoring-domain.example   # external, monitored, not this MX
bash ops/mail/postfix.sh
```

Expected: `postfix check` succeeds. Verify the effective policy:

```bash
postconf -h virtual_mailbox_domains virtual_mailbox_maps virtual_transport mynetworks
postconf -P submission/inet/smtpd_tls_security_level submission/inet/smtpd_client_message_rate_limit
postmap -q "someone@$SUFFIX" sqlite:/etc/postfix/odb-addresses.cf
```

`mynetworks` must remain loopback only: there is no relay bypass for hosted apps or localhost. A real mailbox address returns the address; anything else returns nothing. `postmaster@$MX` and `abuse@$MX` forward to `OPS_CONTACT`.

## 3. Dovecot

```bash
sed "s/@MX@/$MX/g" ops/mail/dovecot.conf.in > /etc/dovecot/dovecot.conf
install -o root -g dovecot -m 0640 ops/mail/odb-sql.conf.ext /etc/dovecot/odb-sql.conf.ext
doveconf -n >/dev/null
systemctl restart dovecot
doveconf -h protocols auth_mechanisms ssl_min_protocol
test -S /var/spool/postfix/private/odb-lmtp && test -S /var/spool/postfix/private/odb-auth
```

Expected: `imap lmtp`, `plain login`, `TLSv1.2`, and both Postfix sockets. Maildirs live at `/var/vmail/<domain>/<local>`, quota is 512 MiB per mailbox, and only full email addresses authenticate. There is no master user and no shared catch-all.

## 4. Rspamd

```bash
install -m 0644 ops/mail/dkim_signing.conf ops/mail/worker-proxy.inc /etc/rspamd/local.d/
install -m 0644 ops/mail/rspamd.local.lua /etc/rspamd/rspamd.local.lua
rspamadm configtest
systemctl restart rspamd postfix
systemctl is-active postfix dovecot rspamd
```

DKIM keys are created per domain by the broker at `/var/lib/odb-mail/keys/<domain>.odb1.key`, mode 0640, group `_rspamd`. Rspamd signs only authenticated submission mail and verifies the From address against the authenticated mailbox. If your distribution does not load `rspamd.local.lua` or does not deliver the milter auth macro, fix that before enabling submission; do not disable the sender check.

## 5. Roundcube

```bash
set -euo pipefail
: "${MX:?}"
test -s /etc/roundcube/config.inc.php
if ! test -e /etc/roundcube/odb-session.key; then (umask 077; openssl rand -hex 12 > /etc/roundcube/odb-session.key); fi
chown root:www-data /etc/roundcube/odb-session.key
chmod 0640 /etc/roundcube/odb-session.key
sed "s/@MX@/$MX/g" ops/mail/roundcube.inc.php.in > /etc/roundcube/odb.inc.php
chown root:www-data /etc/roundcube/odb.inc.php
chmod 0640 /etc/roundcube/odb.inc.php
python3 - <<'PY'
from pathlib import Path
p=Path('/etc/roundcube/config.inc.php'); text=p.read_text().rstrip(); line="require '/etc/roundcube/odb.inc.php';"
if line not in text:
    if '<?php' not in text: raise SystemExit('unexpected distro config')
    p.write_text(text.removesuffix('?>')+'\n'+line+'\n')
PY
php -l /etc/roundcube/config.inc.php
php -l /etc/roundcube/odb.inc.php
install -m 0644 ops/mail/roundcube-pool.conf /etc/php/8.3/fpm/pool.d/odb-roundcube.conf
php-fpm8.3 -t
systemctl reload php8.3-fpm
```

Roundcube uses its own database (distro dbconfig) and a separate PHP-FPM pool listening on `/run/php/odb-roundcube.sock`. The panel's session cookie is not accepted by webmail, and mailbox credentials are never sent to the panel API.

## 6. Webmail vhost

```bash
set -euo pipefail
: "${WEBMAIL:?webmail FQDN}"
RCROOT=''
for dir in /var/lib/roundcube/public_html /var/lib/roundcube /usr/share/roundcube; do
  if test -f "$dir/index.php" && test -d "$dir/skins/elastic" && test -d "$dir/program/js"; then RCROOT=$dir; break; fi
done
test -n "$RCROOT"
sed -e "s/@WEBMAIL@/$WEBMAIL/g" -e "s|@RCROOT@|$RCROOT|g" ops/mail/webmail.caddy.in > /etc/caddy/odb-sites/__webmail.tmp
chmod 0644 /etc/caddy/odb-sites/__webmail.tmp
mv /etc/caddy/odb-sites/__webmail.tmp /etc/caddy/odb-sites/__webmail.caddy
set -a; . /etc/opendevbase/panel.env; set +a
caddy validate --config /etc/caddy/Caddyfile
systemctl reload caddy
curl -fsS "https://$WEBMAIL/" | grep -Eqi 'roundcube|rcmloginuser'
for path in /installer/ /config/config.inc.php /SQL/sqlite.initial.sql /vendor/autoload.php /program/include/iniset.php; do
  test "$(curl -sS -o /dev/null -w '%{http_code}' "https://$WEBMAIL$path")" = 404
done
```

Caddy serves only the Roundcube front controller plus its static assets. Direct requests for configuration, SQL or vendor files return 404.

## 7. Enable mail in the panel

Add `"mail_enabled": true` to `/etc/opendevbase/config.json` (keep existing keys), install the updated `ops/*.py`, `server/panel.js` and Angular build, then `systemctl restart odb-panel`. Until this flag is `true`, the Webmail page reports that mail is not configured.

Permissions to confirm:

```bash
for svc in caddy php8.3-fpm postfix dovecot rspamd; do systemctl is-active "$svc"; done
sudo -u postfix test -r /var/lib/odb-mail/routes/db.sqlite
sudo -u dovecot test -r /var/lib/odb-mail/auth/db.sqlite
if sudo -u postfix test -r /var/lib/odb-mail/auth/db.sqlite; then exit 1; fi
if sudo -u www-data test -r /var/lib/opendevbase/state.db; then exit 1; fi
if sudo -u odb-panel test -r /var/lib/odb-mail/auth/db.sqlite; then exit 1; fi
openssl s_client -connect "$MX:993" -servername "$MX" -verify_hostname "$MX" -verify_return_error -brief </dev/null
openssl s_client -starttls smtp -connect "$MX:587" -servername "$MX" -verify_hostname "$MX" -verify_return_error -brief </dev/null
```

Expected: every service `active`, every permission assertion passing, both TLS probes verifying the chain and hostname.

## 8. Acceptance

1. Create a mailbox in **Webmail** for a DNS-active domain you own. The panel publishes `MX`, `SPF`, `_dmarc` and `odb1._domainkey` for that domain and verifies them on both authoritative servers. Confirm with:

```bash
for n in "$NS1_IP" "$NS2_IP"; do for proto in +tcp +notcp; do
  for t in A NS SOA MX TXT; do dig @"$n" "$DOMAIN" "$t" "$proto" +norecurse +short; done
  dig @"$n" "odb1._domainkey.$DOMAIN" TXT "$proto" +norecurse +short
  dig @"$n" "_dmarc.$DOMAIN" TXT "$proto" +norecurse +short
done; done
postmap -q "$MAIL_A" sqlite:/etc/postfix/odb-addresses.cf
doveadm user -f home "$MAIL_A"
```

The apex A and NS records must not change; MX is `10 $MX.`, SPF is `v=spf1 ip4:<origin> -all`, and DMARC is `v=DMARC1; p=none`.

2. Sign in to Roundcube at `https://$WEBMAIL/` with the full mailbox address and its own password. Send a message between two owned lab mailboxes and reply to it. Panel access alone must not open an inbox.
3. Unauthenticated external relaying must fail: `swaks --server "$MX" --port 25 --from <external> --to <external> --quit-after RCPT` is rejected at RCPT, and submission on 587 requires STARTTLS and authentication. An authenticated mailbox cannot send as another local address.
4. Send one message from an independent external account to the mailbox and one from the mailbox out. At the receiver inspect `Authentication-Results`: expect `spf=pass`, `dkim=pass (d=$DOMAIN, s=odb1)` and `dmarc=pass`. Mailbox placement is a reputation question, not a guarantee.
5. For a repeatable protocol check, use `ops/integration/mail_delivery.py` with `MX`, `MAIL_A`, `MAIL_B` exported and passwords entered at its prompts. It verifies TLS submission, IMAP delivery in both directions, inbox isolation and DKIM verification.

If mail DNS publication fails, the address stays **pending**: it can receive mail but has no password, and the owner retries the same local part with a password once DNS is healthy. Existing untracked MX/SPF/DMARC records are never overwritten; this design manages only the records it created.

## 9. Backups and recovery

Back up together, encrypted: the panel state database (SQLite backup API), both mail catalog databases, `/var/lib/odb-mail/keys`, `/var/vmail`, the authoritative DNS databases, Roundcube's database and `/etc/roundcube/odb-session.key`.

To suspend mail service: set `"mail_enabled": false` and restart `odb-panel`. Routing, IMAP, SMTP, signing keys and Roundcube keep working for existing mailboxes; the flag does not delete zones, records or stored mail.

To withdraw mail from a domain, snapshot everything above, restore only the previously captured tenant mail RRsets on both authorities with a fresh SOA serial, verify answers, wait out DNS TTLs and SMTP retry windows, then stop accepting mail for that domain. Never delete the whole zone or reset its website A/NS, and never hand an old Maildir to a new domain registrant.

DKIM rotation: introduce a new selector, publish its key, overlap signing, then retire `odb1` after the old signatures and DNS TTLs expire. Never overwrite a live key in place.

## 10. Limitations

IPv4 only, one MX, no aliases, catch-alls, forwarding, multi-MX failover, per-mailbox deletion UI or password reset. A single shared webmail origin with per-mailbox credentials is intentional; host root can read mail and is trusted as the operator. Apply abuse monitoring, queue/disk alerts and mailbox quotas before offering public signup, and keep the mail host patched separately from web-only hosts.
