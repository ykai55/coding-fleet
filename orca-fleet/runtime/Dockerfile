FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8

ARG APT_MIRROR=mirrors.aliyun.com
ARG ORCA_VERSION=1.4.322
ARG OPENCODE_VERSION=v2.6.7
ARG NODE_VERSION=22.20.0

RUN set -eux; \
    if [ -n "${APT_MIRROR}" ]; then \
      sed -i "s|http://ports.ubuntu.com/ubuntu-ports|http://${APT_MIRROR}/ubuntu-ports|g; s|http://archive.ubuntu.com/ubuntu|http://${APT_MIRROR}/ubuntu|g; s|http://security.ubuntu.com/ubuntu|http://${APT_MIRROR}/ubuntu|g" /etc/apt/sources.list.d/ubuntu.sources; \
    fi; \
    apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl wget xz-utils unzip zip jq git git-lfs \
        ripgrep fd-find vim nano less procps net-tools iputils-ping dnsutils \
        openssh-client tmux sqlite3 locales gnupg supervisor \
        python3 python3-pip python3-venv build-essential pkg-config \
    ; \
    rm -rf /var/lib/apt/lists/*

RUN set -eux; \
    arch="$(dpkg --print-architecture)"; \
    case "${arch}" in amd64) node_arch=x64 ;; arm64) node_arch=arm64 ;; *) echo "Unsupported architecture: ${arch}" >&2; exit 1 ;; esac; \
    curl -fsSL --retry 3 --retry-delay 5 -o /tmp/node.tar.xz \
        "https://mirrors.aliyun.com/nodejs-release/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${node_arch}.tar.xz"; \
    tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1; \
    rm -f /tmp/node.tar.xz; \
    node --version; \
    npm --version

RUN set -eux; \
    arch="$(dpkg --print-architecture)"; \
    case "${arch}" in amd64) orca_arch=amd64 ;; arm64) orca_arch=arm64 ;; *) echo "Unsupported architecture: ${arch}" >&2; exit 1 ;; esac; \
    curl -fsSL --retry 3 --retry-delay 5 -o /tmp/orca-ide.deb \
        "https://github.com/stablyai/orca/releases/download/v${ORCA_VERSION}/orca-ide_${ORCA_VERSION}_${orca_arch}.deb"; \
    apt-get update; \
    apt-get install -y --no-install-recommends /tmp/orca-ide.deb; \
    rm -f /tmp/orca-ide.deb; \
    rm -rf /var/lib/apt/lists/*; \
    orca-ide --version

RUN set -eux; \
    arch="$(dpkg --print-architecture)"; \
    case "${arch}" in amd64) opencode_arch=x64 ;; arm64) opencode_arch=arm64 ;; *) echo "Unsupported architecture: ${arch}" >&2; exit 1 ;; esac; \
    mkdir -p /opt/opencode/bin; \
    curl -fsSL --retry 3 --retry-delay 5 -o /tmp/opencode.tar.gz \
        "https://github.com/anomalyco/opencode/releases/download/${OPENCODE_VERSION}/opencode-linux-${opencode_arch}.tar.gz"; \
    tar -xzf /tmp/opencode.tar.gz -C /opt/opencode/bin; \
    rm -f /tmp/opencode.tar.gz; \
    chmod 755 /opt/opencode/bin/opencode; \
    ln -sf /opt/opencode/bin/opencode /usr/local/bin/opencode; \
    opencode --version

RUN set -eux; \
    mkdir -p /opt/antigravity/bin; \
    curl -fsSL --retry 3 --retry-delay 5 https://antigravity.google/cli/install.sh \
        | bash -s -- --dir /opt/antigravity/bin; \
    test -x /opt/antigravity/bin/agy; \
    ln -sf /opt/antigravity/bin/agy /usr/local/bin/agy; \
    agy --version

RUN set -eux; \
    existing="$(getent passwd 1000 | cut -d: -f1 || true)"; \
    if [ -n "${existing}" ]; then userdel -r "${existing}" || true; fi; \
    groupdel 1000 2>/dev/null || true; \
    useradd -u 1000 -U -m -s /bin/bash orca; \
    chown -R orca:orca /home/orca /opt/antigravity /opt/opencode

COPY orca-pair-service /usr/local/bin/orca-pair-service
COPY start-orca-serve /usr/local/bin/start-orca-serve
COPY start-orca-pair /usr/local/bin/start-orca-pair
COPY supervisord.conf /etc/supervisor/conf.d/orca.conf
COPY defaults /opt/orca-fleet/defaults
RUN chmod 755 /usr/local/bin/orca-pair-service /usr/local/bin/start-orca-serve /usr/local/bin/start-orca-pair \
    && chmod 644 /etc/supervisor/conf.d/orca.conf \
    && chmod 755 /opt/orca-fleet/defaults \
    && chmod 644 /opt/orca-fleet/defaults/* \
    && chown -R root:root /opt/orca-fleet/defaults

ENV HOME=/home/orca \
    USER=orca \
    PATH="/home/orca/.local/bin:/opt/antigravity/bin:/opt/opencode/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
USER 1000:1000
WORKDIR /home/orca
EXPOSE 6778 6791
HEALTHCHECK --interval=10s --timeout=5s --start-period=45s --retries=6 CMD curl -fsS --max-time 4 http://127.0.0.1:6778/web-index.html >/dev/null || exit 1
CMD ["/bin/sh", "-c", "rm -f /home/orca/.orca/orcad.lock /home/orca/.orca/browser-sidecar-profile/orcad.lock; exec /usr/bin/supervisord -c /etc/supervisor/supervisord.conf -n"]
