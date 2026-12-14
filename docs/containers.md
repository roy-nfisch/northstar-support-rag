# Standalone container demo

Run the application on the Mac with Docker and Docker Compose.
OpenShell remains the development checkout. Choose one application instance to
own an index at a time. The application container runs as UID 1000 and uses
locked CPU dependencies with the pinned MiniLM snapshot.

This project's Mac recovery checkout stays inactive. CI builds the reviewed
application source in its own checkout.

## Prepare and start

First, in the active **OpenShell checkout**, stage the verified public model
with permissions readable by the container's UID 1000. The private cache stays
intact.

```sh
uv run --locked --no-sync python scripts/bootstrap/container-model-cache.py
```

Next, open **Mac Terminal**, outside SSH, in your Mac project directory.
Use Bash or Zsh. Deployment copies go under the ignored `storage/deployments/`
directory. Export the application inputs and staged public model from OpenShell.
Keep this Terminal open for the remaining commands. Continue when the export
prints its deployment path.

```sh
set -o pipefail
mkdir -p storage/deployments
rag_deploy_dir=$(mktemp -d "$PWD/storage/deployments/northstar-rag.XXXXXX")
ssh -o ForwardAgent=no rag-workspace 'set -eu
cd /sandbox/mle-rag-pipeline-project
tar --exclude="__pycache__" --exclude="*.py[cod]" -czf - \
  Dockerfile .dockerignore compose.yaml pyproject.toml uv.lock src data \
  config/minilm.json config/calibration.json config/frozen storage/container-models/minilm \
  tests/container/smoke.py compose.monitoring.yaml monitoring.env.example monitoring' \
  | tar -xzpf - -C "$rag_deploy_dir" &&
  cd "$rag_deploy_dir" &&
  printf 'Deployment copy: %s\n' "$rag_deploy_dir"
```

This copy is for building and running the image. Make source changes in
OpenShell, then export a fresh copy. The Mac checkout's source stays inactive.
The host home directory, SSH agent, and Docker socket are not mounted into
OpenShell or the application container.
Compose uses the fixed project name `northstar-rag`, so a new deployment copy
can reuse its index and report volumes.

The export also includes the optional [monitoring setup](monitoring.md). The
application commands below start only the app.

Check that Mac port 8000 is free before starting Compose. If an SSH tunnel to
the OpenShell app is using that port, close its terminal with Ctrl-C first.
The OpenShell app can keep running with its own separate index.

```sh
lsof -nP -iTCP:8000 -sTCP:LISTEN
```

From that deployment directory in **Mac Terminal**:

```sh
docker compose -p northstar-rag -f compose.yaml stop app
docker compose -p northstar-rag -f compose.yaml build app
docker compose -p northstar-rag -f compose.yaml run --rm app python -m northstar_rag rebuild
docker compose -p northstar-rag -f compose.yaml up -d --wait app
```

Open `http://127.0.0.1:8000/`. Compose maps the host's loopback interface to port
8000 inside the container. The Dockerfile's health probe requests
`http://127.0.0.1:8000/health`. Compose sets its interval to 10 seconds, allows
60 seconds for startup, and marks the container unhealthy after three failed
checks. `docker compose -p northstar-rag -f compose.yaml ps` shows its health state. A server
startup opens the existing index and loads the model before accepting questions.

The staged public model copy and `config/calibration.json` are mounted read-only. Source
documents, frozen evaluation configurations and the web UI are packaged in the
image. Named volumes hold the index and saved evaluation runs. They are separate
from OpenShell's local index and report directories. To use a new frozen
configuration in Docker, export a fresh deployment copy and rebuild the image.
The default Compose service uses local extraction and needs no OpenAI key.
For the confirmed browser OpenAI option, use the
[OpenShell workflow](openai-comparison.md#run-openai-in-the-browser). It requires
a loopback server and OpenShell credential transport. The Compose service binds
to `0.0.0.0` inside its container and keeps the browser OpenAI option disabled.

Ordinary Docker does not provide OpenShell's credential placeholders. Keep real
credentials outside the image and build context. The build context uses an
allowlist of source, data, dependency files, and non-secret settings.

## Stop and rebuild

After updating encoder dependencies, rebuild persisted indexes with the API
stopped. The index records encoder package versions and refuses an older stack.
Use the same Mac deployment directory and its Compose project.

```sh
docker compose -p northstar-rag -f compose.yaml stop app
docker compose -p northstar-rag -f compose.yaml build app
docker compose -p northstar-rag -f compose.yaml run --rm app python -m northstar_rag rebuild
docker compose -p northstar-rag -f compose.yaml up -d --wait app
```

To remove the app container and its network while keeping stored state, run
this from the Mac deployment directory if you started only the app:

```sh
docker compose -p northstar-rag -f compose.yaml down
```

If you also started monitoring, include the overlay so Compose removes both
sets of containers before it removes the shared network:

```sh
docker compose -p northstar-rag --env-file ../../monitoring.env \
  -f compose.yaml -f compose.monitoring.yaml --profile monitoring down
```

Both commands keep named volumes. See the [monitoring guide](monitoring.md)
to stop only Prometheus and Grafana while the app keeps running.

## Isolated verification

A separate CI job validates the Compose configuration, builds the application
image, and runs its smoke test as the default non-root user with the network
disabled. The test mounts only the verified public model snapshot. It builds a
fresh index, checks health, the UI, custom and random questions, and case
inspection over container loopback. It then saves an offline calibration report,
restarts the server, and loads the same report.

To run the same smoke script from the Mac deployment copy, build the image and
run it with external networking disabled. These commands need Docker only and
do not install a Python environment on the Mac.

```sh
docker build -t northstar-rag:local .
docker run --rm --interactive --pull=never --network=none \
  --cap-drop=ALL --security-opt=no-new-privileges \
  --volume "$PWD/storage/container-models/minilm:/app/storage/models/minilm:ro" \
  northstar-rag:local python - < tests/container/smoke.py
```

The OpenShell development environment has no Docker client or socket. Image
execution is verified on the trusted Docker host or by the isolated CI job.
