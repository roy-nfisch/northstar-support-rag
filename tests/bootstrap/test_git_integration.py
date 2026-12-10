"""Exercise real local Git config isolation without any network request."""

import importlib.util
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

spec = importlib.util.spec_from_file_location("git_read_integration", Path(__file__).resolve().parents[2] / "scripts/bootstrap/git-read-check.py")
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)


@pytest.mark.integration
@pytest.mark.skipif(not Path("/usr/bin/git").is_file(), reason="Git not installed at supported path")
def test_real_git_ignores_enclosing_repository_and_global_tls_overrides(tmp_path, capsys, github_repository):
    real_run = subprocess.run
    url = f"https://github.com/{github_repository}.git"
    real_run(["/usr/bin/git", "init", "--quiet", str(tmp_path)], check=True)
    real_run(["/usr/bin/git", "-C", str(tmp_path), "config", f"http.{url}/.sslVerify", "false"], check=True)
    global_config = tmp_path / "host-gitconfig"
    global_config.write_text(f'[http "{url}/"]\nsslVerify = false\n')

    def inspect_config_instead_of_contacting_remote(args, **kwargs):
        # Exercise the helper's actual arguments/env/cwd. Replace only the
        # remote operation with a local query so this test cannot use network.
        assert args[-4:] == ["ls-remote", "--exit-code", url, "HEAD"]
        result = real_run(args[:-4] + ["config", "--get-urlmatch", "http.sslVerify", url], **kwargs)
        assert result.stdout.strip() == "true"
        result.stdout = "a" * 40 + "\tHEAD\n"
        return result

    env = {"RAG_GITHUB_REPOSITORY": github_repository,
           "GITHUB_TOKEN": "openshell:resolve:env:synthetic", "TMPDIR": str(tmp_path),
           "GIT_CONFIG_GLOBAL": str(global_config), "GIT_CONFIG_PARAMETERS": "unsafe"}
    # tempfile may cache its directory, so explicitly choose this enclosing repo.
    with patch.dict(os.environ, env, clear=True), patch.object(reader.tempfile, "tempdir", str(tmp_path)), patch.object(reader.subprocess, "run", side_effect=inspect_config_instead_of_contacting_remote):
        reader.main()
    assert capsys.readouterr().out == "a" * 40 + "\tHEAD\n"
