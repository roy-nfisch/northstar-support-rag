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
        super().__init__(code)
        self.status = status
        self.detail = ErrorDetail(code=code, message=message)
        self.headers = {"Cache-Control": "no-store"}


def _error_response(error: ApiError) -> JSONResponse:
    body = ErrorResponse(error=error.detail)
    return JSONResponse(
        body.model_dump(mode="json"),
        status_code=error.status,
        headers=error.headers,
    )


class _SafeServerErrors:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = False

        async def send_response(message: Message) -> None:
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
    return _error_response(error)


async def _invalid_request(
    _request: Request, _error: RequestValidationError
) -> JSONResponse:
    return _error_response(ApiError(422, "invalid_request", "Invalid request."))


async def _invalid_response(
    _request: Request, _error: ResponseValidationError
) -> JSONResponse:
    return _error_response(
        ApiError(500, "invalid_response", "The result could not be displayed.")
    )


async def _http_error(_request: Request, error: HTTPException) -> JSONResponse:
    code, message = {
        404: ("not_found", "Resource not found."),
        405: ("method_not_allowed", "Method not allowed."),
    }.get(error.status_code, ("http_error", "The request could not be served."))
    response = _error_response(ApiError(error.status_code, code, message))
    if error.headers and "Allow" in error.headers:
        response.headers["Allow"] = error.headers["Allow"]
    return response


def _runtime(request: Request) -> LocalRuntime:
    runtime: LocalRuntime | None = request.app.state.runtime
    if runtime is None:
        raise ApiError(503, "not_ready", "The local index is unavailable.")
    return runtime


def _load_cases(case_dir: Path, case_set: str) -> tuple[EvaluationCase, ...]:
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
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _await_work[T](
    request: Request, action: Callable[[Event], T], timeout: float, operation: str
) -> T:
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
    if not _runtime(request).ready:
        raise ApiError(503, "not_ready", "The local index or settings are unavailable.")
    return HealthResponse()


@_ROUTES.get("/index", responses={503: {"model": ErrorResponse}})
async def inspect_index(request: Request) -> IndexResponse:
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
    runtime: LocalRuntime | None = request.app.state.runtime
    response.headers["Cache-Control"] = "no-store"
    if runtime is None or runtime.openai_browser is None:
        return OpenAIBrowserStatus(state="unavailable")
    _verify_openai_origin(request, require_origin=False)
    return await asyncio.to_thread(runtime.openai_browser.status)


def _confirmed_openai(request: Request, confirmation_id: str) -> OpenAIBrowser:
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
    """Build the app with one index owner and one nonqueued execution slot."""
    settings = settings or ServerSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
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
