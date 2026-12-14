"""Freeze settings against an open index and persist bounded evaluations."""

import json
import re
import subprocess
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import UUID, uuid4

from pydantic import TypeAdapter, ValidationError

from ..generation import CONTEXT_INSTRUCTIONS
from ..model_snapshot import MODEL_ID
from ..openai_generation import (
    APPROVED_CASE_DIGESTS,
    LIVE_ANSWER_SETTINGS,
    OpenAIGenerator,
    approved_corpus,
)
from ..openai_generation import INSTRUCTIONS as LIVE_INSTRUCTIONS
from ..pipeline import Answer, AnswerStatus, AnswerTrace
from ..settings import (
    BASELINE_MODE,
    LIVE_MODE,
    SOL_CONNECTION_CHECK_MODEL,
    AnswerSettings,
    Configuration,
    OpenAISettings,
)
from .models import (
    CaseResult,
    EvaluationCase,
    EvaluationRequest,
    EvaluationRun,
    Provenance,
    Snapshot,
)
from .scoring import score_case, summarize
from .storage import publish

_PACKAGE = Path(__file__).resolve().parents[1]
_CASES = TypeAdapter(list[EvaluationCase])
_FILES = {"calibration": "calibration.json", "final": "questions.json"}
_MAX_CASES = 64
_PUBLISHED_BASELINE_ID = (
    "000921f54dd12e42785404bcf154fae1f2df852d76a37e35eb84cf2d85a2fd79"
)
_PUBLISHED_BASELINE_SOURCE = (
    "492e16f38fc80fab892ddcfa6396a138c146f14bf233379cd0870aba534eb7e6"
)
_COMPATIBLE_BASELINE_SOURCE = (
    "3740cbaf4e7cca2de94de233aab8fd0fbd0162e774dbfbfab85aa569b339fd12"
)
_PUBLISHED_BASELINE_INDEX = (
    "8d87f14732d87a1b3b4a1d73d6bc9d13f46b55f4423658bb8d8c782aafdf4ed4",
    "3230cddf5f3e197cf5455f359ffff9d15e81848d0cd9e54a6e65ebf4acef87a8",
)
_ANSWERING_MODULES = (
    "applicability",
    "generation",
    "pipeline",
    "settings",
    "index",
    "retrieval",
    "ingestion",
    "model_snapshot",
    "embedding",
)
type Ask = Callable[[str, AnswerSettings], Answer]
type PrepareLiveAsk = Callable[[Event, float], tuple[Ask, OpenAIGenerator]]


class ConfigurationError(ValueError):
    """The selected configuration cannot be used with the current pipeline."""


def _source_hash(paths: list[Path]) -> str:
    """Hash exact source bytes and paths, including comments and docstrings."""
    digest = sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(_PACKAGE).as_posix().encode() + b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _provenance(case_bytes: bytes) -> Provenance:
    """Record Git identity when available plus source and fixture byte digests."""
    def git(*args: str) -> str:
        """Read Git output with a short timeout and suppressed error diagnostics."""
        return subprocess.check_output(
            ["git", *args], stderr=subprocess.DEVNULL, text=True, timeout=3
        ).strip()

    try:
        revision = git("rev-parse", "HEAD")
        dirty = bool(git("status", "--porcelain"))
    except (OSError, subprocess.SubprocessError):
        revision = dirty = None
    return Provenance(
        git_revision=revision,
        git_dirty=dirty,
        source_sha256=_source_hash(list(_PACKAGE.rglob("*.py"))),
        cases_sha256=sha256(case_bytes).hexdigest(),
    )


def snapshot_id(snapshot: Snapshot) -> str:
    """Return the canonical JSON digest identifying a complete frozen snapshot."""
    return _json_hash(snapshot.model_dump(mode="json"))


