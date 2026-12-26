FROM python:3.13.7-slim-bookworm@sha256:adafcc17694d715c905b4c7bebd96907a1fd5cf183395f0ebc4d3428bd22d92d AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt requirements-test.txt ./
RUN pip install --no-cache-dir -r requirements.txt && pip check && groupadd -g 1000 broker && useradd -u 1000 -g 1000 --no-create-home broker && mkdir /data && chown broker:broker /data && chmod 700 /data
COPY broker ./broker
USER 1000:1000
EXPOSE 8091
CMD ["uvicorn", "broker.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8091", "--workers", "1", "--no-access-log", "--no-proxy-headers", "--timeout-graceful-shutdown", "10"]

FROM base AS test
USER root
RUN pip install --no-cache-dir -r requirements-test.txt
COPY tests ./tests
USER 1000:1000
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]

FROM base AS production
