#!/usr/bin/env python3
"""Static checks for the template XML, manifest shape, Dockerfile pin and icon."""
from __future__ import annotations

import re
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "template" / "xe-serve-b580.xml"
ICON = ROOT / "template" / "xe-serve-b580-icon.png"
MANIFEST = ROOT / "models.manifest.tsv"
DOCKERFILE = ROOT / "Dockerfile"

EXPECTED_BASE = "https://raw.githubusercontent.com/DiziWizi/unraid-templates/main"
REQUIRED_TAGS = ["Name", "Repository", "Registry", "Network", "Privileged", "Support", "Project",
                 "Overview", "Category", "TemplateURL", "Icon", "ReadMe", "Requires", "ExtraParams"]


def check_template() -> list[str]:
    errs: list[str] = []
    root = ET.parse(TEMPLATE).getroot()
    if root.tag != "Container" or root.attrib.get("version") != "2":
        errs.append("template root must be <Container version=\"2\">")
    tags = {child.tag: (child.text or "").strip() for child in root}
    for t in REQUIRED_TAGS:
        if not tags.get(t):
            errs.append(f"missing or empty <{t}>")
    for forbidden in ("Date", "DateInstalled", "Networking", "Data", "Environment"):
        if root.find(forbidden) is not None:
            errs.append(f"legacy/forbidden tag <{forbidden}> present")
    if not tags.get("TemplateURL", "").startswith(EXPECTED_BASE + "/templates/"):
        errs.append("TemplateURL must be the raw GitHub template URL")
    if not tags.get("Icon", "").startswith(EXPECTED_BASE + "/"):
        errs.append("Icon must be the raw GitHub URL")
    if not tags.get("ReadMe", "").startswith(EXPECTED_BASE + "/docs/apps/"):
        errs.append("ReadMe must be the raw GitHub app doc URL")
    repo = tags.get("Repository", "")
    if repo != "ghcr.io/diziwizi/xe-serve-b580-unraid:latest":
        errs.append(f"unexpected Repository: {repo}")
    if "&" in ET.tostring(root, encoding="unicode"):
        # ElementTree escapes & as &amp; when serialising, so a raw & would only
        # appear inside parsed text; this is a heuristic on the raw file instead.
        pass
    raw = TEMPLATE.read_text(encoding="utf-8")
    if re.search(r"&(?!(amp|lt|gt|quot|apos);)", raw):
        errs.append("unescaped & in template XML")

    configs = root.findall("Config")
    names = set()
    targets = set()
    if not configs:
        errs.append("no <Config> entries")
    for c in configs:
        a = c.attrib
        for attr in ("Name", "Target", "Type", "Default"):
            if attr not in a:
                errs.append(f"Config {a.get('Name', '?')!r} missing {attr}")
        if a.get("Name") in names:
            errs.append(f"duplicate Config Name {a.get('Name')}")
        names.add(a.get("Name"))
        key = (a.get("Type"), a.get("Target"))
        if key in targets:
            errs.append(f"duplicate Config {key}")
        targets.add(key)
        if a.get("Type") == "Variable":
            default = a.get("Default", "")
            text = (c.text or "").strip()
            options = default.split("|")
            if text not in options:
                errs.append(f"Config {a.get('Name')}: text {text!r} not in Default options {options}")
            if len(options) == 1 and text != options[0]:
                errs.append(f"Config {a.get('Name')}: default mismatch")
        if a.get("Type") == "Path" and (c.text or "").strip() == "":
            errs.append(f"Path {a.get('Name')} has no host path value")
        if a.get("Type") == "Path" and "/mnt/user" in (c.text or ""):
            errs.append(f"Path {a.get('Name')} must not default to /mnt/user (shfs)")
    ep = tags.get("ExtraParams", "")
    for needle in ("--device=/dev/dri", "--ulimit memlock=-1:-1", "--init", "--log-opt max-size=10m"):
        if needle not in ep:
            errs.append(f"ExtraParams missing {needle}")
    if tags.get("Privileged", "").lower() == "true":
        errs.append("Privileged must be false")
    return errs


