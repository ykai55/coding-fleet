FROM python:3.13.3-slim-bookworm@sha256:56a11364ffe0fee3bd60af6d6d5209eba8a99c2c16dc4c7c5861dc06261503cc AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY gateway/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check \
    && groupadd --gid 1000 gateway && useradd --uid 1000 --gid gateway --no-create-home gateway \
    && mkdir /data && chown gateway:gateway /data
COPY gateway/gateway ./gateway
USER 1000:1000
EXPOSE 8080
CMD ["uvicorn", "gateway.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--workers", "1", "--no-proxy-headers", "--no-access-log", "--ws-max-size", "1048576", "--ws-max-queue", "8", "--timeout-graceful-shutdown", "10"]

FROM base AS test
COPY --chown=1000:1000 gateway/tests/admin-dist /app/admin-dist
COPY gateway/tests ./tests
CMD ["python", "-m", "unittest", "discover", "-s", "tests", "-v"]

FROM node:22.22.0-bookworm-slim@sha256:dd9d21971ec4395903fa6143c2b9267d048ae01ca6d3ea96f16cb30df6187d94 AS frontend-build
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM base AS production
COPY --from=frontend-build --chown=1000:1000 /frontend/dist /app/admin-dist
