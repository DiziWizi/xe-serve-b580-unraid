#!/usr/bin/env bash
# xe-serve-b580-unraid entrypoint.
#
# Provisions pinned Hugging Face weights into /models (resumable, SHA-256
# verified), builds the Arc B580 launch recipe from template env vars, then
# execs the upstream xe-serve engine. Uses only bash + curl + coreutils: the
# upstream image ships no Python.
set -Eeuo pipefail

MANIFEST="${XES_MANIFEST:-/opt/xe-serve-unraid/models.manifest.tsv}"
WRAPPER_VERSION="$(cat /opt/xe-serve-unraid/VERSION 2>/dev/null || echo unknown)"

log()  { printf '[%s] %s\n' "$(date -u +%FT%TZ)" "$*"; }
warn() { printf '[%s] WARN: %s\n' "$(date -u +%FT%TZ)" "$*" >&2; }
die()  { printf '[%s] ERROR: %s\n' "$(date -u +%FT%TZ)" "$*" >&2; exit 1; }

# Passthrough for engine subcommands: `docker run <image> --version`,
# `--list-devices`, `doctor --json`, `bench ...`.
if [ "$#" -gt 0 ]; then
  exec xe-serve "$@"
fi

# ---------------------------------------------------------------------------
# Settings (defaults live in the Dockerfile ENV; the Unraid template overrides)
# ---------------------------------------------------------------------------
PORT="${XES_PORT:-8000}"
MODELS_DIR="${XES_MODELS_DIR:-/models}"
DATA_DIR="${XES_DATA_DIR:-/data}"
MODEL_VER="${XES_MODEL:-3.65}"
PLE_BIG="${XES_PLE_BIG:-false}"
MOE_HOST_GB="${XE_MOE_HOST_GB:-14}"
MAX_SEQ="${XES_MAX_SEQ:-262144}"
KV_QUANT="${XES_KV_QUANT:-int4}"
MTP_K="${XES_MTP_K:-3}"
VISION="${XES_VISION:-true}"
DOWNLOAD="${XES_DOWNLOAD:-true}"
DOWNLOAD_ONLY="${XES_DOWNLOAD_ONLY:-false}"
AUTO_PROFILE="${XES_AUTO:-false}"
MAX_CONC="${XES_MAX_CONCURRENT:-1}"
PREFILL_SLICE="${XES_PREFILL_SLICE:-0}"
PREFIX_NVME="${XES_PREFIX_NVME:-false}"
SERVED_NAME="${XES_SERVED_MODEL_NAME:-qwen4}"
REASONING_EFFORT="${XES_REASONING_EFFORT:-default}"
THINKING_BUDGET="${XES_THINKING_BUDGET:-unset}"
PREFIX_CACHE_MB="${XES_PREFIX_CACHE_MB:-auto}"
PREFIX_SYSTEM_MAP="${XES_PREFIX_SYSTEM_MAP:-0}"
PREFIX_NVME_GB="${XES_PREFIX_NVME_GB:-32}"
NGRAM_CACHE_MB="${XES_NGRAM_CACHE_MB:-256}"
LOG_REQUESTS="${XES_LOG_REQUESTS:-false}"
API_KEY="${XES_API_KEY:-}"
EXTRA_ARGS="${XES_EXTRA_ARGS:-}"
HF_TOKEN="${HF_TOKEN:-${HUGGING_FACE_HUB_TOKEN:-}}"
HF_BASE="${XES_HF_BASE:-https://huggingface.co}"

norm_bool() {
  case "${1,,}" in
    true|1|yes|on) echo true ;;
    false|0|no|off) echo false ;;
    *) echo "$1" ;;
  esac
}
is_int() { [[ "$1" =~ ^[0-9]+$ ]]; }

# ---------------------------------------------------------------------------
# Validate
# ---------------------------------------------------------------------------
case "$MODEL_VER" in
  3.65|exl3-3.65) MODEL_VER="3.65" ;;
  3.17|exl3-3.17) MODEL_VER="3.17" ;;
  4.17|exl3-4.17) MODEL_VER="4.17" ;;
  *) die "XES_MODEL must be 3.65, 3.17 or 4.17 (got '$MODEL_VER')" ;;
