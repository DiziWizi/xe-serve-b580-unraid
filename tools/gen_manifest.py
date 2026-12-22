#!/usr/bin/env python3
"""Generate models.manifest.tsv from the Hugging Face API.

Each row: group, repo, revision, path, dest, bytes, sha256
  - revision is the repo commit SHA (immutable; branch/tag names move)
  - sha256 is the LFS object id (HF's SHA-256 of the file) for LFS files,
    '-' for small non-LFS files (size is still verified by the entrypoint)
  - files are downloaded from
      https://huggingface.co/<repo>/resolve/<revision>/<path>?download=true

Run: python3 tools/gen_manifest.py [--out models.manifest.tsv]
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

UA = {"User-Agent": "xe-serve-b580-unraid-manifest/1"}

# Pinned definitions. Bump a revision only deliberately (and re-run CI).
GROUPS: list[dict] = [
    {
        "group": "exl3-3.65",
        "repo": "turboderp/Qwen4-35B-A3B-exl3",
        "revision": "7617b0a133ab84a0b96ea77c9d4c3c23305059e7",  # 3.65bpw_h5_ng8
        "revision_label": "3.65bpw_h5_ng8",
        "dest_dir": "Qwen4-35B-A3B-exl3-3.65",
        "exclude": {"ngram_embedding.safetensors", ".gitattributes"},
    },
    {
        "group": "exl3-3.17",
        "repo": "turboderp/Qwen4-35B-A3B-exl3",
        "revision": "ee2ff78cfe159758c40a603f5edb2d072c4288f8",  # 3.17bpw_h4_ng8
        "revision_label": "3.17bpw_h4_ng8",
        "dest_dir": "Qwen4-35B-A3B-exl3-3.17",
        "exclude": {"ngram_embedding.safetensors", ".gitattributes"},
    },
    {
        "group": "exl3-4.17",
        "repo": "turboderp/Qwen4-35B-A3B-exl3",
        "revision": "daa9b5fc34816312ed38e4e3602c59fc47a597d7",  # 4.17bpw_h5_ng8
        "revision_label": "4.17bpw_h5_ng8",
        "dest_dir": "Qwen4-35B-A3B-exl3-4.17",
        "exclude": {"ngram_embedding.safetensors", ".gitattributes"},
    },
    {
        "group": "ple-lm4",
        "repo": "SergiioB/Qwen4-35B-A3B-PLE",
        "revision": "7bccf9854a0c670cd7e57d70567c0c19d7538c52",  # main
        "revision_label": "main",
        "files": {"ngram_lm4_row128.bin": "PLE/ngram_lm4_row128.bin"},
    },
    {
        "group": "ple-int8",
        "repo": "SergiioB/Qwen4-35B-A3B-PLE",
        "revision": "7bccf9854a0c670cd7e57d70567c0c19d7538c52",  # main
        "revision_label": "main",
        "files": {"ngram_int8_row128.bin": "PLE/ngram_int8_row128.bin"},
    },
    {
        "group": "mtp",
        "repo": "SergiioB/Qwen4-35B-A3B-PLE",
        "revision": "7bccf9854a0c670cd7e57d70567c0c19d7538c52",  # main
        "revision_label": "main",
        "files": {"qwen4_mtp_1207_xebit4.safetensors": "PLE/qwen4_mtp_1207_xebit4.safetensors"},
    },
    {
        # BF16 Qwen4 ViT sidecar (851.8 MiB). EXL3 repos embed F16 vision, which
        # xe-serve auto-disables; --vision needs this BF16 file.
        "group": "vision",
        "repo": "SergiioB/Qwen4-35B-A3B-XeBit4.3",
        "revision": "fd9c13e7ea2dc71dc35f168ac088e2ede25e82c9",  # main
        "revision_label": "main",
        "files": {"qwen4_vision.safetensors": "PLE/qwen4_vision.safetensors"},
    },
]


def api_json(url: str):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)


def tree(repo: str, revision: str) -> list[dict]:
    url = f"https://huggingface.co/api/models/{repo}/tree/{revision}?recursive=true&expand=true"
    data = api_json(url)
    if not isinstance(data, list):
        raise SystemExit(f"unexpected HF API response for {repo}@{revision}: {data!r}")
    return data


def sha256_of(entry: dict) -> str:
    lfs = entry.get("lfs") or {}
    oid = lfs.get("oid")
    if oid:
        return oid
    return "-"


def rows_for_group(spec: dict) -> list[tuple]:
    entries = tree(spec["repo"], spec["revision"])
    by_path = {e["path"]: e for e in entries if e.get("type") == "file"}
    rows: list[tuple] = []
    if "files" in spec:
        for src, dest in spec["files"].items():
            if src not in by_path:
                raise SystemExit(f"missing file {src} in {spec['repo']}@{spec['revision']}")
            e = by_path[src]
            rows.append((spec["group"], spec["repo"], spec["revision"], src, dest,
                         int(e["size"]), sha256_of(e)))
        return rows

    dest_dir = spec["dest_dir"]
    exclude = spec.get("exclude", set())
    for path in sorted(by_path):
        if path in exclude:
            continue
        e = by_path[path]
        rows.append((spec["group"], spec["repo"], spec["revision"], path,
                     f"{dest_dir}/{path}", int(e["size"]), sha256_of(e)))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="models.manifest.tsv")
    args = ap.parse_args()

    lines = ["group\trepo\trevision\tpath\tdest\tbytes\tsha256"]
    totals: dict[str, int] = {}
    for spec in GROUPS:
        rows = rows_for_group(spec)
        for r in rows:
            lines.append("\t".join(str(x) for x in r))
            totals[r[0]] = totals.get(r[0], 0) + r[5]
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    for g, b in totals.items():
        print(f"{g}: {b / 1e9:.2f} GB")
    print(f"wrote {args.out}: {len(lines) - 1} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
