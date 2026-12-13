# Fix the dependency vulnerabilities in `opendevbase`

## Goal

Make `npm audit` report **0 vulnerabilities** for both manifests in this repo (root Angular app
and `server/` Fastify panel) while keeping `npm run build`, `ng test` and `npm run test:panel`
green.

## Current context / assumptions

- Repo root `D:\opendevbase`, branch `main`, clean tree at `48ccd4b`. 146 tracked files;
  `package.json`, `package-lock.json`, `src/app/app.html` **are** tracked, so they can be
  committed normally.
- Two independent manifests, two independent installs:
  - `D:\opendevbase\package.json` — Angular 21.2.33 app (`@angular/build` + `@angular/cli`
    21.2.33, TypeScript `~5.9.3`, `vitest ^4.1.12`, `jsdom ^26.1.0`).
  - `D:\opendevbase\server\package.json` — `fastify@^5.12.8`, `@fastify/cors@^11.4.3`.
    **`npm audit` in `server/` is already clean (0 vulnerabilities). Do not touch it.**
- Toolchain on this machine: Windows 11, bash (MSYS) shell, `node -v` = **v26.10.0**,
  `npm -v` = 11.13.0. Native Windows programs need `C:/...` paths, not `/c/...` or `/tmp/...`.
- Current root audit baseline (measured, `npm audit` in `D:\opendevbase`):

  ```
  15 vulnerabilities (14 moderate, 1 high)
  ```

  All 15 are inside **devDependency** build/CLI chains — nothing ships to the browser bundle
  or to the Fastify runtime:

  | package | sev | pulled in by | advisories |
  |---|---|---|---|
  | `tar` | **high** | `@angular/cli` → `pacote` → `@npmcli/run-script` → `node-gyp`, and `pacote` directly | 25 node-tar extraction/symlink/OOM advisories, **all fixed only in `tar >=8.0.2`** |
  | `pacote` | moderate | `@angular/cli` | via `npm-packlist`, `sigstore` |
  | `@angular/cli` | moderate | direct devDep | via `pacote` |
  | `@angular/build` | moderate | direct devDep | via `beasties` |
  | `beasties` | moderate | `@angular/build` (pinned `0.4.1`) | via `css-select`, `css-what` |
  | `css-select` | moderate | `beasties` | via `css-what` |
  | `css-what` | moderate | `beasties`/`css-select` | GHSA-4x64-245j-54h4, GHSA-2xp8-p559-r942, GHSA-9j36-46c5-8qff |
  | `glob` | moderate | `pacote` → `cacache`, `@npmcli/package-json` | GHSA-qxr8-q827-836c, GHSA-c6wh-w8c3-cv3g |
  | `minimatch` | moderate | `glob`, `ignore-walk`, `@tufjs/models` | GHSA-g3hv-75wg-m249, GHSA-c859-jr93-m5j4 |
  | `ignore-walk`, `npm-packlist` | moderate | `pacote` | via `minimatch` |
  | `sigstore`, `@sigstore/tuf`, `tuf-js`, `@tufjs/models` | moderate | `pacote` | via `minimatch` |

- **`npm audit fix` cannot fix any of this.** Measured: `npm audit fix --dry-run` reports
  `added: 0, removed: 0, changed: 0`. Every `fixAvailable` entry is a semver-major:
  `@angular/build@22.3.1`, `@angular/cli@22.3.1`.
- Angular 22 requirements (from the registry, checked): `@angular/compiler-cli@22.3.3`
  peer-requires `typescript >=6.0 <6.1`; `@angular/cli@22.3.1` and `@angular/build@22.3.1`
  declare `engines.node: ^22.22.3 || ^24.15.0 || >=26.0.0`. `rxjs ~7.8.0` still satisfies
  `@angular/core@22.3.3` (`rxjs: ^6.5.3 || ^7.4.0`), so `rxjs` does **not** change.
- `@angular/cli@22.3.1` **no longer depends on `pacote` at all** (verified against the
  published dependency list). That deletes the entire `pacote`/`sigstore`/`tuf`/
  `npm-packlist`/`tar`/`glob`/`minimatch` subtree — 468 installed packages drop to 332.
