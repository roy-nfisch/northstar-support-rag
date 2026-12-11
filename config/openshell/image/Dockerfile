# Supply reviewed registry digests; no floating default images.
ARG PYTHON_IMAGE=python:3.13.18-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af
ARG NODE_IMAGE=node:26.15.0-bookworm-slim@sha256:4a5807762790d6e489c993634938788d597859e636be4c5219f4f3690119ba2f
FROM ${UV_IMAGE} AS uv
FROM ${NODE_IMAGE} AS node
FROM ${PYTHON_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl git openssh-client ripgrep vim libatomic1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && npm install --global --no-audit --no-fund --registry=https://registry.npmjs.org @openai/codex@0.175.0 \
    && npm cache clean --force \
    && test "$(codex --version)" = 'codex-cli 0.175.0'
# Program files only. Authentication is a separate sandbox setup step.
COPY shell-warning.sh /etc/profile.d/openshell-warning.sh
COPY shell-warning.LICENSE /usr/local/share/licenses/openshell-shell-warning/LICENSE
RUN chmod 644 /etc/profile.d/openshell-warning.sh \
    && printf '\n%s\n' '. /etc/profile.d/openshell-warning.sh' >> /etc/bash.bashrc
# Login shells read /etc/profile.d. Non-login sh uses ENV only when interactive.
ENV ENV=/etc/profile.d/openshell-warning.sh
RUN groupadd --gid 1000 sandbox \
    && useradd --uid 1000 --gid 1000 --home-dir /sandbox --shell /bin/bash sandbox \
    && mkdir -p /sandbox && chown sandbox:sandbox /sandbox
ENV HOME=/sandbox
USER 1000:1000
WORKDIR /sandbox
ENTRYPOINT []
CMD ["/bin/sh"]
