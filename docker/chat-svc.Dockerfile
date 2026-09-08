# syntax=docker/dockerfile:1.7

FROM ghcr.io/astral-sh/uv:0.11.28@sha256:0f36cb9361a3346885ca3677e3767016687b5a170c1a6b88465ec14aefec90aa AS uv

FROM python:3.12.11-slim-bookworm@sha256:519591d6871b7bc437060736b9f7456b8731f1499a57e22e6c285135ae657bf7 AS build
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/rqc-venv
WORKDIR /app

# Cache the locked third-party environment independently from source changes.
COPY pyproject.toml uv.lock README.md ./
# Workspace member metadata only (sources are .dockerignore'd); lets uv resolve the
# workspace while --no-dev keeps relationship-quest-eval out of the environment.
COPY packages/relationship-quest-eval/pyproject.toml packages/relationship-quest-eval/pyproject.toml
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12.11-slim-bookworm@sha256:519591d6871b7bc437060736b9f7456b8731f1499a57e22e6c285135ae657bf7 AS runtime

ARG VCS_REF=unknown
ARG IMAGE_VERSION=0.1.0
ARG SOURCE_URL=unknown
LABEL org.opencontainers.image.title="relationship-quest-chat" \
      org.opencontainers.image.description="Internal chapter-chat API, workers, and migration job" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.version="${IMAGE_VERSION}" \
      org.opencontainers.image.source="${SOURCE_URL}"

RUN groupadd --gid 10001 rqc \
    && useradd --uid 10001 --gid rqc --no-create-home --shell /usr/sbin/nologin rqc

ENV PATH="/opt/rqc-venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY --from=build /opt/rqc-venv /opt/rqc-venv
COPY --chown=10001:10001 src ./src
COPY --chown=10001:10001 migrations ./migrations
COPY --chown=10001:10001 alembic.ini pyproject.toml README.md ./
# Git-authored content supports the explicit local compiler fallback; the image has
# no publisher executable or writer credential.
COPY --chown=10001:10001 data ./data

USER 10001:10001
EXPOSE 8010
CMD ["relationship-quest-chat-api"]