def _json_hash(value: dict) -> str:
    """Hash compact, sorted JSON for a stable configuration identity."""
    data = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def _read_cases(directory: Path, selection: str) -> tuple[bytes, list[EvaluationCase]]:
    """Read a bounded case fixture and validate its IDs and expected labels."""
    with (directory / _FILES[selection]).open("rb") as source:
        data = source.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError("Case file exceeds the evaluation limit")
    cases = _CASES.validate_json(data)
    if not 1 <= len(cases) <= _MAX_CASES or len({case.id for case in cases}) != len(
        cases
    ):
        raise ValueError("Case set must contain one to 64 distinct cases")
    for case in cases:
        has_labels = bool(case.expected_sources) and bool(case.required_terms)
        if (case.should_abstain and (case.expected_sources or case.required_terms)) or (
            not case.should_abstain and not has_labels
        ):
            raise ValueError("Case labels disagree with expected decision")
        if not all(
            s.strip() for s in [case.id, case.question, *case.expected_sources]
        ) or not all(re.search(r"\w", term) for term in case.required_terms):
            raise ValueError("Case contains blank fields")
    return data, cases


class Evaluator:
    def __init__(
        self,
        ask: Ask,
        index_identity: Callable[[], tuple[str, dict, str]],
        *,
        settings_path: Path,
        frozen_dir: Path,
        run_dir: Path,
        case_dir: Path,
        timeout_seconds: float,
        openai: OpenAISettings | None = None,
        prepare_live_ask: PrepareLiveAsk | None = None,
    ):
        """Bind pipeline callbacks, storage paths and evaluation limits without running cases."""
        self.ask = ask
        self.index_identity = index_identity
        self.settings_path = settings_path
        self.frozen_dir = frozen_dir
        self.run_dir = run_dir
        self.case_dir = case_dir
        self.timeout_seconds = timeout_seconds
        self.openai = openai
        self.prepare_live_ask = prepare_live_ask

    def _settings(self) -> AnswerSettings:
        """Return fixed live settings or load the current local draft from disk."""
        if self.openai is not None:
            return LIVE_ANSWER_SETTINGS
        return AnswerSettings.load(self.settings_path)

    def _snapshot(self, settings: AnswerSettings) -> Snapshot:
        """Bind settings to current index contents, templates and answering source bytes."""
        fingerprint, index, contents_hash = self.index_identity()
        template = CONTEXT_INSTRUCTIONS
        modules = _ANSWERING_MODULES
        mode = BASELINE_MODE
        if self.openai is not None:
            if settings != LIVE_ANSWER_SETTINGS or not approved_corpus(index):
                raise ConfigurationError(
                    "Live evaluation requires the approved fictional corpus"
                )
            if (fingerprint, contents_hash) != _PUBLISHED_BASELINE_INDEX:
                raise ConfigurationError(
                    "Live evaluation requires the published baseline index"
                )
            template = LIVE_INSTRUCTIONS
            modules += ("openai_generation", "pipeline_factory")
            mode = LIVE_MODE
        return Snapshot(
            configuration=Configuration(
                settings, fingerprint, mode=mode, openai=self.openai
            ),
            index=index,
            model=MODEL_ID,
            index_contents_sha256=contents_hash,
            template_sha256=sha256(template.encode()).hexdigest(),
            answering_source_sha256=_source_hash(
                [_PACKAGE / f"{module}.py" for module in modules]
            ),
        )

    def freeze(self) -> str:
        """Publish an immutable snapshot of the current settings and index.

        Returns:
            The digest used as the frozen snapshot filename and configuration ID.

        Raises:
            ConfigurationError: The selected live model or index is incompatible.
            FileExistsError: This snapshot has already been published.
            OSError: Snapshot inputs or the destination cannot be accessed.
        """
        if self.openai is not None and self.openai.model == SOL_CONNECTION_CHECK_MODEL:
            raise ConfigurationError(
                "Freezing a live comparison requires a dated model ID"
            )
        snapshot = self._snapshot(self._settings())
        identity = snapshot_id(snapshot)
        publish(
            self.frozen_dir / f"{identity}.json",
            snapshot.model_dump_json(indent=2).encode(),
        )
        return identity

    def _select(self, request: EvaluationRequest) -> Snapshot:
        """Validate a final frozen snapshot or capture calibration settings.

        Answering-module source changes, including docstring edits, invalidate
        a frozen snapshot unless they match the supported legacy mapping.
        """
        if request.case_set == "calibration":
            return self._snapshot(self._settings())
        path = self.frozen_dir / f"{request.configuration_id}.json"
        try:
            data = path.read_bytes()
            frozen = Snapshot.model_validate_json(data)
            if _json_hash(json.loads(data)) != request.configuration_id:
                raise ValueError("Frozen snapshot hash differs")
        except (ValueError, FileNotFoundError) as error:
            raise ConfigurationError(
                "Missing or invalid frozen configuration"
            ) from error
        current = self._snapshot(frozen.configuration.settings)
        # The published baseline used source hashes that predate the optional
        # OpenAI path. Accept the exact reviewed local implementation only.
        if (
            request.configuration_id == _PUBLISHED_BASELINE_ID
            and self.openai is None
            and current.answering_source_sha256 == _COMPATIBLE_BASELINE_SOURCE
        ):
            current = current.model_copy(
                update={"answering_source_sha256": _PUBLISHED_BASELINE_SOURCE}
            )
        if snapshot_id(frozen) != request.configuration_id or frozen != current:
            raise ConfigurationError(
                "Frozen configuration differs from the active pipeline"
            )
        return frozen

    def _cases(self, case_set: str) -> tuple[bytes, list[EvaluationCase]]:
        """Load selected cases and require the approved fixture hash in live mode."""
        raw, cases = _read_cases(self.case_dir, case_set)
        if self.openai is not None and (
            sha256(raw).hexdigest() != APPROVED_CASE_DIGESTS[case_set]
        ):
            raise ConfigurationError("Live evaluation requires the approved case fixture")
        return raw, cases

    def validate_live_index(self) -> None:
        """Verify the approved published index for a live browser action."""
        if self.openai is None:
            raise ConfigurationError("Live generation is unavailable")
        self._snapshot(self._settings())

    def live_calibration_case(self, question_id: str) -> EvaluationCase:
        """Preview a reviewed case after validating the live index and settings."""
        self.validate_live_index()
        _, cases = self._cases("calibration")
        for case in cases:
            if case.id == question_id:
                return case
        raise ConfigurationError("Unknown approved calibration case")

    def run(
        self,
        request: EvaluationRequest,
        stop: Event,
        *,
        run_id: UUID | None = None,
        question_id: str | None = None,
    ) -> EvaluationRun:
        """Run selected cases with one settings snapshot and save an immutable report.

        Args:
            request: Calibration with draft settings or final with a frozen ID.
            stop: Cooperative cancellation event checked between cases.
            run_id: Optional externally assigned identifier for saved result lookup.
            question_id: Optional single case, supported only for live calibration.

        Returns:
            A saved completed, failed or incomplete run with metrics and case traces.

        Raises:
            ConfigurationError: Setup is incompatible, after saving a failed setup run.
            ValueError: A case fixture or single-case selection is invalid.
            FileExistsError: Publishing would replace an existing report.
            OSError: Inputs or persistent output cannot be accessed.

        Setup exceptions are re-raised after recording failure. Case failures become
        outcomes. Cancellation and deadlines stop new cases, but cannot forcibly
        interrupt a blocking ask. Later final runs retain the first completed run.
        """
        deadline = monotonic() + self.timeout_seconds
        run_id = run_id or uuid4()
        ask = self.ask
        generator = None
        try:
            if (
                self.openai is not None
                and self.openai.model == SOL_CONNECTION_CHECK_MODEL
                and (question_id is None or self.openai.max_requests != 1)
            ):
                raise ConfigurationError(
                    "The Sol model ID is limited to a one-question connection check"
                )
            snapshot = self._select(request)
            raw, cases = self._cases(request.case_set)
            if question_id is not None:
                if self.openai is None or request.case_set != "calibration":
                    raise ValueError("A single-case run requires live calibration")
                cases = [case for case in cases if case.id == question_id]
                if not cases:
                    raise ValueError("Unknown calibration question ID")
            if self.openai is not None:
                if self.prepare_live_ask is None:
                    raise ConfigurationError("Live generation is unavailable")
                ask, generator = self.prepare_live_ask(stop, deadline)
            provenance = _provenance(raw)
        except Exception as error:
            reason = (
                "configuration_mismatch"
                if isinstance(error, ConfigurationError)
                else "evaluation_setup_failed"
            )
            # The API may already have returned this run ID before setup failed.
            self._save(
                EvaluationRun(
                    run_id=run_id.hex,
                    case_set=request.case_set,
                    configuration_id=(
                        request.configuration_id
                        if request.case_set == "final"
                        else None
                    ),
                    first_final_run_id=None,
                    exploratory=False,
                    status="failed",
                    reason=reason,
                    selected_count=0,
                    snapshot=None,
                    provenance=None,
                    cases=[],
                    metrics=summarize([], []),
                    report_markdown="",
                )
            )
            raise
        results = []
        status = "completed"
        reason = None
        settings = snapshot.configuration.settings
        for case in cases:
            if stop.is_set() or monotonic() >= deadline:
                status, reason = "incomplete", "cancelled_or_timed_out"
                break
            try:
                actual = ask(case.question, settings)
                if actual.status in (
                    AnswerStatus.ANSWERED,
                    AnswerStatus.ABSTAINED,
                ) and (
                    actual.trace.configuration != snapshot.configuration
                    or actual.trace.configuration_id
                    != snapshot.configuration.configuration_id
                ):
                    actual = Answer(
                        AnswerStatus.OPERATIONAL_ERROR,
                        actual.trace,
                        "configuration_changed",
                    )
                scores = score_case(case, actual, settings.top_k)
            except Exception:
                actual = Answer(
                    AnswerStatus.OPERATIONAL_ERROR,
                    AnswerTrace(),
                    "evaluation_case_failed",
                )
                scores = score_case(case, actual, settings.top_k)
            results.append(CaseResult(expected=case, actual=actual, scores=scores))
            if actual.reason in ("live_budget_exhausted", "live_deadline_reached"):
                status, reason = "incomplete", actual.reason
                break
            if (
                self.openai is not None
                and actual.status == AnswerStatus.OPERATIONAL_ERROR
            ):
                status, reason = "failed", actual.reason
                break
            if actual.status == AnswerStatus.OPERATIONAL_ERROR and actual.reason in (
                "index_or_encoder_unavailable",
                "configuration_changed",
                "evaluation_case_failed",
            ):
                status, reason = "failed", actual.reason
                break
            if actual.status not in (AnswerStatus.ANSWERED, AnswerStatus.ABSTAINED):
                status, reason = "failed", "case_error"
        if stop.is_set() or monotonic() >= deadline:
            status, reason = "incomplete", "cancelled_or_timed_out"
        run = EvaluationRun(
            run_id=run_id.hex,
            case_set=request.case_set,
            configuration_id=snapshot_id(snapshot),
            first_final_run_id=None,
            exploratory=self.openai is not None and request.case_set == "final",
            status=status,
            reason=reason,
            selected_count=len(cases),
            snapshot=snapshot,
            provenance=provenance,
            cases=results,
            metrics=summarize(results, cases),
            report_markdown="",
            live_requests=generator.requests if generator is not None else None,
            live_response_model=generator.response_model if generator else None,
            live_reserved_microusd=(
                generator.reserved_microusd if generator is not None else None
            ),
        )
        self._save(run)
        return run

    def _save(self, run: EvaluationRun) -> None:
        """Publish the run and reserve the first completed final result without overwrite."""
        if run.case_set == "final" and run.status == "completed":
            first = _first_final_path(self.run_dir)
            run.first_final_run_id = run.run_id
            run.report_markdown = _markdown(run)
            try:
                publish(first, run.model_dump_json(indent=2).encode())
            except FileExistsError:
                run.first_final_run_id = EvaluationRun.model_validate_json(
                    first.read_bytes()
                ).run_id
                run.exploratory = True
        run.report_markdown = _markdown(run)
        publish(
            self.run_dir / f"{run.run_id}.json", run.model_dump_json(indent=2).encode()
        )


