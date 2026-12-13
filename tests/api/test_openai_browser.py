import json
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from northstar_rag.api import create_app
from northstar_rag.api.models import ServerSettings
from northstar_rag.evaluation.models import Snapshot
from northstar_rag.ingestion import Chunk
from northstar_rag.retrieval import SearchHit
from northstar_rag.settings import SOL_CONNECTION_CHECK_MODEL

pytestmark = pytest.mark.unit

ORIGIN = "http://127.0.0.1:8000"
PATH = "/evaluation/openai"
ASK_PATH = "/questions/ask/openai"
MODEL = "test-model-2026-01-01"
BASELINE = Snapshot.model_validate_json(
    Path(
        "config/frozen/000921f54dd12e42785404bcf154fae1f2df852d76a37e35eb84cf2d85a2fd79.json"
    ).read_bytes()
)
POLICY = "When reporting a duplicate charge, include invoice number and payment references."
ANSWER = "Include your invoice number and any payment references. [billing-refunds]"


@pytest.fixture
def openai_setup(tmp_path, monkeypatch):
    config_path = tmp_path / "openai-browser.json"
    config_path.write_text(json.dumps({
        "model": MODEL,
        "max_completion_tokens": 256,
        "timeout_seconds": 2,
        "max_requests": 1,
        "budget_microusd": 50_000,
        "input_microusd_per_million_tokens": 500_000,
        "output_microusd_per_million_tokens": 1_000_000,
    }))
    index = Mock(
        chunk_count=1,
        token_count=Mock(return_value=20),
        validate_current=Mock(return_value=BASELINE.configuration.index_fingerprint),
        search=Mock(return_value=[
            SearchHit(Chunk("billing-refunds", "Billing", 1, 1, 1, POLICY), 0.9),
        ]),
        inspect=Mock(return_value={"document_count": 1, "chunk_count": 1, "sample": None}),
        evaluation_identity=Mock(),
    )
    # Local Qdrant may alter in-memory vector bytes during its first search.
    def collection_identity():
        contents = "f" * 64 if index.search.called else BASELINE.index_contents_sha256
        return BASELINE.configuration.index_fingerprint, BASELINE.index, contents

    index.evaluation_identity.side_effect = collection_identity
    def open_index(*_args, **_kwargs):
        index.search.reset_mock()
        return nullcontext(index)

    monkeypatch.setattr("northstar_rag.api.runtime.create_embedder", Mock())
    monkeypatch.setattr("northstar_rag.api.runtime.open_index", open_index)
    transport = Mock()
    transport_factory = Mock(return_value=transport)
    monkeypatch.setattr("northstar_rag.api.runtime.openshell_transport", transport_factory)
    settings = ServerSettings(run_dir=tmp_path, openai_browser_config=config_path)
    return settings, transport, index


def provider_answer(model=MODEL):
    return json.dumps({
        "model": model,
        "choices": [{
            "finish_reason": "stop",
            "message": {"role": "assistant", "content": ANSWER},
        }],
        "usage": {"prompt_tokens": 400, "completion_tokens": 30},
    }).encode()


def test_previous_reservation_filename_still_blocks_openai(openai_setup):
    settings, transport, _ = openai_setup
    previous_claim = settings.run_dir / "openai-previous-attempt"
    previous_claim.write_text("ask", encoding="ascii")

    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN) as client:
        preview = client.get(PATH).json()
        assert preview["state"] == "claimed"
        assert preview["claimed_by"] == "ask"
        browser = app.state.runtime.openai_browser
        response = client.post(
            ASK_PATH,
            json={
                "confirmation_id": browser.confirmation_id,
                "confirmed": True,
                "question": "Can I request a refund for a duplicate payment?",
            },
            headers={"Origin": ORIGIN},
        )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "openai_attempt_claimed"
    assert previous_claim.read_text(encoding="ascii") == "ask"
    assert not (settings.run_dir / "openai-browser-attempt").exists()
    transport.assert_not_called()


