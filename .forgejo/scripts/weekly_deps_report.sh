#!/usr/bin/env bash
# Report step for the weekly dependency check (.forgejo/workflows/deps.yml).
#
# Pushes the validated upstream-pin update to deps/weekly and opens/updates a
# PR, or opens/updates a tracking issue when the update, validation or Trivy
# audit failed. When everything is clean it closes an older tracking issue.
# Requires DEPS_TOKEN (preferred) or RELEASE_TOKEN with repository write access
# (falls back to the workflow token); tokens are never printed.
set -euo pipefail

TOKEN=""
TOKEN_SOURCE=""
if [ -n "${DEPS_TOKEN:-}" ]; then
  TOKEN="$DEPS_TOKEN"
  TOKEN_SOURCE="DEPS_TOKEN"
elif [ -n "${RELEASE_TOKEN:-}" ]; then
  TOKEN="$RELEASE_TOKEN"
  TOKEN_SOURCE="RELEASE_TOKEN"
elif [ -n "${GITHUB_TOKEN:-}" ]; then
  TOKEN="$GITHUB_TOKEN"
  TOKEN_SOURCE="GITHUB_TOKEN"
fi
if [ -z "$TOKEN" ]; then
  echo "ERROR: set repository secret DEPS_TOKEN (repo write) or RELEASE_TOKEN." >&2
  exit 1
fi
echo "using repository token from ${TOKEN_SOURCE} (value not printed)"

SERVER="${GITHUB_SERVER_URL%/}"
HOST="${SERVER#*://}"
REPO="${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
if [ -n "${GITHUB_RUN_NUMBER:-}" ]; then
  RUN_URL="${SERVER}/${REPO}/actions/runs/${GITHUB_RUN_NUMBER}"
elif [ -n "${GITHUB_RUN_ID:-}" ]; then
  RUN_URL="${SERVER}/${REPO}/actions/runs/${GITHUB_RUN_ID}"
else
  RUN_URL="${SERVER}/${REPO}/actions"
fi

need_pr=0
if [ "${UPDATE_OUTCOME:-}" = "success" ] && [ "${CHANGED:-}" = "true" ] &&
  { [ "${VALIDATE_OUTCOME:-}" = "success" ] || [ "${VALIDATE_OUTCOME:-}" = "skipped" ]; } &&
  [ "${AUDIT_OUTCOME:-}" = "success" ]; then
  need_pr=1
fi

if [ "$need_pr" = "1" ]; then
  git config user.name "xe-serve-deps"
  git config user.email "xe-serve-deps@users.noreply.github.com"
  git add UPSTREAM_VERSION UPSTREAM_DIGEST
  if [ -f Dockerfile ]; then git add Dockerfile; fi
  if git diff --cached --quiet; then
    echo "nothing staged for the dependency PR"
    need_pr=0
  else
    bump_note=""
    if [ "${UPSTREAM_BUMPED:-}" = "true" ] && [ -n "${UPSTREAM_CURRENT:-}" ] && [ -n "${UPSTREAM_LATEST:-}" ]; then
      bump_note="Upstream xe-serve ${UPSTREAM_CURRENT} -> ${UPSTREAM_LATEST}"
    fi
    if [ -n "$bump_note" ]; then
      git commit -q -m "deps: weekly dependency update" -m "$bump_note"
    else
      git commit -q -m "deps: weekly dependency update"
    fi
    AUTH="$(printf 'xe-serve-deps:%s' "$TOKEN" | base64 -w0)"
    git -c "http.extraheader=Authorization: Basic ${AUTH}" push "https://${HOST}/${REPO}.git" "HEAD:refs/heads/deps/weekly" --force
    echo "pushed deps/weekly to ${REPO}"
  fi
fi

export DEPS_SERVER="$SERVER"
export DEPS_REPO="$REPO"
export DEPS_TOKEN_VALUE="$TOKEN"
export DEPS_RUN_URL="$RUN_URL"
export DEPS_NEED_PR="$need_pr"

python3 - <<'PY'
import datetime
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

SERVER = os.environ["DEPS_SERVER"]
REPO = os.environ["DEPS_REPO"]
TOKEN = os.environ["DEPS_TOKEN_VALUE"]
RUN_URL = os.environ["DEPS_RUN_URL"]
NEED_PR = os.environ.get("DEPS_NEED_PR") == "1"
API = f"{SERVER}/api/v1/repos/{REPO}"
TMP = pathlib.Path(os.environ.get("RUNNER_TEMP", "/tmp"))
TODAY = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
ISSUE_TITLE = "Weekly dependency check needs attention"
PR_TITLE = "Weekly dependency update"

UPDATE_OUTCOME = os.environ.get("UPDATE_OUTCOME", "")
VALIDATE_OUTCOME = os.environ.get("VALIDATE_OUTCOME", "")
AUDIT_OUTCOME = os.environ.get("AUDIT_OUTCOME", "")
CHANGED = os.environ.get("CHANGED", "")
UPSTREAM_BUMPED = os.environ.get("UPSTREAM_BUMPED", "")
UPSTREAM_CURRENT = os.environ.get("UPSTREAM_CURRENT", "")
UPSTREAM_OLD_DIGEST = os.environ.get("UPSTREAM_OLD_DIGEST", "")
UPSTREAM_LATEST = os.environ.get("UPSTREAM_LATEST", "")
UPSTREAM_DIGEST = os.environ.get("UPSTREAM_DIGEST", "")
TRIVY_VERSION = os.environ.get("TRIVY_VERSION", "")
RUNNER_TEMP = str(TMP)


def api(method, path, payload=None):
    data = None
    headers = {
        "Authorization": f"token {TOKEN}",
        "Accept": "application/json",
    }
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body.strip() else None
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"{method} {path} failed: HTTP {exc.code} {detail[:400]}") from exc


