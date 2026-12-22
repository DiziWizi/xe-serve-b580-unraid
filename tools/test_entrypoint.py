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
    expect(ts, "--kv-quant", "int4", "default")
    expect(ts, "--max-seq", "262144", "default")
    expect(ts, "--mtp-weights", "/models/PLE/qwen4_mtp_1207_xebit4.safetensors", "default")
    expect(ts, "--mtp-k", "3", "default")
    expect(ts, "--host", "0.0.0.0", "default")
    expect(ts, "--port", "8000", "default")
    expect(ts, "--vision", "/models/PLE/qwen4_vision.safetensors", "default vision on")
    expect(ts, "--vision-residency", "ram", "default vision on")
    assert "--no-vision" not in ts
    assert "--prefix-cache" in ts
    expect(ts, "--ngram-cache-mb", "2048", "default")
    expect(ts, "--served-model-name", "qwen4", "default")
    expect(ts, "--thinking-token-budget", "8192", "default")
    expect(ts, "--prefix-cache-mb", "4096", "default")
    expect(ts, "--prefix-cache-system-map", "2", "default")
    expect(ts, "--prefix-cache-nvme-dir", "/data/prefix", "default")
    expect(ts, "--prefix-cache-nvme-gb", "32", "default")
    for absent in ("--reasoning-effort", "--no-think", "--log-requests", "--max-concurrent",
                   "--prefill-layer-slice"):
        assert absent not in ts, absent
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

    # Vision off (explicit override).
    ts = tokens(run({"XES_VISION": "false"}))
    assert "--no-vision" in ts and "--vision" not in ts

    # Agent / prefix-cache / observability knobs.
    ts = tokens(run({
        "XES_SERVED_MODEL_NAME": "qwen4-local", "XES_REASONING_EFFORT": "high",
        "XES_THINKING_BUDGET": "4096", "XES_PREFIX_CACHE_MB": "4096",
        "XES_PREFIX_SYSTEM_MAP": "2", "XES_PREFIX_NVME": "true", "XES_PREFIX_NVME_GB": "64",
        "XES_NGRAM_CACHE_MB": "2048", "XES_MAX_CONCURRENT": "2", "XES_LOG_REQUESTS": "true",
    }))
    expect(ts, "--served-model-name", "qwen4-local", "served-name")
    expect(ts, "--reasoning-effort", "high", "effort")
    expect(ts, "--thinking-token-budget", "4096", "budget")
    expect(ts, "--prefix-cache-mb", "4096", "prefix-ram")
    expect(ts, "--prefix-cache-system-map", "2", "system-map")
    expect(ts, "--prefix-cache-nvme-gb", "64", "nvme-gb")
    expect(ts, "--ngram-cache-mb", "2048", "ngram-cache")
    expect(ts, "--max-concurrent", "2", "max-conc 2")
    assert "--log-requests" in ts

    ts = tokens(run({"XES_REASONING_EFFORT": "off"}))
    assert "--no-think" in ts and "--reasoning-effort" not in ts

    # Long context coerces KV quant to int4 (int8/bf16 cannot fit on 12 GB).
    ts = tokens(run({"XES_MAX_SEQ": "262144", "XES_KV_QUANT": "int8"}))
    expect(ts, "--kv-quant", "int4", "coerce int8 -> int4")
    ts = tokens(run({"XES_MAX_SEQ": "196608", "XES_KV_QUANT": "bf16"}))
    expect(ts, "--kv-quant", "int4", "coerce bf16 -> int4")
    ts = tokens(run({"XES_MAX_SEQ": "131072", "XES_KV_QUANT": "int8"}))
    expect(ts, "--kv-quant", "int8", "no coercion below 196608")
    ts = tokens(run({"XES_MAX_SEQ": "524288"}))
    expect(ts, "--max-seq", "524288", "512K option")
    expect(ts, "--kv-quant", "int4", "512K int4")

    # 4.17 (16 GB+ cards).
    ts = tokens(run({"XES_MODEL": "4.17"}))
    expect(ts, "--model", "/models/Qwen4-35B-A3B-exl3-4.17", "4.17")
    expect(ts, "--moe-hot-profile", "/data/qwen4-exl3-4.17.xeh1", "4.17")

    # Optional knobs are omitted when disabled, present when set.
    ts = tokens(run({"XES_MAX_CONCURRENT": "2", "XES_PREFILL_SLICE": "2"}))
    expect(ts, "--max-concurrent", "2", "max-conc")
    expect(ts, "--prefill-layer-slice", "2", "slice")
    ts = tokens(run({"XES_PREFIX_NVME": "false"}))
    assert "--prefix-cache-nvme-dir" not in ts and "--prefix-cache-nvme-gb" not in ts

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
                {"XE_MOE_HOST_GB": "lots"}, {"XES_PLE_BIG": "maybe"}, {"XES_MTP_K": "9"},
                {"XES_MAX_CONCURRENT": "0"}, {"XES_MAX_CONCURRENT": "nine"}, {"XES_PREFILL_SLICE": "17"},
                {"XES_LOG_REQUESTS": "true"},  # needs max-concurrent >= 2
                {"XES_SERVED_MODEL_NAME": "bad name"},
                {"XES_REASONING_EFFORT": "max"}, {"XES_THINKING_BUDGET": "lots"},
                {"XES_PREFIX_CACHE_MB": "300000"}, {"XES_PREFIX_SYSTEM_MAP": "999"},
                {"XES_NGRAM_CACHE_MB": "8"}, {"XES_PREFIX_NVME_GB": "0"}):
        p = run(bad)
        assert p.returncode != 0, f"expected failure for {bad}"

    print("entrypoint argv tests OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
