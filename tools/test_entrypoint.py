#!/usr/bin/env python3
"""Golden argv tests for entrypoint.sh via XES_DRY_RUN=1 (no GPU, no downloads)."""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENTRY = ROOT / "entrypoint.sh"


def run(env_extra: dict[str, str] | None = None):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "XES_DRY_RUN": "1"}
    env.update(env_extra or {})
    p = subprocess.run(["bash", str(ENTRY)], env=env, capture_output=True, text=True, timeout=30)
    return p


def tokens(p) -> list[str]:
    assert p.returncode == 0, f"entrypoint failed ({p.returncode}): {p.stderr}"
    return shlex.split(p.stdout.strip())


def pair(ts: list[str], flag: str) -> str:
    i = ts.index(flag)
    return ts[i + 1]


def expect(ts: list[str], flag: str, value: str, label: str) -> None:
    got = pair(ts, flag)
    assert got == value, f"{label}: {flag} expected {value!r}, got {got!r}"


def main() -> int:
    # Defaults (B580 recipe).
    ts = tokens(run())
    assert ts[:2] == ["xe-serve", "serve"], ts[:2]
    expect(ts, "--model", "/models/Qwen4-35B-A3B-exl3-3.65", "default")
    expect(ts, "--ngram-table", "/models/PLE/ngram_lm4_row128.bin", "default")
    expect(ts, "--ngram-residency", "nvme", "default")
    expect(ts, "--moe-cache-slots", "auto", "default")
    expect(ts, "--moe-host-gb", "14", "default")
    expect(ts, "--moe-hot-profile", "/data/qwen4-exl3-3.65.xeh1", "default")
    expect(ts, "--kv-quant", "int8", "default")
    expect(ts, "--max-seq", "131072", "default")
    expect(ts, "--mtp-weights", "/models/PLE/qwen4_mtp_1207_xebit4.safetensors", "default")
    expect(ts, "--mtp-k", "2", "default")
    expect(ts, "--host", "0.0.0.0", "default")
    expect(ts, "--port", "8000", "default")
    assert "--no-vision" in ts and "--vision" not in ts
    assert "--prefix-cache" in ts
    assert "--no-mtp" not in ts
    assert "--api-key" not in ts

    # 3.17 model + custom paths.
    ts = tokens(run({"XES_MODEL": "3.17", "XES_MODELS_DIR": "/mnt/cache/m", "XES_DATA_DIR": "/data2", "XES_PORT": "8088"}))
    expect(ts, "--model", "/mnt/cache/m/Qwen4-35B-A3B-exl3-3.17", "3.17")
    expect(ts, "--moe-hot-profile", "/data2/qwen4-exl3-3.17.xeh1", "3.17")
    expect(ts, "--port", "8088", "port")
    expect(ts, "--ngram-table", "/mnt/cache/m/PLE/ngram_lm4_row128.bin", "3.17")

    # INT8 PLE + RAM residency toggle.
    ts = tokens(run({"XES_PLE_BIG": "true"}))
    expect(ts, "--ngram-table", "/models/PLE/ngram_int8_row128.bin", "ple-big")
    expect(ts, "--ngram-residency", "ram", "ple-big")

    # Vision on.
    ts = tokens(run({"XES_VISION": "true"}))
    assert "--vision" in ts and "--no-vision" not in ts
    expect(ts, "--vision-residency", "ram", "vision")

    # MTP off.
    ts = tokens(run({"XES_MTP_K": "0"}))
    assert "--no-mtp" in ts and "--mtp-weights" not in ts and "--mtp-k" not in ts

    # Auto profile.
    ts = tokens(run({"XES_AUTO": "true"}))
    assert ts[:2] == ["xe-serve", "run"], ts[:2]

    # API key stays out of argv (passed via XE_API_KEY env).
    ts = tokens(run({"XES_API_KEY": "super-secret-value"}))
    assert "super-secret-value" not in ts and "--api-key" not in ts

    # Extra args appended verbatim.
    ts = tokens(run({"XES_EXTRA_ARGS": "--prefill-layer-slice 2 --prefill-chunk 4096"}))
    assert ts[-4:] == ["--prefill-layer-slice", "2", "--prefill-chunk", "4096"], ts[-4:]

    # moe-host-gb auto allowed.
    ts = tokens(run({"XE_MOE_HOST_GB": "auto"}))
    expect(ts, "--moe-host-gb", "auto", "moe-auto")

    # Invalid values fail closed.
    for bad in ({"XES_MODEL": "9"}, {"XES_KV_QUANT": "fp8"}, {"XES_MAX_SEQ": "12"},
                {"XE_MOE_HOST_GB": "lots"}, {"XES_PLE_BIG": "maybe"}, {"XES_MTP_K": "9"}):
        p = run(bad)
        assert p.returncode != 0, f"expected failure for {bad}"

    print("entrypoint argv tests OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
