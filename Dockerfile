# syntax=docker/dockerfile:1.7
# Thin Unraid wrapper around upstream xe-serve (Apache-2.0):
#   https://github.com/SergiioB/xe-serve
# Downloads pinned Qwen4-35B-A3B weights on first start, maps Unraid template
# variables to the Arc B580 recipe, then execs the engine.
ARG UPSTREAM_IMAGE=ghcr.io/sergiiob/xe-serve:v0.18.0@sha256:472c2b59bafd36fada6afb4c3f674bb00265adc7031ccd06875957eba393d7a0
FROM ${UPSTREAM_IMAGE}

USER root
ENV HOME=/data \
    XES_PORT=8000 \
    XES_MODELS_DIR=/models \
    XES_DATA_DIR=/data \
    XES_MODEL=3.65 \
    XES_PLE_BIG=false \
    XE_MOE_HOST_GB=14 \
    XES_MAX_SEQ=262144 \
    XES_KV_QUANT=int4 \
    XES_MTP_K=3 \
    XES_VISION=true \
    XES_DOWNLOAD=true \
    XES_DOWNLOAD_ONLY=false \
    XES_AUTO=false \
    XES_MAX_CONCURRENT=1 \
    XES_PREFILL_SLICE=0 \
    XES_PREFIX_NVME=false \
    XES_SERVED_MODEL_NAME=qwen4 \
    XES_REASONING_EFFORT=default \
    XES_THINKING_BUDGET=unset \
    XES_PREFIX_CACHE_MB=auto \
    XES_PREFIX_SYSTEM_MAP=0 \
    XES_PREFIX_NVME_GB=32 \
    XES_NGRAM_CACHE_MB=256 \
    XES_LOG_REQUESTS=false \
    XE_HC_G32=0

COPY entrypoint.sh /opt/xe-serve-unraid/entrypoint.sh
COPY models.manifest.tsv /opt/xe-serve-unraid/models.manifest.tsv
COPY VERSION /opt/xe-serve-unraid/VERSION
COPY LICENSE NOTICE /opt/xe-serve-unraid/
RUN chmod 0755 /opt/xe-serve-unraid/entrypoint.sh

ARG XES_WRAPPER_VERSION=dev
LABEL org.opencontainers.image.title="xe-serve-b580-unraid" \
      org.opencontainers.image.description="Unraid wrapper for xe-serve (Intel Arc B580): pinned weight provisioning + B580 recipe" \
      org.opencontainers.image.source="https://forgejo.dizi.dev/SlopWare/xe-serve-b580-unraid" \
      org.opencontainers.image.version="${XES_WRAPPER_VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0"

EXPOSE 8000
# A first start can download ~30 GB of weights; 4 h grace keeps Docker/Unraid
# from reporting Unhealthy while the model is still being provisioned.
HEALTHCHECK --interval=30s --timeout=5s --start-period=14400s --retries=3 \
  CMD curl -fsS --max-time 4 http://127.0.0.1:8000/health || exit 1

ENTRYPOINT ["/opt/xe-serve-unraid/entrypoint.sh"]
CMD []
