# Local monitoring

The API exposes Prometheus metrics at `GET /metrics`. The dashboard shows
request counts, errors, server latency, and answer outcomes. These measure
runtime behavior. The evaluation report is where we assess answer relevance
and faithfulness.

The app's Docker health check requests `/health` to check readiness.
Prometheus reports the target as **UP** when it can scrape `/metrics`.
Check both when diagnosing startup or connectivity.

The metrics use fixed route names, HTTP status codes, the generation mode,
and known answer outcomes. They contain no question or answer text, query strings,
raw paths, source IDs, run IDs, or credentials. The current Prometheus endpoint
omits provider-specific calls, failures, timeouts, and token usage, including
when browser OpenAI is enabled.

## Start with Docker on the Mac

Follow the [container guide](containers.md) to create a fresh deployment copy.
From that directory in Mac Terminal, copy
[`monitoring.env.example`](../monitoring.env.example) to `../../monitoring.env`.
That destination is `storage/monitoring.env` under your Mac project directory.
Reuse that file on later deployments.

```sh
if [ ! -e ../../monitoring.env ]; then
  (umask 077; cp monitoring.env.example ../../monitoring.env)
fi
vim ../../monitoring.env
```

Fill in the blank `NORTHSTAR_GRAFANA_PASSWORD` with your own password. Compose
requires a value. Use single quotes if the password contains dollar signs or
spaces. Grafana uses this value to create the initial administrator account.
Use Grafana's settings to change an existing password. Keep the file private
and use `config --quiet` to validate Compose without printing the password.

Check for port conflicts with `lsof -nP -iTCP:9090 -iTCP:3000 -sTCP:LISTEN`.
In the same Mac Terminal, define `rag_monitor` as a shell function to reuse
the Compose files and options. Define it again if you open another terminal
for the monitoring commands.

```sh
rag_monitor() {
  docker compose -p northstar-rag --env-file ../../monitoring.env \
    -f compose.yaml -f compose.monitoring.yaml --profile monitoring "$@"
}
rag_monitor config --quiet
rag_monitor up -d prometheus grafana
```

