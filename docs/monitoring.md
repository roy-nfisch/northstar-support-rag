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
raw paths, source IDs, run IDs, or credentials. Provider calls, failures, timeouts,
and token usage are unavailable in local extractive mode. Add those measurements
at the provider boundary when live generation is implemented.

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

## Native VM setup

The native VM launcher is local to the separately prepared OpenShell workspace.
It generates the initial Grafana password without `monitoring.env` and saves
the password inside the VM at
`storage/monitoring-native/grafana-admin-password`. The Compose instructions
above apply when Grafana runs in Docker on the Mac, even if it scrapes the app
in OpenShell.

## Verify the scrape and dashboard

Once the target is up, send a known request, then ask a question the index can
answer and one that should abstain. Confirm the request counts, latency and
outcome panels change.

To check that request data stays out of metrics, send a harmless test value in
the URL and question. The API rejects the unexpected query parameter before
answering. Run this from Mac Terminal for the Docker app or inside the VM for
the native app. If you use the SSH forward from the Mac, change the port to
`18000`.

```sh
(
  set -eu
  app_url=http://127.0.0.1:8000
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