def test_confirmed_openai_is_bounded_and_saved_across_restart(openai_setup):
    settings, transport, _ = openai_setup
    transport.return_value = provider_answer()
    origin = {"Origin": ORIGIN}
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        preview = client.get(PATH)
        assert preview.headers["cache-control"] == "no-store"
        info = preview.json()
        assert info["state"] == "available"
        assert info["case_id"] == "cal01"
        assert "duplicate charge" in info["question"]
        assert info["model"] == MODEL and info["budget_microusd"] == 50_000
        payload = {"confirmation_id": info["confirmation_id"], "confirmed": True}
        assert client.post(PATH, json=payload).status_code == 403
        assert client.post(
            PATH, json=payload, headers={"Origin": "http://cross-origin.example"}
        ).status_code == 403
        assert client.post(
            PATH, json=payload, headers={"Origin": ORIGIN, "Host": "rebound.example"}
        ).status_code == 403
        assert client.post(PATH, json={**payload, "confirmed": 1}, headers=origin).status_code == 422
        assert client.post(PATH, json={**payload, "confirmed": False}, headers=origin).status_code == 422
        assert client.post(PATH, json={**payload, "model": "other"}, headers=origin).status_code == 422
        assert client.post(PATH, json={**payload, "question": "other"}, headers=origin).status_code == 422
        assert client.post(PATH, json={**payload, "confirmation_id": "f" * 64}, headers=origin).status_code == 409
        assert client.post("/questions/ask", json={"question": info["question"]}).json()["status"] == "answered"
        transport.assert_not_called()

        response = client.post(PATH, json=payload, headers=origin)
        assert response.status_code == 200
        run = response.json()
        assert run["status"] == "completed"
        assert run["live_requests"] == 1
        assert 0 < run["live_reserved_microusd"] <= info["budget_microusd"]
        [case] = run["cases"]
        assert case["expected"]["question"] == info["question"]
        assert case["actual"]["answer"] == ANSWER
        saved_location = response.headers["location"]
        metrics = text_string_to_metric_families(client.get("/metrics").text)
        durations = {
            (sample.labels["route"], sample.labels["mode"]): sample.value
            for family in metrics
            for sample in family.samples
            if sample.name == "northstar_http_request_duration_seconds_count"
        }
        assert durations[(PATH, "openai_chat_completions")] == 9
        assert durations[(PATH, "local_extractive")] == 1
        assert durations[("/questions/ask", "local_extractive")] == 1
        replay = client.post(PATH, json=payload, headers=origin)
        assert replay.status_code == 409
        assert replay.headers["location"] == saved_location
        ask_replay = client.post(
            ASK_PATH, json={**payload, "question": info["question"]}, headers=origin
        )
        assert ask_replay.status_code == 409

    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        status = client.get(PATH).json()
        assert status["state"] == "claimed"
        assert status["run_id"] == run["run_id"]
        assert client.post(PATH, json=payload, headers=origin).status_code == 409

    with TestClient(create_app(settings.model_copy(update={"openai_browser_config": None})),
                    base_url=ORIGIN) as client:
        assert client.get(PATH).json()["state"] == "unavailable"
        assert client.get(saved_location).json() == run
    transport.assert_called_once()
    request = json.loads(transport.call_args.args[0])
    assert request["model"] == MODEL and request["max_completion_tokens"] == 256
    assert json.loads(request["messages"][1]["content"])["question"] == info["question"]


@pytest.mark.parametrize("failure", ["timeout", "wrong_model"])
def test_failed_demo_never_retries(openai_setup, failure):
    settings, transport, _ = openai_setup
    if failure == "timeout":
        transport.side_effect = TimeoutError
    else:
        transport.return_value = provider_answer("different-model")
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        preview = client.get(PATH).json()
        headers = {"Origin": ORIGIN}
        payload = {"confirmation_id": preview["confirmation_id"], "confirmed": True}
        response = client.post(PATH, json=payload, headers=headers)
        assert response.status_code == 200
        assert response.json()["status"] == "failed"
        assert response.json()["reason"] in ("provider_timeout", "invalid_provider_response")
        assert client.get(response.headers["location"]).status_code == 200
        assert client.post(PATH, json=payload, headers=headers).status_code == 409
    transport.assert_called_once()


