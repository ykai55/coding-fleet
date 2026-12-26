# syntax=docker/dockerfile:1@sha256:ecfaec9ed6d810b56388c508f4121597bfbba70d41a6dfeee4d8cad5f295fc32
ARG BASE_IMAGE=production-base
FROM node:24.14.0-bookworm-slim@sha256:d8e448a56fc63242f70026718378bd4b00f8c82e78d20eefb199224a4d8e33d8 AS node
FROM oven/bun:1.4.4@sha256:1d22548f177f4ff38e0c15baa3c2c46c6c2060ba2d1bc573bb4720b407548f1d AS builder
WORKDIR /app
COPY debian.sources /etc/apt/sources.list.d/debian.sources
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
RUN git init . && git remote add origin https://github.com/openchamber/openchamber.git && git fetch --depth 1 origin 30c70496a5ca0105e04e60a783964576973edc8f && git checkout --detach FETCH_HEAD && test "$(git rev-parse HEAD)" = 30c70496a5ca0105e04e60a783964576973edc8f
RUN bun install --frozen-lockfile --ignore-scripts && bun run --cwd packages/sdk build
COPY vite.config.ts /app/fleet-vite.config.ts
COPY patch-openchamber.mjs /app/fleet-patch-openchamber.mjs
COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN node /app/fleet-patch-openchamber.mjs /app/packages/web/server/lib/opencode/proxy.ts
RUN NODE_OPTIONS=--max-old-space-size=2048 bun run build:web --config /app/fleet-vite.config.ts

FROM oven/bun:1.4.4@sha256:1d22548f177f4ff38e0c15baa3c2c46c6c2060ba2d1bc573bb4720b407548f1d AS production-base
COPY --from=builder /app/package.json /tmp/fleet-build-complete.json
COPY debian.sources /etc/apt/sources.list.d/debian.sources
RUN apt-get update && apt-get install -y --no-install-recommends bash ca-certificates git less openssh-client python3 procps iproute2 curl util-linux && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
RUN userdel bun && groupadd -g 1000 openchamber && useradd -u 1000 -g 1000 -m -s /bin/bash openchamber
RUN npm install -g --prefix /opt/opencode @opencode/cli@2.3.2
COPY --from=cloudflare/cloudflared@sha256:6d91c121b803126f7a5344005d17a9324788fc09d305b6e2560ec6040a7ae283 /usr/local/bin/cloudflared /usr/local/bin/cloudflared
WORKDIR /opt/openchamber
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/packages/web/node_modules ./packages/web/node_modules
COPY --from=builder /app/package.json ./package.json
COPY --from=builder /app/packages/web/package.json ./packages/web/package.json
COPY --from=builder /app/packages/web/build ./packages/web/build
COPY --from=builder /app/packages/web/dist ./packages/web/dist
COPY --from=builder /app/packages/sdk/package.json ./packages/sdk/package.json
COPY --from=builder /app/packages/sdk/dist ./packages/sdk/dist

FROM ${BASE_IMAGE} AS runtime
USER root
WORKDIR /opt/coding-fleet
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --cache /tmp/fleet-build-npm && rm -rf /tmp/fleet-build-npm
COPY *.mjs *.js *.schema.json ./
COPY tests ./tests
COPY seed-lllw.sh /opt/coding-fleet/seed-lllw.sh
COPY fleet-gitea-token.sh /usr/local/bin/fleet-gitea-token
COPY register-lllw-project.py /opt/coding-fleet/register-lllw-project.py
COPY secrets/lllw_deploy_key /opt/coding-fleet/secrets/lllw_deploy_key
COPY secrets/lllw_known_hosts /opt/coding-fleet/secrets/lllw_known_hosts
COPY fleet-config /usr/local/bin/fleet-config
COPY entrypoint.sh /opt/coding-fleet/entrypoint.sh
COPY enterprise-policy.json /etc/openchamber/policy.json
COPY model-policy.json /etc/opencode/opencode.json
RUN mkdir -p /run/opencode-tmp && chown 1000:1000 /run/opencode-tmp && chmod 700 /run/opencode-tmp
RUN chmod 755 /usr/local/bin/fleet-config /usr/local/bin/fleet-gitea-token /opt/coding-fleet/entrypoint.sh /opt/coding-fleet/seed-lllw.sh \
    && chown -R root:root /opt/coding-fleet \
    && chown 1000:1000 /opt/coding-fleet/secrets/lllw_deploy_key \
    && chmod 600 /opt/coding-fleet/secrets/lllw_deploy_key \
    && chmod 644 /opt/coding-fleet/secrets/lllw_known_hosts \
    && test "$(node --version)" = v24.14.0 \
    && HOME=/tmp/fleet-version /opt/opencode/bin/opencode --version | grep -E '(^|v)2\.3\.2$' \
    && command -v flock \
    && rm -rf /tmp/fleet-version \
    && chown -R 1000:1000 /home/openchamber
ENV HOME=/home/openchamber NODE_ENV=production LANG=C.UTF-8 OPENCHAMBER_HOST=0.0.0.0 OPENCODE_DISABLE_AUTOUPDATE=true
ENV PATH=/opt/opencode/bin:${PATH}
USER 1000:1000
WORKDIR /home/openchamber
EXPOSE 3000
HEALTHCHECK --interval=10s --timeout=5s --start-period=120s --retries=3 CMD node -e "fetch('http://127.0.0.1:3000/health').then(async r=>{const x=await r.json();process.exit(r.ok&&x.isOpenCodeReady&&x.openCodeRunning?0:1)}).catch(()=>process.exit(1))"
ENTRYPOINT ["/opt/coding-fleet/entrypoint.sh"]
