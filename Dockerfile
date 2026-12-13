ARG PYTHON_IMAGE=python:3.13.18-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af
FROM ${UV_IMAGE} AS uv
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-editable
COPY src/ src/
RUN uv sync --locked --no-dev --no-editable

FROM ${PYTHON_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates libgomp1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 northstar \
    && useradd --uid 1000 --gid 1000 --create-home northstar \
    && mkdir -p /app/storage/models /app/storage/index /app/storage/reports \
    && chown -R 1000:1000 /app/storage
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY config/minilm.json config/calibration.json config/
COPY --chown=1000:1000 config/frozen/ config/frozen/
COPY data/ data/
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HUB_OFFLINE=1 \
    HF_HUB_DISABLE_IMPLICIT_TOKEN=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TMPDIR=/tmp \
    SQLITE_TMPDIR=/tmp
USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).close()"]
CMD ["python", "-m", "northstar_rag", "serve", "--host", "0.0.0.0", "--port", "8000"]
