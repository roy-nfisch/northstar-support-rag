import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import get_ident
from unittest.mock import Mock

import pytest
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from starlette.background import BackgroundTask

from northstar_rag.api import create_app
from northstar_rag.api.models import IndexResponse, IndexSample, ServerSettings
from northstar_rag.api.runtime import LocalRuntime
from northstar_rag.ingestion import Chunk
from northstar_rag.pipeline import Answer, AnswerStatus, AnswerTrace
from northstar_rag.retrieval import SearchHit

ROOT = Path(__file__).resolve().parents[2]
CASE_DIR = ROOT / "data/evaluation"
MARKUP = '<img src=x onerror="window.compromised=true">'
INDEX = IndexResponse(
    document_count=1,
    chunk_count=1,
    sample=IndexSample(
        document_id="policy",
        title="Policy",
        position=1,
        paragraph=1,
        part=1,
        text=MARKUP,
    ),
)
HIT = SearchHit(Chunk("policy", "Policy", 1, 1, 1, MARKUP), 0.75)


def fake_answer(_question: str) -> Answer:
    return Answer(
        AnswerStatus.ANSWERED,
        AnswerTrace(
            passed_evidence=(HIT,),
            ranked_safe=(HIT,),
            configuration_id="config-id",
        ),
        answer=f"{MARKUP} [policy]",
        citations=("policy",),
    )


def application(runtime_ask, case_dir=CASE_DIR):
    @contextmanager
    def runtime(_settings: ServerSettings) -> Iterator[LocalRuntime]:
        yield LocalRuntime(runtime_ask, INDEX)

    return create_app(
        ServerSettings(case_dir=case_dir),
        runtime_factory=runtime,
        choose_question=lambda cases: cases[-1],
    )


@pytest.mark.unit
def test_ask_and_inspection_keep_results_separate_from_expected_labels():
    ask = Mock(side_effect=fake_answer)
    with TestClient(application(ask)) as client:
        assert client.get("/health").json() == {
            "status": "ready",
            "mode": "local_extractive",
        }
        assert client.get("/index").json() == INDEX.model_dump(mode="json")
        for name in ("calibration", "supplemental"):
            random_case = client.get("/questions/random", params={"set": name}).json()
            assert set(random_case) == {"id", "question"}
            inspected = client.get("/evaluation/cases", params={"set": name}).json()
            assert inspected["case_set"] == name
            assert inspected["cases"][-1]["id"] == random_case["id"]
            assert {
                "expected_sources",
                "required_terms",
                "should_abstain",
            } <= set(inspected["cases"][-1])
        final = client.get("/evaluation/cases", params={"set": "final"}).json()
        assert final["case_set"] == "final"
        assert len(final["cases"]) == 16
        assert client.get("/questions/random?set=final").status_code == 404
        ask.assert_not_called()
        question = "My edited policy question?"
        response = client.post("/questions/ask", json={"question": question})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["question"] == question
    assert result["status"] == "answered"
    assert result["answer"] == f"{MARKUP} [policy]"
    assert result["citations"] == ["policy"]
    assert result["trace"]["configuration_id"] == "config-id"
    assert result["trace"]["ranked_safe"][0]["score"] == 0.75
    assert result["trace"]["ranked_safe"][0]["chunk"]["text"] == MARKUP
    assert result["server_elapsed_ms"] >= 0
    ask.assert_called_once_with(question)


@pytest.mark.unit
@pytest.mark.parametrize(
    "payload",
    [
        {"question": " \n"},
        {"question": 42},
        {"question": "q" * 2049},
        {"question": MARKUP, "required_terms": ["private-value"]},
        ["private-value"],
    ],
)
def test_rejects_invalid_or_labeled_requests_without_exposing_body(payload):
    ask = Mock()
    with TestClient(application(ask)) as client:
        response = client.post("/questions/ask", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert "private-value" not in response.text
    assert MARKUP not in response.text
    ask.assert_not_called()


@pytest.mark.unit
def test_bounds_raw_body_and_requires_json():
    ask = Mock()
    with TestClient(application(ask)) as client:
        assert client.post("/questions/ask", content="A question").status_code == 415
        too_big = client.post("/questions/ask", json={"question": "q" * 17000})
        assert too_big.status_code == 413
        malformed = client.post(
            "/questions/ask",
            content='{"private-value":',
            headers={"Content-Type": "application/json"},
        )
        assert malformed.status_code == 422
        assert "private-value" not in malformed.text
    ask.assert_not_called()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("case_file", "requested", "status", "reason"),
    [
        (None, "../../private-path", 404, "unknown_case_set"),
        (None, "supplemental", 404, "case_set_unavailable"),
        ("[]", "calibration", 404, "empty_case_set"),
        ('{"opaque-key": 23}', "calibration", 503, "case_set_invalid"),
    ],
)
def test_case_set_errors_are_bounded_to_approved_names(
    tmp_path, case_file, requested, status, reason
):
    if case_file is not None:
        (tmp_path / "calibration.json").write_text(case_file, encoding="utf-8")
    ask = Mock()
    with TestClient(application(ask, tmp_path)) as client:
        for endpoint in ("/questions/random", "/evaluation/cases"):
            response = client.get(endpoint, params={"set": requested})
            assert response.status_code == status
            assert response.json()["error"]["code"] == reason
            assert "private-path" not in response.text
            assert "opaque-key" not in response.text
    ask.assert_not_called()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("status", "code"),
    [
        (AnswerStatus.ABSTAINED, 200),
        (AnswerStatus.INVALID_INPUT, 422),
        (AnswerStatus.INVALID_CITATION, 502),
        (AnswerStatus.OPERATIONAL_ERROR, 503),
    ],
)
def test_answer_outcomes_remain_distinct(status, code):
    ask = Mock(return_value=Answer(status, AnswerTrace(), "reason"))
    with TestClient(application(ask)) as client:
        response = client.post("/questions/ask", json={"question": "Policy?"})
    assert response.status_code == code
    assert response.json()["status"] == status
    assert response.json()["reason"] == "reason"