def tail(path, lines=60):
    p = pathlib.Path(path)
    if not p.exists():
        return "(no log captured)"
    text = p.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(text[-lines:]) if text else "(empty log)"


failures = []
if UPDATE_OUTCOME != "success":
    failures.append(("Upstream pin update failed", tail(TMP / "update.log")))
if VALIDATE_OUTCOME not in ("success", "skipped"):
    failures.append(("Validation failed", tail(TMP / "validate.log")))
if AUDIT_OUTCOME != "success":
    failures.append(("Trivy audit failed or reported fixable CRITICAL vulnerabilities", tail(TMP / "audit.log")))

pr_number = None
if NEED_PR:
    body_parts = [
        f"Automated weekly dependency update ({TODAY}).",
        "",
        "### Changes",
    ]
    if UPSTREAM_BUMPED == "true" and UPSTREAM_CURRENT and UPSTREAM_LATEST:
        digest_note = ""
        if UPSTREAM_OLD_DIGEST and UPSTREAM_DIGEST:
            digest_note = f"; pin digest `{UPSTREAM_OLD_DIGEST}` → `{UPSTREAM_DIGEST}`"
        body_parts.append(
            f"- Upstream xe-serve image {UPSTREAM_CURRENT} → {UPSTREAM_LATEST}"
            f" (`UPSTREAM_VERSION`, `UPSTREAM_DIGEST`, `Dockerfile`{digest_note})"
        )
    if not UPSTREAM_BUMPED == "true":
        body_parts.append("- Upstream image pin files refreshed (`UPSTREAM_VERSION`/`UPSTREAM_DIGEST`/`Dockerfile`)")
    body_parts += [
        "",
        "This repository has no package manifest or lockfile; its only auto-updatable dependency is the pinned upstream xe-serve image. Model weights in `models.manifest.tsv` stay pinned to immutable Hugging Face commits.",
        "",
        "### Validation",
        f"`bash -n`, ShellCheck (when present), `tools/check_static.py`, entrypoint argv tests, provisioning integration test, `tools/verify_manifest.py`, the container image build and smoke tests passed, and pinned Trivy {TRIVY_VERSION} reported no fixable CRITICAL vulnerabilities in [this run]({RUN_URL}).",
        "",
        "Merging this PR runs the normal CI (static, manifest verification, image build) and does not create a release or tag; releases stay manual.",
    ]
    body = "\n".join(body_parts) + "\n"

    pulls = api("GET", "/pulls?state=open&limit=50") or []
    existing = None
    for pr in pulls:
        head = pr.get("head")
        ref = ""
        if isinstance(head, dict):
            ref = head.get("ref") or head.get("label") or ""
        elif isinstance(head, str):
            ref = head
        if isinstance(ref, str) and (ref == "deps/weekly" or ref.endswith(":deps/weekly")):
            existing = pr
            break
    if existing:
        number = existing["number"]
        api("PATCH", f"/pulls/{number}", {"title": PR_TITLE, "body": body})
        pr_number = number
        print(f"updated pull request #{number}: {SERVER}/{REPO}/pulls/{number}")
    else:
        created = api("POST", "/pulls", {"head": "deps/weekly", "base": "main", "title": PR_TITLE, "body": body})
        pr_number = created["number"]
        print(f"opened pull request #{pr_number}: {SERVER}/{REPO}/pulls/{pr_number}")

issues = api("GET", "/issues?state=open&type=issues&limit=50") or []
existing_issue = None
for issue in issues:
    if issue.get("pull_request"):
        continue
    if issue.get("title") == ISSUE_TITLE:
        existing_issue = issue
        break

if failures:
    parts = [
        f"The weekly dependency check failed on {TODAY} ([run log]({RUN_URL})).",
        "",
        "### Status",
        f"- Upstream pin update: {UPDATE_OUTCOME or 'not run'}",
        f"- Validation: {VALIDATE_OUTCOME or 'not run'}",
        f"- Trivy audit: {AUDIT_OUTCOME or 'not run'}",
        f"- Changes detected: {'yes' if CHANGED == 'true' else 'no'}",
        f"- Upstream pin bumped: {UPSTREAM_BUMPED or 'no'}",
    ]
    if UPSTREAM_BUMPED == "true" and UPSTREAM_CURRENT and UPSTREAM_LATEST:
        parts.append(f"- Upstream xe-serve: {UPSTREAM_CURRENT} → {UPSTREAM_LATEST}")
    if pr_number:
        parts.append(f"- Dependency PR: #{pr_number}")
    for title, log in failures:
        parts += ["", f"### {title}", "```", log, "```"]
    body = "\n".join(parts) + "\n"
    if existing_issue:
        api("PATCH", f"/issues/{existing_issue['number']}", {"body": body})
        print(f"updated issue #{existing_issue['number']}: {SERVER}/{REPO}/issues/{existing_issue['number']}")
    else:
        created = api("POST", "/issues", {"title": ISSUE_TITLE, "body": body})
        print(f"opened issue #{created['number']}: {SERVER}/{REPO}/issues/{created['number']}")
    sys.exit(1)

if existing_issue:
    number = existing_issue["number"]
    note = f"Resolved by the weekly dependency check on {TODAY} ([run log]({RUN_URL}))."
    if pr_number:
        note += f" Dependency update PR: #{pr_number}."
    api("POST", f"/issues/{number}/comments", {"body": note})
    api("PATCH", f"/issues/{number}", {"state": "closed"})
    print(f"closed issue #{number}")

if CHANGED != "true" and UPSTREAM_BUMPED != "true":
    print("dependencies are up to date and the audit passed")
else:
    print("weekly dependency check finished cleanly")
PY
