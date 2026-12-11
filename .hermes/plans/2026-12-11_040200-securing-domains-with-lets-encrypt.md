# Securing domains with Let's Encrypt (the HTTPS tool under each domain)

## Goal

An authenticated owner can open **HTTPS** for a domain they own and see whether that
domain is protected by a publicly-trusted Let's Encrypt certificate and when it expires,
and can re-trigger issuance after a transient ACME failure — without ever handling a key
or talking to the certificate authority directly.

## Current context / assumptions

- Repo `C:\opendevbase`, branch `main`, HEAD `eea5300`. Only the DNS feature files plus
  `README.md`/`docs/ubuntu.md` are tracked (`git ls-files` = 24 entries); the rest of
  `ops/`, `server/`, `src/`, `fixtures/` and `docs/webmail.md` are pre-existing **untracked**
  work. Never `git add .`, never clean the tree, never read or commit secrets.
- Stack: Angular 21 (standalone components, signals) → Fastify (`server/panel.js`) → one
  fixed sudo broker (`ops/broker.py`) that reads a JSON request on stdin and writes a JSON
  result on stdout. `broker.rpc` validates `set(args) == set(PARAMS[op])`, maps exceptions
  to a fixed `PUBLIC_ERRORS` allowlist, and derives the actor from the session token
  (`principal`) — never from request data. `ops/core.py:owned(db, actor, sid)` checks site
  **and** owner, so an admin is not an ownership bypass.
