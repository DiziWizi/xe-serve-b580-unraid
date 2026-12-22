#!/usr/bin/env python3
"""Verify models.manifest.tsv against the live Hugging Face API.

Fails when any row's size or sha256 differs from the pinned commit, when a
pinned file vanished, or when a new non-excluded file appeared in a pinned
model revision. Re-run tools/gen_manifest.py only deliberately.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_manifest import GROUPS, sha256_of, tree  # noqa: E402

MANIFEST = Path(__file__).resolve().parent.parent / "models.manifest.tsv"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def load_manifest() -> list[list[str]]:
    rows = []
    for i, line in enumerate(MANIFEST.read_text(encoding="utf-8").splitlines()):
        if i == 0:
            if line.split("\t") != ["group", "repo", "revision", "path", "dest", "bytes", "sha256"]:
                raise SystemExit("manifest header mismatch")
            continue
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != 7:
            raise SystemExit(f"manifest row {i + 1}: expected 7 columns, got {len(parts)}")
        rows.append(parts)
    return rows


def main() -> int:
    rows = load_manifest()
    errors: list[str] = []

    # 1. Revisions are pinned commit SHAs, and match GROUPS.
    spec_by_group = {g["group"]: g for g in GROUPS}
    for group, spec in spec_by_group.items():
        if not SHA_RE.match(spec["revision"]):
            errors.append(f"spec {group}: revision {spec['revision']} is not a 40-char commit sha")
        grows = [r for r in rows if r[0] == group]
        if not grows:
            errors.append(f"manifest has no rows for group {group}")
        for r in grows:
            if r[2] != spec["revision"]:
                errors.append(f"{group}: manifest revision {r[2]} != pinned {spec['revision']}")

    # 2. Each manifest row matches the HF tree at the pinned revision.
    cache: dict[tuple[str, str], dict[str, dict]] = {}
    for r in rows:
        group, repo, rev, path, dest, size, sha = r
        key = (repo, rev)
        if key not in cache:
            cache[key] = {e["path"]: e for e in tree(repo, rev) if e.get("type") == "file"}
        e = cache[key].get(path)
        if e is None:
            errors.append(f"{group}: {path} not found in {repo}@{rev}")
            continue
        if str(int(e["size"])) != size:
            errors.append(f"{group}: {path} size {size} != {int(e['size'])}")
        if sha256_of(e) != sha:
            errors.append(f"{group}: {path} sha256 {sha} != {sha256_of(e)}")

    # 3. No non-excluded file in a full-repo group is missing from the manifest.
    listed = {(r[0], r[3]) for r in rows}
    for spec in GROUPS:
        if "exclude" not in spec:
            continue
        key = (spec["repo"], spec["revision"])
        if key not in cache:
            cache[key] = {e["path"]: e for e in tree(*key) if e.get("type") == "file"}
        for path in cache[key]:
            if path in spec["exclude"]:
                continue
            if (spec["group"], path) not in listed:
                errors.append(f"{spec['group']}: tree file {path} missing from manifest (run gen_manifest.py)")

    if errors:
        print("manifest verification FAILED:", file=sys.stderr)
        for e in errors:
            print(" -", e, file=sys.stderr)
        return 1
    total = sum(int(r[5]) for r in rows)
    print(f"manifest OK: {len(rows)} files, {total / 1e9:.2f} GB total, revisions pinned")
    return 0


if __name__ == "__main__":
    sys.exit(main())