esac

PLE_BIG="$(norm_bool "$PLE_BIG")"
VISION="$(norm_bool "$VISION")"
DOWNLOAD="$(norm_bool "$DOWNLOAD")"
DOWNLOAD_ONLY="$(norm_bool "$DOWNLOAD_ONLY")"
AUTO_PROFILE="$(norm_bool "$AUTO_PROFILE")"
PREFIX_NVME="$(norm_bool "$PREFIX_NVME")"
LOG_REQUESTS="$(norm_bool "$LOG_REQUESTS")"
for pair in "XES_PLE_BIG:$PLE_BIG" "XES_VISION:$VISION" "XES_DOWNLOAD:$DOWNLOAD" "XES_DOWNLOAD_ONLY:$DOWNLOAD_ONLY" "XES_AUTO:$AUTO_PROFILE" "XES_PREFIX_NVME:$PREFIX_NVME" "XES_LOG_REQUESTS:$LOG_REQUESTS"; do
  case "${pair#*:}" in true|false) ;; *) die "${pair%%:*} must be true or false (got '${pair#*:}')" ;; esac
done

if [ "$MOE_HOST_GB" != "auto" ]; then
  is_int "$MOE_HOST_GB" || die "XE_MOE_HOST_GB must be a whole number of GiB or 'auto' (got '$MOE_HOST_GB')"
  [ "$MOE_HOST_GB" -ge 1 ] || die "XE_MOE_HOST_GB must be >= 1"
fi
is_int "$MAX_SEQ" || die "XES_MAX_SEQ must be a whole number (got '$MAX_SEQ')"
[ "$MAX_SEQ" -ge 4096 ] && [ "$MAX_SEQ" -le 1048576 ] || die "XES_MAX_SEQ must be between 4096 and 1048576"
case "$KV_QUANT" in bf16|int8|int4) ;; *) die "XES_KV_QUANT must be bf16, int8 or int4 (got '$KV_QUANT')" ;; esac
is_int "$MTP_K" || die "XES_MTP_K must be a whole number (got '$MTP_K')"
[ "$MTP_K" -le 7 ] || die "XES_MTP_K must be 0..7"
is_int "$MAX_CONC" || die "XES_MAX_CONCURRENT must be a whole number (got '$MAX_CONC')"
[ "$MAX_CONC" -ge 1 ] && [ "$MAX_CONC" -le 8 ] || die "XES_MAX_CONCURRENT must be 1..8"
is_int "$PREFILL_SLICE" || die "XES_PREFILL_SLICE must be a whole number (got '$PREFILL_SLICE')"
[ "$PREFILL_SLICE" -le 16 ] || die "XES_PREFILL_SLICE must be 0..16"
if [ "$MAX_SEQ" -ge 196608 ] && [ "$KV_QUANT" != "int4" ]; then
  warn "XES_MAX_SEQ=${MAX_SEQ} needs KV quant int4 on a 12 GB B580; overriding XES_KV_QUANT=${KV_QUANT} -> int4"
  KV_QUANT="int4"
fi
if [ -z "$SERVED_NAME" ] || [[ "$SERVED_NAME" =~ [[:space:]] ]]; then
  die "XES_SERVED_MODEL_NAME must be non-empty and contain no whitespace (got '$SERVED_NAME')"
fi
case "$REASONING_EFFORT" in
  default|low|medium|high|xhigh|off) ;;
  *) die "XES_REASONING_EFFORT must be default, low, medium, high, xhigh or off (got '$REASONING_EFFORT')" ;;
esac
if [ "$THINKING_BUDGET" != "unset" ]; then
  is_int "$THINKING_BUDGET" || die "XES_THINKING_BUDGET must be 'unset' or a whole number (got '$THINKING_BUDGET')"
