# ADR 0001 — Weekly dependency check workflow

- **Status:** accepted
- **Date:** 2026-12-23
- **Scope:** CI automation only (no app, template, model or version changes; a run only bumps the pinned upstream image when xe-serve publishes a newer release)

## Context

This repository packages an upstream engine image; it is not a library with a package manifest or lockfile. Its pinned third-party surfaces are:

- the upstream engine image `ghcr.io/sergiiob/xe-serve:<version>@sha256:…`, pinned in `UPSTREAM_VERSION`, `UPSTREAM_DIGEST` and the `ARG UPSTREAM_IMAGE` line in the `Dockerfile`;
- the Hugging Face model weights in `models.manifest.tsv`, pinned to immutable commit SHAs and verified by `tools/verify_manifest.py`;
- Python 3 stdlib-only tooling and bash. There is no pip/npm/go.mod/Cargo manifest, no lockfile, and no configured formatter beyond `bash -n` (plus ShellCheck when the runner has it) and the Python test scripts.

`ci.yml` validates on push/PR, `release.yml` builds and publishes on tags, and `upstream-watch.yml` (daily) opens a PR when xe-serve publishes a new release. Nothing ran a scheduled vulnerability audit. There is no scheduled base-image refresh workflow (release images are rebuilt only on tags), so no monthly→weekly refresh change applies here.

## Decision

- New `.forgejo/workflows/deps.yml` runs **weekly** (Mondays 03:17 UTC, `17 3 * * 1`) and on `workflow_dispatch`, with `permissions: contents: read` and one concurrency group (`weekly-deps`, no cancel).
- **Toolchain/upstream pin bump:** fetches `https://api.github.com/repos/SergiioB/xe-serve/releases/latest`, compares the semver tag with `UPSTREAM_VERSION`, resolves the GHCR index digest for the new tag (anonymous pull token + `HEAD` manifest), and rewrites `UPSTREAM_VERSION`, `UPSTREAM_DIGEST` and the Dockerfile `ARG UPSTREAM_IMAGE`. Network, parse or digest-resolution failures are warnings only — the run continues on the current pin (`changed=false`).
- **No package manager:** there is no dependency update/tidy command to run; the upstream image pin is the only auto-updatable dependency. `models.manifest.tsv` revisions are immutable commit pins and are never auto-bumped (a model or quant change is a deliberate, reviewed change via `tools/gen_manifest.py`).
- **Validation** (only when the pin changed): `bash -n entrypoint.sh`, ShellCheck when installed (same as CI), `tools/check_static.py` (template XML, manifest schema, Dockerfile pin ↔ `UPSTREAM_VERSION`/`UPSTREAM_DIGEST`, icon), `tools/test_entrypoint.py`, `tools/test_provisioning.py` (local fixtures, no model downloads), `tools/verify_manifest.py` (live HF pins: sizes and SHA-256), a `docker buildx build --load` image build, and smoke tests (`--version`, kernel-pack count ≥ 100, `XES_DRY_RUN=1` default-recipe argv checks). Logs go to `${RUNNER_TEMP}/validate.log`; nothing is pushed when any step fails.
- **Audit every week** (regardless of changes): pinned **Trivy v0.77.0** (`trivy_0.77.0_Linux-64bit.tar.gz`, SHA-256 pinned in the workflow) scans the wrapper image built in the same run from the pinned upstream (`docker buildx build --load … -t xe-serve-b580-unraid:audit`, then `trivy image --image-src docker …`), with `--severity CRITICAL --ignore-unfixed --exit-code 1`. The docker-daemon transport is used instead of `--image-src remote` because anonymous GHCR token requests (`ghcr.io/token`) were denied from the Forgejo runner on the first dispatch run (which exercised the failure path and opened tracking issue #2); the local image is already available from the same pinned digest. The gate is **fixable CRITICAL** vulnerabilities: the pinned upstream images (v0.18.0 and v0.19.0) report 5 fixable HIGH findings in Ubuntu base libraries and `pebble` and zero CRITICAL. Those HIGH findings are owned by the upstream image and cannot be fixed from this wrapper, so they are documented here instead of making the weekly gate permanently red; tightening the gate to HIGH is a one-line change once upstream rebuilds. Trivy findings or a failed scan fail the audit step.
- **Report** (`.forgejo/scripts/weekly_deps_report.sh`):
  - Passed (update success, changed, validation success/skipped, audit success): force-update the bot-owned `deps/weekly` branch, committing only `UPSTREAM_VERSION`, `UPSTREAM_DIGEST` and `Dockerfile`, and create or update a PR to `main` titled “Weekly dependency update” listing the upstream version/digest change (old → new), validation and audit summary, and a link to the run. Push uses basic auth through `-c http.extraheader` with the static bot user `xe-serve-deps`. Normal `pull_request` CI then runs; releases and tags remain manual — nothing auto-tags, auto-releases, auto-merges or pushes to `main`.
  - Update/validation/audit failed: do **not** push; create or update the open issue “Weekly dependency check needs attention” with step outcomes, the run link and 60-line tails of `update.log`/`validate.log`/`audit.log`, then fail the job.
  - Clean and up to date: close that tracking issue if it exists; otherwise stay silent (no PR, no issue).
  - Tokens: `secrets.DEPS_TOKEN` when present, else `secrets.RELEASE_TOKEN` (the repo-write token already used by this repo's workflows), else the workflow token. Only the secret *name* is logged; values are never printed. Run links use `github.run_number` (the `/actions/runs/<n>` UI path), not the internal run id.
- **Relationship to `upstream-watch.yml`:** upstream-watch (daily) stays the fast notice channel for new xe-serve releases. The weekly workflow re-validates against the full gate and audits the pinned image; both can open a bump PR for the same release (as happened for v0.19.0, where `upstream/v0.19.0` was already open on the first weekly dispatch). The owner may retire upstream-watch and rely on this workflow, or keep both.

## Verification

- Workflow YAML parses (PyYAML); every inline `run:` block and the report script pass `bash -n`; embedded Python compiles.
- Scratch-worktree dry run: the update step bumped the pin from `v0.18.0` (`sha256:472c2b59…`) to `v0.19.0` (`sha256:54082663…`), changing only `UPSTREAM_VERSION`, `UPSTREAM_DIGEST` and `Dockerfile`; `bash -n`, `check_static.py`, argv tests, provisioning fixtures and `verify_manifest.py` passed; a second run reported up to date (`bumped=false`, `changed=false`). Trivy v0.77.0 passed the CRITICAL gate against both pinned upstream images locally. Docker build/smoke and the real push/PR path were exercised by the live `workflow_dispatch` below (the local host has no Docker daemon).
- Stub-API tests of the report script: PR-update path (force-push to a bare repo, PATCH of the existing PR with old → new details and run link), audit-failure path (no push, exit 1, issue created with log tail), clean path (comment + close of an existing tracking issue). All passed.
- Live dispatch on Forgejo confirmed the end-to-end path; see the PR/run linked in this repository's history.
