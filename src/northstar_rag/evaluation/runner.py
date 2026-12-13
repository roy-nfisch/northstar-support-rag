"""Freeze settings against an open index and persist bounded offline evaluations."""

import json
import os
import re
import subprocess
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event
from time import monotonic
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from ..generation import CONTEXT_INSTRUCTIONS
from ..model_snapshot import MODEL_ID
from ..pipeline import Answer, AnswerStatus, AnswerTrace
from ..settings import AnswerSettings, Configuration
from .models import (
    CaseResult,
    EvaluationCase,
    EvaluationRequest,
    EvaluationRun,
    Provenance,
    Snapshot,
)
from .scoring import score_case, summarize

_PACKAGE = Path(__file__).resolve().parents[1]
_CASES = TypeAdapter(list[EvaluationCase])
_FILES = {"calibration": "calibration.json", "final": "questions.json"}
_MAX_CASES = 64


class ConfigurationError(ValueError):
    """The selected configuration cannot be used with the current pipeline."""


def _source_hash(paths: list[Path]) -> str:
    digest = sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(_PACKAGE).as_posix().encode() + b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _provenance(case_bytes: bytes) -> Provenance:
    def git(*args: str) -> str:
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


def _publish(path: Path, data: bytes) -> None:
    """Atomically publish a complete file, refusing to replace an existing name."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            os.link(temp.name, path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def snapshot_id(snapshot: Snapshot) -> str:
    return _json_hash(snapshot.model_dump(mode="json"))


def _json_hash(value: dict) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def _read_cases(directory: Path, selection: str) -> tuple[bytes, list[EvaluationCase]]:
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
        ask: Callable[[str, AnswerSettings], Answer],
        index_identity: Callable[[], tuple[str, dict, str]],
        *,
        settings_path: Path,
        frozen_dir: Path,
        run_dir: Path,
        case_dir: Path,
        timeout_seconds: float,
    ):
        self.ask = ask
        self.index_identity = index_identity
        self.settings_path = settings_path
        self.frozen_dir = frozen_dir
        self.run_dir = run_dir
        self.case_dir = case_dir
        self.timeout_seconds = timeout_seconds

    def _snapshot(self, settings: AnswerSettings) -> Snapshot:
        fingerprint, index, contents_hash = self.index_identity()
        return Snapshot(
            configuration=Configuration(settings, fingerprint),
            index=index,
            model=MODEL_ID,
            index_contents_sha256=contents_hash,
            template_sha256=sha256(CONTEXT_INSTRUCTIONS.encode()).hexdigest(),
            answering_source_sha256=_source_hash(
                [
                    _PACKAGE / f"{module}.py"
                    for module in (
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
                ]
            ),
        )

    def freeze(self) -> str:
        snapshot = self._snapshot(AnswerSettings.load(self.settings_path))
        identity = snapshot_id(snapshot)
        _publish(
            self.frozen_dir / f"{identity}.json",
            snapshot.model_dump_json(indent=2).encode(),
        )
        return identity

    def _select(self, request: EvaluationRequest) -> Snapshot:
        if request.case_set == "calibration":
            return self._snapshot(AnswerSettings.load(self.settings_path))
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
        if snapshot_id(frozen) != request.configuration_id or frozen != current:
            raise ConfigurationError(
                "Frozen configuration differs from the active pipeline"
            )
        return current

    def run(
        self, request: EvaluationRequest, stop: Event, *, run_id: UUID | None = None
    ) -> EvaluationRun:
        deadline = monotonic() + self.timeout_seconds
        run_id = run_id or uuid4()
        try:
            snapshot = self._select(request)
            raw, cases = _read_cases(self.case_dir, request.case_set)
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
                actual = self.ask(case.question, settings)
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
            exploratory=False,
            status=status,
            reason=reason,
            selected_count=len(cases),
            snapshot=snapshot,
            provenance=provenance,
            cases=results,
            metrics=summarize(results, cases),
            report_markdown="",
        )
        self._save(run)
        return run

    def _save(self, run: EvaluationRun) -> None:
        if run.case_set == "final" and run.status == "completed":
            first = _first_final_path(self.run_dir)
            run.first_final_run_id = run.run_id
            run.report_markdown = _markdown(run)
            try:
                _publish(first, run.model_dump_json(indent=2).encode())
            except FileExistsError:
                run.first_final_run_id = EvaluationRun.model_validate_json(
                    first.read_bytes()
                ).run_id
                run.exploratory = True
        run.report_markdown = _markdown(run)
        _publish(
            self.run_dir / f"{run.run_id}.json", run.model_dump_json(indent=2).encode()
        )


def _first_final_path(directory: Path) -> Path:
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
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise FileNotFoundError
    # A canonical result is durable even if its run-ID copy was never published.
    for name in (f"{run_id}.json", "first-final.json", "first-completed-final.json"):
        try:
            data = (directory / name).read_bytes()
        except FileNotFoundError:
            continue
        run = EvaluationRun.model_validate_json(data)
        if run.run_id == run_id:
            return run
    raise FileNotFoundError


def _markdown(run: EvaluationRun) -> str:
    lines = [
        f"# {run.case_set.title()} evaluation",
        "",
        f"Run {run.run_id} · {run.status} · "
        f"{len(run.cases)}/{run.selected_count} cases",
        f"Configuration {run.configuration_id or 'unavailable'}",
    ]
    if run.exploratory:
        lines.append(f"Exploratory run. First final run: {run.first_final_run_id}")
    elif run.first_final_run_id == run.run_id:
        lines.append("First final run.")
    if run.reason is not None:
        lines.append(f"Run reason: {run.reason}")
    lines.extend(["", "| Metric | Value | Denominator |", "| --- | ---: | ---: |"])
    for name in type(run.metrics).model_fields:
        metric = getattr(run.metrics, name)
        value = f"{metric.value:.4f}" if metric.value is not None else "N/A"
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