@pytest.mark.unit
def test_unexpected_error_is_a_generic_response_with_type_only_log(caplog):
    app = application(Mock())

    @app.get("/test-error")
    async def fail():
        raise RuntimeError("Private failure body")

    with TestClient(app) as client:
        response = client.get("/test-error")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "operational_error"
    assert "Private failure body" not in response.text + caplog.text
    assert "RuntimeError" in caplog.text


@pytest.mark.unit
def test_index_is_opened_used_and_closed_on_one_owner_thread():
    operations = []

    def ask(question: str) -> Answer:
        operations.append(("ask", get_ident()))
        return fake_answer(question)

    @contextmanager
    def runtime(_settings: ServerSettings) -> Iterator[LocalRuntime]:
        operations.append(("open", get_ident()))
        try:
            yield LocalRuntime(ask, INDEX)
        finally:
            operations.append(("close", get_ident()))

    with TestClient(create_app(runtime_factory=runtime)) as client:
        assert client.get("/health").status_code == 200
        assert (
            client.post("/questions/ask", json={"question": "Policy?"}).status_code
            == 200
        )
    assert [action for action, _ in operations] == ["open", "ask", "close"]
    assert len({thread for _, thread in operations}) == 1
    assert operations[0][1] != get_ident()


@pytest.mark.unit
def test_startup_error_hides_private_path_and_releases_runtime(caplog):
    cleanup = Mock()

    @contextmanager
    def runtime(_settings: ServerSettings) -> Iterator[LocalRuntime]:
        try:
            raise ValueError("bad manifest /private/path")
            yield
        finally:
            cleanup()

    with (
        pytest.raises(RuntimeError, match="Could not start the local Northstar index"),
        TestClient(create_app(runtime_factory=runtime)),
    ):
        pytest.fail("Index startup should have failed")
    cleanup.assert_called_once_with()
    assert "/private/path" not in caplog.text


@pytest.mark.unit
def test_ui_and_only_expected_assets_are_served():
    with TestClient(application(Mock())) as client:
        ui = client.get("/")
        script = client.get("/assets/app.js")
        css = client.get("/assets/style.css")
        assert client.get("/assets/%2e%2e/index.html").status_code == 404
        assert client.get("/openapi.json").status_code == 200
    assert "frame-ancestors 'none'" in ui.headers["content-security-policy"]
    for element in (
        "ask-form",
        "server-time",
        "browser-time",
        "evidence",
        "cases-form",
        "sample-text",
    ):
        assert f'id="{element}"' in ui.text
    assert script.status_code == css.status_code == 200
    assert ".textContent" in script.text
    assert "innerHTML" not in script.text
    assert "insertAdjacentHTML" not in script.text
    assert json.dumps(MARKUP) not in ui.text


@pytest.mark.unit
@pytest.mark.parametrize("params", [{"mode": "live"}, {"debug": "private-key"}])
def test_ask_rejects_query_overrides_without_invoking_pipeline(params):
    ask = Mock()
    with TestClient(application(ask)) as client:
        response = client.post(
            "/questions/ask", params=params, json={"question": "Policy?"}
        )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unexpected_query_parameters"
    assert "private-key" not in response.text
    ask.assert_not_called()


