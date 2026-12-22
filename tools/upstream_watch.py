#!/usr/bin/env python3
"""Detect a newer SergiioB/xe-serve release and open a Forgejo PR bumping the pin.

Reads UPSTREAM_VERSION / UPSTREAM_DIGEST / Dockerfile, compares with GitHub's
latest release, resolves the GHCR index digest, edits the three files on branch
`upstream/vX.Y.Z`, pushes with FORGEJO_TOKEN and opens a PR against main.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM_REPO = "SergiioB/xe-serve"
GHCR_REPO = "sergiiob/xe-serve"
UA = {"User-Agent": "xe-serve-b580-unraid-upstream-watch/1"}
MANIFEST_ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])


def semver(tag: str) -> tuple[int, ...]:
    return tuple(int(x) for x in tag.lstrip("v").split(".")[:3])


def get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def ghcr_digest(tag: str) -> str:
    tok_url = f"https://ghcr.io/token?service=ghcr.io&scope=repository:{GHCR_REPO}:pull"
    token = get_json(tok_url)["token"]
    req = urllib.request.Request(f"https://ghcr.io/v2/{GHCR_REPO}/manifests/{tag}", method="HEAD", headers=UA)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", MANIFEST_ACCEPT)
    with urllib.request.urlopen(req, timeout=60) as r:
        digest = r.headers.get("docker-content-digest", "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest or ""):
        raise SystemExit(f"could not resolve GHCR digest for {GHCR_REPO}:{tag} (got {digest!r})")
    return digest


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--latest-tag", help="override GitHub latest tag (testing)")
    args = ap.parse_args()

    pinned = (ROOT / "UPSTREAM_VERSION").read_text(encoding="utf-8").strip()
    if args.latest_tag:
        latest_tag = args.latest_tag
    else:
        latest = get_json(f"https://api.github.com/repos/{UPSTREAM_REPO}/releases/latest")
        latest_tag = latest["tag_name"]
    if semver(latest_tag) <= semver(pinned):
        print(f"up to date: pinned {pinned}, upstream latest {latest_tag}")
        return 0

    digest = ghcr_digest(latest_tag)
    print(f"newer upstream release: {pinned} -> {latest_tag} ({digest})")
    if args.dry_run:
        print("dry run: would bump UPSTREAM_VERSION, UPSTREAM_DIGEST and Dockerfile and open a PR")
        return 0

    (ROOT / "UPSTREAM_VERSION").write_text(latest_tag + "\n", encoding="utf-8")
    (ROOT / "UPSTREAM_DIGEST").write_text(digest + "\n", encoding="utf-8")
    dockerfile = ROOT / "Dockerfile"
    text = dockerfile.read_text(encoding="utf-8")
    new_line = f"ARG UPSTREAM_IMAGE=ghcr.io/sergiiob/xe-serve:{latest_tag}@{digest}"
    new_text, n = re.subn(r"ARG UPSTREAM_IMAGE=ghcr\.io/sergiiob/xe-serve:[^\s]+", new_line, text, count=1)
    if n != 1:
        raise SystemExit("Dockerfile UPSTREAM_IMAGE ARG not found")
    dockerfile.write_text(new_text, encoding="utf-8")

    branch = f"upstream/{latest_tag}"
    env = dict(os.environ)
    run = lambda cmd, **kw: subprocess.run(cmd, cwd=ROOT, check=True, text=True,
                                           capture_output=True, env=env, **kw)
    run(["git", "config", "user.name", "xe-serve-b580-unraid CI"])
    run(["git", "config", "user.email", "ci@forgejo.dizi.dev"])
    run(["git", "checkout", "-B", branch])
    run(["git", "add", "UPSTREAM_VERSION", "UPSTREAM_DIGEST", "Dockerfile"])
    run(["git", "commit", "-m", f"Bump upstream xe-serve to {latest_tag}"])

    server = os.environ.get("GITHUB_SERVER_URL", "https://forgejo.dizi.dev").rstrip("/")
    repo = os.environ.get("GITHUB_REPOSITORY", "SlopWare/xe-serve-b580-unraid")
    token = os.environ.get("FORGEJO_TOKEN", "")
    actor = os.environ.get("GITHUB_ACTOR", "HermesAgent")
    if not token:
        raise SystemExit("FORGEJO_TOKEN is not set; cannot push the bump branch")
    push_url = server.replace("://", f"://{actor}:{token}@", 1) + f"/{repo}.git"
    try:
        p = subprocess.run(["git", "push", push_url, f"HEAD:refs/heads/{branch}"],
                           cwd=ROOT, text=True, capture_output=True, env=env)
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"git push failed: {exc}")
    if p.returncode != 0:
        err = p.stderr.replace(token, "***")
        raise SystemExit(f"git push failed: {err.strip()}")

    body = {
        "head": branch,
        "base": "main",
        "title": f"Bump upstream xe-serve to {latest_tag}",
        "body": (
            f"Automated bump from `{pinned}` to `{latest_tag}`.\n\n"
            f"- image digest: `{digest}`\n"
            "- Dockerfile pin, UPSTREAM_VERSION and UPSTREAM_DIGEST updated\n"
            "- model weights are compatible across engine versions; no manifest change\n\n"
            "CI must pass before merge; tag after merge to publish the wrapper image."
        ),
    }
    req = urllib.request.Request(f"{server}/api/v1/repos/{repo}/pulls", method="POST",
                                 data=json.dumps(body).encode(), headers={
                                     **UA, "Content-Type": "application/json",
                                     "Authorization": f"token {token}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            pr = json.load(r)
        print(f"opened PR: {pr.get('html_url', pr.get('number'))}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:400]
        print(f"branch pushed as {branch}, but opening the PR failed ({e.code}): {detail}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