def _first_final_path(directory: Path) -> Path:
    """Choose a completed-final slot while retaining an earlier failed canonical file."""
    first = directory / "first-final.json"
    try:
        existing = EvaluationRun.model_validate_json(first.read_bytes())
    except FileNotFoundError:
        return first
    if existing.status == "completed":
        return first
    # Retain an older failed first attempt and reserve a separate completed slot.
    return directory / "first-completed-final.json"


def load_run(directory: Path, run_id: str) -> EvaluationRun:
    """Read a saved run by its exact ID from local or live report locations.

    Args:
        directory: Root report directory, including its optional openai subdirectory.
        run_id: Lowercase 32-character hexadecimal run ID.

    Returns:
        The validated report, including canonical-file recovery after interruption.

    Raises:
        FileNotFoundError: The ID is malformed or no matching report exists.
        ValidationError: The exact run file contains invalid report data.
        OSError: A report cannot be read.
    """
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise FileNotFoundError
    run_file = f"{run_id}.json"
    locations = (directory, directory / "openai")
    # Prefer exact IDs. Canonical files also cover interrupted publication.
    for name in (run_file, "first-final.json", "first-completed-final.json"):
        for location in locations:
            try:
                run = EvaluationRun.model_validate_json((location / name).read_bytes())
            except FileNotFoundError:
                continue
            except ValidationError:
                if name == run_file:
                    raise
                continue
            if run.run_id == run_id:
                return run
    raise FileNotFoundError