- Pre-existing environment quirk: `npm run test:panel` fails on a fresh clone with
  `Cannot find package 'fastify' imported from ...\server\panel.js` because `server/node_modules`
  is not installed. Run `npm --prefix server install` first (13 tests then pass). This is not
  caused by this work.
- `npm test` / `ng test` start in **watch mode** and never exit. Always invoke
  `npx ng test --watch=false`.

### Evidence gathered before writing this plan (all run in a throwaway copy, repo untouched)

A copy of this repo was upgraded in `C:\Users\Daniel\AppData\Local\Temp\app22b` and the full
pipeline was executed. Measured results, which the verification steps below reproduce:

| check | result |
|---|---|
| `npm install` after version bump | `added 332 packages` |
| `npm audit` | `found 0 vulnerabilities` |
| `npm ci` (clean) | `added 332 packages` |
| `npm run build` | `Application bundle generation complete`, `dist/OpenDevBase` |
| `npx ng build --configuration preview` | `dist/OpenDevBase-preview` |
| `npx ng test --watch=false` | `Test Files 6 passed (6)`, `Tests 39 passed (39)` |
| `npm --prefix server install && npm run test:panel` | `tests 13`, `pass 13`, `fail 0` |

Two concrete obstacles were found and solved there, which is why the tasks below are shaped
this way:

1. **`tar@8` must not be forced onto `@angular/cli@21`.** A `{"overrides": {"tar": "8.1.8"}}`
   experiment made `pacote@21.5.1` throw
   `TypeError: this.dest.on is not a function` / `extract needs input or file` inside
   `tar/dist/commonjs/server/index.min.js` — i.e. `ng add` / `ng update` / `ng new` would break.
   The same `pacote.extract()` call on the unmodified tree returns `OK object`.
   There is **no 7.x fix** for the `tar` advisories, so "patch `tar` in place" is impossible.
2. **Angular 22 + TypeScript 6 turns one template expression into a compile error.** `ng build`
   fails with
   `X [ERROR] TS2531: Object is possibly 'null'` at `src/app/app.html:11:26` and `:12:42`
   (`health().data.status`, `health().data.time`) because the `@if (health().ok && health().data)`
   narrowing no longer applies across repeated calls to the `health()` signal. Fixed with
   `@let` (exact patch in Task 4).

## Architecture / proposed approach

Upgrade the Angular toolchain as one coordinated major bump — `@angular/*` 21.2.33 → 22.3.3,
`@angular/build` + `@angular/cli` → 22.3.1, `typescript ~5.9.3` → `~6.0.3` — and let the new
CLI's dependency graph replace the vulnerable one; no `overrides` blocks, no forced transitive
versions, no `pacote`/`tar` pointers left in the tree. The only source change required is one
`@let` line in `src/app/app.html`. `server/` and `rxjs` are untouched.

## Step-by-step tasks

Do them in order. Each ends with a command whose *expected output* is given; if the output
differs, stop and read the "Risks" section instead of continuing.

---

### Task 1 — Record the baseline (2 min, no edits)

```bash
cd /d/opendevbase
npm audit 2>&1 | tail -3
npx ng test --watch=false 2>&1 | tail -6
```

Expected:

```
15 vulnerabilities (14 moderate, 1 high)
...
Test Files  6 passed (6)
     Tests  39 passed (39)
```

If the test count is not 39/39 **before** any edit, stop: the tree is not in the expected
state and you would not be able to tell your own breakage from pre-existing breakage.

---

### Task 2 — Confirm the non-major fix is a dead end (1 min, read-only)

```bash
cd /d/opendevbase
npm audit fix --dry-run 2>&1 | tail -5
```

Expected: `up to date` / `added 0, removed 0, changed 0`, and every `fixAvailable` listed as a
`isSemVerMajor: true` bump to `22.3.1`. **Do not run `npm audit fix --force`** — it upgrades the
packages but leaves the `app.html` compile error from Task 4 unfixed, so the build fails and you
have an unexplained broken tree.

---

### Task 3 — Rewrite `D:\opendevbase\package.json` (3 min)

Replace the entire file with exactly this (only `dependencies`/`devDependencies` versions and
the new `engines` block change; scripts, `private`, `packageManager` stay as they are):

