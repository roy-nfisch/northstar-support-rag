#!/usr/bin/env python3
"""Preview, create or inspect one project sandbox; never configure credentials."""

import argparse
import json
import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_CHECK = """import re, subprocess, sys
if not (3, 13, 18) <= sys.version_info[:3] < (3, 14):
    sys.exit('Python must be >=3.13.18,<3.14')
match = re.match(r'uv (\\d+)\\.(\\d+)\\.(\\d+)(?:\\s|$)', subprocess.check_output(['uv', '--version'], text=True))
if match is None or tuple(map(int, match.groups())) < (0, 13, 13):
    sys.exit('uv must be >=0.13.13')
"""
TOOLS_CHECK = """set -eu
for tool in python3 uv git codex
do
    command -v "$tool" >/dev/null
    readlink -f "$(command -v "$tool")"
done
python3 -c """ + shlex.quote(VERSION_CHECK) + """
python3 --version
uv --version
git --version
codex --version
"""


def run(args):
    """Return checked command output with a ten-minute timeout, propagating failures."""
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=600).stdout


def config(path):
    """Validate the runtime JSON and resolve its policy relative to the config file."""
    data = json.loads(path.read_text())
    expected = {"gateway", "workspace", "sandbox", "image", "policy"}
    if not isinstance(data, dict) or set(data) != expected or any(not isinstance(v, str) or not v for v in data.values()):
        raise ValueError("Config must contain only gateway, workspace, sandbox, image and policy strings")
    for key in ("gateway", "workspace", "sandbox"):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", data[key]):
            raise ValueError(f"Invalid {key}")
    if data["image"] != "rag-tools:reviewed" and not re.fullmatch(r"[a-zA-Z0-9./:_-]+@sha256:[0-9a-f]{64}|sha256:[0-9a-f]{64}", data["image"]):
        raise ValueError("image must be rag-tools:reviewed, an immutable registry digest or local sha256 image ID")
    policy = (path.parent / data["policy"]).resolve()
    if not policy.is_file():
        raise ValueError("Policy file does not exist")
    data["policy"] = str(policy)
    return data


def main(argv=None):
    """Plan, create or check the configured sandbox, returning zero on success."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "create", "check"), nargs="?", default="plan")
    parser.add_argument("--config", type=Path, default=ROOT / "config/openshell/runtime.json")
    args = parser.parse_args(argv)
    snapshot = None
    try:
        if os.environ.get("OPENSHELL_GATEWAY_ENDPOINT"):
            raise ValueError("Unset OPENSHELL_GATEWAY_ENDPOINT so the configured gateway is used")
        if os.environ.get("OPENSHELL_GATEWAY_INSECURE", "").lower() not in ("", "0", "false"):
            raise ValueError("Unset OPENSHELL_GATEWAY_INSECURE to require verified gateway TLS")
        settings = config(args.config.resolve())
        if args.mode == "create":
            # Lint, display and apply the same private snapshot, even if the
            # source policy is edited while the confirmation prompt is open.
            snapshot = tempfile.TemporaryDirectory(prefix="rag-policy-")
            policy = Path(snapshot.name) / "policy.yaml"
            policy.write_bytes(Path(settings["policy"]).read_bytes())
            policy.chmod(0o600)
            settings["policy"] = str(policy)
        if run(["openshell", "--version"]).strip() != "openshell 0.1.10":
            raise ValueError("This bootstrap supports OpenShell 0.1.10; review newer versions first")
        run(["openshell", "policy", "lint", settings["policy"]])
        base = ["openshell", "--gateway", settings["gateway"], "--workspace", settings["workspace"]]
        print("Operator commands (printed only):")
        for action in ("get", "stop", "start"):
            print(shlex.join(base + ["sandbox", action, settings["sandbox"]]))
        print(shlex.join(base + ["sandbox", "exec", settings["sandbox"], "--tty", "--", "/bin/bash"]))
        print("Cleanup deletes workspace data. Review and approve separately:")
        print(shlex.join(base + ["sandbox", "delete", settings["sandbox"]]))
        # A failed inventory is an error, never evidence that the name is free.
        response = json.loads(run(base + ["sandbox", "list", "-o", "json"]))
        if not isinstance(response, dict) or response.get("next_page_token"):
            raise ValueError("Incomplete sandbox inventory; inspect it manually before creation")
        inventory = response.get("sandboxes")
        if not isinstance(inventory, list) or any(not isinstance(s, dict) or "name" not in s for s in inventory):
            raise ValueError("Unexpected sandbox inventory format")
        exists = any(s["name"] == settings["sandbox"] for s in inventory)
        if args.mode == "check":
            if not exists:
                raise ValueError("Sandbox does not exist")
            state = json.loads(run(base + ["sandbox", "get", settings["sandbox"], "-o", "json"]))
            if not isinstance(state, dict) or state.get("phase") != "Ready":
                raise ValueError("Sandbox is not Ready")
            print(run(base + ["sandbox", "exec", settings["sandbox"], "--no-login-shell", "--no-tty", "--timeout", "60", "--",
                              "/bin/sh", "-c", TOOLS_CHECK]).strip())
            print("Basic tools checked; policy, image identity, SSH and application acceptance need separate verification.")
            return 0
        if exists:
            raise ValueError("Sandbox name already exists; use check or choose a new name. Nothing overwritten")
        image = json.loads(run(["docker", "image", "inspect", settings["image"], "--format", "{{json .}}"]))
        if not isinstance(image, dict) or image.get("Os") != "linux" or image.get("Architecture") not in ("arm64", "amd64"):
            raise ValueError("Expected a locally available Linux arm64/amd64 image")
        image_id = image.get("Id", "")
        if not isinstance(image_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
            raise ValueError("Image inspection did not return a valid immutable local ID")
        # Resolve the built local tag once. Retagging during confirmation cannot
        # change the image supplied to OpenShell.
        selected_image = image_id if settings["image"] == "rag-tools:reviewed" else settings["image"]
        command = base + ["sandbox", "create", "--name", settings["sandbox"],
                          "--from", selected_image, "--policy", settings["policy"],
                          # OpenShell exec sessions do not inherit Docker's ENV.
                          "--env", "ENV=/etc/profile.d/openshell-warning.sh",
                          "--approval-mode", "manual", "--no-auto-providers", "--detach",
                          "--", "/bin/sh", "-c", "exec sleep infinity"]
        print(f"Local image architecture: {image['Architecture']}. Verify it matches the gateway before confirming.")
        print("Policy to review:")
        print(Path(settings["policy"]).read_text())
        print("Creation arguments:", json.dumps(command))
        print("No providers, source upload, SSH edits, forwards or application startup.")
        print("No port is opened or reserved. Check forwarding ports during handover.")
        if args.mode == "plan":
            return 0
        if input(f"Type {settings['sandbox']} to create this sandbox: ") != settings["sandbox"]:
            raise ValueError("Creation cancelled")
        print("Creating. On failure inspect the named sandbox; no automatic deletion or retry.")
        run(command)
        print("Creation command completed. Run check; then follow docs/openshell.md for reviewed handover.")
        return 0
    except (OSError, ValueError, subprocess.SubprocessError, EOFError) as error:
        # Do not echo external output, environments or authentication diagnostics.
        message = str(error) if isinstance(error, ValueError) else type(error).__name__
        parser.exit(1, f"Bootstrap stopped: {message}\n")
    finally:
        if snapshot is not None:
            snapshot.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
