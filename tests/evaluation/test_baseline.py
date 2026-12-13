import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from northstar_rag.api import create_app
from northstar_rag.api.models import IndexResponse, ServerSettings
from northstar_rag.api.runtime import LocalRuntime
from northstar_rag.evaluation import ConfigurationError, Evaluator, load_run
from northstar_rag.evaluation.models import (
    CaseResult,
    EvaluationCase,
    EvaluationRequest,
    EvaluationRun,
)
from northstar_rag.evaluation.scoring import score_case, summarize
from northstar_rag.ingestion import Chunk
from northstar_rag.pipeline import Answer, AnswerStatus, AnswerTrace
from northstar_rag.retrieval import SearchHit
from northstar_rag.settings import Configuration

pytestmark = pytest.mark.unit


def hit(source, text="Copy two forms."):
    return SearchHit(Chunk(source, source, 1, 1, 1, text), 0.1)


SUPPORTED = EvaluationCase(
    id="s",
    question="Which forms?",
    expected_sources=["policy", "absent"],
    required_terms=["TWO-forms", "passport"],
    should_abstain=False,
)
UNSUPPORTED = EvaluationCase(
    id="u",
    question="Anything else?",
    expected_sources=[],
    required_terms=[],
    should_abstain=True,
)
LOCAL = "b" * 64
DRAFT = EvaluationRequest(case_set="calibration", configuration_id="draft")


def extracted(question, settings):
    config = Configuration(settings, LOCAL)
    trace = AnswerTrace(
        configuration=config,
        configuration_id=config.configuration_id,
        ranked_safe=(hit("other"), hit("other"), hit("policy")),
        passed_evidence=(hit("policy"),),
    )
    if question == UNSUPPORTED.question:
        return Answer(AnswerStatus.ABSTAINED, trace, "inapplicable")
    return Answer(
        AnswerStatus.ANSWERED,
        trace,
        answer="Copy two forms. [policy]",
        citations=("policy",),
    )


def evaluator(tmp_path, ask=extracted):
    for name in ("calibration", "questions"):
        (tmp_path / f"{name}.json").write_text(
            json.dumps([case.model_dump() for case in (SUPPORTED, UNSUPPORTED)])
        )
    settings = tmp_path / "draft.json"
    settings.write_text(Path("config/calibration.json").read_text())
    return Evaluator(
        ask,
        lambda: (LOCAL, {"inputs": {"distance": "Cosine"}}, "a" * 64),
        settings_path=settings,
        frozen_dir=tmp_path / "frozen",
        run_dir=tmp_path / "runs",
        case_dir=tmp_path,
        timeout_seconds=4,
    )


def app_for(service, timeout=4):
    @contextmanager
    def runtime(_settings) -> Iterator[LocalRuntime]:
        yield LocalRuntime(
            lambda question: Answer(
                AnswerStatus.ABSTAINED, AnswerTrace(), "inapplicable"
            ),
            IndexResponse(document_count=1, chunk_count=1, sample=None),
            service,
        )

    settings = ServerSettings(
        case_dir=service.case_dir,
        run_dir=service.run_dir,
        evaluation_timeout_seconds=timeout,
    )
    return create_app(settings, runtime_factory=runtime)


def test_scoring_uses_safe_ranks_and_only_cited_passed_evidence():
    actual = Answer(
        AnswerStatus.ANSWERED,
        AnswerTrace(
            ranked_safe=(hit("other"), hit("other"), hit("policy"), hit("absent")),
            passed_evidence=(hit("policy"), hit("absent", "Bring a passport.")),
        ),
        answer="Copy two forms. [policy]",
        citations=("policy",),
    )
    scores = score_case(SUPPORTED, actual, 3)
    assert scores.recall_at_k == 0.5
    assert scores.mrr_at_k == pytest.approx(1 / 3)
    assert scores.relevance == 0.5
    assert scores.faithfulness is scores.decision_correct is True
    incorrect = Answer(
        AnswerStatus.ANSWERED,
        actual.trace,
        answer="Bring a passport. [policy]",
        citations=("policy",),
    )
    assert score_case(SUPPORTED, incorrect, 3).faithfulness is False
    error = Answer(AnswerStatus.OPERATIONAL_ERROR, AnswerTrace(), "retrieval_failed")
    failed = score_case(UNSUPPORTED, error, 3)
    assert failed.decision_correct is False
    assert failed.faithfulness is failed.relevance is None
    totals = summarize(
        [CaseResult(expected=UNSUPPORTED, actual=error, scores=failed)], [UNSUPPORTED]
    )
    assert totals.decision_accuracy.value == 0
    for name in (
        "recall_at_k",
        "mrr_at_k",
        "relevance",
        "faithfulness",
        "faithfulness_coverage",
    ):
        assert getattr(totals, name).value is None
        assert getattr(totals, name).denominator == 0


