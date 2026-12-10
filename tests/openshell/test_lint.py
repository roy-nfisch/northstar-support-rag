"""Local policy lint and explicitly opted-in, read-only gateway profile lint."""

import shutil
import os
import subprocess
from pathlib import Path

import pytest

CONFIG = Path(__file__).resolve().parents[2] / "config/openshell"


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("openshell") is None, reason="OpenShell CLI not installed")
@pytest.mark.parametrize("name,command", [
    ("development-policy.yaml", ["policy", "lint"]),
    ("github-profile.yaml", ["profile", "lint", "--file"]),
    ("openai-profile.yaml", ["profile", "lint", "--file"]),
])
def test_schema(name, command):
    if command[0] == "profile" and os.environ.get("OPENSHELL_PROFILE_LINT") != "1":
        pytest.skip("Profile lint may contact the gateway. Opt in with OPENSHELL_PROFILE_LINT=1")
    subprocess.run(["openshell", *command, str(CONFIG / name)],
                   check=True, capture_output=True, text=True, timeout=30)
