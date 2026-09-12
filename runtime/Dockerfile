# syntax=docker/dockerfile:1@sha256:ecfaec9ed6d810b56388c508f4121597bfbba70d41a6dfeee4d8cad5f295fc32
ARG BASE_IMAGE=production-base
FROM node:22.22.0-bookworm-slim@sha256:dd9d21971ec4395903fa6143c2b9267d048ae01ca6d3ea96f16cb30df6187d94 AS node
FROM oven/bun:1.3.14@sha256:e10577f0db68676a7024391c6e5cb4b879ebd17188ab750cf10024a6d700e5c4 AS builder
WORKDIR /app
COPY debian.sources /etc/apt/sources.list.d/debian.sources
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
RUN git init . && git remote add origin https://github.com/openchamber/openchamber.git && git fetch --depth 1 origin 111c4bf9d18618944fb17ac4a90c30ea4bdb31f7 && git checkout --detach FETCH_HEAD && test "$(git rev-parse HEAD)" = 111c4bf9d18618944fb17ac4a90c30ea4bdb31f7
RUN bun install --frozen-lockfile --ignore-scripts && bunx patch-package
COPY vite.config.ts /app/fleet-vite.config.ts
COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN NODE_OPTIONS=--max-old-space-size=2048 bun run build:web --config /app/fleet-vite.config.ts

FROM oven/bun:1.3.14@sha256:e10577f0db68676a7024391c6e5cb4b879ebd17188ab750cf10024a6d700e5c4 AS production-base
COPY --from=builder /app/package.json /tmp/fleet-build-complete.json
COPY debian.sources /etc/apt/sources.list.d/debian.sources
RUN apt-get update && apt-get install -y --no-install-recommends bash ca-certificates git less openssh-client python3 procps iproute2 curl util-linux && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
RUN userdel bun && groupadd -g 1000 openchamber && useradd -u 1000 -g 1000 -m -s /bin/bash openchamber
RUN npm install -g --prefix /opt/opencode opencode-ai@1.18.30
COPY --from=cloudflare/cloudflared@sha256:6d91c121b803126f7a5344005d17a9324788fc09d305b6e2560ec6040a7ae283 /usr/local/bin/cloudflared /usr/local/bin/cloudflared
WORKDIR /opt/openchamber
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/packages/web/node_modules ./packages/web/node_modules
COPY --from=builder /app/package.json ./package.json
COPY --from=builder /app/packages/web/package.json ./packages/web/package.json
COPY --from=builder /app/packages/web/bin ./packages/web/bin
COPY --from=builder /app/packages/web/server ./packages/web/server
COPY --from=builder /app/packages/web/dist ./packages/web/dist

FROM ${BASE_IMAGE} AS runtime
USER root
WORKDIR /opt/coding-fleet
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --cache /tmp/fleet-build-npm && rm -rf /tmp/fleet-build-npm
COPY *.mjs *.schema.json ./
RUN node /opt/coding-fleet/patch-openchamber.mjs
COPY tests ./tests
COPY fleet-config /usr/local/bin/fleet-config
COPY entrypoint.sh /opt/coding-fleet/entrypoint.sh
RUN chmod 755 /usr/local/bin/fleet-config /opt/coding-fleet/entrypoint.sh && chown -R root:root /opt/coding-fleet && test "$(node --version)" = v22.22.0 && test "$(HOME=/tmp/fleet-version /opt/opencode/bin/opencode --version)" = 1.18.30 && command -v flock && rm -rf /tmp/fleet-version && chown -R 1000:1000 /home/openchamber
ENV HOME=/home/openchamber NODE_ENV=production LANG=C.UTF-8 OPENCHAMBER_HOST=0.0.0.0 OPENCODE_DISABLE_AUTOUPDATE=true
ENV PATH=/opt/opencode/bin:${PATH}
USER 1000:1000
WORKDIR /home/openchamber
EXPOSE 3000
HEALTHCHECK --interval=10s --timeout=5s --start-period=120s --retries=3 CMD node -e "fetch('http://127.0.0.1:3000/health').then(async r=>{const x=await r.json();process.exit(r.ok&&x.isOpenCodeReady&&x.openCodeRunning?0:1)}).catch(()=>process.exit(1))"
ENTRYPOINT ["/opt/coding-fleet/entrypoint.sh"]