Start the app separately using the container guide if it is not already running.
Check it with `curl -fsS http://127.0.0.1:8000/metrics`. If it returns HTTP 404,
rebuild the image from the fresh deployment copy using the
[container instructions](containers.md#prepare-and-start).
Prometheus scrapes `app:8000` over the Compose network. Open
[Prometheus Targets](http://127.0.0.1:9090/targets) and look for the
`northstar` target to report **UP**. Open [Grafana](http://127.0.0.1:3000/),
sign in as `admin`, and select **Northstar runtime** under Dashboards.

## Scrape the OpenShell app from Docker

Keep the OpenShell server running on its loopback port using the
[API guide](api.md#run-in-openshell). In a separate Mac Terminal, open
the loopback-only forward if it is not already running:

```sh
ssh -o ForwardAgent=no -o ExitOnForwardFailure=yes \
  -N -L 127.0.0.1:18000:127.0.0.1:8000 rag-workspace
```

In the Mac deployment terminal, select the alternate scrape file:

```sh
curl -fsS http://127.0.0.1:18000/metrics
export NORTHSTAR_PROMETHEUS_CONFIG=./monitoring/prometheus.openshell.yml
rag_monitor up -d prometheus grafana
```

Use Docker Desktop's [host DNS name](https://docs.docker.com/desktop/features/networking/networking-how-tos/#connect-a-container-to-a-service-on-the-host)
for traffic to the Mac.
Check the actual container route in **Prometheus Targets**. The first
`curl` only checks the SSH forward from the Mac. If the target stays down,
keep the forward on loopback and use the Docker app configuration instead.
This route depends on the Mac Docker Desktop setup.

To switch back, run `unset NORTHSTAR_PROMETHEUS_CONFIG`, then repeat
`rag_monitor up -d prometheus grafana`. After a switch, allow one Grafana
query window (`$__rate_interval`) before the start of the displayed range
to exclude samples from the previous target.

## Native monitoring on the demo VM

This runbook assumes a separately provisioned Linux ARM64 OpenShell demo VM.
For a fresh checkout, follow the [Docker setup](#start-with-docker-on-the-mac).
The standard OpenShell setup leaves the native launcher and archives unstaged.
For the demo VM, obtain these files from the workspace operator and put them
in `storage/monitoring-native/`:

- `start.py`, the native monitoring launcher
- `prometheus-3.17.0.linux-arm64.tar.gz`
- `grafana_13.4.0_47910217634_linux_arm64.tar.gz`

The launcher verifies both archive checksums. Follow the [API guide](api.md#run-in-openshell)
to start the app on VM port 8000. In a second VM terminal, run this from the
project root using the project's Python version.

```sh
python3 storage/monitoring-native/start.py
```

The launcher binds both services to VM loopback and checks that Prometheus can
scrape the app.

### Open the SSH tunnel

In **Mac Terminal**, open a tunnel for the app, Prometheus, and Grafana. Use the
direct SSH alias configured in the [OpenShell setup guide](openshell.md#host-vs-code).
The example uses `rag-workspace`. If the app tunnel is already open, omit the
8000 forwarding line.

```sh
ssh -N -o ForwardAgent=no -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:8000:127.0.0.1:8000 \
  -L 127.0.0.1:9090:127.0.0.1:9090 \
  -L 127.0.0.1:3000:127.0.0.1:3000 \
  rag-workspace
```

Leave the terminal open while using the services. Press Ctrl-C to close the
tunnel. The VM services keep running. Open [Northstar](http://127.0.0.1:8000/).
Check for **UP** in [Prometheus Targets](http://127.0.0.1:9090/targets). Sign in
to [Grafana](http://127.0.0.1:3000/) as `admin` and open **Northstar runtime**.
View the initial Grafana password privately in a VM terminal with
`vim -R storage/monitoring-native/grafana-admin-password`.

### Stop native monitoring

The launcher detaches the monitoring processes. Run the following in the demo
VM from the project root to send each service a graceful stop signal. It
checks the executable of each recorded PID before signaling it and skips stale
PID records. The app, dashboard state, and stored samples are preserved.

```sh
python3 - <<'PYTHON'
import json
import os
import signal
from pathlib import Path

root = Path("storage/monitoring-native").resolve()
pids = json.loads((root / "pids.json").read_text())
executables = {
    "prometheus": root / "prometheus/prometheus",
    "grafana": root / "grafana/bin/grafana",
}
for name, executable in executables.items():
    pid = pids[name]
    try:
        if Path(f"/proc/{pid}/exe").readlink() != executable:
            print(f"Skipped {name}: PID {pid} is running a different executable")
            continue
        os.kill(pid, signal.SIGTERM)
        print(f"Sent SIGTERM to {name}")
    except (FileNotFoundError, ProcessLookupError):
        print(f"{name} already stopped")
PYTHON
```

Confirm the Prometheus and Grafana endpoints stop responding before restarting
the launcher. Keep `storage/monitoring-native/` to retain the data and settings.

## Verify the scrape and dashboard

Once the target is up, send a known request, then ask a question the index can
answer and one that should abstain. Confirm the request counts, latency and
outcome panels change.

To check that request data stays out of metrics, send a harmless test value in
the URL and question. The API rejects the unexpected query parameter before
answering. Run this from Mac Terminal for the Docker app or inside the VM for
the native app. If you use an SSH forward from the Mac, set `app_url` to the
local port you forwarded, such as `http://127.0.0.1:18000`.

```sh
(
  set -eu
  app_url=${app_url:-http://127.0.0.1:8000}
  test_value="northstar-metrics-check-$(date +%s)-$$"

  status=$(curl -sS -o /dev/null -w '%{http_code}' \
    -H 'Content-Type: application/json' \
    --data "{\"question\":\"$test_value\"}" \
    "$app_url/questions/ask?metrics_check=$test_value")
  if [ "$status" != 422 ]; then
    printf 'Expected HTTP 422, got %s\n' "$status" >&2
    exit 1
  fi

  metrics=$(curl -fsS "$app_url/metrics")
  if printf '%s\n' "$metrics" | grep -Fq "$test_value"; then
    printf 'Metrics check failed. The test value appeared in /metrics.\n' >&2
    exit 1
  fi
  if ! printf '%s\n' "$metrics" |
    grep -Fq 'northstar_http_requests_total{route="/questions/ask",status="422"}'; then
    printf 'Metrics check failed. The expected route counter is missing.\n' >&2
    exit 1
  fi
  printf 'HTTP 422 was counted and the test value stayed out of /metrics.\n'
)
```

In Prometheus, query `northstar_http_requests_total{status="422"}` to check the
counter directly. If a series appears for the first time, let
Prometheus scrape it, then repeat the request to see the increase on the
dashboard.

## Stop Docker monitoring on the Mac

From the Mac deployment directory, run `rag_monitor stop prometheus grafana`
to stop monitoring and preserve the app, dashboard state and stored samples.
Prometheus is configured for
seven days of retention. Named volumes `northstar-rag_prometheus-data` and
`northstar-rag_grafana-data` hold monitoring state. To intentionally reset only
monitoring, stop the services, remove their containers with
`rag_monitor rm prometheus grafana`, then remove those two named volumes.
Removing the Grafana volume also resets its local account.
