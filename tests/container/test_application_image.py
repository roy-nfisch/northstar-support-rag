"""Opt-in smoke checks for the installed application image."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from northstar_rag.model_snapshot import load_manifest, verify_snapshot

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.docker
@pytest.mark.skipif(
    not os.environ.get("RAG_APP_IMAGE")
    or not os.environ.get("RAG_MODEL_CACHE"),
    reason="Set RAG_APP_IMAGE and RAG_MODEL_CACHE for container verification",
)
def test_application_image_uses_local_model_without_network(tmp_path):
    image = os.environ["RAG_APP_IMAGE"]
    assert re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9./:@_-]*", image)
    manifest = load_manifest(ROOT / "config/minilm.json")
    snapshot = verify_snapshot(Path(os.environ["RAG_MODEL_CACHE"]), manifest)
    staged_root = tmp_path / "container-models"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/bootstrap/container-model-cache.py"),
            "--cache-dir",
            str(snapshot.parent),
            "--output-dir",
            str(staged_root),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    staged = verify_snapshot(staged_root / manifest["revision"], manifest)
    target = f"/app/storage/models/minilm/{manifest['revision']}"
    mount = f"{staged.resolve()}:{target}:ro"
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--interactive",
            "--pull=never",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--volume",
            mount,
            image,
            "python",
            "-",
        ],
        input=(ROOT / "tests/container/smoke.py").read_text(),
        check=True,
        text=True,
        capture_output=True,
        timeout=360,
    )
