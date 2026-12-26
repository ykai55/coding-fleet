FROM python:3.13.3-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY gateway/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check \
    && groupadd --gid 1000 gateway && useradd --uid 1000 --gid gateway --no-create-home gateway \
    && mkdir /data && chown gateway:gateway /data
COPY --chown=1000:1000 gateway/gateway ./gateway
USER 1000:1000
EXPOSE 8080
CMD ["uvicorn", "gateway.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--workers", "1", "--no-proxy-headers", "--no-access-log", "--ws-max-size", "8388608", "--ws-max-queue", "16", "--timeout-graceful-shutdown", "10"]

FROM node:22.22.0-bookworm-slim AS frontend-build
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM base AS production
COPY --from=frontend-build --chown=1000:1000 /frontend/dist /app/admin-dist
