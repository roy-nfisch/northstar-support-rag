"""Bounded in-process metrics for the single-worker local API."""

from collections.abc import Callable, Sequence
from time import perf_counter

from fastapi import Request
from fastapi.responses import Response
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_PLAIN_0_0_4
from starlette.routing import BaseRoute, Mount, Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..pipeline import AnswerStatus
from ..settings import LIVE_MODE
from .models import Mode

_BUCKETS = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1,
    2.5,
    5,
    10,
    30,
    60,
    90,
    120,
    180,
    240,
    300,
    360,
)


class ApiMetrics:
    def __init__(self, mode: Mode) -> None:
        """Create an isolated registry with bounded route, mode and outcome labels."""
        self.registry = CollectorRegistry()
        self._mode = mode
        self._requests = Counter(
            "northstar_http_requests_total",
            "Completed HTTP responses by route and status.",
            ("route", "status"),
            registry=self.registry,
        )
        self._duration = Histogram(
            "northstar_http_request_duration_seconds",
            "Time to complete an HTTP response in seconds.",
            ("route", "mode"),
            buckets=_BUCKETS,
            registry=self.registry,
        )
        self._outcomes = Counter(
            "northstar_rag_outcomes_total",
            "RAG outcomes received by the question endpoints.",
            ("mode", "outcome"),
            registry=self.registry,
        )
        for status in AnswerStatus:
            self._outcomes.labels(mode=mode, outcome=status.value)

    def observe_request(
        self, route: str, status: int, elapsed: float, *, live_openai: bool = False
    ) -> None:
        """Count a completed response and observe its duration in seconds."""
        self._requests.labels(route=route, status=str(status)).inc()
        mode = LIVE_MODE if live_openai else self._mode
        self._duration.labels(route=route, mode=mode).observe(elapsed)

    def observe_outcome(self, outcome: AnswerStatus, *, live_openai: bool = False) -> None:
        """Count an answer outcome under the local or live generation mode."""
        mode = LIVE_MODE if live_openai else self._mode
        self._outcomes.labels(mode=mode, outcome=outcome.value).inc()


class RequestMetrics:
    def __init__(
        self,
        app: ASGIApp,
        metrics: ApiMetrics,
        routes: dict[Callable[..., object], str],
    ) -> None:
        """Bind the application, metric registry and registered endpoint templates."""
        self._app = app
        self._metrics = metrics
        self._routes = routes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Observe completed HTTP responses while forwarding the ASGI stream."""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = perf_counter()
        status = 0

        async def send_response(message: Message) -> None:
            """Forward a message and record metrics after its response body completes."""
            nonlocal status
            await send(message)
            message_type = message["type"]
            if message_type == "http.response.start":
                status = message["status"]
                return
            completed = message_type == "http.response.pathsend" or (
                message_type == "http.response.body" and not message.get("more_body")
            )
            if completed and 100 <= status <= 599:
                self._observe_response(scope, status, perf_counter() - started)

        await self._app(scope, receive, send_response)

    def _observe_response(self, scope: Scope, status: int, elapsed: float) -> None:
        """Resolve bounded route labels and omit metrics-scrape requests."""
        route = getattr(scope.get("route"), "path_format", None)
        if route is None:
            route = self._routes.get(scope.get("endpoint"), "unmatched")
        if route == "/metrics" and scope["method"] == "GET":
            return
        live_openai = scope["method"] == "POST" and route in (
            "/evaluation/openai", "/questions/ask/openai"
        )
        self._metrics.observe_request(route, status, elapsed, live_openai=live_openai)


def endpoint_templates(
    routes: Sequence[BaseRoute],
) -> dict[Callable[..., object], str]:
    # FastAPI records API routes in the scope. Starlette's built-in routes and
    # mounts expose their endpoint instead. Resolve those from registered routes.
    """Map registered Starlette endpoint callables to route templates."""
    templates = {}
    for route in routes:
        if isinstance(route, Mount):
            templates[route.app] = route.path_format
        elif isinstance(route, Route):
            templates[route.endpoint] = route.path_format
    return templates


async def scrape_metrics(request: Request) -> Response:
    """Return the app registry in Prometheus text format with caching disabled."""
    metrics: ApiMetrics = request.app.state.metrics
    return Response(
        generate_latest(metrics.registry),
        media_type=CONTENT_TYPE_PLAIN_0_0_4,
        headers={"Cache-Control": "no-store"},
    )
