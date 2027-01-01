# https://contributors.home-assistant.io/apps/guides/dockerfile/
# BASE_IMAGE_DIGEST=sha256:a7e1db1748f4b3c2d5c01d680f5f85ab32bfd3a0d320d1a9647e6a74e049ed9e
ARG BUILD_FROM=ghcr.io/home-assistant/base-debian:trixie
FROM ${BUILD_FROM}

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ARG TARGETARCH
ARG TTYD_VERSION=1.7.7
ARG HA_CLI_VERSION=6.2.0

# Install developer and system administration packages, apply Debian security updates,
# and remove unused base-image /usr/bin/tempio (Go binary with upstream CVEs)
# hadolint ignore=DL3005
RUN \
    apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
        -o Dpkg::Options::="--force-confdef" \
        -o Dpkg::Options::="--force-confold" \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        dnsutils \
        fd-find \
        gh \
        git \
        iputils-ping \
        less \
        nano \
        netcat-openbsd \
        nginx \
        openssh-client \
        openssl \
        procps \
        python3 \
        python3-pip \
        python3-venv \
        ripgrep \
        sqlite3 \
        tmux \
        vim-tiny \
    && ln -sf /usr/bin/fdfind /usr/local/bin/fd \
    && rm -rf /var/lib/apt/lists/* /usr/bin/tempio

# Install ttyd (Ingress web terminal) and Home Assistant CLI (ha)
RUN \
    if [ -z "${TARGETARCH}" ]; then \
        echo "TARGETARCH is not set, please use Docker BuildKit for the build." && exit 1; \
    fi \
    && case "${TARGETARCH}" in \
        amd64) \
            ttyd_arch="x86_64"; \
            ha_arch="amd64"; \
            ;; \
        arm64) \
            ttyd_arch="aarch64"; \
            ha_arch="aarch64"; \
            ;; \
        *) \
            echo "Unsupported TARGETARCH: ${TARGETARCH}" && exit 1; \
            ;; \
    esac \
    && curl -fsSL -o /usr/bin/ttyd \
        "https://github.com/tsl0922/ttyd/releases/download/${TTYD_VERSION}/ttyd.${ttyd_arch}" \
    && chmod +x /usr/bin/ttyd \
    && curl -fsSL -o /usr/bin/ha \
        "https://github.com/home-assistant/cli/releases/download/${HA_CLI_VERSION}/ha_${ha_arch}" \
    && chmod +x /usr/bin/ha

# Pre-install Google Antigravity CLI (agy) into /opt/antigravity/bin
# Use a throwaway HOME so install.sh (`agy install --dir ...`) does not pollute
# /root/.bashrc or /root/.profile with /opt/antigravity/bin ahead of /data/bin.
RUN \
    mkdir -p /opt/antigravity/bin /tmp/agy-install-home \
    && HOME=/tmp/agy-install-home curl -fsSL https://antigravity.google/cli/install.sh \
        | HOME=/tmp/agy-install-home bash -s -- --dir /opt/antigravity/bin \
    && rm -rf /tmp/agy-install-home /root/.cache

# Copy app configuration metadata for local version resolution
COPY config.yaml /etc/antigravity/config.yaml

# Copy root filesystem
COPY rootfs /

# Ensure all lifecycle and helper scripts are executable
RUN \
    chmod +x \
        /etc/s6-overlay/scripts/* \
        /etc/s6-overlay/s6-rc.d/*/run \
        /etc/s6-overlay/s6-rc.d/*/finish \
        /opt/antigravity/defaults/skills/*/scripts/*.py \
        /usr/local/bin/agy-*

ENV \
    HOME="/root" \
    SHELL="/bin/bash" \
    TERM="xterm-256color" \
    SSH_CONNECTION="127.0.0.1 0 127.0.0.1 22" \
    PATH="/data/bin:/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

WORKDIR /homeassistant

HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD ["/bin/bash", "-o", "pipefail", "-c", "curl -fsS http://127.0.0.1:8099/ >/dev/null || exit 1"]

LABEL \
    org.opencontainers.image.title="Home Assistant App: Google Antigravity (Gemini AI)" \
    org.opencontainers.image.description="Google Antigravity autonomous AI agent CLI (agy) with persistent Remote Control daemon and Ingress web terminal" \
    org.opencontainers.image.source="https://github.com/morhimi/ha-antigravity-app" \
    org.opencontainers.image.licenses="MIT"
