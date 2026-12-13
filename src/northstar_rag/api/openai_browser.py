"""Share one operator-approved OpenAI reservation across both browser views."""

import re
from pathlib import Path
from secrets import token_hex
from threading import Event
from time import monotonic
from uuid import UUID

from ..evaluation import ConfigurationError, Evaluator
from ..evaluation.models import EvaluationRequest, EvaluationRun
from ..evaluation.storage import publish
from ..openai_generation import LIVE_ANSWER_SETTINGS
from ..pipeline import Answer
from ..settings import SOL_CONNECTION_CHECK_MODEL
from .models import OpenAIBrowserStatus

_CASE_ID = "cal01"


class OpenAIAttemptClaimed(RuntimeError):
    """The operator-approved browser attempt has already been claimed."""

    def __init__(self, run_id: str | None = None) -> None:
        super().__init__("The shared OpenAI reservation has already been used.")
        self.run_id = run_id


class OpenAIBrowser:
    def __init__(self, evaluator: Evaluator, run_dir: Path) -> None:
        if evaluator.openai is None:
            raise ValueError("Browser OpenAI access requires OpenAI settings")
        self.evaluator = evaluator
        self._settings = evaluator.openai
        self._case = evaluator.live_calibration_case(_CASE_ID)
        self.confirmation_id = token_hex(32)
        self._claim_file = run_dir / "openai-browser-attempt"
        if not self._claim_file.exists():
            # A reservation written by an earlier release still blocks a new one.
            self._claim_file = next(run_dir.glob("openai-*-attempt"), self._claim_file)

    @property
    def supports_ask(self) -> bool:
        return self._settings.model != SOL_CONNECTION_CHECK_MODEL

    def status(self) -> OpenAIBrowserStatus:
        try:
            claim = self._claim_file.read_text(encoding="ascii")
        except FileNotFoundError:
            return OpenAIBrowserStatus(
                state="available",
                ask_available=self.supports_ask,
                case_id=_CASE_ID,
                question=self._case.question,
                model=self._settings.model,
                budget_microusd=self._settings.budget_microusd,
                confirmation_id=self.confirmation_id,
            )
        if claim == "ask":
            return OpenAIBrowserStatus(state="claimed", claimed_by="ask")
        if re.fullmatch(r"[a-f0-9]{32}", claim):
            return OpenAIBrowserStatus(
                state="claimed", claimed_by="evaluation", run_id=claim
            )
        return OpenAIBrowserStatus(state="claimed")

    def _claim(self, marker: str) -> None:
        # Keep the reservation even if the worker dies or the provider outcome
        # is ambiguous. A typed question never becomes part of this marker.
        try:
            publish(self._claim_file, marker.encode("ascii"))
        except FileExistsError:
            raise OpenAIAttemptClaimed(self.status().run_id) from None

    def ask(self, question: str, stop: Event, timeout: float) -> Answer:
        deadline = monotonic() + timeout
        self.evaluator.validate_live_index()
        prepare = self.evaluator.prepare_live_ask
        if prepare is None:
            raise ConfigurationError("Live generation is unavailable")
        self._claim("ask")
        ask, _generator = prepare(stop, deadline)
        return ask(question, LIVE_ANSWER_SETTINGS)

    def run(self, stop: Event, run_id: UUID) -> EvaluationRun:
        self._claim(run_id.hex)
        return self.evaluator.run(
            EvaluationRequest(case_set="calibration", configuration_id="draft"),
            stop,
            run_id=run_id,
            question_id=_CASE_ID,
        )
