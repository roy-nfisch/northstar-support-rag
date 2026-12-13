import json
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

from northstar_rag.evaluation import ConfigurationError, Evaluator, load_run
from northstar_rag.evaluation.models import EvaluationRequest, Snapshot
from northstar_rag.evaluation.runner import snapshot_id
from northstar_rag.ingestion import Chunk
from northstar_rag.openai_generation import OpenAIGenerator
from northstar_rag.pipeline import Answer, AnswerStatus, AnswerTrace
from northstar_rag.pipeline_factory import prepare_openai_ask
from northstar_rag.retrieval import SearchHit
from northstar_rag.settings import LIVE_MODE, Configuration, OpenAISettings

pytestmark = pytest.mark.unit

CASES = Path("data/evaluation")
FROZEN = Path("config/frozen")
BASELINE_ID = "000921f54dd12e42785404bcf154fae1f2df852d76a37e35eb84cf2d85a2fd79"
BASELINE = Snapshot.model_validate_json((FROZEN / f"{BASELINE_ID}.json").read_bytes())
DRAFT = EvaluationRequest(case_set="calibration", configuration_id="draft")
LIVE = OpenAISettings("test-model-2026-01-01", 256, 2, 1, 50_000, 500_000, 1_000_000)


def identity():
    return (
        BASELINE.configuration.index_fingerprint,
        BASELINE.index,
        BASELINE.index_contents_sha256,
    )


def evaluator(
    tmp_path, *, live=None, prepare=None, cases=CASES, index_identity=identity
):
    return Evaluator(
        Mock(side_effect=AssertionError("unexpected baseline ask")),
        index_identity,
        settings_path=Path("config/calibration.json"),
        frozen_dir=tmp_path / "frozen" / ("openai" if live else "local"),
        run_dir=tmp_path / "runs" / "openai" if live else tmp_path / "runs",
        case_dir=cases,
        timeout_seconds=4,
        openai=live,
        prepare_live_ask=prepare,
    )


def test_published_baseline_keeps_its_identity_and_checks_index_contents(tmp_path):
    service = evaluator(tmp_path)
    final = EvaluationRequest(case_set="final", configuration_id=BASELINE_ID)
    assert snapshot_id(BASELINE) == BASELINE_ID
    service.frozen_dir.mkdir(parents=True)
    (service.frozen_dir / f"{BASELINE_ID}.json").write_bytes(
        (FROZEN / f"{BASELINE_ID}.json").read_bytes()
    )
    with pytest.raises(ConfigurationError, match="active pipeline"):
        service._select(final)

    candidate_id = service.freeze()
    assert candidate_id != BASELINE_ID
    final = EvaluationRequest(case_set="final", configuration_id=candidate_id)
    assert service._select(final).index_contents_sha256 == BASELINE.index_contents_sha256
    fingerprint, index, _ = identity()
    service.index_identity = lambda: (fingerprint, index, "f" * 64)
    with pytest.raises(ConfigurationError, match="active pipeline"):
        service._select(final)


@pytest.mark.parametrize(
    ("model", "returned_model"),
    [
        (LIVE.model, LIVE.model),
        ("gpt-6.2-sol", "gpt-6.2-sol-2026-09-10"),
        ("gpt-5.4-mini", "gpt-5.4-mini"),
        ("gpt-5.4-mini", "gpt-5.4-mini-2026-03-17"),
    ],
)
def test_live_calibration_can_run_a_single_approved_question_with_unrated_faithfulness(
    tmp_path, monkeypatch, model, returned_model
):
    live = replace(LIVE, model=model)
    policy = (
        "When reporting a duplicate charge, include invoice number and "
        "payment references."
    )
    hit = SearchHit(Chunk("billing-refunds", "Billing", 1, 1, 1, policy), 0.9)
    index = Mock(
        chunk_count=1,
        token_count=Mock(return_value=20),
        validate_current=Mock(return_value=BASELINE.configuration.index_fingerprint),
        search=Mock(return_value=[hit]),
    )
    paraphrase = (
        "Include your invoice number and any payment references. [billing-refunds]"
    )
    transport = Mock(
        return_value=json.dumps(
            {
                "model": returned_model,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": paraphrase},
                    }
                ],
                "usage": {"prompt_tokens": 400, "completion_tokens": 30},
            }
        ).encode()
    )

    monkeypatch.setattr(
        "northstar_rag.pipeline_factory.openshell_transport", lambda: transport
    )

    def prepare(stop, deadline):
        return prepare_openai_ask(index, live, stop, deadline)

    service = evaluator(tmp_path, live=live, prepare=prepare)
    run = service.run(DRAFT, Event(), question_id="cal01")
    [case] = run.cases
    assert run.status == "completed" and run.selected_count == 1
    assert run.snapshot.configuration.mode == LIVE_MODE
    assert run.snapshot.configuration.settings == BASELINE.configuration.settings
    assert run.live_requests == 1 and run.live_reserved_microusd > 0
    assert run.live_response_model == returned_model
    assert case.actual.answer == paraphrase
    assert case.scores.faithfulness is None
    assert run.metrics.faithfulness.value is None
    assert run.metrics.faithfulness_coverage.value == 0
    assert "Unrated" in run.report_markdown
    assert load_run(service.run_dir.parent, run.run_id) == run
    transport.assert_called_once()


