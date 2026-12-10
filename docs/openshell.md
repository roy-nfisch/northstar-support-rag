# OpenShell development setup

Run development tools in one OpenShell sandbox with one project checkout.
The host machine manages OpenShell. In our setup, VS Code on the host and Codex
in Tart connect to the same checkout over SSH.

This guide prepares the development environment, not the application's Docker
deployment. Credentials and checkout handover are separate approval steps.

## Before you start

On the host machine, you need:

- OpenShell **0.1.10** with a working gateway.
- Docker with access to the image registries and npm for the image build.
- Python **3.13 or newer** to run the bootstrap.
- A POSIX shell for the commands below. They are not PowerShell commands.

Run commands from the project root. Review the Dockerfile and scripts before
giving them access to your host. The bootstrap currently checks for OpenShell
0.1.10. Newer releases need separate compatibility testing before upgrading
the live gateway or changing that check.

## 1. Build the development image

On the **host machine**:

```sh
docker build -t rag-tools:reviewed config/openshell/image
docker image inspect rag-tools:reviewed --format '{{.Id}}'
```

Keep the image ID from the second command for the next step. For example,
`sha256:<image-id>` means the complete `sha256:` value printed by Docker,
without angle brackets.

The image contains Python **3.13.18**, uv **0.13.13**, Node **26.15.0 LTS**,
Codex **0.175.0**, Git and basic shell tools on Debian Bookworm LTS.
The Python, uv and Node images are pinned by digest in the Dockerfile.
Node and uv are copied from build stages, not started as separate services.

Codex installs from npm during the build. No manual archive or login files are
needed. Codex is required inside the sandbox for the Codex Desktop SSH workflow,
not for VS Code itself or the deployed RAG application. Installing it during the
build does not grant npm network access in the running sandbox.

Build locally on a new machine or use a separately reviewed registry image by
digest. A cached image on someone else's machine is not a portable setup.
The gateway must be able to access the selected image and support its architecture.
Apt packages are not snapshot-pinned, so rebuilding is not guaranteed to produce
an identical image.

## 2. Configure and preview the sandbox

On the **host machine**:

```sh
cp -n config/openshell/runtime.example.json config/openshell/runtime.local.json
vim config/openshell/runtime.local.json
```

Set `image` to the image ID from step 1. Review the gateway, workspace and sandbox
name. The defaults use sandbox `rag-workspace` in workspace `default` on gateway
`openshell`. The policy path is relative to the JSON file.

Preview the settings and creation command:

```sh
python3 scripts/bootstrap-openshell.py plan
```

The script checks the CLI version, policy syntax, existing sandbox names and
local Linux image metadata. It prints the architecture for you to compare with
the gateway. It makes no changes, opens no ports and attaches no credentials.
It refuses inherited gateway-endpoint overrides and insecure gateway TLS settings.
Unset those overrides rather than bypassing the check.

The initial policy preserves Landlock and terminal access but requests no
network grants. Review package, pinned-model, project-only Git and agent-login
access before using the sandbox for development. Do not copy another project's
permissions or credential attachments. The baseline does not need an OpenAI key.

## 3. Create and check

After reviewing the preview and approving creation, run on the **host machine**:

```sh
python3 scripts/bootstrap-openshell.py create
python3 scripts/bootstrap-openshell.py check
```

Type the sandbox name exactly as configured. With the default settings:

```text
Type rag-workspace to create this sandbox: rag-workspace
```

Here, you type `rag-workspace` after the colon and press Enter. `yes` will not
confirm creation. If you changed the name in your JSON, type that name instead.

Creation lints, displays and applies the
same private policy snapshot. Existing names or failed checks stop the script.
It never overwrites a sandbox, retries creation or deletes resources.

`check` verifies Ready, each required tool, Python >=3.13.18,<3.14 and uv
>=0.13.13. It prints canonical executable paths for policy review. The automated
probe skips login scripts and has a 60-second timeout.

Before handover, inspect the **effective** policy. A global policy can replace
the sandbox policy, and attached profiles can add permissions:

```sh
openshell --gateway openshell --workspace default policy get rag-workspace --full
```

Replace the example names with those in your JSON settings. Review the native
Codex executable paths too, not just its npm launcher. A successful tool check
does not verify network restrictions, credential handling or application readiness.

## 4. Connect and hand over

The script prints inspect, reconnect, stop and start commands using your settings.
For the default names, open a shell from the **host machine** with:

```sh
openshell --gateway openshell --workspace default sandbox exec rag-workspace --tty -- /bin/bash
```

Handover needs explicit approval. It includes the reviewed commit at
`/sandbox/mle-rag-pipeline-project`, locked dependencies, pinned model cache and
verified SSH access. In our setup, check both host VS Code and the restricted Tart
relay against that same checkout. Keep the existing MLOps connection unchanged.

### Host VS Code

OpenShell's proxy finds the sandbox by name through the gateway. You do not need
to discover or hard-code a sandbox IP. On the **host machine**, inspect the generated entry:

```sh
openshell --gateway openshell --workspace default sandbox ssh-config rag-workspace
```