@pytest.mark.unit
@pytest.mark.parametrize(
    "reason", ["index_or_encoder_unavailable", "settings_unavailable"]
)
def test_readiness_tracks_observed_prerequisite_failure_and_recovery(reason):
    failed = Answer(AnswerStatus.OPERATIONAL_ERROR, AnswerTrace(), reason)
    failed_generation = Answer(
        AnswerStatus.OPERATIONAL_ERROR,
        AnswerTrace(query_tokens=6),
        "generation_failed",
    )
    ask = Mock(side_effect=[failed_generation, failed, failed_generation])
    with TestClient(application(ask)) as client:
        assert client.get("/health").status_code == 200
        request = {"question": "Policy?"}
        assert client.post("/questions/ask", json=request).status_code == 503
        assert client.get("/health").status_code == 200
        assert client.post("/questions/ask", json=request).status_code == 503
        assert client.get("/health").status_code == 503
        assert client.get("/index").status_code == 200
        assert client.post("/questions/ask", json=request).status_code == 503
        assert client.get("/health").status_code == 200


@pytest.mark.unit
def test_metrics_observe_bounded_requests_and_rag_outcomes():
    ask = Mock(
        side_effect=[
            fake_answer("private-question"),
            Answer(AnswerStatus.ABSTAINED, AnswerTrace(), "private-reason"),
            Answer(AnswerStatus.INVALID_CITATION, AnswerTrace(), "private-reason"),
            Answer(AnswerStatus.OPERATIONAL_ERROR, AnswerTrace(), "private-reason"),
            RuntimeError("private-worker-failure"),
        ]
    )
    app = application(ask)

    @app.get("/examples/{name}")
    async def fail(name: str):
        raise RuntimeError(name)

    with TestClient(app) as client:
        for code in (200, 200, 502, 503, 500):
            response = client.post(
                "/questions/ask", json={"question": "private-question"}
            )
            assert response.status_code == code
        assert client.get("/health?private-query=yes").status_code == 200
        assert client.get("/examples/private-parameter").status_code == 500
        for suffix in ("one", "two"):
            assert client.get(f"/private-path-{suffix}").status_code == 404
            assert client.get(f"/assets/private-asset-{suffix}").status_code == 404
        assert client.get("/questions/ask").status_code == 405
        scrape = client.get("/metrics?private-scrape=yes")
        assert scrape.status_code == 200
        assert scrape.headers["content-type"].startswith("text/plain; version=0.0.4")
        assert scrape.headers["cache-control"] == "no-store"
        assert client.get("/metrics").text == scrape.text

    samples = [
        sample
        for family in text_string_to_metric_families(scrape.text)
        for sample in family.samples
    ]
    assert {
        (sample.labels["route"], sample.labels["status"]): sample.value
        for sample in samples
        if sample.name == "northstar_http_requests_total"
    } == {
        ("/questions/ask", "200"): 2,
        ("/questions/ask", "405"): 1,
        ("/questions/ask", "500"): 1,
        ("/questions/ask", "502"): 1,
        ("/questions/ask", "503"): 1,
        ("/health", "200"): 1,
        ("/examples/{name}", "500"): 1,
        ("/assets/{path}", "404"): 2,
        ("unmatched", "404"): 2,
    }
    assert {
        sample.labels["outcome"]: sample.value
        for sample in samples
        if sample.name == "northstar_rag_outcomes_total"
    } == {
        "answered": 1,
        "abstained": 1,
        "invalid_citation": 1,
        "invalid_input": 0,
        "operational_error": 1,
    }
    ask_histogram = {
        sample.name: sample.value
        for sample in samples
        if sample.name.startswith("northstar_http_request_duration_seconds")
        and sample.labels.get("route") == "/questions/ask"
        and sample.labels["mode"] == "local_extractive"
        and sample.labels.get("le", "+Inf") == "+Inf"
    }
    assert ask_histogram["northstar_http_request_duration_seconds_count"] == 6
    assert ask_histogram["northstar_http_request_duration_seconds_bucket"] == 6
    assert ask_histogram["northstar_http_request_duration_seconds_sum"] > 0
    assert all(
        private not in scrape.text
        for private in ("private-", "config-id", MARKUP, "[policy]")
    )

    with TestClient(application(Mock())) as fresh_client:
        fresh_scrape = fresh_client.get("/metrics").text
    assert 'route="/questions/ask"' not in fresh_scrape
    assert 'outcome="answered"} 0.0' in fresh_scrape


@pytest.mark.unit
def test_metrics_keep_completed_response_when_background_work_fails():
    app = application(Mock())

    def fail_after_response() -> None:
        raise RuntimeError("background work failed")

    @app.get("/background-example")
    async def example():
        return PlainTextResponse("sent", background=BackgroundTask(fail_after_response))

    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/background-example").text == "sent"
        scrape = client.get("/metrics").text

    assert (
        'northstar_http_requests_total{route="/background-example",status="200"} 1.0'
        in scrape
    )
