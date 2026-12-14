"""Serve the Northstar question and inspection API and its local web UI."""

import asyncio
import logging
import random
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, asynccontextmanager
from pathlib import Path
from secrets import compare_digest
from threading import Event
from time import perf_counter
from typing import Annotated, cast
from uuid import uuid4

from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, TypeAdapter, ValidationError
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..evaluation import ConfigurationError, load_run
from ..evaluation.models import EvaluationRequest, EvaluationRun, RunId
from ..pipeline import Answer, AnswerStatus
from .metrics import ApiMetrics, RequestMetrics, endpoint_templates, scrape_metrics
from .models import (
    AnswerResponse,
    AskRequest,
    CaseSet,
    CasesResponse,
    ErrorDetail,
    ErrorResponse,
    EvaluationCase,
    HealthResponse,
    IndexResponse,
    OpenAIAskRequest,
    OpenAIConfirmation,
    OpenAIBrowserStatus,
    RandomQuestion,
    ServerSettings,
)
from .openai_browser import OpenAIAttemptClaimed, OpenAIBrowser
from .runtime import Busy, ExecutionSlot, LocalRuntime, open_runtime

_LOG = logging.getLogger(__name__)
_WEB = Path(__file__).resolve().parents[1] / "web"
_ROUTES = APIRouter()
_CASE_FILES = {
    "calibration": "calibration.json",
    "supplemental": "supplemental.json",
    "final": "questions.json",
}
_CASES = TypeAdapter(list[EvaluationCase])
_REQUEST_LIMIT = 16384
_ANSWER_CODES = {
    AnswerStatus.INVALID_INPUT: 422,
    AnswerStatus.INVALID_CITATION: 502,
    AnswerStatus.OPERATIONAL_ERROR: 503,
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        """Store an HTTP status and bounded error detail with caching disabled."""
        super().__init__(code)
        self.status = status
        self.detail = ErrorDetail(code=code, message=message)
        self.headers = {"Cache-Control": "no-store"}


def _error_response(error: ApiError) -> JSONResponse:
    """Serialize a safe API error without exposing exception internals."""
    body = ErrorResponse(error=error.detail)
    return JSONResponse(
        body.model_dump(mode="json"),
        status_code=error.status,
        headers=error.headers,
    )


class _SafeServerErrors:
    def __init__(self, app: ASGIApp) -> None:
        """Wrap an ASGI application with bounded server-error responses."""
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Hide unexpected HTTP errors unless response streaming has already begun."""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = False

        async def send_response(message: Message) -> None:
            """Track response-start messages before forwarding them."""
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self._app(scope, receive, send_response)
        except Exception as error:
            _LOG.error("Local request failed (%s)", type(error).__name__)
            if started:
                raise RuntimeError("The HTTP response stream failed.") from None
            response = _error_response(
                ApiError(500, "operational_error", "The local request failed.")
            )
            await response(scope, receive, send)


async def _api_error(_request: Request, error: ApiError) -> JSONResponse:
    """Return the bounded error response selected by the request handler."""
    return _error_response(error)


async def _invalid_request(
    _request: Request, _error: RequestValidationError
) -> JSONResponse:
    """Return a generic validation error without echoing request contents."""
    return _error_response(ApiError(422, "invalid_request", "Invalid request."))


async def _invalid_response(
    _request: Request, _error: ResponseValidationError
) -> JSONResponse:
    """Hide invalid server output behind a generic HTTP 500 response."""
    return _error_response(
        ApiError(500, "invalid_response", "The result could not be displayed.")
    )


async def _http_error(_request: Request, error: HTTPException) -> JSONResponse:
    """Map HTTP errors to safe messages while preserving any Allow header."""
    code, message = {
        404: ("not_found", "Resource not found."),
        405: ("method_not_allowed", "Method not allowed."),
    }.get(error.status_code, ("http_error", "The request could not be served."))
    response = _error_response(ApiError(error.status_code, code, message))
    if error.headers and "Allow" in error.headers:
        response.headers["Allow"] = error.headers["Allow"]
    return response


def _runtime(request: Request) -> LocalRuntime:
    """Return the app runtime or raise a service-unavailable API error."""
    runtime: LocalRuntime | None = request.app.state.runtime
    if runtime is None:
        raise ApiError(503, "not_ready", "The local index is unavailable.")
    return runtime


def _load_cases(case_dir: Path, case_set: str) -> tuple[EvaluationCase, ...]:
    """Read a known, nonempty case set and reject invalid or duplicate records."""
    filename = _CASE_FILES.get(case_set)
    if filename is None:
        raise ApiError(404, "unknown_case_set", "Unknown case set.")
    try:
        cases = _CASES.validate_json((case_dir / filename).read_bytes())
    except FileNotFoundError:
        raise ApiError(404, "case_set_unavailable", "Case set unavailable.") from None
    except (OSError, ValidationError):
        raise ApiError(
            503, "case_set_invalid", "Could not read the case set."
        ) from None
    if not cases:
        raise ApiError(404, "empty_case_set", "The case set is empty.")
    if len({case.id for case in cases}) != len(cases):
        raise ApiError(503, "case_set_invalid", "The case set has duplicate IDs.")
    return tuple(cases)


async def _read_body[T: BaseModel](request: Request, model: type[T]) -> T:
    """Read bounded JSON into the requested model or raise a safe API error."""
    content_type = request.headers.get("content-type", "").split(";", 1)[0]
    if content_type.strip().lower() != "application/json":
        raise ApiError(415, "expected_json", "Send a JSON request body.")
    body = bytearray()
    try:
        async for part in request.stream():
            if len(body) + len(part) > _REQUEST_LIMIT:
                raise ApiError(413, "body_too_large", "Request body is too large.")
            body.extend(part)
    except ClientDisconnect:
        raise ApiError(499, "client_disconnected", "Client disconnected.") from None
    try:
        return model.model_validate_json(body)
    except ValidationError:
        raise ApiError(
            422,
            "invalid_request",
            "Invalid request body.",
        ) from None


async def _wait_for_disconnect(request: Request) -> None:
    """Wait for the ASGI receive stream to report an HTTP disconnect."""
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _await_work[T](
    request: Request, action: Callable[[Event], T], timeout: float, operation: str
) -> T:
    """Await one blocking operation while watching timeout and client disconnect.

    The execution slot stays held until the worker finishes even if this caller
    stops waiting. Translate worker, configuration and reservation errors into
    bounded API errors, and signal cancellation through the slot's stop event.
    """
    slot: ExecutionSlot = request.app.state.execution_slot
    work = asyncio.create_task(slot.run(action))
    disconnect = asyncio.create_task(_wait_for_disconnect(request))
    try:
        done, _ = await asyncio.wait(
            (work, disconnect),
            timeout=timeout,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if work in done:
            return work.result()
        if disconnect in done:
            raise ApiError(499, "client_disconnected", "Client disconnected.")
        raise ApiError(504, f"{operation}_timeout", "The local worker took too long.")
    except Busy:
        raise ApiError(409, "busy", "The local worker is busy.") from None
    except OpenAIAttemptClaimed as claimed:
        error = ApiError(409, "openai_attempt_claimed", str(claimed))
        if claimed.run_id is not None:
            error.headers["Location"] = f"/evaluations/{claimed.run_id}"
        raise error from None
    except ConfigurationError:
        raise ApiError(
            409,
            "configuration_mismatch",
            "Verify the frozen configuration and active index.",
        ) from None
    except ApiError:
        raise
    except Exception:
        code = "answering_failed" if operation == "answer" else "evaluation_failed"
        raise ApiError(500, code, "The local operation failed.") from None
    finally:
        work.cancel()
        disconnect.cancel()
        await asyncio.gather(work, disconnect, return_exceptions=True)


@_ROUTES.get("/", include_in_schema=False)
async def home() -> FileResponse:
    """Serve the bundled HTML page with restrictive content and framing headers."""
    return FileResponse(
        _WEB / "index.html",
        headers={
            "Content-Security-Policy": (
                "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                "form-action 'self'"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


@_ROUTES.get("/health", responses={503: {"model": ErrorResponse}})
async def health(request: Request) -> HealthResponse:
    """Report local readiness or return HTTP 503 when inputs are unavailable."""
    if not _runtime(request).ready:
        raise ApiError(503, "not_ready", "The local index or settings are unavailable.")
    return HealthResponse()


@_ROUTES.get("/index", responses={503: {"model": ErrorResponse}})
async def inspect_index(request: Request) -> IndexResponse:
    """Return the cached index summary without opening or rebuilding another index."""
    return _runtime(request).index_summary


@_ROUTES.get(
    "/questions/random",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def random_question(
    request: Request,
    case_set: Annotated[str, Query(alias="set", max_length=32)] = "calibration",
) -> RandomQuestion:
    """Choose a calibration or supplemental example without generating an answer."""
    if case_set == "final":
        raise ApiError(404, "unknown_case_set", "Unknown random question set.")
    cases = await asyncio.to_thread(
        _load_cases, request.app.state.settings.case_dir, case_set
    )
    case = request.app.state.choose_question(cases)
    return RandomQuestion(id=case.id, question=case.question)


@_ROUTES.get(
    "/evaluation/cases",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def evaluation_cases(
    request: Request,
    case_set: Annotated[str, Query(alias="set", max_length=32)] = "calibration",
) -> CasesResponse:
    """Return case labels for inspection, including explicit final-set selection."""
    cases = await asyncio.to_thread(
        _load_cases, request.app.state.settings.case_dir, case_set
    )
    return CasesResponse(case_set=cast(CaseSet, case_set), cases=cases)


@_ROUTES.post(
    "/questions/ask",
    response_model=AnswerResponse,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": AskRequest.model_json_schema()}},
        }
    },
    responses={
        409: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        415: {"model": ErrorResponse},
        422: {"model": ErrorResponse | AnswerResponse},
        500: {"model": ErrorResponse},
        502: {"model": AnswerResponse},
        503: {"model": AnswerResponse | ErrorResponse},
        504: {"model": ErrorResponse},
    },
)
async def ask_question(request: Request, response: Response) -> AnswerResponse:
    """Answer a JSON question locally through the shared execution slot."""
    started = perf_counter()
    if request.query_params:
        raise ApiError(
            422,
            "unexpected_query_parameters",
            "Submit the question in the JSON body only.",
        )
    payload = await _read_body(request, AskRequest)
    runtime = _runtime(request)
    result = await _await_work(
        request,
        lambda _stop: runtime.ask(payload.question),
        request.app.state.settings.ask_timeout_seconds,
        "answer",
    )
    metrics: ApiMetrics = request.app.state.metrics
    metrics.observe_outcome(result.status)
    return _answer_response(payload.question, result, response, started)


def _answer_response(
    question: str, result: Answer, response: Response, started: float
) -> AnswerResponse:
    """Map a pipeline outcome to HTTP status, trace and server elapsed time."""
    response.status_code = _ANSWER_CODES.get(result.status, 200)
    response.headers["Cache-Control"] = "no-store"
    return AnswerResponse(
        question=question,
        status=result.status,
        reason=result.reason,
        answer=result.answer,
        citations=result.citations,
        trace=result.trace,
        server_elapsed_ms=(perf_counter() - started) * 1000,
    )


@_ROUTES.post(
    "/evaluations",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": EvaluationRequest.model_json_schema()}
            },
        }
    },
    responses={
        code: {"model": ErrorResponse} for code in (409, 413, 415, 422, 500, 503, 504)
    },
)
async def evaluate(request: Request, response: Response) -> EvaluationRun:
    """Run local evaluation through the shared slot and link its persisted report."""
    if request.query_params:
        raise ApiError(
            422, "unexpected_query_parameters", "Send the selection in the JSON body."
        )
    payload = await _read_body(request, EvaluationRequest)
    evaluator = _runtime(request).evaluator
    if evaluator is None:
        raise ApiError(503, "not_ready", "The local evaluator is unavailable.")
    run_id = uuid4()
    try:
        run = await _await_work(
            request,
            lambda stop: evaluator.run(payload, stop, run_id=run_id),
            request.app.state.settings.evaluation_timeout_seconds,
            "evaluation",
        )
    except ApiError as error:
        saved_path = evaluator.run_dir / f"{run_id.hex}.json"
        if error.status == 504 or await asyncio.to_thread(saved_path.is_file):
            error.headers["Location"] = f"/evaluations/{run_id.hex}"
        raise
    response.headers["Location"] = f"/evaluations/{run.run_id}"
    response.headers["Cache-Control"] = "no-store"
    return run


def _verify_openai_origin(request: Request, *, require_origin: bool = True) -> None:
    """Require a loopback Host and, when supplied or required, a matching Origin."""
    settings: ServerSettings = request.app.state.settings
    port = "" if settings.port == 80 else f":{settings.port}"
    hosts = {f"{host}{port}" for host in ("127.0.0.1", "localhost", "[::1]")}
    supplied = request.headers.getlist("host")
    if len(supplied) != 1 or supplied[0] not in hosts:
        raise ApiError(403, "invalid_openai_origin", "Open the Northstar UI on the loopback server.")
    expected = f"http://{supplied[0]}"
    origin = request.headers.getlist("origin")
    if (require_origin or origin) and origin != [expected]:
        raise ApiError(403, "invalid_openai_origin", "Use the same-origin Northstar page.")


@_ROUTES.get("/evaluation/openai")
async def openai_browser_status(request: Request, response: Response) -> OpenAIBrowserStatus:
    """Preview OpenAI availability without claiming the shared attempt."""
    runtime: LocalRuntime | None = request.app.state.runtime
    response.headers["Cache-Control"] = "no-store"
    if runtime is None or runtime.openai_browser is None:
        return OpenAIBrowserStatus(state="unavailable")
    _verify_openai_origin(request, require_origin=False)
    return await asyncio.to_thread(runtime.openai_browser.status)


def _confirmed_openai(request: Request, confirmation_id: str) -> OpenAIBrowser:
    """Require an enabled browser provider and its current confirmation identifier."""
    browser_openai = _runtime(request).openai_browser
    if browser_openai is None:
        raise ApiError(503, "openai_unavailable", "OpenAI is unavailable in the browser.")
    if not compare_digest(confirmation_id, browser_openai.confirmation_id):
        raise ApiError(
            409, "stale_openai_confirmation", "Reload the OpenAI preview and confirm again."
        )
    return browser_openai


@_ROUTES.post(
    "/questions/ask/openai",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": OpenAIAskRequest.model_json_schema()}
            },
        }
    },
    responses={
        403: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        415: {"model": ErrorResponse},
        422: {"model": ErrorResponse | AnswerResponse},
        500: {"model": ErrorResponse},
        502: {"model": AnswerResponse},
        503: {"model": AnswerResponse | ErrorResponse},
        504: {"model": ErrorResponse},
    },
)
async def ask_openai_question(request: Request, response: Response) -> AnswerResponse:
    """Validate same-origin confirmation and consume one attempt for a typed question."""
    started = perf_counter()
    _verify_openai_origin(request)
    if request.query_params:
        raise ApiError(
            422, "unexpected_query_parameters", "Submit the question and confirmation in JSON."
        )
    payload = await _read_body(request, OpenAIAskRequest)
    browser_openai = _confirmed_openai(request, payload.confirmation_id)
    if not browser_openai.supports_ask:
        raise ApiError(
            503, "openai_ask_unavailable", "This model is enabled for Evaluation only."
        )
    timeout = request.app.state.settings.ask_timeout_seconds
    result = await _await_work(
        request, lambda stop: browser_openai.ask(payload.question, stop, timeout), timeout, "answer"
    )
    metrics: ApiMetrics = request.app.state.metrics
    metrics.observe_outcome(result.status, live_openai=True)
    return _answer_response(payload.question, result, response, started)


@_ROUTES.post(
    "/evaluation/openai",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": OpenAIConfirmation.model_json_schema()}
            },
        }
    },
    responses={
        code: {"model": ErrorResponse}
        for code in (403, 409, 413, 415, 422, 500, 503, 504)
    },
)
async def run_openai_evaluation(request: Request, response: Response) -> EvaluationRun:
    """Validate same-origin confirmation and persist the fixed live evaluation."""
    _verify_openai_origin(request)
    if request.query_params:
        raise ApiError(422, "unexpected_query_parameters", "Send the confirmation in JSON.")
    payload = await _read_body(request, OpenAIConfirmation)
    browser_openai = _confirmed_openai(request, payload.confirmation_id)
    run_id = uuid4()
    try:
        run = await _await_work(
            request,
            lambda stop: browser_openai.run(stop, run_id),
            request.app.state.settings.evaluation_timeout_seconds,
            "evaluation",
        )
    except ApiError as error:
        saved_path = browser_openai.evaluator.run_dir / f"{run_id.hex}.json"
        if error.status == 504 or await asyncio.to_thread(saved_path.is_file):
            error.headers["Location"] = f"/evaluations/{run_id.hex}"
        raise
    response.headers["Location"] = f"/evaluations/{run.run_id}"
    response.headers["Cache-Control"] = "no-store"
    return run


@_ROUTES.get("/evaluations/{run_id}", responses={404: {"model": ErrorResponse}})
async def saved_evaluation(run_id: RunId, request: Request) -> EvaluationRun:
    """Read an existing report by run ID without starting any evaluation."""
    try:
        return await asyncio.to_thread(
            load_run, request.app.state.settings.run_dir, run_id
        )
    except FileNotFoundError:
        raise ApiError(404, "not_found", "Evaluation run not found.") from None


def create_app(
    settings: ServerSettings | None = None,
    *,
    runtime_factory: Callable[
        [ServerSettings], AbstractContextManager[LocalRuntime]
    ] = open_runtime,
    choose_question: Callable[
        [Sequence[EvaluationCase]], EvaluationCase
    ] = random.choice,
) -> FastAPI:
    """Build the API and UI with one index owner and one nonqueued work slot.

    Args:
        settings: Server configuration, defaulting to project-local paths.
        runtime_factory: Context manager used to acquire and release index ownership.
        choose_question: Selector for examples, injectable for deterministic tests.

    Returns:
        A FastAPI application. Runtime setup occurs during lifespan startup,
        and shutdown signals pending work before releasing owned resources.
    """
    settings = settings or ServerSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Acquire runtime ownership and release it after pending worker shutdown."""
        loop = asyncio.get_running_loop()
        executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="northstar-index"
        )
        stack = ExitStack()
        slot = ExecutionSlot(executor)
        try:
            context = runtime_factory(settings)
            opening = loop.run_in_executor(executor, stack.enter_context, context)
            try:
                app.state.runtime = await asyncio.shield(opening)
            except Exception as error:
                _LOG.error("Local startup failed (%s)", type(error).__name__)
                raise RuntimeError(
                    "Could not start the local Northstar index."
                ) from None
            app.state.execution_slot = slot
            yield
        finally:
            app.state.runtime = None
            slot.close()
            try:
                # Close on the index thread after the current call returns.
                await asyncio.shield(loop.run_in_executor(executor, stack.close))
            finally:
                executor.shutdown(wait=True)

    app = FastAPI(
        title="Northstar Support API",
        lifespan=lifespan,
        redoc_url=None,
        middleware=[Middleware(_SafeServerErrors)],
    )
    metrics = ApiMetrics(settings.mode)
    app.state.metrics = metrics
    app.state.settings = settings
    app.state.runtime = None
    app.state.choose_question = choose_question
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(ResponseValidationError, _invalid_response)
    app.add_exception_handler(HTTPException, _http_error)
    app.include_router(_ROUTES)
    app.mount("/assets", StaticFiles(directory=_WEB / "assets"), name="assets")
    app.add_api_route(
        "/metrics", scrape_metrics, methods=["GET"], include_in_schema=False
    )
    app.add_middleware(
        RequestMetrics, metrics=metrics, routes=endpoint_templates(app.routes)
    )
    return app