fi
if [ "$PREFIX_CACHE_MB" != "auto" ]; then
  is_int "$PREFIX_CACHE_MB" || die "XES_PREFIX_CACHE_MB must be 'auto' or a whole number (got '$PREFIX_CACHE_MB')"
  [ "$PREFIX_CACHE_MB" -le 262144 ] || die "XES_PREFIX_CACHE_MB must be 0..262144"
fi
is_int "$PREFIX_SYSTEM_MAP" || die "XES_PREFIX_SYSTEM_MAP must be a whole number (got '$PREFIX_SYSTEM_MAP')"
[ "$PREFIX_SYSTEM_MAP" -le 256 ] || die "XES_PREFIX_SYSTEM_MAP must be 0..256"
is_int "$PREFIX_NVME_GB" || die "XES_PREFIX_NVME_GB must be a whole number (got '$PREFIX_NVME_GB')"
{ [ "$PREFIX_NVME_GB" -ge 1 ] && [ "$PREFIX_NVME_GB" -le 4096 ]; } || die "XES_PREFIX_NVME_GB must be 1..4096"
is_int "$NGRAM_CACHE_MB" || die "XES_NGRAM_CACHE_MB must be a whole number (got '$NGRAM_CACHE_MB')"
{ [ "$NGRAM_CACHE_MB" -ge 16 ] && [ "$NGRAM_CACHE_MB" -le 16384 ]; } || die "XES_NGRAM_CACHE_MB must be 16..16384"
if [ "$LOG_REQUESTS" = true ] && [ "$MAX_CONC" -lt 2 ]; then
  die "XES_LOG_REQUESTS=true requires XES_MAX_CONCURRENT >= 2 (upstream --log-requests needs serve mode with at least 2 slots)"
fi
is_int "$PORT" || die "XES_PORT must be a whole number (got '$PORT')"

# ---------------------------------------------------------------------------
# Derived paths
# ---------------------------------------------------------------------------
MODEL_GROUP="exl3-${MODEL_VER}"
MODEL_DIR="${MODELS_DIR}/Qwen4-35B-A3B-exl3-${MODEL_VER}"
if [ "$PLE_BIG" = true ]; then
  PLE_GROUP="ple-int8"
  PLE_TABLE="${MODELS_DIR}/PLE/ngram_int8_row128.bin"
  PLE_RESIDENCY="ram"
  PLE_LABEL="INT8 + RAM"
else
  PLE_GROUP="ple-lm4"
  PLE_TABLE="${MODELS_DIR}/PLE/ngram_lm4_row128.bin"
  PLE_RESIDENCY="nvme"
  PLE_LABEL="LM4 + NVMe"
fi
MTP_WEIGHTS="${MODELS_DIR}/PLE/qwen4_mtp_1207_xebit4.safetensors"
VISION_PATH="${MODELS_DIR}/PLE/qwen4_vision.safetensors"
HOT_PROFILE="${DATA_DIR}/qwen4-exl3-${MODEL_VER}.xeh1"

# ---------------------------------------------------------------------------
# Build the engine command line
# ---------------------------------------------------------------------------
if [ "$AUTO_PROFILE" = true ]; then
  CMD=(xe-serve run)
else
  CMD=(xe-serve serve)
fi
ARGS=(
  --model "$MODEL_DIR"
  --ngram-table "$PLE_TABLE"
  --ngram-residency "$PLE_RESIDENCY"
  --ngram-cache-mb "$NGRAM_CACHE_MB"
  --moe-cache-slots auto
  --moe-host-gb "$MOE_HOST_GB"
  --moe-hot-profile "$HOT_PROFILE"
  --kv-quant "$KV_QUANT"
  --max-seq "$MAX_SEQ"
  --prefix-cache
  --served-model-name "$SERVED_NAME"
  --host 0.0.0.0
  --port "$PORT"
)
if [ "$MTP_K" -gt 0 ]; then
  ARGS+=(--mtp-weights "$MTP_WEIGHTS" --mtp-k "$MTP_K")