```json
{
  "name": "open-dev-base",
  "version": "0.0.0",
  "scripts": {
    "ng": "ng",
    "start": "ng serve",
    "preview": "ng serve --configuration preview",
    "build": "ng build",
    "watch": "ng build --watch --configuration development",
    "test": "ng test",
    "test:panel": "node --test server/panel.test.js",
    "panel": "node server/panel-main.js",
    "dev:frontend": "ng serve",
    "dev:backend": "npm --prefix server run dev",
    "backend": "npm --prefix server start",
    "dev": "concurrently -n frontend,backend -c cyan,magenta \"npm run dev:frontend\" \"npm run dev:backend\""
  },
  "private": true,
  "packageManager": "npm@11.17.0",
  "engines": {
    "node": "^22.22.3 || ^24.15.0 || >=26.0.0"
  },
  "dependencies": {
    "@angular/common": "^22.3.3",
    "@angular/compiler": "^22.3.3",
    "@angular/core": "^22.3.3",
    "@angular/forms": "^22.3.3",
    "@angular/platform-browser": "^22.3.3",
    "@angular/router": "^22.3.3",
    "rxjs": "~7.8.0",
    "tslib": "^2.3.0"
  },
  "devDependencies": {
    "@angular/build": "^22.3.1",
    "@angular/cli": "^22.3.1",
    "@angular/compiler-cli": "^22.3.3",
    "concurrently": "^10.1.0",
    "jsdom": "^26.1.0",
    "prettier": "^3.8.1",
    "typescript": "~6.0.3",
    "vitest": "^4.1.12"
  }
}
```

Notes on why these exact pins:
- `@angular/core` family `^22.3.3` (latest 22.x), CLI/build `^22.3.1` (their own latest).
- `typescript ~6.0.3` — mandatory, `@angular/compiler-cli@22` peers on `>=6.0 <6.1`.
  Do **not** use TypeScript 7.x (latest on the registry): it is outside the peer range.
- `vitest ^4.1.12` and `jsdom ^26.1.0` are already compatible with
  `@angular/build@22.3.1` (peers `vitest ^4.0.8 || ^5.0.0`). Do not bump them here.
- The `engines` block documents Angular 22's Node floor; npm only warns on mismatch (no
  `engine-strict` in this repo), so it can't brick an existing checkout, but `ng build` fails
  loudly on an old Node anyway.

Verify the JSON parses and nothing else drifted:

```bash
cd /d/opendevbase
node -e "const p=require('./package.json');console.log(Object.keys(p.dependencies).length, Object.keys(p.devDependencies).length, p.engines.node)"
```

Expected: `8 8 ^22.22.3 || ^24.15.0 || >=26.0.0`

---

### Task 4 — Fix the template nullability error in `D:\opendevbase\src\app\app.html` (3 min)