def test_unapproved_fixture_hides_demo(openai_setup, tmp_path):
    settings, transport, _ = openai_setup
    cases = tmp_path / "cases"
    cases.mkdir()
    original = Path("data/evaluation/calibration.json").read_bytes()
    (cases / "calibration.json").write_bytes(original + b"\n")
    with TestClient(create_app(settings.model_copy(update={"case_dir": cases})),
                    base_url=ORIGIN) as client:
        assert client.get(PATH).json()["state"] == "unavailable"
    transport.assert_not_called()


def test_concurrent_demo_shares_the_execution_slot(openai_setup):
    settings, transport, _ = openai_setup
    started, release = Event(), Event()

    def blocked_provider(_payload, _timeout):
        started.set()
        if not release.wait(5):
            raise TimeoutError
        return provider_answer()

    transport.side_effect = blocked_provider
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        preview = client.get(PATH).json()
        payload = {"confirmation_id": preview["confirmation_id"], "confirmed": True}
        with ThreadPoolExecutor(max_workers=1) as executor:
            first = executor.submit(client.post, PATH, json=payload, headers={"Origin": ORIGIN})
            try:
                assert started.wait(5)
                assert client.get(PATH).json()["state"] == "claimed"
                replay = client.post(PATH, json=payload, headers={"Origin": ORIGIN})
                assert replay.status_code == 409
                assert replay.json()["error"]["code"] == "busy"
                paid_ask = client.post(
                    ASK_PATH, json={**payload, "question": preview["question"]},
                    headers={"Origin": ORIGIN}
                )
                assert paid_ask.status_code == 409
                assert paid_ask.json()["error"]["code"] == "busy"
                ask = client.post("/questions/ask", json={"question": preview["question"]})
                assert ask.status_code == 409
                assert ask.json()["error"]["code"] == "busy"
            finally:
                release.set()
            assert first.result(timeout=5).json()["status"] == "completed"
    transport.assert_called_once()


def test_unapproved_index_keeps_local_ask_available(openai_setup):
    settings, transport, index = openai_setup
    index.evaluation_identity.side_effect = None
    index.evaluation_identity.return_value = (
        BASELINE.configuration.index_fingerprint, BASELINE.index, "f" * 64
    )
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        assert client.get(PATH).json()["state"] == "unavailable"
        assert client.post(
            "/questions/ask",
            json={"question": "What should I include when reporting a duplicate charge?"},
        ).status_code == 200
    assert not (settings.run_dir / "openai-browser-attempt").exists()
    transport.assert_not_called()