else
  ARGS+=(--no-mtp)
fi
if [ "$VISION" = true ]; then
  ARGS+=(--vision "$VISION_PATH" --vision-residency ram)
else
  ARGS+=(--no-vision)
fi
if [ "$MAX_CONC" -gt 1 ]; then
  ARGS+=(--max-concurrent "$MAX_CONC")
fi
if [ "$PREFILL_SLICE" -gt 0 ]; then
  ARGS+=(--prefill-layer-slice "$PREFILL_SLICE")
fi
if [ "$PREFIX_NVME" = true ]; then
  ARGS+=(--prefix-cache-nvme-dir "$DATA_DIR/prefix" --prefix-cache-nvme-gb "$PREFIX_NVME_GB")
fi
if [ "$REASONING_EFFORT" != default ]; then
  if [ "$REASONING_EFFORT" = off ]; then
    ARGS+=(--no-think)
  else
    ARGS+=(--reasoning-effort "$REASONING_EFFORT")
  fi
fi
if [ "$THINKING_BUDGET" != unset ]; then
  ARGS+=(--thinking-token-budget "$THINKING_BUDGET")
fi
if [ "$PREFIX_CACHE_MB" != auto ]; then
  ARGS+=(--prefix-cache-mb "$PREFIX_CACHE_MB")
fi
if [ "$PREFIX_SYSTEM_MAP" -gt 0 ]; then
  ARGS+=(--prefix-cache-system-map "$PREFIX_SYSTEM_MAP")
fi
if [ "$LOG_REQUESTS" = true ]; then
  ARGS+=(--log-requests)
fi
if [ -n "$EXTRA_ARGS" ]; then
  read -r -a EXTRA_ARR <<<"$EXTRA_ARGS"
  ARGS+=("${EXTRA_ARR[@]}")
fi

# Dry run: print the argv (no downloads, no GPU access, no secret values) and exit.
if [ "${XES_DRY_RUN:-0}" = "1" ]; then
  printf '%s ' "${CMD[@]}" "${ARGS[@]}"
  printf '\n'
  exit 0
fi

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }
fmt_size() { if [ "$1" -ge 1048576 ]; then echo "$(( $1 / 1048576 )) MiB"; else echo "$1 B"; fi; }

sha256_matches() { # file expected-sha256
  local got
  got="$(sha256sum "$1" | awk '{print $1}')"
  [ "$got" = "$2" ]
}

marker_ok() { # dest sha256
  [ -f "${1}.ok" ] && [ "$(cat "${1}.ok" 2>/dev/null || true)" = "$2" ]
}

CURL_PID=""
cleanup_curl() {
  if [ -n "${CURL_PID:-}" ]; then
    kill "$CURL_PID" 2>/dev/null || true
    wait "$CURL_PID" 2>/dev/null || true
    CURL_PID=""
  fi
}
trap 'cleanup_curl; exit 143' TERM INT