The failing check is the build itself. First see it fail (this is the RED step; it takes ~30 s
because the lockfile is still stale at this point — if `@angular/*@22` is not installed yet,
skip straight to the patch and let Task 5's build be the RED/GREEN witness):

```bash
cd /d/opendevbase
npm install 2>&1 | tail -5
npm run build 2>&1 | tail -20
```

Expected failure:

```
Application bundle generation failed
X [ERROR] TS2531: Object is possibly 'null'. [plugin angular-compiler]
    src/app/app.html:11:26:
      11 │       <p>{{ health().data.status === 'preview' ? ...
```

Now apply this exact edit. Replace:

```html
    @if (health().ok && health().data) {
      <p>{{ health().data.status === 'preview' ? 'The preview is responding with sample data.' : 'Fastify is responding.' }}</p>
      <code>Server time: {{ health().data.time }}</code>
    } @else {
```

with:

```html
    @let h = health();
    @if (h.ok && h.data) {
      <p>{{ h.data.status === 'preview' ? 'The preview is responding with sample data.' : 'Fastify is responding.' }}</p>
      <code>Server time: {{ h.data.time }}</code>
    } @else {
```

Leave line 6 (`{{ health().data?.status === 'preview' ? ... }}`) untouched — it already uses
optional chaining and is outside the narrowed block. The reason `@let` works and the old form
does not: Angular 22 narrows `h.data` for the whole block from a single read, whereas each
`health()` call in the old template produced an independent, un-narrowed `HealthResponse | null`.

Verify the block now reads as expected:

```bash
cd /d/opendevbase
grep -n "@let h" -A 4 src/app/app.html
```

Expected:

```
9:    @let h = health();
10:    @if (h.ok && h.data) {
```

---

### Task 5 — Install the new tree (3 min)

```bash
cd /d/opendevbase
npm install 2>&1 | tail -6
```

Expected: exit 0, `package-lock.json` rewritten, and the only warnings are deprecation notices
(`dts-resolver@3.0.0`, `whatwg-encoding@3.1.1`) — no `ERESOLVE`, no `EBADENGINE` fatal.

Sanity-check the vulnerable chain is gone:

```bash
cd /d/opendevbase
npm ls pacote tar beasties glob minimatch 2>&1 | head -12
```

Expected — `pacote`, `tar`, `glob`, `minimatch` are absent, only beasties remains at 0.5.x
under `@angular/build`:

```
open-dev-base@0.0.0 D:\opendevbase
└─┬ @angular/build@22.3.1
  └── beasties@0.5.5
```

---

### Task 6 — Prove the audit is clean (1 min)

```bash
cd /d/opendevbase
npm audit 2>&1 | tail -3
cd server && npm audit 2>&1 | tail -3
```

Expected, both directories:

```
found 0 vulnerabilities
```

---

### Task 7 — Verify the production and preview builds (3 min)

```bash
cd /d/opendevbase
npm run build 2>&1 | tail -12
npx ng build --configuration preview 2>&1 | tail -8
ls dist
```

Expected: both report `Application bundle generation complete`; `npm run build` writes
`dist/OpenDevBase` and the preview config writes `dist/OpenDevBase-preview`; `ls dist` prints
`OpenDevBase` and `OpenDevBase-preview`. `npm run build` must print
`Initial total` around `214 kB` — a jump past `1 MB` would mean tree-shaking regressed.

Also confirm critical-CSS inlining still ran (it is the `beasties` code path — the thing the
audit flagged):

```bash
cd /d/opendevbase
grep -c "<style" dist/OpenDevBase/browser/index.html
grep -c "data-beasties-container" dist/OpenDevBase/browser/index.html
```

Expected: `1` and `1`.

---

### Task 8 — Run the test suites (4 min)

```bash
cd /d/opendevbase
npx ng test --watch=false 2>&1 | tail -6
```

Expected:

```
Test Files  6 passed (6)
     Tests  39 passed (39)
```

Then the panel suite (needs `server/` deps installed once — this is the pre-existing quirk, not
a regression):

```bash
cd /d/opendevbase
npm --prefix server install 2>&1 | tail -2
npm run test:panel 2>&1 | tail -8
```

Expected: `added 50 packages`, then `tests 13`, `pass 13`, `fail 0`.

---

### Task 9 — Prove the committed lockfile is self-consistent (4 min)

This is the check that protects `docs/ubuntu.md`'s `npm ci && npm run build` recipe.

```bash
cd /d/opendevbase
rm -rf node_modules
npm ci 2>&1 | tail -3
npm audit 2>&1 | tail -2
npm run build 2>&1 | tail -4
```

Expected: `added 332 packages`, `found 0 vulnerabilities`, `Application bundle generation
complete.` If `npm ci` reports the lockfile is out of sync, re-run `npm install`, commit the
regenerated `package-lock.json`, and repeat Task 9.

(Leave `node_modules` installed afterwards — delete only `dist/` if you want a clean tree;
both are gitignored.)

---

### Task 10 — Record the raised build-time Node floor in `D:\opendevbase\docs\ubuntu.md` (1 min)

Line 7 currently says *"use the repo's Node 22.17+ toolchain for Angular builds"*, which is now
wrong — Angular 22 needs 22.22.3+. Replace the sentence fragment

```
use the repo's Node 22.17+ toolchain for Angular builds
```

with

```
use a Node.js that satisfies Angular 22 for Angular builds (22.22.3+, 24.15.0+, or 26+)
```

Verify:

```bash
cd /d/opendevbase
grep -n "Angular 22" docs/ubuntu.md
```

Expected: one line containing `use a Node.js that satisfies Angular 22 for Angular builds
(22.22.3+, 24.15.0+, or 26+)`. Do not touch line 36 or the debootstrap lines: the Fastify
runtime keeps its Node ≥20 floor.

---

### Task 11 — Commit in two reviewable steps (2 min)

```bash
cd /d/opendevbase
git add package.json package-lock.json src/app/app.html
git commit -m "fix(deps): upgrade Angular to 22.3 and TypeScript to 6.0 to clear audit findings"
git add docs/ubuntu.md
git commit -m "docs(ubuntu): require Node 22.22.3+ for the Angular 22 build"
git status --short
git log --oneline -3
```

Expected: `git status --short` is empty, and the log shows both commits. Commit only these
paths — never `git add .` (the repo carries untracked operational material).

---

## Tests / validation

Definition of done — every line must reproduce:

| # | command | expected |
|---|---|---|
| 1 | `npm audit` (repo root) | `found 0 vulnerabilities` |
| 2 | `npm audit` (`server/`) | `found 0 vulnerabilities` |
| 3 | `npm run build` | `Application bundle generation complete`, total ≈ 214 kB |
| 4 | `npx ng build --configuration preview` | `dist/OpenDevBase-preview` |
| 5 | `npx ng test --watch=false` | `6 passed (6)`, `39 passed (39)` |
| 6 | `npm run test:panel` | `13` tests, `0` failures |
| 7 | `rm -rf node_modules && npm ci` | `added 332 packages`, audit still clean |
| 8 | `grep -c data-beasties-container dist/OpenDevBase/browser/index.html` | `1` |

Manual smoke (not automatable here, do it before telling anyone it is shipped):

```bash
cd /d/opendevbase
npm run preview    # then open http://127.0.0.1:4300
```

Expected: the preview app renders, the "API connection" card shows **Simulated** and a server
time, no red console errors. `Ctrl+C` to stop.

## Risks, tradeoffs, and open questions

- **This is a framework major bump (Angular 21 → 22, TypeScript 5.9 → 6.0), not a patch bump.**
  It is the only path that clears the `tar` high finding, because `tar` has no 7.x fix and
  forcing `tar@8` onto `pacote@21` is proven broken (Task "Evidence" above). Mitigation: build
  (prod + preview) and both test suites were run against this exact version set and pass; the
  Angular 22 API surface used by this app (`bootstrapApplication`, `provideHttpClient`,
  `provideBrowserGlobalErrorListeners`, signals, `@if`/`@for`/`@let`) is unchanged.
- **Do not "helpfully" add `overrides` for `beasties`/`glob`/`minimatch` on top of this.** They
  become unnecessary, and an override on `tar` specifically re-creates the `pacote` crash.
- **Node floor for builds rises to 22.22.3.** Any build host or CI pinned to 22.17 (as
  `docs/ubuntu.md` said) will fail `ng build`. Task 10 updates the docs; the `engines` field
  surfaces the mismatch at install time. The deployed Fastify server is unaffected (still Node ≥20).
- **Lockfile churn is large** (468 → 332 packages). Review `git diff package-lock.json` at least
  for unexpected removals; every removal should be traceable to the vanished `pacote` subtree.
- **`@angular/cli` 22 dropped `pacote`.** If a future workflow relies on the CLI installing
  packages through that path (it did not in this repo), behaviour changes are outside this plan's
  verification.
- Open question: `vitest` is still `^4.1.12` while `5.1.2` is current, and `prettier`/`concurrently`
  are untouched. All are audit-clean; bumping them is deliberately out of scope (YAGNI) and can be
  a separate change.
- Open question: no CI configuration exists in the repo, so nothing enforces `npm audit = 0` going
  forward. Adding an `npm audit --audit-level=high` gate is a reasonable follow-up, not part of
  this task.

## Rollback

```bash
cd /d/opendevbase
git revert --no-edit HEAD~1 HEAD    # reverts docs + deps commits
npm ci
npm run build
npx ng test --watch=false
```

Expected after rollback: audit returns to `15 vulnerabilities (14 moderate, 1 high)` and tests to
39/39 on Angular 21.