def check_manifest() -> list[str]:
    errs: list[str] = []
    lines = MANIFEST.read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != ["group", "repo", "revision", "path", "dest", "bytes", "sha256"]:
        errs.append("manifest header mismatch")
    groups = set()
    for i, line in enumerate(lines[1:], 2):
        p = line.split("\t")
        if len(p) != 7:
            errs.append(f"manifest line {i}: {len(p)} columns")
            continue
        groups.add(p[0])
        if not re.fullmatch(r"[0-9a-f]{40}", p[2]):
            errs.append(f"manifest line {i}: revision not a commit sha")
        if not p[5].isdigit():
            errs.append(f"manifest line {i}: bytes not numeric")
        if p[6] != "-" and not re.fullmatch(r"[0-9a-f]{64}", p[6]):
            errs.append(f"manifest line {i}: sha256 malformed")
        if p[3] == "ngram_embedding.safetensors":
            errs.append(f"manifest line {i}: bundled ngram_embedding must be excluded")
        if p[4].startswith("/") or ".." in p[4].split("/"):
            errs.append(f"manifest line {i}: unsafe dest path")
    for g in ("exl3-3.65", "exl3-3.17", "exl3-4.17", "ple-lm4", "ple-int8", "mtp", "vision"):
        if g not in groups:
            errs.append(f"manifest missing group {g}")
    return errs


def check_dockerfile() -> list[str]:
    errs: list[str] = []
    text = DOCKERFILE.read_text(encoding="utf-8")
    if not re.search(r"FROM \$\{UPSTREAM_IMAGE\}|FROM ghcr\.io/sergiiob/xe-serve:v[^@\s]+@sha256:[0-9a-f]{64}", text):
        errs.append("Dockerfile must pin the upstream image by digest")
    if "USER root" not in text:
        errs.append("Dockerfile must switch to USER root")
    if 'ENTRYPOINT ["/opt/xe-serve-unraid/entrypoint.sh"]' not in text:
        errs.append("Dockerfile entrypoint missing")
    if "CMD []" not in text:
        errs.append("Dockerfile must clear the inherited CMD (CMD [])")
    if "start-period=14400s" not in text:
        errs.append("healthcheck start-period must be 14400s (4 h grace for the first-run download)")
    arg = re.search(r"ARG UPSTREAM_IMAGE=ghcr\.io/sergiiob/xe-serve:(v[0-9.]+)@sha256:([0-9a-f]{64})", text)
    if not arg:
        errs.append("Dockerfile UPSTREAM_IMAGE ARG missing/invalid")
    else:
        ver = (ROOT / "UPSTREAM_VERSION").read_text().strip()
        dig = (ROOT / "UPSTREAM_DIGEST").read_text().strip()
        if arg.group(1) != ver:
            errs.append(f"Dockerfile version {arg.group(1)} != UPSTREAM_VERSION {ver}")
        if "sha256:" + arg.group(2) != dig:
            errs.append("Dockerfile digest != UPSTREAM_DIGEST")
    return errs


def check_icon() -> list[str]:
    errs: list[str] = []
    if not ICON.exists():
        return ["template/xe-serve-b580-icon.png missing"]
    data = ICON.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return ["icon is not a PNG"]
    w, h = struct.unpack(">II", data[16:24])
    if (w, h) != (256, 256):
        errs.append(f"icon must be 256x256, got {w}x{h}")
    return errs


def main() -> int:
    errs = check_template() + check_manifest() + check_dockerfile() + check_icon()
    if errs:
        print("static checks FAILED:", file=sys.stderr)
        for e in errs:
            print(" -", e, file=sys.stderr)
        return 1
    print("static checks OK (template, manifest, Dockerfile pin, icon)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
