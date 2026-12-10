"""Opt-in shell startup checks in Docker and a prepared OpenShell sandbox."""

import os
import re
import shutil
import subprocess

import pytest

TITLE = "OPENSHELL VM - CODEX CAN ACCESS THIS TERMINAL"


@pytest.fixture
def warning_image():
    image = os.environ.get("RAG_TOOLS_IMAGE")
    if not image:
        pytest.skip("Set RAG_TOOLS_IMAGE to a built development image")
    assert re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9./:@_-]*", image)
    return image


def shell_output(image, shell, flags, *, tty=False, term="xterm"):
    command = ["docker", "run", "--rm", "--pull=never", "--network=none",
               "--cap-drop=ALL", "--security-opt=no-new-privileges", "--env", f"TERM={term}"]
    if tty:
        command.append("--tty")
    # Source twice to verify duplicate suppression, in addition to startup hooks.
    probe = "printf STARTUP_DONE; . /etc/profile.d/openshell-warning.sh; . /etc/profile.d/openshell-warning.sh; printf PROBE_OK"
    result = subprocess.run(command + [image, shell, flags, probe],
                            check=True, capture_output=True, text=True, timeout=30)
    return result.stdout


@pytest.mark.docker
@pytest.mark.parametrize("shell,flags", [
    ("/bin/bash", "-ic"), ("/bin/bash", "-lic"),
    ("/bin/sh", "-ic"), ("/bin/sh", "-lic"),
])
def test_interactive_terminal_warns_once_in_red(warning_image, shell, flags):
    output = shell_output(warning_image, shell, flags, tty=True)
    assert output.count(TITLE) == 1
    assert output.index(TITLE) < output.index("STARTUP_DONE")
    assert "\x1b[1;31m" in output and "\x1b[0m" in output
    assert "DO NOT enter real API keys" in output
    assert "trusted host machine" in output
    assert "PROBE_OK" in output


@pytest.mark.docker
@pytest.mark.parametrize("shell,flags,tty", [
    ("/bin/bash", "-c", False), ("/bin/bash", "-lc", False),
    ("/bin/sh", "-c", False), ("/bin/sh", "-lc", False),
    ("/bin/bash", "-ic", False), ("/bin/sh", "-ic", False),
    ("/bin/bash", "-lc", True), ("/bin/sh", "-lc", True),
])
def test_commands_without_interactive_terminal_stay_quiet(warning_image, shell, flags, tty):
    assert shell_output(warning_image, shell, flags, tty=tty) == "STARTUP_DONEPROBE_OK"


@pytest.mark.docker
def test_dumb_terminal_gets_plain_warning(warning_image):
    output = shell_output(warning_image, "/bin/bash", "-ic", tty=True, term="dumb")
    assert output.count(TITLE) == 1
    assert output.index(TITLE) < output.index("STARTUP_DONE")
    assert "\x1b[" not in output


@pytest.mark.integration
@pytest.mark.skipif(not os.environ.get("RAG_TEST_SANDBOX"),
                    reason="Set RAG_TEST_SANDBOX to a prepared running test sandbox")
@pytest.mark.skipif(shutil.which("openshell") is None, reason="OpenShell CLI not installed")
@pytest.mark.parametrize("interactive", [True, False])
def test_non_login_sh_over_openshell_exec(interactive):
    sandbox = os.environ["RAG_TEST_SANDBOX"]
    assert re.fullmatch(r"[a-z0-9][a-z0-9-]{0,18}", sandbox)
    # Do not supply ENV here: the sandbox's creation settings must provide it.
    command = ["openshell", "--gateway", "openshell", "--workspace", "default",
               "sandbox", "exec", sandbox, "--no-login-shell", "--tty", "--timeout", "30",
               "--", "/usr/bin/env", "TERM=xterm", "/bin/sh",
               "-ic" if interactive else "-c", "printf LIVE_SH_OK"]
    # Keep the named gateway and verified TLS, regardless of ambient overrides.
    env = {key: value for key, value in os.environ.items()
           if key not in ("OPENSHELL_GATEWAY_ENDPOINT", "OPENSHELL_GATEWAY_INSECURE")}
    output = subprocess.run(command, check=True, capture_output=True, text=True,
                            timeout=45, env=env).stdout
    if interactive:
        assert output.count(TITLE) == 1
        assert output.index(TITLE) < output.index("LIVE_SH_OK")
        assert "\x1b[1;31m" in output and "\x1b[0m" in output
    else:
        assert output == "LIVE_SH_OK"