def test_freeze_validates_contents_and_pins_draft_across_all_cases(tmp_path):
    calls = []

    def ask(question, settings):
        calls.append((question, settings))
        service.settings_path.write_text("{}")
        return extracted(question, settings)

    service = evaluator(tmp_path, ask)
    digest = service.freeze()
    with pytest.raises(FileExistsError):
        service.freeze()
    selection = EvaluationRequest(case_set="final", configuration_id=digest)
    run = service.run(selection, Event())
    assert [question for question, _ in calls] == [
        SUPPORTED.question,
        UNSUPPORTED.question,
    ]
    assert calls[0][1] is calls[1][1]
    assert run.status == "completed" and not run.exploratory
    assert run.run_id == run.first_final_run_id
    assert "First final run." in run.report_markdown
    assert run.metrics.decision_accuracy.value == 1
    assert run.metrics.decision_accuracy.denominator == 2
    assert load_run(service.run_dir, run.run_id) == run
    with pytest.raises(FileExistsError):
        service._save(run.model_copy())
    repeat = service.run(selection, Event())
    assert repeat.exploratory and repeat.first_final_run_id == run.run_id
    assert f"Exploratory run. First final run: {run.run_id}" in repeat.report_markdown
    assert load_run(service.run_dir, run.run_id) == run
    original_identity = service.index_identity
    service.index_identity = lambda: (LOCAL, original_identity()[1], "f" * 64)
    with pytest.raises(ConfigurationError):
        service.run(selection, Event())
    service.index_identity = original_identity
    path = service.frozen_dir / f"{digest}.json"
    data = json.loads(path.read_bytes())
    data["configuration"]["settings"]["top_k"] = 3
    path.write_text(json.dumps(data))
    with pytest.raises(ConfigurationError):
        service.run(selection, Event())
    with pytest.raises(ValidationError):
        EvaluationRequest(case_set="final", configuration_id="../draft")


def test_failure_saves_trace_and_scores_against_the_entire_set(tmp_path):
    def broken(_question, _settings):
        raise RuntimeError("private diagnostic")

    service = evaluator(tmp_path, broken)
    run = service.run(DRAFT, Event())
    assert run.status == "failed"
    assert "Run reason: evaluation_case_failed" in run.report_markdown
    assert run.metrics.decision_accuracy.value == 0
    assert run.metrics.decision_accuracy.denominator == 2
    assert run.metrics.relevance.denominator == 1
    assert run.cases[0].actual.status == AnswerStatus.OPERATIONAL_ERROR
    assert "private diagnostic" not in run.model_dump_json()
    assert load_run(service.run_dir, run.run_id) == run


@pytest.mark.parametrize("legacy_pointer", [False, True])
def test_first_completed_final_ignores_interrupted_attempts(tmp_path, legacy_pointer):
    service = evaluator(tmp_path)
    request = EvaluationRequest(case_set="final", configuration_id=service.freeze())
    stop = Event()
    stop.set()
    interrupted = service.run(request, stop)
    first = service.run_dir / "first-final.json"
    assert interrupted.status == "incomplete"
    assert interrupted.first_final_run_id is None
    assert "First final run." not in interrupted.report_markdown
    assert load_run(service.run_dir, interrupted.run_id) == interrupted
    assert not first.exists()

    if legacy_pointer:
        previous = (
            interrupted.model_copy(update={"first_final_run_id": interrupted.run_id})
            .model_dump_json()
            .encode()
        )
        first.write_bytes(previous)
        (service.run_dir / f"{interrupted.run_id}.json").unlink()

    completed = service.run(request, Event())
    assert completed.status == "completed" and not completed.exploratory
    assert completed.first_final_run_id == completed.run_id
    later = service.run(request, Event())
    assert later.exploratory and later.first_final_run_id == completed.run_id
    assert load_run(service.run_dir, completed.run_id) == completed
    if legacy_pointer:
        assert first.read_bytes() == previous
        assert load_run(service.run_dir, interrupted.run_id).status == "incomplete"
    else:
        assert EvaluationRun.model_validate_json(first.read_bytes()) == completed


