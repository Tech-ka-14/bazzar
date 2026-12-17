# Staged CI configuration

The files in this directory are **staged, not active**. The release
automation cannot push files under `.github/`, so CI additions live here
until a maintainer copies them into place (a one-time, one-minute step):

```bash
cp docs/ci/security.yml .github/workflows/security.yml
cp docs/ci/e2e.yml .github/workflows/e2e.yml
cp docs/ci/release.yml .github/workflows/release.yml
cp docs/ci/dependabot.yml .github/dependabot.yml   # optional, see below
git add .github && git commit -m "ci: activate security, E2E, and release gates"
```

**What already exists:** `.github/workflows/ci.yml` already runs a gitleaks
secret-scan job (it now picks up the root `.gitleaks.toml` automatically),
and a basic `.github/dependabot.yml` already watches pip/npm/github-actions.
The staged `security.yml` therefore only *adds* the two dependency-audit
jobs (pip-audit, npm audit) plus a weekly schedule — the gitleaks job in it
is a belt-and-braces duplicate you may delete when copying. The staged
`dependabot.yml` is an optional upgrade of the existing one (adds update
grouping and ignores breaking major upgrades of electron/electron-builder/
vite/vitest); skip the copy if you prefer the current config.

## What each file does

- **`security.yml`** — three jobs on every push/PR plus a weekly sweep:
  1. **gitleaks** (full-history secret scan using `.gitleaks.toml`),
  2. **pip-audit** on the fully resolved Python environment,
  3. **npm audit --audit-level=high**.
  Locally the same gates are `make secrets` and `make audit`. Known accepted
  exceptions are listed in `SECURITY.md` ("Dependency audit exceptions") —
  when the audit jobs start failing, either bump the dependency or extend
  that list with a justification.

- **`dependabot.yml`** — weekly Dependabot PRs for the `pip`, `npm`, and
  `github-actions` ecosystems. Major upgrades of `electron`,
  `electron-builder`, `vite`, and `vitest` are ignored on purpose: they are
  breaking and are handled manually (see `SECURITY.md`).

- **`e2e.yml`** — one Ubuntu web-E2E job on every push to `main` and pull
  request. It installs Python and Node dependencies, installs Playwright
  Chromium, runs `npm run test:e2e`, and uploads the HTML report plus failure
  traces for seven days. The seeded fixture and provider/keyring isolation need
  no credentials or network access beyond dependency installation. The Electron
  project is intentionally a local full-fidelity release check; run it under
  `xvfb-run -a` on headless Linux if desired. Electron binary download is skipped
  in this web-only job.

- **`release.yml`** — on a `v*` tag, a Windows runner installs Python, Node and
  NSIS; checks that the tag matches `package.json`; runs the renderer build,
  deterministic payload staging/verification, `win-unpacked` packaging and the
  custom NSIS compiler; then uploads
  `release/Bazzar Terminal Setup <version>.exe` to that tag's GitHub Release.
  After a successful upload, a second job checks out `main`, sets
  `electron/update-manifest.json`'s `latestVersion` and ISO `publishedAt`, and
  commits/pushes the manifest as `github-actions[bot]`. **This commit is made by
  the workflow on GitHub, not by the staging automation**; it cannot be tested
  before the workflow is activated. Repository Actions must have read/write
  contents permission and permission to push to `main` (adjust branch protection
  or use a release bot if necessary). Tag only after the release version and
  changelog are merged. The manifest job is serialized to avoid concurrent tag
  builds overwriting one another; a rejected non-fast-forward push must be
  rebased and rerun rather than force-pushed.

## Local release check

```bash
npm install
npm run build
npm run prepare:payload   # stages build/repository and runs verify-payload.cjs
npm run verify:payload    # optional independent re-check
npm run dist:win:nsis     # requires makensis; Windows release runner installs it
```

The payload contains only the built renderer, Electron runtime files, backend,
quant library, migrations/seed calendar, dependency requirements and config
templates. It intentionally excludes tests, docs, caches, local `data/`, logs,
credentials and archives. Python is not embedded: install Python 3.11+ and the
staged `requirements.txt`, or set `BAZZAR_PYTHON` to the prepared interpreter.