For our named connection, open `vim ~/.ssh/config` and add a separate block.
Keep existing connections unchanged. The example below uses our Mac's executable
path, `/opt/homebrew/bin/openshell`. On your host, check `command -v openshell`
and replace that path in `ProxyCommand` with its absolute output:

```sshconfig
Host rag-workspace
    HostName openshell-rag-workspace.default
    User sandbox
    StrictHostKeyChecking yes
    UserKnownHostsFile ~/.ssh/rag-workspace-known-hosts
    GlobalKnownHostsFile /dev/null
    ForwardAgent no
    IdentityAgent none
    IdentityFile none
    ServerAliveInterval 15
    ServerAliveCountMax 3
    ProxyCommand /opt/homebrew/bin/openshell ssh-proxy --gateway-name openshell --name rag-workspace --workspace default
```

Replace the gateway, workspace and sandbox name consistently if your settings
differ. `rag-workspace` is the SSH shortcut you will select in VS Code.

Before trusting its key, obtain the expected **public fingerprint** through the
authenticated gateway on the **host machine**:

```sh
openshell --gateway openshell --workspace default sandbox get rag-workspace -o json | \
  python3 -c 'import json,sys; d=json.load(sys.stdin); f=d.get("host_key_fingerprint", "");
if not f.startswith("SHA256:"): raise SystemExit("No usable public host fingerprint")
print("Expected fingerprint:", f)'
```

For the first connection only, ask SSH to display its offered key:

```sh
ssh -o StrictHostKeyChecking=ask -o HostKeyAlgorithms=ssh-ed25519 rag-workspace true
```

Compare the displayed SHA256 fingerprint with the gateway result. Type `yes`
only if they match exactly. SSH saves the public key in the dedicated known-hosts
file. Stop on a missing fingerprint or mismatch. Keep `StrictHostKeyChecking yes`
in the saved config. A changed existing key needs investigation, not blind removal.

Then test `ssh rag-workspace 'hostname; pwd'`. In VS Code, install **Remote - SSH**,
open the Command Palette, choose **Remote-SSH: Connect to Host**, select
`rag-workspace`, then open `/sandbox/mle-rag-pipeline-project` after checkout
handover. Verify the integrated terminal's working directory.

### Codex in Tart

Do not copy the Mac proxy configuration into Tart. It relies on the Mac's gateway
login. Follow the [restricted SSH relay guide](https://github.com/roygrssmn/openshell-dev-guide/blob/main/apps/ssh.md)
to prepare a separate RAG relay, pin both public server identities and configure
Tart's SSH alias. Check its hostname, source IP, keys and fixed sandbox target
against the new setup. Keep the existing MLOps relay unchanged.

Neither connection should copy authentication caches, share the host home
directory, forward its SSH agent or expose its Docker socket.

After handover, edit only the sandbox checkout. Keep the host copy inactive for
recovery. Check loopback port availability when adding the application forward.
Do not claim the UI works before the application exists and forwarding is tested.

If setup fails, use the printed inspect command and leave resources intact for
diagnosis. The script prints a cleanup command but never executes it. Deletion
needs a separate decision because it can remove workspace data.

## Verification

From a prepared project environment:

```sh
uv run --locked pytest -m unit tests/bootstrap/test_bootstrap.py
RAG_TOOLS_IMAGE=rag-tools:reviewed uv run --locked pytest -m docker tests/bootstrap/test_image.py
```

Unit tests fake OpenShell commands. The opt-in Docker test checks the built
toolchain as UID 1000 without network, credentials or mounted host files.
Neither test proves that an OpenShell sandbox boots or that SSH works.

Verified on ARM64: image build, non-root Docker smoke test and a fresh OpenShell
bootstrap run. AMD64 execution, scoped development-access tests, dependency/model
cache setup and SSH handover remain pending.

## Optional image overrides

The default build needs no `.env`. To change the image inputs on the **host machine**:

```sh
cp -n config/openshell/image/.env.example config/openshell/image/.env
vim config/openshell/image/.env
```

The example contains the Dockerfile's pinned image references. To find a new
digest, inspect the chosen image, for example:

```sh
docker buildx imagetools inspect python:3.13.18-slim-bookworm
```

This reads registry metadata, not builds an image. Replace the digest after
`@sha256:` with the 64 hexadecimal characters shown in `Digest:`. Check Linux
architecture support. Repeat for uv or Node if changing those inputs.

Review the local `.env` before loading it, because sourcing executes shell code.
Keep only non-secret `PYTHON_IMAGE`, `UV_IMAGE` and `NODE_IMAGE` references there:

```sh
(
  set -eu
  set -a
  . ./config/openshell/image/.env
  set +a
  docker build --build-arg PYTHON_IMAGE="$PYTHON_IMAGE" \
    --build-arg UV_IMAGE="$UV_IMAGE" --build-arg NODE_IMAGE="$NODE_IMAGE" \
    -t rag-tools:reviewed config/openshell/image
)
```

Docker build does not load `.env` automatically. This subshell loads it only for
the build. The local file is ignored by Git and excluded from the build context.
