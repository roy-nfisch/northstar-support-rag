# OpenShell development setup

Run development tools in one OpenShell sandbox with one project checkout.
The host machine manages OpenShell. In our setup, VS Code on the host and Codex
in Tart connect to the same checkout over SSH.

This guide prepares a new development environment. The [container guide](containers.md)
covers Docker deployment. Credentials and checkout handover are separate steps.

The examples use gateway `openshell`, workspace `default`, and sandbox/SSH alias
`rag-workspace`, as configured in `config/openshell/runtime.json`.
Use your reviewed target names consistently in host commands and SSH settings.
If your environment is already prepared, start with the [API guide](api.md).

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

The checked-in configuration uses this local `rag-tools:reviewed` tag.
The bootstrap resolves it to an immutable local image ID before approval and
uses that ID for creation, even if the tag is changed while you confirm.

The image contains Python **3.13.18**, uv **0.13.13**, Node **26.15.0 LTS**,
Codex **0.175.0**, Git, Vim and basic shell tools on Debian Bookworm LTS.
The Python, uv and Node images are pinned by digest in the Dockerfile.
Node and uv are copied from build stages, not started as separate services.

Interactive Bash and sh terminals show a red warning not to enter real keys,
passwords or deployment tokens. It reuses the warning from
[openshell-dev-guide](https://github.com/roygrssmn/openshell-dev-guide/blob/main/tools/install-shell-warning.sh).
The image includes the banner directly because the guide's runtime installer
intentionally refuses to run outside OpenShell, including during Docker builds.
No installer guard was weakened.

The bootstrap also sets the non-secret `ENV=/etc/profile.d/openshell-warning.sh`
in the sandbox's creation settings. Docker's image environment alone does not
reach OpenShell exec sessions, so non-login `sh` needs this explicit setting.
It is a shell startup path, not a credential.

The banner appears once per interactive shell with terminal output. Non-interactive
commands and SSH probes stay quiet. A `dumb` terminal gets plain text rather than
colour codes. Bash login/non-login and sh startup are covered by the image hooks.
Custom startup files, an overridden `ENV`, or disabling startup processing can
bypass them. This is a visual reminder, not a security control or proof of isolation.
Rebuild the development image to receive it. This does not update existing sandboxes.
Sandboxes created before the explicit `ENV` setting need separate review before
replacement. Do not delete an existing workspace to pick up this change.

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

Use the checked-in `config/openshell/runtime.json` directly. It selects sandbox
`rag-workspace`, workspace `default`, gateway `openshell` and the restrictive
`sandbox-policy.yaml`. No copied example or placeholder is required.
On the **host machine**, preview the settings and creation command:

```sh
python3 scripts/bootstrap-openshell.py plan
```

If your gateway or workspace differs, copy `runtime.json` to the ignored
`runtime.local.json`, edit it with `vim`, and pass
`--config config/openshell/runtime.local.json` to each bootstrap command.
The policy path is relative to the JSON file. Never put credentials in either file.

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

For the draft credential and network templates, see the steps below. Their
tests check template contents and offline schemas, not live enforcement.

From a prepared project environment:

```sh
uv run --locked pytest -m unit tests/bootstrap tests/openshell
uv run --locked pytest -m integration tests/bootstrap tests/openshell
RAG_TOOLS_IMAGE=rag-tools:reviewed uv run --locked pytest -m docker tests/bootstrap
```

After creating a separately approved, credential-free test sandbox, check the
actual OpenShell exec startup path from the **host machine**:

```sh
RAG_TEST_SANDBOX=rag-sh-check uv run --locked pytest -m integration tests/bootstrap/test_shell_warning.py
```

Here `rag-sh-check` is an example of a prepared, running test sandbox. Use its
actual name. These opt-in tests only execute shell probes. They do not create or
start sandboxes, attach providers, or change policies. They verify the warning
without setting `ENV` in the test command, and check that automated commands
with a TTY stay quiet. The color probe sets `TERM=xterm`, not `ENV`.
It uses gateway `openshell` and workspace `default`, ignoring gateway-endpoint
and insecure-TLS environment overrides.
Leave `RAG_TEST_SANDBOX` unset for offline-only checks.

Tests carry explicit pytest decorators: `unit`, `integration` or `docker`.
Unit tests fake external commands. Integration tests exercise real local Git
configuration isolation and OpenShell policy lint. Profile lint is opt-in because
it can contact the gateway. These integration tests make no remote Git requests.
The opt-in Docker tests check the built toolchain as UID 1000 and the terminal
warning, without network, credentials or mounted host files. These tests do not
prove that an OpenShell sandbox boots or that SSH works.

The original ARM64 setup verified the image build, non-root Docker checks, and
credential-free OpenShell boot and shell checks, including non-login `sh` with
the explicit startup setting. Those checks left AMD64 execution and private Git
authentication unverified. Check the target gateway separately for current access.
Host model-cache preparation, locked dependency installation, snapshot transfer
and offline CPU encoding in OpenShell are verified. SSH access, host VS Code
and remote Codex command execution are also verified. The active development
checkout has been handed over to OpenShell.

## CPU dependencies and MiniLM cache

The project installs CPU-only PyTorch. MiniLM needs no API key.
The [ADR](adr/001-rag-pipeline.md#cpu-dependencies-and-pinned-model-cache)
explains the dependency and cache choices.

On the **host machine**, from the project root:

```sh
uv sync --locked
uv run --no-project --python 3.13 scripts/bootstrap/model-cache.py download
uv run --no-project --python 3.13 scripts/bootstrap/model-cache.py verify
uv run --locked python scripts/bootstrap/model-cache.py check
```

The download/verify commands need only Python's standard library. The explicit
uv command avoids an older system `python3`. `check` needs the locked environment.

`config/minilm.json` records the pinned revision, required files and checksums.
Downloads use public HTTPS without a Hugging Face token or login cache.
An unrecognised redirect host stops the download for review.

Files are staged under ignored `storage/models/minilm/`. The helper checks every
file before publishing the revision directory and reuses an existing valid cache.
Missing or changed files, symbolic links and unexpected entries stop the check.
Preserve a damaged snapshot for inspection and choose a new `--cache-dir` rather
than overwriting it.

Prepare one snapshot at a time in a private directory. Do not modify it while
transferring or loading it. Checksums detect changes, not malicious concurrent editing.

`check` loads the verified local Safetensors files on CPU, with remote code and
token use disabled. It checks two short encodings, not retrieval quality.

For the opt-in real-model integration and isolated Docker check, set the path
printed by the download command. With the current manifest, for example:

```sh
export RAG_MODEL_CACHE="$PWD/storage/models/minilm/1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
uv run --locked pytest tests/bootstrap/test_model_cache.py -m integration
RAG_TOOLS_IMAGE=rag-tools:reviewed uv run --locked pytest tests/bootstrap/test_model_cache.py -m docker
```

The two Dockerfiles have separate jobs:

- `config/openshell/image/Dockerfile` builds the development tools for OpenShell.
- `tests/bootstrap/cpu-model.Dockerfile` extends that image only to test locked
  CPU dependencies and the model. Pytest builds it automatically, not as a second service.

The test sends only approved files and the verified public snapshot to Docker.
Dependency installation needs host network access. Encoding runs non-root with
network disabled, no host mounts and no credentials. The container is removed,
but its image stays cached. This test does not change an OpenShell sandbox.

After separate transfer approval, upload **only** the verified snapshot directory
to the matching `storage/models/minilm/<revision>` inside the prepared checkout.
Stop if that destination already exists. Verify it there with the same manifest
before use. Never transfer `.venv`, a complete Hugging Face cache or login files.
This keeps model-download hosts out of the sandbox policy.

The host commands above do not change OpenShell. Before running `uv sync` there,
review and approve uv's package routes. The current development policy does not
include the extra PyTorch CPU-wheel hosts. Do not enable general internet access
to work around a blocked download.

## Credentials and scoped access

The checked-in policies describe the initial project setup. Inspect the target
sandbox's effective policy and existing attachments before using these commands.
A prepared environment may already have the required access. Review any proposed
change against that environment and obtain approval before applying it.
Use a disposable sandbox for dummy-credential checks.

### 1. Review the configurations

On the **host machine**, from the project root:

```sh
openshell policy lint config/openshell/development-policy.yaml
```

Policy lint is offline. Profile lint can contact the configured gateway even
though it does not register anything. After approving that read-only validation:

```sh
openshell profile lint --file config/openshell/github-profile.yaml
openshell profile lint --file config/openshell/openai-profile.yaml
```

The development policy keeps the bootstrap isolation settings and adds
uv package reads, this repository's Git reads and the observed ARM64 Codex
sign-in binary. The profile files contain rules, never credentials. The OpenAI
profile is configured for Chat Completions only, matching the application's
`POST /v1/chat/completions` transport. The application also requires runtime opt-in
and an approved provider attachment.

No model-storage access is included. The pinned revision and public-file hashes
are in `config/minilm.json`. Use the host-staged workflow above, then approve and
verify the snapshot transfer separately. CPU-wheel package routes also need
separate review before sandbox installation. A failed download is not permission
for general internet.

#### Apply development access only after approval

The initial sandbox has no network grants. Importing a credential profile does
not replace its base policy. After explicit approval, use the trusted **host
machine** to inspect the existing base and effective policies:

```sh
openshell --gateway openshell --workspace default policy get rag-workspace --base
openshell --gateway openshell --workspace default policy get rag-workspace --full
```

Compare them with `config/openshell/development-policy.yaml`. Preserve the existing
filesystem, Landlock and terminal protections. Check every attached profile and
any global policy. This is a complete replacement, not a merge. Stop if it would
discard unrelated settings, if a global policy overrides it, or if the repository
or native executable paths do not match. Keep a private recovery copy of the
authored base, not an effective-policy export presented as an authored file.

Only after that review and approval, verify the named gateway's address and TLS
trust in the host configuration. Run this guarded update, replacing names only
with the reviewed target settings:

```sh
(
  set -eu
  test -z "${OPENSHELL_GATEWAY_ENDPOINT-}" || { printf '%s\n' 'Gateway endpoint override refused' >&2; exit 1; }
  case ${OPENSHELL_GATEWAY_INSECURE-} in
    ''|0|false) ;;
    *) printf '%s\n' 'Insecure gateway TLS refused' >&2; exit 1 ;;
  esac
  unset OPENSHELL_GATEWAY_ENDPOINT OPENSHELL_GATEWAY_INSECURE
  openshell --gateway openshell --workspace default policy set rag-workspace \
    --policy config/openshell/development-policy.yaml --wait
  openshell --gateway openshell --workspace default policy get rag-workspace --full
)
```

Never add `--global` to this project update. Verify the effective result and
allowed/denied requests before continuing. Later profile imports and credential
commands need the same verified gateway, with endpoint and insecure-TLS
overrides unset.

### 2. Choose GitHub permissions

For public reads, try without a token after approved Git network access.
For a private repository, first select its owner/path in your **host shell**:

```sh
export RAG_GITHUB_REPOSITORY=roy-nfisch/mle-rag-pipeline-project
```

Use the corresponding GitHub account in the host browser. The commands above
select this project explicitly. The helper has no default repository and derives
the HTTPS URL from this value. A different target needs matching reviewed
profile/policy routes before authentication, not broader wildcard permissions.

1. Avatar → account **Settings** → **Developer settings**.
2. **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
3. Give it a descriptive name and short expiry. Choose the resource owner from
   the part before `/` in `RAG_GITHUB_REPOSITORY`.
4. Choose **Only select repositories**, then the repository named after `/`.
5. Repository permissions: **Contents → Read-only**. Metadata read access is
   included automatically. Leave other optional permissions unset.

Do not grant Contents write, Pull requests, Actions, Workflows or Administration.
Git fetch/clone can read without push rights. Push/PR work needs a later explicit
decision, matching network rules and token permissions. Do not widen a shared
taxi token. Fine-grained tokens can also read public repositories, so the exact
OpenShell repository route remains important.

### 3. Import approved profiles on the host

Inspect existing profile/provider names first. If one exists, compare its rules
and attached sandboxes rather than overwriting it. After separate approval:

```sh
openshell --gateway openshell --workspace default profile import --file config/openshell/github-profile.yaml
```

This registers rules only. It does not create a token or attach credentials.
Keep the OpenAI profile unimported until its route and purpose are agreed.

### 4. Test with dummy credentials first

After approval, use a **disposable sandbox**, not an existing project sandbox:

```sh
GITHUB_TOKEN=dummy-not-a-real-token openshell --gateway openshell --workspace default provider create \
  --name northstar-github-dummy --type northstar-github-read --credential GITHUB_TOKEN
openshell --gateway openshell --workspace default sandbox provider attach SCRATCH_SANDBOX northstar-github-dummy --wait
```

Replace `SCRATCH_SANDBOX` with the reviewed disposable sandbox name. Open a fresh
process after attachment. Check only whether the variable has the
`openshell:resolve:env:` prefix, never print its value or dump the environment.

Before a real token, verify replacement with a controlled dummy-only fixture
and inspect allowed/denied endpoint decisions. Wrong host, repository and method
must be denied without credential disclosure. A GitHub 401 or successful public
read does not prove replacement or private authentication. Offline template tests
do not prove these live checks passed.
Any controlled replacement fixture must have its own dummy-only profile and
test server. Never change the production profile to bind a real token to it.
Run the fixture and live deny checks only with approval.

### 5. Store a real token only after approval

Use the trusted **host machine**, with host-side agent access inactive during
secret entry. Shared clipboard can mirror a copied token into Tart. Keep that
feature if desired, but enter the token without using the shared clipboard.
Never send a real token through chat, a file in this repo or a VM terminal.

First verify the named gateway's address and TLS trust in your trusted host
configuration. Do not select a gateway from an unverified environment override.
Then open **Bash** on the host and use this hidden-input command:

```bash
(
  set +x
  test -z "${OPENSHELL_GATEWAY_ENDPOINT-}" || { printf '%s\n' 'Gateway endpoint override refused' >&2; exit 1; }
  case ${OPENSHELL_GATEWAY_INSECURE-} in
    ''|0|false) ;;
    *) printf '%s\n' 'Insecure gateway TLS refused' >&2; exit 1 ;;
  esac
  unset OPENSHELL_GATEWAY_ENDPOINT OPENSHELL_GATEWAY_INSECURE
  IFS= read -r -s -p 'GitHub read-only token (hidden): ' GITHUB_TOKEN || exit 1
  printf '\n'
  test -n "$GITHUB_TOKEN" || exit 1
  export GITHUB_TOKEN
  openshell --gateway openshell --workspace default provider create \
    --name northstar-github-key --type northstar-github-read --credential GITHUB_TOKEN
)
```

The CLI reads the token from the environment, not a literal command argument.
This does not protect it from other privileged host processes. If the record
already exists, stop and inspect it instead of creating or replacing it blindly.
Then, only for the approved project sandbox:

```sh
openshell --gateway openshell --workspace default sandbox provider attach rag-workspace northstar-github-key --wait
```

These names assume the default gateway/workspace and the new RAG sandbox.
Use your reviewed settings, not the existing MLOps sandbox or bootstrap test.

### 6. Use Git inside the sandbox

Git does not automatically use `GITHUB_TOKEN`. This bootstrap-only helper lives
under `scripts/bootstrap/`, not in the application. In a **fresh sandbox shell**,
set the approved GitHub repository before running the check:

```sh
export RAG_GITHUB_REPOSITORY=roy-nfisch/mle-rag-pipeline-project
python3 scripts/bootstrap/git-read-check.py
```

Alternatively, keep the non-secret settings in an ignored `.env` inside your
checkout. Copy once, edit the required repository value, then export it:

```sh
cp -n .env.example .env
vim .env
set -a
. ./.env
set +a
python3 scripts/bootstrap/git-read-check.py
```

The helper does not automatically load `.env`. Review it before sourcing because
it is shell code. Keep only the documented non-secret settings in it, never
`GITHUB_TOKEN` or `OPENAI_API_KEY`. Those placeholders come from the provider
attachment and must not be overwritten. Optional entries are commented out so
they do not override derived URLs or enable Docker tests accidentally.

Use the same target inside the sandbox. For a different approved repository,
replace `OWNER/REPOSITORY` below with its actual GitHub path:

```sh
export RAG_GITHUB_REPOSITORY=OWNER/REPOSITORY
python3 scripts/bootstrap/git-read-check.py
```

`RAG_GITHUB_REPOSITORY` means GitHub's `owner/repository`, not a local directory.
It is required, with no fallback. The helper derives `https://github.com/OWNER/REPOSITORY.git`
from it. An optional `RAG_GIT_URL` must match that derived URL exactly. A missing
or empty repository stops before Git or credential handling. Only GitHub HTTPS `.git` URLs are supported, without
embedded credentials, query strings or redirects.

These variables choose the read target, not its permissions. A different repo
also needs separately reviewed matching profile/policy routes and token scope.
The helper does not rewrite, apply or widen those rules automatically.

The helper accepts only a placeholder and uses an isolated temporary directory,
clean Git configuration, no credential prompts, no redirects and verified TLS.
It retains explicit CA environment paths, but not repository/global Git config.
If the injected CA was configured only in Git config, set the verified
`GIT_SSL_CAINFO` path in the sandbox before running it. Never disable TLS.
The encoded header contains a placeholder, not the real token. Do not enable
HTTP tracing to troubleshoot. Errors do not echo raw Git stderr or headers.
This is only a read check, not a general Git wrapper or automatic GUI login.
Prepare clone/fetch during checkout handover and prove private access separately.

### 7. Keep OpenAI and coding-agent login separate

The baseline needs no application OpenAI key. Coding-agent sign-in uses its own
flow and observed executable, not the RAG application's `OPENAI_API_KEY`.
The development policy allows only the observed ARM64 native binary to contact the two named
sign-in hosts. Recheck paths on AMD64 and after image changes.
These are TCP host grants, not restrictions to sign-in URL paths. The executable
can contact other HTTPS routes on those same hosts. Review that trade-off.

Before live generation, agree the model, API route and per-run budget. Use a
dedicated project key with only the required generation permission. Store it via
trusted-host credential entry, validate dummy replacement first, attach it only
after approval, then start fresh app processes. No curl access, model listing,
file upload or second API route is granted by the proposal. One paid smoke call
and paid evaluation remain separate approvals. A placeholder hides the key,
but permitted calls can still spend quota.
Likewise, an interpreter allowlist does not distinguish trusted app code from
other code the agent runs using that interpreter.

### Verify effective access before handover

After any separately approved change, inspect `policy get rag-workspace --full`
with the explicit gateway and workspace. Check the base, global policy and all
attached profiles together. Preserve hard-required isolation and verified TLS.
The development policy is a complete replacement candidate, not an additive
fragment. Never apply it over an existing sandbox's settings without comparison.

Acceptance includes successful allowed package/Git requests, denied wrong routes,
dummy credential replacement, fresh-process behaviour, and cache-only model reuse.
Record live evidence in Jira. Offline checks only:

```sh
uv run --locked pytest -m unit tests/bootstrap tests/openshell
uv run --locked pytest -m integration tests/bootstrap tests/openshell
```

The first checks templates and the Git helper with synthetic inputs. The second
runs local Git configuration checks and offline policy lint, skipping profile
lint by default. After approval, opt
into read-only gateway profile validation with:

```sh
OPENSHELL_PROFILE_LINT=1 uv run --locked pytest -m integration tests/bootstrap tests/openshell
```

None of these applies rules, attaches providers or proves runtime denial.

References: [OpenShell profiles](https://docs.nvidia.com/openshell/v0.1.10/how-it-works/providers/profiles)
and [GitHub token permissions](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens).