def test_live_freeze_is_separate_and_final_comparison_is_exploratory(tmp_path):
    def prepare(stop, deadline):
        generator = OpenAIGenerator(LIVE, Mock(), stop, deadline)

        def ask(_question, settings):
            configuration = Configuration(
                settings, BASELINE.configuration.index_fingerprint, mode=LIVE_MODE, openai=LIVE
            )
            trace = AnswerTrace(
                configuration=configuration,
                configuration_id=configuration.configuration_id,
            )
            return Answer(AnswerStatus.ABSTAINED, trace, "no_evidence")

        return ask, generator

    factory = Mock(side_effect=prepare)
    service = evaluator(tmp_path, live=LIVE, prepare=factory)
    frozen = service.freeze()
    factory.assert_not_called()
    assert frozen != BASELINE_ID
    selection = EvaluationRequest(case_set="final", configuration_id=frozen)
    run = service.run(selection, Event())
    assert run.status == "completed"
    assert run.first_final_run_id == run.run_id
    assert run.exploratory
    assert "First live final run. Exploratory comparison." in run.report_markdown
    local_first = service.run_dir.parent / "first-final.json"
    assert not local_first.exists()
    local_first.write_text("{")
    assert load_run(service.run_dir.parent, run.run_id) == run
    # The canonical live report also works if publication stopped before the copy.
    (service.run_dir / f"{run.run_id}.json").unlink()
    assert load_run(service.run_dir.parent, run.run_id) == run
    service.openai = replace(LIVE, max_completion_tokens=512)
    with pytest.raises(ConfigurationError, match="active pipeline"):
        service.run(selection, Event())
    factory.assert_called_once()


def test_live_run_refuses_modified_fixture_and_corpus_before_init(tmp_path):
    case_dir = tmp_path / "cases"
    case_dir.mkdir()
    (case_dir / "calibration.json").write_bytes(
        (CASES / "calibration.json").read_bytes() + b"\n"
    )
    factory = Mock()
    service = evaluator(tmp_path, live=LIVE, cases=case_dir, prepare=factory)
    with pytest.raises(ConfigurationError, match="approved case fixture"):
        service.run(DRAFT, Event())
    fingerprint, index, contents = identity()
    modified = {**index, "inputs": {**index["inputs"], "documents": {}}}
    service.index_identity = lambda: (fingerprint, modified, contents)
    with pytest.raises(ConfigurationError, match="approved fictional corpus"):
        service.freeze()
    factory.assert_not_called()


@pytest.mark.parametrize("changed", ["fingerprint", "vectors"])
def test_live_refuses_an_index_different_from_the_published_baseline(tmp_path, changed):
    fingerprint, index, contents = identity()
    if changed == "fingerprint":
        fingerprint = "f" * 64
    else:
        contents = "e" * 64
    factory = Mock()
    service = evaluator(
        tmp_path,
        live=LIVE,
        prepare=factory,
        index_identity=lambda: (fingerprint, index, contents),
    )
    with pytest.raises(ConfigurationError, match="published baseline index"):
        service.run(DRAFT, Event())
    factory.assert_not_called()


def test_sol_alias_cannot_freeze_or_run_beyond_one_approved_case(tmp_path):
    factory = Mock()
    live = replace(LIVE, model="gpt-6.2-sol")
    service = evaluator(tmp_path, live=live, prepare=factory)
    with pytest.raises(ConfigurationError, match="dated model ID"):
        service.freeze()
    with pytest.raises(ConfigurationError, match="one-question connection"):
        service.run(DRAFT, Event())

    service.openai = replace(live, max_requests=2)
    with pytest.raises(ConfigurationError, match="one-question connection"):
        service.run(DRAFT, Event(), question_id="cal01")
    factory.assert_not_called()


def test_listed_mini_alias_can_freeze_without_provider_setup(tmp_path):
    factory = Mock()
    live = replace(LIVE, model="gpt-5.4-mini")
    service = evaluator(tmp_path, live=live, prepare=factory)
    identity = service.freeze()
    assert (
        service._select(
            EvaluationRequest(case_set="final", configuration_id=identity)
        ).configuration.openai
        == live
    )
    factory.assert_not_called()


def test_failed_live_evaluation_stops_and_manual_rerun_gets_a_new_id(tmp_path):
    generator = Mock(requests=1, response_model=None, reserved_microusd=10)
    failed_ask = Mock(
        return_value=Answer(
            AnswerStatus.OPERATIONAL_ERROR, AnswerTrace(), "provider_http_403"
        )
    )
    prepare = Mock(return_value=(failed_ask, generator))
    service = evaluator(tmp_path, live=LIVE, prepare=prepare)

    failed = service.run(DRAFT, Event())
    assert failed.status == "failed"
    assert failed.reason == "provider_http_403"
    failed_ask.assert_called_once()
    prepare.assert_called_once()

    configuration = Configuration(
        BASELINE.configuration.settings,
        BASELINE.configuration.index_fingerprint,
        mode=LIVE_MODE,
        openai=LIVE,
    )
    trace = AnswerTrace(
        configuration=configuration,
        configuration_id=configuration.configuration_id,
    )
    rerun_ask = Mock(return_value=Answer(AnswerStatus.ABSTAINED, trace, "no_evidence"))
    prepare.return_value = (
        rerun_ask,
        Mock(requests=0, response_model=None, reserved_microusd=0),
    )

    rerun = service.run(DRAFT, Event())
    assert rerun.status == "completed"
    assert rerun.run_id != failed.run_id
    assert rerun_ask.call_count == len(rerun.cases) == 6
    assert load_run(service.run_dir, failed.run_id) == failed