def _markdown(run: EvaluationRun) -> str:
    """Render saved metrics and outcomes, leaving unreviewed live faithfulness unrated."""
    lines = [
        f"# {run.case_set.title()} evaluation",
        "",
        f"Run {run.run_id} · {run.status} · "
        f"{len(run.cases)}/{run.selected_count} cases",
        f"Configuration {run.configuration_id or 'unavailable'}",
    ]
    settings = run.snapshot.configuration.openai if run.snapshot is not None else None
    if settings is not None:
        lines += [
            f"OpenAI Chat Completions · {settings.model}",
            f"Provider returned model · {run.live_response_model or 'unavailable'}",
            f"Provider attempts {run.live_requests} · reserved "
            f"{run.live_reserved_microusd} μUSD of {settings.budget_microusd} μUSD",
            "Faithfulness is unrated pending independent review of cited claims.",
        ]
    if run.exploratory and settings is not None:
        if run.first_final_run_id == run.run_id:
            lines.append("First live final run. Exploratory comparison.")
        elif run.first_final_run_id is not None:
            lines.append(
                "Exploratory comparison. First live final run "
                f"{run.first_final_run_id}."
            )
        else:
            lines.append("Exploratory comparison.")
    elif run.exploratory:
        lines.append(f"Exploratory run. First final run: {run.first_final_run_id}")
    elif run.first_final_run_id == run.run_id:
        lines.append("First final run.")
    if run.reason is not None:
        lines.append(f"Run reason: {run.reason}")
    lines.extend(["", "| Metric | Value | Denominator |", "| --- | ---: | ---: |"])
    for name in type(run.metrics).model_fields:
        metric = getattr(run.metrics, name)
        value = f"{metric.value:.4f}" if metric.value is not None else "N/A"
        if name == "faithfulness" and run.live_requests is not None:
            value = "Unrated"
        lines.append(f"| {name} | {value} | {metric.denominator} |")
    lines.extend(
        ["", "| Case | Expected | Actual | Citations |", "| --- | --- | --- | --- |"]
    )
    for row in run.cases:
        expected = "abstained" if row.expected.should_abstain else "answered"
        lines.append(
            f"| {row.expected.id} | {expected} | {row.actual.status} | "
            f"{', '.join(row.actual.citations)} |"
        )
    return "\n".join(lines) + "\n"
