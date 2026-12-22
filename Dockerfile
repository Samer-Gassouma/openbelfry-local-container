# OpenBelfry local container: real belfry-onboarding + real belfry-signer on SQLite,
# with a built-in local dev SMTP code logger. Works with Docker and Podman.
#
# Build args:
#   BELFRY_SERVER_REPO  upstream server git URL (default https://github.com/open-belfry/server.git)
#   BELFRY_SERVER_REF   branch, tag or commit to build (default main)

ARG BELFRY_SERVER_REPO=https://github.com/open-belfry/server.git
ARG BELFRY_SERVER_REF=main

# ── Stage 1: build belfry-signer (Rust) ──────────────────────────────────────────────────────
FROM rust:1.93-slim-bookworm AS signer-build

ARG BELFRY_SERVER_REPO
ARG BELFRY_SERVER_REF

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# One shallow clone of the selected ref; falls back to a full clone for commit SHAs.
RUN git clone --depth 1 --branch "${BELFRY_SERVER_REF}" "${BELFRY_SERVER_REPO}" /src \
    || (rm -rf /src && git clone "${BELFRY_SERVER_REPO}" /src \
        && git -C /src checkout "${BELFRY_SERVER_REF}")

WORKDIR /src/services/signer
RUN cargo build --release --locked \
    && cp target/release/belfry-signer /belfry-signer

# ── Stage 2: runtime (Python + belfry-onboarding + signer binary) ───────────────────────────
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/shim \
    BELFRY_PORT=8180 \
    BELFRY_HOST=127.0.0.1 \
    BELFRY_ADMIN_EMAIL=dev@belfry.local \
    CONTENT_DIR=/app/content \
    BRAND_DIR=/app/brand \
    SKILLS_DIR=/app/skills

RUN apt-get update \
    && apt-get install -y --no-install-recommends git curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy the upstream onboarding service and assets from the build stage (same cloned ref).
COPY --from=signer-build /src/services/onboarding /app/onboarding
COPY --from=signer-build /src/services/onboarding/content /app/content
COPY --from=signer-build /src/brand /app/brand
COPY --from=signer-build /src/skills /app/skills
COPY --from=signer-build /belfry-signer /usr/local/bin/belfry-signer

RUN pip install --no-cache-dir /app/onboarding \
    && rm -rf /app/onboarding

# Entrypoint and the small single-origin runtime shim (keeps /health reachable when the
# console host and the public host are the same local origin).
COPY entrypoint.py /app/entrypoint.py
COPY shim/ /app/shim/

# Rootless-safe for Docker and Podman: UID 1000, GID 0, group bits equal owner bits.
RUN useradd --uid 1000 --gid 0 --no-create-home --home-dir /app --shell /usr/sbin/nologin belfry \
    && mkdir -p /data/secrets /data/register /data/signer /data/dev-mail \
                /data/setup /data/theme /data/apps \
    && chown -R 1000:0 /data /app \
    && chmod -R g=u /data /app

USER 1000:0
EXPOSE 8100

HEALTHCHECK --interval=5s --timeout=5s --start-period=45s --retries=12 \
    CMD curl -fsS http://127.0.0.1:8100/health >/dev/null || exit 1

ENTRYPOINT ["python3", "/app/entrypoint.py"]
