"""Synthetic checks for the configurable bootstrap Git reader, without network."""

import base64
import importlib.util
import os
from pathlib import Path
from unittest.mock import patch

import pytest

spec = importlib.util.spec_from_file_location("git_read", Path(__file__).resolve().parents[2] / "scripts/bootstrap/git-read-check.py")
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)
HEAD_OUTPUT = "a" * 40 + "\tHEAD"


@pytest.fixture
def git_read_env():
    return {"RAG_GITHUB_REPOSITORY": "test-org/repository",
            "GITHUB_TOKEN": "openshell:resolve:env:synthetic"}


@pytest.mark.unit
@pytest.mark.parametrize("value", ["", "real-looking-token", "openshell:resolve:env:"])
def test_missing_or_raw_credentials_never_reach_git(value, git_read_env):
    with patch.dict(os.environ, git_read_env | {"GITHUB_TOKEN": value}, clear=True), patch.object(reader.subprocess, "run") as git, pytest.raises(SystemExit, match="placeholder"):
        reader.main()
    git.assert_not_called()


@pytest.mark.unit
def test_placeholder_request_is_repo_scoped_and_has_clean_environment(capsys, github_repository):
    url = f"https://github.com/{github_repository}.git"
    placeholder = "openshell:resolve:env:synthetic"
    env = {"RAG_GITHUB_REPOSITORY": github_repository,
           "GITHUB_TOKEN": placeholder, "GIT_TRACE_CURL": "1", "GIT_SSL_NO_VERIFY": "0",
           "GIT_CONFIG_PARAMETERS": "unsafe", "GIT_ASKPASS": "unsafe",
           "GIT_DIR": "/unrelated", "GIT_SSL_CAINFO": "/trusted/ca.pem"}
    with patch.dict(os.environ, env, clear=True), patch.object(reader.subprocess, "run") as git:
        git.return_value.stdout = HEAD_OUTPUT + "\n"
        reader.main()
    args, kwargs = git.call_args
    assert args[0][0] == "/usr/bin/git"
    assert args[0][-4:] == ["ls-remote", "--exit-code", url, "HEAD"]
    header = next(a for a in args[0] if "Authorization: Basic " in a)
    assert header.startswith(f"http.{url}/.extraHeader=")
    assert base64.b64decode(header.split("Authorization: Basic ")[1]).decode() == "x-access-token:" + placeholder
    assert "http.sslVerify=true" in args[0]
    assert "http.followRedirects=false" in args[0]
    assert kwargs["env"]["GIT_SSL_CAINFO"] == "/trusted/ca.pem"
    assert kwargs["env"]["GIT_CONFIG_GLOBAL"] == os.devnull
    assert kwargs["env"]["GIT_CEILING_DIRECTORIES"] == str(Path(kwargs["cwd"]).parent)
    assert kwargs["env"]["GIT_ASKPASS"] == "/bin/false"
    assert not {"GITHUB_TOKEN", "GIT_TRACE_CURL", "GIT_SSL_NO_VERIFY", "GIT_CONFIG_PARAMETERS", "GIT_DIR"} & kwargs["env"].keys()
    assert not Path(kwargs["cwd"]).exists()
    assert capsys.readouterr().out == HEAD_OUTPUT + "\n"


@pytest.mark.unit
def test_tls_bypass_stops_before_git(git_read_env):
    with patch.dict(os.environ, git_read_env | {"GIT_SSL_NO_VERIFY": "1"}, clear=True), patch.object(reader.subprocess, "run") as git, pytest.raises(SystemExit, match="TLS"):
        reader.main()
    git.assert_not_called()


@pytest.mark.unit
def test_git_errors_do_not_echo_headers(capsys, git_read_env):
    with patch.dict(os.environ, git_read_env, clear=True), patch.object(reader.subprocess, "run", side_effect=reader.subprocess.CalledProcessError(1, "git", stderr="private diagnostic")), pytest.raises(SystemExit) as error:
        reader.main()
    assert "private diagnostic" not in str(error.value)
    assert capsys.readouterr().out == ""


@pytest.mark.unit
def test_repository_and_url_can_be_configured_together(github_repository):
    url = f"https://github.com/{github_repository}.git"
    env = {"RAG_GITHUB_REPOSITORY": github_repository, "RAG_GIT_URL": url,
           "GITHUB_TOKEN": "openshell:resolve:env:synthetic"}
    with patch.dict(os.environ, env, clear=True), patch.object(reader.subprocess, "run") as git:
        git.return_value.stdout = HEAD_OUTPUT + "\n"
        reader.main()
    assert git.call_args.args[0][-4:] == ["ls-remote", "--exit-code", url, "HEAD"]
    assert any(arg.startswith(f"http.{url}/.extraHeader=") for arg in git.call_args.args[0])


@pytest.mark.unit
@pytest.mark.parametrize("settings", [{}, {"RAG_GITHUB_REPOSITORY": ""},
    {"RAG_GIT_URL": "https://github.com/test-org/repository.git"}])
def test_repository_is_required_even_if_url_is_supplied(settings):
    env = {"GITHUB_TOKEN": "openshell:resolve:env:synthetic"} | settings
    with patch.dict(os.environ, env, clear=True), patch.object(reader.subprocess, "run") as git, pytest.raises(SystemExit, match="RAG_GITHUB_REPOSITORY is required"):
        reader.main()
    git.assert_not_called()


@pytest.mark.unit
@pytest.mark.parametrize("repository,url", [
    ("../other", "https://github.com/other.git"),
    ("owner/repo", "https://github.com/other/repo.git"),
    ("owner/repo", "https://user:token@github.com/owner/repo.git"),
    ("owner/repo", "http://github.com/owner/repo.git"),
    ("owner/repo", "https://example.com/owner/repo.git"),
    ("owner/repo", "https://github.com/owner/repo.git?x=1"),
])
def test_invalid_or_mismatched_target_stops_before_git(repository, url):
    with patch.dict(os.environ, {"RAG_GITHUB_REPOSITORY": repository, "RAG_GIT_URL": url, "GITHUB_TOKEN": "openshell:resolve:env:synthetic"}, clear=True), patch.object(reader.subprocess, "run") as git, pytest.raises(SystemExit) as error:
        reader.main()
    assert "RAG_" in str(error.value)
    git.assert_not_called()


@pytest.mark.unit
@pytest.mark.parametrize("output", ["", "a" * 40 + "\trefs/tags/HEAD\n", "bad\tHEAD\n"])
def test_missing_head_is_not_a_success(capsys, output, git_read_env):
    with patch.dict(os.environ, git_read_env, clear=True), patch.object(reader.subprocess, "run") as git, pytest.raises(SystemExit, match="no HEAD"):
        git.return_value.stdout = output
        reader.main()
    assert capsys.readouterr().out == ""


@pytest.mark.unit
def test_only_actual_head_is_reported_when_tag_also_matches(capsys, git_read_env):
    with patch.dict(os.environ, git_read_env, clear=True), patch.object(reader.subprocess, "run") as git:
        git.return_value.stdout = HEAD_OUTPUT + "\n" + "b" * 40 + "\trefs/tags/HEAD\n"
        reader.main()
    assert capsys.readouterr().out == HEAD_OUTPUT + "\n"