def test_api_serves_durable_results_and_validates_selection(tmp_path):
    service = evaluator(tmp_path)
    with TestClient(app_for(service)) as client:
        response = client.post("/evaluations", json=DRAFT.model_dump())
        assert response.status_code == 200
        assert client.get(response.headers["location"]).json() == response.json()
        trace = response.json()["cases"][0]["actual"]["trace"]
        assert "openai" not in trace["configuration"]
        assert client.get("/evaluations/" + "f" * 32).status_code == 404
        for invalid in (
            {"case_set": "final", "configuration_id": "draft"},
            {"case_set": "supplemental", "configuration_id": "draft"},
            {**DRAFT.model_dump(), "should_abstain": True},
        ):
            assert client.post("/evaluations", json=invalid).status_code == 422
        mismatch = client.post(
            "/evaluations",
            json={"case_set": "final", "configuration_id": "f" * 64},
        )
        assert mismatch.status_code == 409
        saved = client.get(mismatch.headers["location"])
        assert saved.status_code == 200
        assert saved.json()["reason"] == "configuration_mismatch"


def test_timeout_stops_scheduling_and_holds_shared_worker_until_return(tmp_path):
    started, release = Event(), Event()
    calls = []

    def slow(question, settings):
        calls.append(question)
        started.set()
        assert release.wait(5)
        return extracted(question, settings)

    service = evaluator(tmp_path, slow)

    async def scenario():
        app = app_for(service, timeout=0.25)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://local"
            ) as client,
        ):
            post = asyncio.create_task(
                client.post("/evaluations", json=DRAFT.model_dump())
            )
            try:
                assert await asyncio.to_thread(started.wait, 2)
                assert (await client.get("/index")).status_code == 200
                assert (await client.get("/evaluation/cases")).status_code == 200
                busy = await client.post("/evaluations", json=DRAFT.model_dump())
                assert busy.status_code == 409
                assert "location" not in busy.headers
                timeout_response = await post
                assert timeout_response.status_code == 504
                assert (
                    await client.post("/questions/ask", json={"question": "Next?"})
                ).status_code == 409
            finally:
                release.set()
        assert calls == [SUPPORTED.question]
        [path] = service.run_dir.glob("*.json")
        run = load_run(service.run_dir, path.stem)
        assert run.status == "incomplete" and len(run.cases) == 1
        assert timeout_response.headers["location"] == f"/evaluations/{run.run_id}"

    asyncio.run(scenario())


def test_timeout_during_failed_preflight_has_recoverable_trace(tmp_path):
    started, release = Event(), Event()
    service = evaluator(tmp_path)
    request = EvaluationRequest(case_set="final", configuration_id=service.freeze())
    original_identity = service.index_identity

    def stale_identity():
        started.set()
        assert release.wait(5)
        identity, metadata, _ = original_identity()
        return identity, metadata, "f" * 64

    service.index_identity = stale_identity

    async def scenario():
        app = app_for(service, timeout=0.25)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://local"
            ) as client,
        ):
            post = asyncio.create_task(
                client.post("/evaluations", json=request.model_dump())
            )
            try:
                assert await asyncio.to_thread(started.wait, 2)
                response = await post
                assert response.status_code == 504
                location = response.headers["location"]
            finally:
                release.set()
        return location

    location = asyncio.run(scenario())
    with TestClient(app_for(service)) as client:
        response = client.get(location)
    assert response.status_code == 200
    run = EvaluationRun.model_validate(response.json())
    assert run.status == "failed"
    assert run.reason == "configuration_mismatch"
    assert run.configuration_id == request.configuration_id
    assert run.cases == [] and run.selected_count == 0
    assert run.snapshot is None and run.provenance is None
    assert run.metrics.decision_accuracy.value is None
    assert not (service.run_dir / "first-final.json").exists()
