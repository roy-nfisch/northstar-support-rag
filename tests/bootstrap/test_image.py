"""Opt-in smoke check for an already-built development image, without network."""

import os
import re
import subprocess

import pytest

@pytest.mark.docker
@pytest.mark.skipif(not os.environ.get("RAG_TOOLS_IMAGE"), reason="Set RAG_TOOLS_IMAGE to a built image")
def test_development_tools_work_without_network_as_non_root():
    image = os.environ["RAG_TOOLS_IMAGE"]
    assert re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9./:@_-]*", image)
    probe = """set -eu
test "$(id -u)" = 1000
test "$HOME" = /sandbox
test -w "$HOME"
test "$(python3 --version)" = 'Python 3.13.18'
uv --version | grep -q '^uv 0.13.13 '
test "$(node --version)" = v26.15.0
test "$(codex --version)" = 'codex-cli 0.175.0'
git --version
vim --version
"""
    subprocess.run(
        ["docker", "run", "--rm", "--pull=never", "--network=none", "--cap-drop=ALL",
         "--security-opt=no-new-privileges", image, "/bin/sh", "-c", probe],
        check=True, capture_output=True, text=True, timeout=60,
    )
