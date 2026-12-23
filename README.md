# xe-serve-b580-unraid

Thin Unraid wrapper image + template for running **Qwen4-35B-A3B** on an **Intel Arc B580** with
[xe-serve](https://github.com/SergiioB/xe-serve) (a native Level-Zero engine for Battlemage).

The upstream image is a binary plus flags: no model downloader, no shell tooling, non-root user. This
wrapper adds the Unraid ergonomics:

- **First-start provisioning** — downloads the pinned Hugging Face files (EXL3 3.65 or 3.17 decoder,
  PLE table, MTP sidecar, vision sidecar; ~29.6 GB default) into `/models`, resumable and SHA-256 verified
  (large files) / size-verified (small configs). Re-starts skip everything via `.ok` markers.
- **Template env → argv** — the Unraid template fields map to the tested Arc B580 recipe
  (`--moe-host-gb 14`, `--ngram-residency nvme`, int4 KV, 256K context, MTP depth 3, vision on).
- **Vision sidecar** — `XES_VISION` defaults to `true`; it downloads the BF16 Qwen4 ViT sidecar
  (`qwen4_vision.safetensors`, 852 MiB from `SergiioB/Qwen4-35B-A3B-XeBit4.3`) and passes
  `--vision <path> --vision-residency ram`; the EXL3 checkpoint's embedded F16 vision is refused by
  the engine, so the sidecar is required.
- **EXL3 4.17 option** — `XES_MODEL=4.17` for 16 GB+ Battlemage cards (Pro B50/B60/B65/B70).
- **Pre-seed / verify only** — `XES_DOWNLOAD_ONLY=true` provisions and checks the selected files,
  then exits 0 without starting the engine.
- **Preflight** — checks free space, GPU visibility (`xe-serve --list-devices`), FUSE paths, RAM
  headroom for pinned experts, 192K+ context vs KV quant; logs `xe-serve doctor`.
- **Passthrough** — `docker run <image> --version | --list-devices | doctor --json ...` goes straight
  to the engine.

Base image: `ghcr.io/sergiiob/xe-serve:v0.18.0@sha256:472c2b59…` (pinned, see `UPSTREAM_DIGEST`).
Model revisions are pinned by commit SHA in `models.manifest.tsv` (generated/verified by
`tools/gen_manifest.py` / `tools/verify_manifest.py`).

## Image

- GHCR (public, what the template uses): `ghcr.io/diziwizi/xe-serve-b580-unraid:latest`
- Forgejo registry: `forgejo.dizi.dev/slopware/xe-serve-b580-unraid:latest`

## Install on Unraid

Use the template from [DiziWizi/unraid-templates](https://github.com/DiziWizi/unraid-templates)
(`templates/xe-serve-b580.xml`) — install via Community Apps, or save the XML to
`/boot/config/plugins/dockerMan/templates-user/xe-serve-b580.xml` and pick it under
**Docker → Add Container → Template**.

Requirements: Intel Arc Battlemage GPU on the `xe` kernel driver (Unraid 7.4+ / kernel 6.18+), ReBAR
enabled, a NVMe pool path for the **Models** field (never `/mnt/user`), ≥18 GiB free RAM for the
default 14 GiB MoE host tier, and ~29 GB free disk.

## docker run (no template)

```bash
docker run -d --name xe-serve-b580 --restart unless-stopped \
  --device=/dev/dri --ulimit memlock=-1:-1 --init \
  -v /mnt/cache/appdata/xe-serve-b580/models:/models \
  -v /mnt/cache/appdata/xe-serve-b580/data:/data \
  -p 8000:8000 \
  ghcr.io/diziwizi/xe-serve-b580-unraid:latest
```

The entrypoint downloads the weights on first start (watch `docker logs -f xe-serve-b580`), then
serves on port 8000 (`/health`, `/v1/chat/completions`, `/v1/messages`).

## Environment variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `XES_MODEL` | `3.65` | `3.65`, `3.17` or `4.17` — EXL3 checkpoint (group `exl3-<ver>` in the manifest); 4.17 needs a 16 GB+ card |
| `XES_PLE_BIG` | `false` | `false` = LM4 PLE table streamed from NVMe; `true` = INT8 table pinned in RAM |
| `XE_MOE_HOST_GB` | `14` | GiB of routed experts pinned in host RAM, or `auto` |
| `XES_MAX_SEQ` | `262144` | Context length (4096..1048576); 524288 is the 512K option; values >= 196608 force KV quant int4 |
| `XES_KV_QUANT` | `int4` | `int4`, `int8` or `bf16` KV/state cache (int8 ~10.7 KiB/token, int4 ~5.35 KiB/token); forced to int4 at context >= 196608 |
| `XES_MTP_K` | `3` | MTP speculative depth (0 disables, 1..7) |
| `XES_VISION` | `true` | Image/video input; downloads the 852 MiB BF16 sidecar and passes `--vision <path> --vision-residency ram` |
| `XES_MAX_CONCURRENT` | `1` | Concurrent request slots (1..8); values > 1 add `--max-concurrent N` |
| `XES_PREFILL_SLICE` | `0` | 0 = engine default; > 0 adds `--prefill-layer-slice N` |
| `XES_PREFIX_NVME` | `true` | `true` adds `--prefix-cache-nvme-dir /data/prefix` and `--prefix-cache-nvme-gb` (persistent prefix cache) |
| `XES_PREFIX_NVME_GB` | `32` | Shared GiB cap for the NVMe prefix cache (1..4096) |
| `XES_PREFIX_CACHE_MB` | `4096` | Tier-2 host-RAM prefix-cache budget: `auto` or 0..262144 MB (adds `--prefix-cache-mb`) |
| `XES_PREFIX_SYSTEM_MAP` | `2` | Pin up to N system-prompt base snapshots in Tier-2 RAM (0..256; adds `--prefix-cache-system-map` when > 0) |
| `XES_NGRAM_CACHE_MB` | `2048` | PLE table row cache in MB (16..16384; `--ngram-cache-mb`) |
| `XES_SERVED_MODEL_NAME` | `qwen4` | Model id advertised by `/v1/models` and echoed in responses (`--served-model-name`) |
| `XES_REASONING_EFFORT` | `default` | `default`, `low`, `medium`, `high`, `xhigh` or `off` (`--reasoning-effort`; `off` = `--no-think`) |
| `XES_THINKING_BUDGET` | `8192` | Integer thinking-token cap (`--thinking-token-budget`), or `unset` to pass nothing |
| `XES_LOG_REQUESTS` | `false` | `true` adds `--log-requests`; requires `XES_MAX_CONCURRENT` >= 2 |
| `XES_AUTO` | `false` | Run `xe-serve run` (auto profile) instead of the pinned recipe |
| `XES_DOWNLOAD` | `true` | `false` = skip downloads, require pre-seeded `/models` |
| `XES_DOWNLOAD_ONLY` | `false` | `true` = provision + verify the selected files, then exit 0 without starting the engine |
| `XES_HF_BASE` | `https://huggingface.co` | Hugging Face endpoint override (mirrors, tests) |
| `XES_API_KEY` | (empty) | Optional API bearer key — exported as `XE_API_KEY`, never on argv |
| `XES_EXTRA_ARGS` | (empty) | Extra flags appended to the engine command line |
| `XE_HC_G32` | `0` | Gated hyper-connection grouping for MTP (+5% on native B580) |
| `HF_TOKEN` | (empty) | Optional Hugging Face token for rate limits |
| `XES_MODELS_DIR` / `XES_DATA_DIR` / `XES_PORT` | `/models` / `/data` / `8000` | Container-side paths/port |
| `XES_DRY_RUN` | `0` | `1` prints the engine argv (no downloads, no GPU access) and exits |

Expected `/models` layout: `Qwen4-35B-A3B-exl3-{3.65,3.17,4.17}/…`, `PLE/ngram_*_row128.bin`,
`PLE/qwen4_mtp_1207_xebit4.safetensors`, and (only when Vision is on) `PLE/qwen4_vision.safetensors`
(see `models.manifest.tsv` `dest` column). Default download: EXL3 3.65 + LM4 PLE + MTP + vision = 29.60 GB (28.71 GB with `XES_VISION=false`).

## Development & CI

```bash
bash -n entrypoint.sh
python3 tools/check_static.py        # template XML, manifest, Dockerfile pin, icon
python3 tools/test_entrypoint.py     # golden argv matrix via XES_DRY_RUN=1
python3 tools/test_provisioning.py   # local-fixture download/resume/verify/download-only tests (no weights)
python3 tools/verify_manifest.py     # re-check pinned HF files/sizes/sha256
python3 tools/gen_manifest.py        # regenerate manifest (deliberate bumps only)
python3 tools/upstream_watch.py --dry-run
```

Forgejo workflows (`.forgejo/workflows`): `ci.yml` (static checks, manifest verification, image
build and smoke), `release.yml` (tag → Forgejo release with template/icon/manifest/checksums +
image push), `upstream-watch.yml` (daily PR when xe-serve releases), and `deps.yml` (weekly
Mondays 03:17 UTC plus manual dispatch, ADR 0001: bumps the pinned upstream xe-serve image when a
newer release exists, runs the full validation, audits the pinned upstream image with pinned Trivy
v0.77.0, then opens/updates a `deps/weekly` PR or a tracking issue; releases stay manual). The
GitHub mirror also has `.github/workflows/ghcr.yml` to publish the GHCR image on tag pushes. The
GitHub mirror is kept in sync by a Forgejo push mirror (branches and tags, sync on commit), so push
to Forgejo only.
Repo secrets expected in Forgejo: `RELEASE_TOKEN` (also registry login token), `REGISTRY_USERNAME`,
`DEPS_TOKEN` (optional, repo-write token for the weekly dependency PR/issue; falls back to
`RELEASE_TOKEN`), and optionally `GHCR_TOKEN` and `GHCR_USERNAME`.

Note: CI runners have no Intel GPU — the GPU smoke test is manual (see the app doc: `doctor`, `/health`,
one prompt, and the decode tok/s in the request log). Never claim a GPU step ran in CI.

## License

Apache-2.0 (see `LICENSE`). Includes software from xe-serve (Copyright 2026 SergiioB and
contributors) — attribution kept in `NOTICE`. Model weights come from their Hugging Face repos
(Apache-2.0); the template/docs live in `DiziWizi/unraid-templates` (MIT).
