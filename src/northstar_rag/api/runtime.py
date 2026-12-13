"""Own the local index and reserve one slot for blocking answer work."""

import asyncio
import logging
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event

from ..evaluation import Evaluator
from ..generation import contains_unsafe_content
from ..index import open_index
from ..pipeline import Answer, AnswerStatus, AnswerTrace
from ..pipeline_factory import create_embedder, create_pipeline
from ..settings import AnswerSettings
from .models import IndexResponse, ServerSettings

_LOG = logging.getLogger(__name__)


class Busy(RuntimeError):
    """The request cannot start because the worker is in use."""


class ExecutionSlot:
    def __init__(self, executor: ThreadPoolExecutor) -> None:
        self._executor = executor
        self._active: asyncio.Future | None = None
        self._closing = False
        self._stop: Event | None = None

    def close(self) -> None:
        self._closing = True
        if self._stop is not None:
            self._stop.set()

    async def run[T](self, work: Callable[[Event], T]) -> T:
        if self._closing or (self._active is not None and not self._active.done()):
            raise Busy
        stop = Event()
        self._stop = stop
        worker = asyncio.get_running_loop().run_in_executor(self._executor, work, stop)
        self._active = worker
        # Observe worker failures after a caller disconnects.
        worker.add_done_callback(_observe_failure)
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            stop.set()
            raise


def _observe_failure(worker: asyncio.Future) -> None:
    if not worker.cancelled():
        error = worker.exception()
        if error is not None:
            _LOG.debug("Local worker failed (%s)", type(error).__name__)


class LocalRuntime:
    def __init__(
        self,
        ask: Callable[[str], Answer],
        index_summary: IndexResponse,
        evaluator: Evaluator | None = None,
    ) -> None:
        self._ask = ask
        self.index_summary = index_summary
        self.evaluator = evaluator
        self._ready = Event()
        self._ready.set()

    @property
    def ready(self) -> bool:
        return self._ready.is_set()

    def ask(self, question: str) -> Answer:
        result = self._ask(question)
        if result.status == AnswerStatus.OPERATIONAL_ERROR and result.reason in (
            "index_or_encoder_unavailable",
            "settings_unavailable",
        ):
            self._ready.clear()
        elif result.trace.query_tokens is not None:
            self._ready.set()
        return result


@contextmanager
def open_runtime(settings: ServerSettings) -> Iterator[LocalRuntime]:
    AnswerSettings.load(settings.answer_settings)
    model = create_embedder(settings.manifest, settings.model_cache)
    with open_index(
        settings.index,
        settings.corpus,
        model,
        required_sources=settings.required_sources,
    ) as index:
        index.validate_current()
        model.token_count("Northstar support")
        summary = IndexResponse.model_validate(index.inspect())
        if summary.sample is not None and contains_unsafe_content(
            f"{summary.sample.title}\n{summary.sample.text}"
        ):
            summary.sample = None
        pipeline = create_pipeline(index)

        def ask(question: str) -> Answer:
            try:
                snapshot = AnswerSettings.load(settings.answer_settings)
            except (OSError, ValueError) as error:
                _LOG.debug("Could not load settings (%s)", type(error).__name__)
                return Answer(
                    AnswerStatus.OPERATIONAL_ERROR,
                    AnswerTrace(),
                    "settings_unavailable",
                )
            return pipeline.ask(question, snapshot)

        evaluator = Evaluator(
            pipeline.ask,
            index.evaluation_identity,
            settings_path=settings.answer_settings,
            frozen_dir=settings.frozen_dir,
            run_dir=settings.run_dir,
            case_dir=settings.case_dir,
            timeout_seconds=settings.evaluation_timeout_seconds,
        )
        yield LocalRuntime(ask, summary, evaluator)
