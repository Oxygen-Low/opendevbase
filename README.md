# OpenDevBase

OpenDevBase is a self-hosted Ubuntu hosting panel. An operator creates Linux-backed accounts, users delegate domains to two authoritative nameservers, and a public Git repository can be deployed as a Node website behind HTTPS. Each release lives under `/srv/opendevbase/users/<account>/<domain>/<release>/`.

The origin can keep its own control plane current: a 10-minute systemd timer fast-forwards a configured public Git repository and reinstalls the panel, restarting only the panel and reloading Caddy, so every hosted domain keeps serving ([automatic updates](docs/ubuntu.md#3-configure-and-stage-the-release)).

**Root can promote normal users.** On an installed origin, run `sudo odb-login` at the Ubuntu console and paste the one-use ticket into the HTTPS panel. Open **Accounts**, select the existing user, change their role to **admin**, and confirm. The user must sign in again. An admin has host-wide SSH/SFTP access; this is a grant of Ubuntu root-equivalent authority, not just permission to edit a site. Root itself cannot be demoted. Normal users cannot grant roles.

For a deployable installation, DNS prerequisites, SSH setup, recovery and live acceptance tests, follow **[Install on Ubuntu](docs/ubuntu.md)**. Do not deploy the development server on a public interface or use real tenant sites to try the installer.

## Install

```bash
pnpm install
pnpm --ignore-workspace --dir server install --frozen-lockfile
```

## Run

The dashboard opens on **Overview**. Use the sidebar for **Domains** and **Webmail**; administrators also see **Accounts** and **Host access**. On narrow screens, choose **Menu**. Each page has a bookmarkable URL (for example, `/#/domains`) and supports browser back/forward. The sign-in screen and dashboard use the same dark theme from first paint.

To explore the real dashboard without setting up Ubuntu, DNS, SSH keys or a backend, run `pnpm run preview` from the repo root. Open **http://127.0.0.1:4300/**. It starts in a populated admin workspace; **Tenant view** shows the ordinary-user experience. Add a `.test` domain, simulate a deployment, or try promoting a sample user. Everything happens in browser memory and resets on reload. This separate preview build has no API proxy and cannot change real infrastructure. Stop the preview server with Ctrl+C.

On the **Domains** page, each domain name expands or collapses its own tools. Multiple rows can stay open, including when you return from a tool page. **DNS settings** shows that domain’s nameservers and delegation check and, once the domain is live, a DNS record table where you can **Add DNS record** (A, AAAA, CNAME, TXT, MX, SRV or CAA) and delete your own records — the hosting A, NS, SOA and mail records are managed automatically. **HTTPS** reports the Let’s Encrypt certificate for a published domain — its issuer and expiry — and can request or retry one after a transient failure; Caddy obtains and renews it automatically once the domain resolves here. **Git deployment** publishes to that domain after DNS activation. **Files** shows the checkout location and access instructions, and **Node.js** shows the runtime settings and published release. Adding a domain opens its DNS settings automatically.

Tool tiles link to dedicated pages at `/domain/<domain>/<tool>`, where `<tool>` is `dns`, `tls`, `files`, `git`, or `node`. For example, open `http://127.0.0.1:4300/domain/northstar-studio.test/tls` in the preview. Links can be bookmarked or opened in a new tab; the **Domains** breadcrumb returns to the expanded row. The production `ops/Caddyfile` serves the Angular entry point for direct tool-page requests without rewriting the API routes.

For the development frontend, backend and full panel API:

```bash
pnpm run dev
```

`pnpm start` runs the same stack without backend watch mode. Angular at `http://localhost:4200` proxies `/api` to Fastify at `127.0.0.1:3000`. For SSH testing, forward port 4200 and open `http://localhost:4200` locally.

`pnpm run ProdDev` starts both services plus a public Cloudflare Quick Tunnel. Use the printed HTTPS URL. Only use this on an isolated test origin: it exposes the development server and real panel API. Stop with Ctrl+C.

All three commands use the real [installed Ubuntu broker](docs/ubuntu.md) for login and hosting. The backend process needs permission to run the installed broker's `api` command as provided for `odb-panel`. Do not run the development stack as root. A healthy API alone does not mean the broker is installed. Production still uses `pnpm run panel` behind Caddy with an exact HTTPS `ODB_ORIGIN`.

Run either side separately with `pnpm run dev:frontend` or `pnpm run dev:backend`.

Webmail is optional. Open **Webmail** in the workspace sidebar to create mailboxes on your own verified domains; **Open Roundcube webmail** signs in with a mailbox credential. See [mail host installation and recovery](docs/webmail.md). The normal web-only install stays small.

## Verify

```bash
pnpm run build
pnpm test -- --watch=false
pnpm run test:panel
node fixtures/hello/smoke.mjs
```

On Ubuntu with `python3-dnspython` installed, also run `PYTHONPATH=ops python3 -m unittest discover -s ops -p 'test_*.py' -v`. For a real, isolated DNS check using the distro's PowerDNS SQLite backend, run `unshare -Urnm --propagation private -- python3 ops/integration/dns_lab.py` as an unprivileged user. No registrar or public DNS changes are made by these tests.