download_file() { # url dest bytes sha256 label
  local url="$1" dest="$2" bytes="$3" sha="$4" label="$5"
  local part="${dest}.part" size rc
  mkdir -p "$(dirname "$dest")"

  if [ -f "$dest" ]; then
    size="$(file_size "$dest")"
    if [ "$size" != "$bytes" ]; then
      log "stale ${label}: ${size} bytes, expected ${bytes}; removing"
      rm -f "$dest" "${dest}.ok"
    elif [ -z "$sha" ] || marker_ok "$dest" "$sha"; then
      return 0
    elif sha256_matches "$dest" "$sha"; then
      printf '%s\n' "$sha" > "${dest}.ok"
      log "verified existing ${label}"
      return 0
    else
      warn "checksum mismatch for existing ${label}; re-downloading"
      rm -f "$dest" "${dest}.ok"
    fi
  fi

  if [ -f "$part" ]; then
    size="$(file_size "$part")"
    if [ "$size" -gt "$bytes" ]; then
      warn "partial ${label} is larger than expected; restarting download"
      rm -f "$part"
    elif [ "$size" -eq "$bytes" ]; then
      log "partial ${label} already complete; verifying"
    fi
  fi

  size="$(file_size "$part")"
  if [ "$size" -ne "$bytes" ]; then
    log "downloading ${label}: $(fmt_size "$size") / $(fmt_size "$bytes")"
    local -a hdr=()
    if [ -n "${HF_TOKEN:-}" ]; then
      hdr=(-H "Authorization: Bearer ${HF_TOKEN}")
    fi
    curl -fsSL --retry 5 --retry-delay 3 --connect-timeout 20 -C - "${hdr[@]}" -o "$part" "$url" &
    CURL_PID=$!
    local last_log=0 now
    while kill -0 "$CURL_PID" 2>/dev/null; do
      sleep 1
      now="$(date +%s)"
      if [ $(( now - last_log )) -ge 30 ]; then
        size="$(file_size "$part")"
        log "  ${label}: $(fmt_size "$size") / $(fmt_size "$bytes")"
        last_log="$now"
      fi
    done
    set +e
    wait "$CURL_PID"
    rc=$?
    set -e
    CURL_PID=""
    if [ "$rc" -ne 0 ]; then
      die "download failed for ${label} (curl exit ${rc}); the .part file is kept for resume"
    fi
  fi

  size="$(file_size "$part")"
  [ "$size" -eq "$bytes" ] || die "${label}: downloaded ${size} bytes, expected ${bytes}"
  if [ -n "$sha" ]; then
    log "verifying ${label} sha256"
    if ! sha256_matches "$part" "$sha"; then
      rm -f "$part"
      die "sha256 mismatch for ${label}; the partial file was removed — restart the container to retry"
    fi
  fi
  mv -f "$part" "$dest"
  if [ -n "$sha" ]; then printf '%s\n' "$sha" > "${dest}.ok"; else : > "${dest}.ok"; fi
  log "ready ${label}"
}

selected_group() { # group
  local g
  for g in "$MODEL_GROUP" "$PLE_GROUP" "mtp"; do
    [ "$1" = "$g" ] && return 0
  done
  if [ "$VISION" = true ] && [ "$1" = "vision" ]; then
    return 0
  fi
  return 1
}

# ---------------------------------------------------------------------------
# Start
# ---------------------------------------------------------------------------
log "xe-serve-b580-unraid ${WRAPPER_VERSION} | engine $(xe-serve --version 2>&1 | head -1 || true)"
log "model EXL3 ${MODEL_VER} | PLE ${PLE_LABEL} | ctx ${MAX_SEQ} | kv ${KV_QUANT} | mtp ${MTP_K} | vision ${VISION} | moe-host ${MOE_HOST_GB} GiB"

mkdir -p "$MODELS_DIR" "$DATA_DIR"
export HOME="$DATA_DIR"

fstype="$(stat -f -c %T "$MODELS_DIR" 2>/dev/null || echo unknown)"
case "$fstype" in
  *fuse*) warn "models path is on '${fstype}' (shfs/FUSE): O_DIRECT table reads and mmap are slow or unsupported. Use a direct pool path like /mnt/cache/appdata/xe-serve-b580/models, not /mnt/user/..." ;;
esac


