"""Offline template regression checks, not a simulator of OpenShell enforcement."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config/openshell"


def load(name):
    return yaml.safe_load((CONFIG / name).read_text())


def routes(endpoint):
    assert endpoint["port"] == 443
    assert endpoint["protocol"] == "rest"
    assert endpoint["enforcement"] == "enforce"
    assert all(set(rule) == {"allow"} for rule in endpoint["rules"])
    return {(r["allow"]["method"], r["allow"]["path"]) for r in endpoint["rules"]}


@pytest.mark.unit
def test_development_preserves_isolation_without_attaching_credentials():
    base = load("sandbox-policy.yaml")
    draft = load("development-policy.yaml")
    assert {k: v for k, v in draft.items() if k != "network_policies"} == {
        k: v for k, v in base.items() if k != "network_policies"
    }
    assert set(draft["network_policies"]) == {"python_packages", "project_git_read", "codex_sign_in"}


@pytest.mark.unit
def test_package_reads_are_limited_to_uv_and_public_index_files():
    rule = load("development-policy.yaml")["network_policies"]["python_packages"]
    assert rule["binaries"] == [{"path": "/usr/local/bin/uv"}]
    assert len(rule["endpoints"]) == 2
    assert {ep["host"]: routes(ep) for ep in rule["endpoints"]} == {
        "pypi.org": {("GET", "/simple/**"), ("HEAD", "/simple/**")},
        "files.pythonhosted.org": {("GET", "/packages/**"), ("HEAD", "/packages/**")},
    }


@pytest.mark.unit
def test_git_profile_and_base_grant_only_this_repository_reads(configured_repository_path):
    repo = configured_repository_path
    profile = load("github-profile.yaml")
    assert profile["id"] == "northstar-github-read"
    assert profile["credentials"] == [{"name": "api_token", "env_vars": ["GITHUB_TOKEN"],
        "required": True, "auth_style": "basic", "header_name": "Authorization"}]
    assert profile["binaries"] == ["/usr/bin/git", "/usr/lib/git-core/git-remote-http"]
    assert len(profile["endpoints"]) == 1
    endpoint = profile["endpoints"][0]
    assert endpoint["host"] == "github.com"
    assert endpoint["path"] == repo + "/**"
    expected = {("GET", repo + "/info/refs*"), ("POST", repo + "/git-upload-pack")}
    assert routes(endpoint) == expected
    base = load("development-policy.yaml")["network_policies"]["project_git_read"]
    assert base["binaries"] == [{"path": p} for p in profile["binaries"]]
    assert len(base["endpoints"]) == 1
    assert base["endpoints"][0]["host"] == "github.com"
    assert routes(base["endpoints"][0]) == expected


@pytest.mark.unit
def test_openai_proposal_has_one_route_and_one_application_interpreter():
    profile = load("openai-profile.yaml")
    assert profile["id"] == "northstar-openai-generation"
    assert profile["credentials"] == [{"name": "api_key", "env_vars": ["OPENAI_API_KEY"],
        "required": True, "auth_style": "bearer", "header_name": "Authorization"}]
    assert profile["binaries"] == ["/usr/local/bin/python3.13"]
    assert len(profile["endpoints"]) == 1
    endpoint = profile["endpoints"][0]
    assert endpoint["host"] == "api.openai.com"
    assert endpoint["path"] == "/v1/chat/completions"
    assert routes(endpoint) == {("POST", "/v1/chat/completions")}


@pytest.mark.unit
def test_agent_login_does_not_grant_python_or_node_general_network():
    rule = load("development-policy.yaml")["network_policies"]["codex_sign_in"]
    assert len(rule["binaries"]) == 1
    assert rule["binaries"][0]["path"] == "/usr/local/lib/node_modules/@openai/codex/node_modules/@openai/codex-linux-arm64/vendor/aarch64-unknown-linux-musl/bin/codex"
    assert rule["endpoints"] == [
        {"host": "auth.openai.com", "port": 443, "protocol": "tcp"},
        {"host": "chatgpt.com", "port": 443, "protocol": "tcp"},
    ]
