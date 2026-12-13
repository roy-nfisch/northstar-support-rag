ARG TOOLS_IMAGE=rag-tools:reviewed
FROM ${TOOLS_IMAGE}
WORKDIR /sandbox/cpu-check
COPY --chown=1000:1000 pyproject.toml uv.lock ./
RUN test "$(id -u)" = 1000 && uv sync --locked --no-install-project --no-dev
COPY --chown=1000:1000 model-cache.py scripts/bootstrap/model-cache.py
COPY --chown=1000:1000 __init__.py model_snapshot.py src/northstar_rag/
COPY --chown=1000:1000 minilm.json config/minilm.json
COPY --chown=1000:1000 models/ models/
CMD [".venv/bin/python", "scripts/bootstrap/model-cache.py", "check", "--cache-dir", "models"]