# ---- model provisioning ----------------------------------------------------
if [ "$DOWNLOAD" = true ]; then
  missing_bytes=0
  while IFS=$'\t' read -r grp repo rev path dest bytes sha; do
    [ "$grp" = "group" ] && continue
    selected_group "$grp" || continue
    [ "$sha" = "-" ] && sha=""
    target="${MODELS_DIR}/${dest}"
    ok=false
    if [ -f "$target" ] && [ "$(file_size "$target")" = "$bytes" ]; then
      if [ -z "$sha" ] || marker_ok "$target" "$sha"; then ok=true; fi
    fi
    if [ "$ok" = false ]; then
      have=0
      [ -f "${target}.part" ] && have="$(file_size "${target}.part")"
      add=$(( bytes - have ))
      [ "$add" -lt 0 ] && add=0
      missing_bytes=$(( missing_bytes + add ))
    fi
  done <"$MANIFEST"

  if [ "$missing_bytes" -gt 0 ]; then
    avail_bytes="$(df -Pk "$MODELS_DIR" | awk 'NR==2 {print $4 * 1024}')"
    log "weights to fetch: $(( missing_bytes / 1048576 )) MiB | free on models path: $(( avail_bytes / 1048576 )) MiB"
    if [ "$avail_bytes" -lt $(( missing_bytes + 1073741824 )) ]; then
      die "not enough free space on ${MODELS_DIR}: need $(( (missing_bytes + 1073741824) / 1048576 )) MiB (download plus 1 GiB margin). Point 'Models' at a large NVMe pool path."
    fi
  fi

  while IFS=$'\t' read -r grp repo rev path dest bytes sha; do
    [ "$grp" = "group" ] && continue
    selected_group "$grp" || continue
    [ "$sha" = "-" ] && sha=""
    url="${HF_BASE%/}/${repo}/resolve/${rev}/${path}?download=true"
    download_file "$url" "${MODELS_DIR}/${dest}" "$bytes" "$sha" "$dest"
  done <"$MANIFEST"
else
  log "XES_DOWNLOAD=false: skipping downloads (expecting pre-seeded files under ${MODELS_DIR})"
  missing_list=""
  while IFS=$'\t' read -r grp repo rev path dest bytes sha; do
    [ "$grp" = "group" ] && continue
    selected_group "$grp" || continue
    target="${MODELS_DIR}/${dest}"
    if [ ! -f "$target" ] || [ "$(file_size "$target")" != "$bytes" ]; then
      missing_list="${missing_list} ${dest}"
    fi
  done <"$MANIFEST"
  if [ -n "$missing_list" ]; then
    die "XES_DOWNLOAD=false but these files are missing or incomplete under ${MODELS_DIR}:${missing_list}"
  fi
fi

if [ "$DOWNLOAD_ONLY" = true ]; then
  log "XES_DOWNLOAD_ONLY=true: selected weights are present under ${MODELS_DIR}; exiting without starting the server"
  exit 0
fi

# ---- environment checks ----------------------------------------------------
mem_avail_kb="$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)"
if ! [[ "$MOE_HOST_GB" =~ ^[0-9]+$ ]] && [ "$MOE_HOST_GB" != "auto" ]; then MOE_HOST_GB="auto"; fi
if [[ "$MOE_HOST_GB" =~ ^[0-9]+$ ]] && [ "$mem_avail_kb" -gt 0 ]; then
  need_kb=$(( (MOE_HOST_GB + 4) * 1048576 ))
  if [ "$mem_avail_kb" -lt "$need_kb" ]; then
    warn "MemAvailable is $(( mem_avail_kb / 1048576 )) GiB but --moe-host-gb ${MOE_HOST_GB} needs about $(( need_kb / 1048576 )) GiB (pinned experts + 4 GiB headroom). Lower 'MoE host RAM' or free RAM; pinning may otherwise fail."
  fi
fi

devices="$(xe-serve --list-devices 2>&1 || true)"
log "Level Zero devices: $(printf '%s' "$devices" | tr '\n' '|' | sed 's/|*$//')"
if ! grep -qiE 'intel|arc|bmg|b580|b570' <<<"$devices"; then
  die "no Intel Arc GPU visible to Level Zero. Check the Unraid 'xe' kernel driver, the template Device entry (/dev/dri), and that the container can open /dev/dri/renderD128."
fi

if [ -n "$API_KEY" ]; then
  export XE_API_KEY="$API_KEY"
fi

log "running: xe-serve doctor (advisory)"
xe-serve doctor --model "$MODEL_DIR" --models-dir "$MODELS_DIR" --no-color 2>&1 | sed 's/^/[doctor] /' || true

log "exec: ${CMD[*]} ${ARGS[*]}"
exec "${CMD[@]}" "${ARGS[@]}"
