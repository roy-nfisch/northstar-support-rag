"""Select the checked-in policy target explicitly for isolated tests."""

import runpy
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml


@pytest.fixture
def configured_repository_path(monkeypatch):
    script = Path(__file__).resolve().parents[2] / "scripts/bootstrap/git-read-check.py"
    settings = runpy.run_path(str(script))
    # Use the credential profile as the declared scope, then verify the base
    # policy matches it. Do not copy its owner/repository into test code.
    profile_path = script.parents[2] / "config/openshell/github-profile.yaml"
    profile = yaml.safe_load(profile_path.read_text())
    scope = profile["endpoints"][0]["path"]
    assert scope.startswith("/") and scope.endswith(".git/**")
    repository = scope[1:-len(".git/**")]
    monkeypatch.setenv("RAG_GITHUB_REPOSITORY", repository)
    monkeypatch.delenv("RAG_GIT_URL", raising=False)
    return urlsplit(settings["repository_url"]()).path