def test_custom_openai_ask_claims_once_without_saving_question(openai_setup, caplog):
    caplog.set_level(logging.DEBUG, logger="northstar_rag")
    settings, transport, _ = openai_setup
    transport.return_value = provider_answer()
    # Distinct text accepted by the real evidence matcher, never a fixture.
    custom = "Please tell me, when reporting a duplicate charge should I include payment references?!"
    origin = {"Origin": ORIGIN}
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        preview = client.get(PATH).json()
        assert custom != preview["question"]
        confirmed = {"confirmation_id": preview["confirmation_id"], "confirmed": True}
        payload = {**confirmed, "question": custom}
        foreign = client.post(ASK_PATH, json=payload, headers={"Origin": "http://other"})
        assert foreign.status_code == 403
        assert client.post(ASK_PATH, json=payload).status_code == 403
        for changes in ({"confirmed": False}, {"confirmed": 1}, {"question": " "},
                        {"model": "other"}, {"budget_microusd": 50_000}):
            assert client.post(
                ASK_PATH, json={**payload, **changes}, headers=origin
            ).status_code == 422
        stale = client.post(
            ASK_PATH, json={**payload, "confirmation_id": "f" * 64}, headers=origin
        )
        assert stale.status_code == 409
        assert client.get(PATH).json()["state"] == "available"
        assert client.post("/questions/ask", json={"question": custom}).status_code == 200
        transport.assert_not_called()

        response = client.post(ASK_PATH, json=payload, headers=origin)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert "location" not in response.headers
        result = response.json()
        assert result["question"] == custom
        assert result["status"] == "answered" and result["answer"] == ANSWER
        assert result["trace"]["configuration"]["openai"]["model"] == MODEL
        status = client.get(PATH).json()
        assert status["state"] == "claimed"
        assert status["claimed_by"] == "ask" and status["run_id"] is None
        blocked_evaluation = client.post(PATH, json=confirmed, headers=origin)
        assert blocked_evaluation.status_code == 409
        assert "location" not in blocked_evaluation.headers
        assert client.post(ASK_PATH, json=payload, headers=origin).status_code == 409
        metrics = client.get("/metrics").text
        assert custom not in metrics
        assert 'mode="openai_chat_completions",route="/questions/ask/openai"' in metrics
        assert 'northstar_rag_outcomes_total{mode="openai_chat_completions",outcome="answered"} 1.0' in metrics

    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        assert client.get(PATH).json()["claimed_by"] == "ask"
        assert client.post(ASK_PATH, json=payload, headers=origin).status_code == 409
        assert client.post("/questions/ask", json={"question": custom}).status_code == 200

    transport.assert_called_once()
    content = json.loads(transport.call_args.args[0])["messages"][1]["content"]
    assert json.loads(content)["question"] == custom
    assert json.loads(content)["evidence"][0]["document_id"] == "billing-refunds"
    assert (settings.run_dir / "openai-browser-attempt").read_text() == "ask"
    assert sorted(path.name for path in settings.run_dir.iterdir()) == [
        "openai-browser-attempt", "openai-browser.json"
    ]
    assert custom not in caplog.text


@pytest.mark.parametrize("fails", [True, False])
def test_openai_ask_provider_failure_and_evidence_abstention(openai_setup, fails):
    settings, transport, _ = openai_setup
    transport.side_effect = TimeoutError
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        preview = client.get(PATH).json()
        question = preview["question"] if fails else "How do I repair a toaster?"
        approval = {"confirmation_id": preview["confirmation_id"], "confirmed": True}
        headers = {"Origin": ORIGIN}
        response = client.post(ASK_PATH, json={**approval, "question": question}, headers=headers)
        assert response.status_code == (503 if fails else 200)
        result = response.json()
        assert result["status"] == ("operational_error" if fails else "abstained")
        assert result["reason"] == ("provider_timeout" if fails else "inapplicable")
        series = 'northstar_rag_outcomes_total{mode="openai_chat_completions",outcome="%s"}'
        assert f'{series % result["status"]} 1.0' in client.get("/metrics").text
        assert client.post(PATH, json=approval, headers=headers).status_code == 409

    assert transport.call_count == int(fails)


def test_connection_check_model_is_limited_to_evaluation(openai_setup):
    settings, transport, _ = openai_setup
    config_path = settings.openai_browser_config
    config = json.loads(config_path.read_text())
    config_path.write_text(json.dumps({**config, "model": SOL_CONNECTION_CHECK_MODEL}))
    transport.return_value = provider_answer(SOL_CONNECTION_CHECK_MODEL)
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        preview = client.get(PATH).json()
        assert preview["state"] == "available"
        assert not preview["ask_available"]
        payload = {"confirmation_id": preview["confirmation_id"], "confirmed": True}
        origin = {"Origin": ORIGIN}
        response = client.post(
            ASK_PATH, json={**payload, "question": preview["question"]}, headers=origin
        )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "openai_ask_unavailable"
        assert not (settings.run_dir / "openai-browser-attempt").exists()
        transport.assert_not_called()
        evaluation = client.post(PATH, json=payload, headers=origin)
        assert evaluation.status_code == 200 and evaluation.json()["status"] == "completed"
    transport.assert_called_once()