- **Caddy is the TLS terminator and the ACME client.** `ops/Caddyfile` serves the panel host
  and `import`s `/etc/caddy/odb-sites/*.caddy`; `ops/deploy.py:_vhost` writes
  `name { reverse_proxy unix//run/odb-sites/<release>.sock }`, and `deploy()` reloads Caddy
  after a promotion. Caddy's automatic HTTPS then obtains and renews a certificate for
  `name` from a public ACME CA (Let's Encrypt by default) as soon as the domain's A record
  points at the origin and ports 80/443 are reachable.
- Facts verified against the Caddy documentation: automatic HTTPS activates for every
  hostname in the config once the data directory is writable and 80/443 are reachable; the
  global `email <address>` option sets the ACME account email for all sites; managed
  certificates are stored under the data directory at
  `certificates/<issuer-id>-directory/<name>/<name>.crt` (and `.key`, `.json`); the systemd
  default data directory is `/var/lib/caddy/.local/share/caddy`.
- Today the panel says **nothing** about TLS. `src/app/domain-tools.ts` lists only DNS
  settings, Files, Git deployment and Node.js; there is no certificate operation in the
  broker, the transport, or the preview.
- `server/panel.js` has an exact `fields` allowlist and hand-written response validators;
  unexpected or extra response fields are stripped or rejected. `src/preview/backend.ts` is
  the in-memory fake used by `npm run preview`, and every op must be simulated there too.
- Tests: `PYTHONPATH=ops $HOME/odbvenv/bin/python -m unittest ...` (Ubuntu/WSL, needs
  `cryptography`), `node --test server/panel.test.js` and `npm test -- --watch=false`
  (Windows).

## Architecture

**Do not write an ACME client.** Caddy already is one; re-implementing JWS/account keys/
challenges would be a large, error-prone security surface for no gain. The feature has three
parts and delegates issuance to Caddy:

1. **A contact for the ACME account.** Add the `email` global option to `ops/Caddyfile`,
   fed from `ODB_ACME_EMAIL` (set in `/etc/opendevbase/panel.env`), so Let's Encrypt has an
   operator-owned address for expiry notices instead of Caddy guessing or skipping the CA.
2. **Read the certificate Caddy actually stored.** `ops/tlsops.py` locates the managed
   leaf certificate for the domain under Caddy's data directory and reports its issuer,
   expiry and whether it still covers the name — proving the domain is secured rather than
   guessing from a reload.
3. **An explicit request/retry.** `secure()` re-proves delegation and reloads Caddy, so a
   certificate that failed (a race with the A record, a rate limit, a first boot before
   80/443 was open) is attempted again. Issuance is asynchronous; the owner refreshes.

## Data model and invariants

1. **Nothing new is persisted.** The certificate Caddy stores is the state of record — no
   database table and no cached status, because a cached "secured" would keep lying after an
   expiry, a rollback or a manual Caddy change.
2. `status(site, cfg)` is a **pure local read** (no network): glob
   `certificates/*/<name>/<name>.crt`, parse each candidate, keep the one with the latest
   `not_after`, and require the domain to be present in its SANs. States are `secured`
   (valid and covers the name), `expired` (covers the name but past `not_after`), `pending`
   (no usable certificate). An unparseable or wrong-name file is ignored, never adopted.
3. `secure(db, actor, sid, cfg)` requires an **owned, live** site **with a published release**
   (the vhost is what tells Caddy the hostname), re-proves delegation with
   `dnsops.referral`, then runs `systemctl reload caddy` and returns a fresh status. A domain
   that no longer delegates here must never be handed to a CA.
4. The wire shape is exactly `{state, issuer, expires, days}`: `issuer` is the CA organisation
   from the leaf certificate, `expires` a Unix epoch, `days` whole days until expiry (negative
   once expired). The transport strips anything else.
5. Issuance is asynchronous, so `tls-secure` normally returns `pending` on the first call and
   the owner refreshes. **Never report `secured` from a reload alone** — only from a parsed,
   in-date certificate that covers the name.

## File map

- `ops/tlsops.py` — **new**: storage lookup, PEM parse, `status`, `published`, `secure`.
- `ops/broker.py` — `tls-status`/`tls-secure` RPCs, `PARAMS`, `PUBLIC_ERRORS`.
- `ops/Caddyfile` — `email {$ODB_ACME_EMAIL}` global option.
- `ops/test-package.sh` — assert the ACME email wiring.
- `server/panel.js` — transport allowlist + certificate-status validator.
- `src/app/https-cert.ts` / `src/app/https-cert.html` — **new** certificate panel.
- `src/app/domain-tools.ts` — the `tls` tool tile ("HTTPS").
- `src/app/domain-tool-page.ts` / `.html` — mount it under `@case ('tls')`.
- `src/preview/backend.ts` — simulate both ops in memory.
- `README.md`, `docs/ubuntu.md` — document the feature, install `tlsops`, require `ODB_ACME_EMAIL`.
- Tests: `ops/test_tls.py`, `ops/test_tls_rpc.py`, `server/panel.test.js`,
  `src/app/https-cert.spec.ts`, `src/app/panel.spec.ts`, `src/preview/backend.spec.ts`.

## Execution rules

For each task: run the **RED** command, see the stated failure, apply only that task's
**GREEN** code, run the verify command. Run Python tasks on the Ubuntu lab
(`PYTHONPATH=ops $HOME/odbvenv/bin/python -m unittest ...`), and the JS/Angular tasks on this
host (`node --test server/panel.test.js`, `npm test -- --watch=false`). Do not run the Python
suite on Windows without `cryptography`; if it cannot be installed, state that instead of
claiming a pass.

## Tasks

1. **`ops/tlsops.py`** — storage lookup, PEM parse, `status`, `published`. RED: `ops/test_tls.py`
   builds self-signed certificates with `cryptography` in a temp storage tree and asserts
   `secured`/`expired`/`pending`, that a certificate whose SAN is another name is not adopted,
   and that the newest of two issuer directories wins. GREEN: the module.
2. **`secure`** — live + release + delegation gates and the Caddy reload. RED: extend
   `ops/test_tls.py` with the gate cases (non-live → `activate DNS first`, live with no
   release → `publish a release before requesting a certificate`, happy path calls `referral`
   and the reload exactly once). GREEN: `secure` and `reload_caddy`.
3. **Broker RPCs** — RED: `ops/test_tls_rpc.py` drives `broker.rpc` for `tls-status`/`tls-secure`
   (root is not an ownership bypass; a non-live site fails `activate DNS first`; unknown field
   sets are rejected). GREEN: `PARAMS`, the dispatch block, and the new `PUBLIC_ERRORS` entries.
4. **Transport** — RED: append a `node --test server/panel.test.js` case asserting the two ops
   are allowlisted, their responses are stripped to the four fields, extra args are rejected,
   and an unauthenticated call is `401`. GREEN: `fields` + the validator in `server/panel.js`.
5. **Angular component** — RED: `src/app/https-cert.spec.ts` (secured renders the issuer and no
   request button; pending offers **Request certificate** and issues `tls-secure`; a `401`
   emits `expired`). GREEN: `src/app/https-cert.ts` + `.html`.
6. **Mount the tool** — RED: append the `panel.spec.ts` case (a live domain with a release
   reaches `/domain/<name>/tls`, mounts `odb-https-cert` and issues `tls-status`). GREEN:
   `domain-tools.ts`, `domain-tool-page.ts`/`.html`.
7. **Preview** — RED: append the `backend.spec.ts` case (a foreign id is `403`; a non-live site
   is refused; a live site with a release is `secured`; a live site with no release is `pending`
   and its `tls-secure` is refused). GREEN: the two ops in `src/preview/backend.ts`.
8. **Caddy + docs** — `ops/Caddyfile` gains `email {$ODB_ACME_EMAIL}` and `ops/test-package.sh`
   asserts it; `docs/ubuntu.md` installs `tlsops`, requires `ODB_ACME_EMAIL` in `panel.env` and
   documents the HTTP-01/TLS-ALPN-01 requirements; `README.md` describes the **HTTPS** tool.

## Risks, tradeoffs and open questions

- **Storage layout is an interface.** `ops/tlsops.py` reads a path Caddy owns
  (`certificates/*/<name>/<name>.crt`). It is configurable via the optional `caddy_storage`
  config key and defaults to the systemd path; a different storage module would report
  `pending` rather than a false `secured`, which fails safe.
- **`certificates/*` may hold both Let's Encrypt and ZeroSSL.** Caddy can fall back to
  ZeroSSL on renewal, so the tool reports the issuer it actually found instead of asserting
  "Let's Encrypt"; the newest covering certificate wins.
- **`tls-secure` is a retry, not a forced renewal.** Caddy renews on its own schedule and
  there is no supported "renew now" for a healthy certificate, so the button appears only when
  there is no usable certificate. Deleting a healthy certificate to force re-issuance would
  spend a CA rate-limit budget for nothing.
- **`ODB_ACME_EMAIL` becomes required** in the fresh-install recipe: an empty `email`
  argument makes Caddy refuse to load the Caddyfile. The recipe fails fast with `:?` and the
  package check asserts the line, so the failure is at install time, not at first reload.
- **Open question:** should a domain whose A record is wrong (so ACME cannot validate) surface
  the ACME error text? v1 shows `pending` plus guidance and leaves the reason in
  `journalctl -u caddy`; parsing Caddy's log is deliberately out of scope.

## Deviations found while implementing this plan

1. **`status` ignores a bad certificate instead of raising** (`ops/tlsops.py`). A file that
   does not parse, or that does not list the domain in its SANs, is skipped so the result
   falls through to `pending`. Raising would have turned a single corrupt file into a `503`
   and, worse, a wrong-name certificate must never be reported as this domain's.
2. **The tool needs its own glyph colour** (`src/app/domain-manager.css`). The plan's file map
   missed it: the tiles share a stroke-SVG contract (`fill:none; stroke:currentColor`) and each
   tool id carries a colour class, so `.tls` was added beside `.dns`/`.files`/`.git`/`.node`.
3. **Label vs. heading.** The tile label is `HTTPS`, so the tool-page `h1` is `HTTPS`, the
   `@case` mounts an `h2` `HTTPS certificate`, and the component's own heading is
   `Certificate status` — otherwise the title appears twice on one screen.
4. **`server/panel.test.js` expects two broker calls, not three.** The unauthenticated request
   is refused with `401` *before* the broker is invoked, so it never reaches `calls`.
5. **Preview expiry is relative to the request** (`Math.floor(Date.now()/1000) + 88*86400`)
   rather than a fixed epoch, so the simulated `days: 88` agrees with the date the UI renders.
6. **`README.md` also lists the new tool id** in the `/domain/<domain>/<tool>` sentence
   (`dns`, `tls`, `files`, `git`, `node`) — one edit beyond the paragraph the plan named.

## Verified after implementation

All on this machine (`cryptography` 51.0.1 in the WSL venv):

- `PYTHONPATH=ops $HOME/odbvenv/bin/python -m unittest discover -s ops -p 'test_*.py'` →
  **83 tests `OK`** (was 67; adds `ops.test_tls` ×12 and `ops.test_tls_rpc` ×4).
- `node --test server/panel.test.js` → **13 pass** (was 11).
- `npm test -- --watch=false` → **39 tests, 6 files pass** (was 32/5; adds the component spec,
  two panel cases and the preview case).
- `npm run build` and `npm run ng -- build --configuration preview` both succeed.
- `bash ops/test-package.sh` → `production wiring OK` (now asserts the ACME email line);
  `bash ops/test-units.sh app` / `proxy` → `OK`.
- **Playwright smoke** against `npm run preview -- --port 4301` (9 checks, 0 failed): a
  published domain reports `Secured` with its issuer and offers no request button; an
  undelegated domain says the delegation must be verified; a delegated domain with no release
  asks for a release; a deployed domain becomes `Secured` with an expiry; refresh keeps it.
- **Not run here:** a real Let's Encrypt issuance, which needs a public Ubuntu origin with TCP
  80/443 open and a delegated domain. `ops/test_tls.py` covers the read/parse/gate logic with
  self-signed certificates in a temp storage tree instead; `docs/ubuntu.md` step 5 is the real
  acceptance gate.

