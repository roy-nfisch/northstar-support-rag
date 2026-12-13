import os
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from northstar_rag.api import create_app
from northstar_rag.api.models import ServerSettings
from northstar_rag.embedding import MiniLM
from northstar_rag.index import open_index, rebuild_index
from northstar_rag.ingestion import NORTHSTAR_SOURCE_IDS

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "config/minilm.json"


@pytest.mark.integration
@pytest.mark.skipif(
    not os.environ.get("RAG_MODEL_CACHE"),
    reason="Set RAG_MODEL_CACHE to the pinned snapshot",
)
def test_offline_api_owns_a_real_index_and_rechecks_corpus(tmp_path):
    model_cache = Path(os.environ["RAG_MODEL_CACHE"]).parent
    corpus = tmp_path / "corpus"
    shutil.copytree(ROOT / "data/knowledge_base", corpus)
    store = tmp_path / "index"
    model = MiniLM(MANIFEST, model_cache)
    rebuild_index(store, corpus, model, required_sources=NORTHSTAR_SOURCE_IDS)
    settings = ServerSettings(
        manifest=MANIFEST,
        model_cache=model_cache,
        corpus=corpus,
        index=store,
        answer_settings=ROOT / "config/calibration.json",
        case_dir=ROOT / "data/evaluation",
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/index").json()["chunk_count"] == 22
        question = (
            "How should my integration handle rate limiting from the Northstar API?"
        )
        payload = {"question": question}
        response = client.post("/questions/ask", json=payload)
        assert response.status_code == 200
        assert response.json()["status"] == "answered"
        assert response.json()["citations"] == ["technical-api-limits"]
        assert "exponential backoff" in response.json()["answer"]
        assert response.json()["trace"]["configuration_id"]
        with pytest.raises(RuntimeError, match="already has an owner"):
            rebuild_index(store, corpus, model, required_sources=NORTHSTAR_SOURCE_IDS)
        filename = corpus / "technical-api-limits.md"
        original = filename.read_text(encoding="utf-8")
        filename.write_text(original + "\nNew policy detail.\n", encoding="utf-8")
        stale = client.post("/questions/ask", json=payload)
        assert stale.status_code == 503
        assert stale.json()["reason"] == "index_or_encoder_unavailable"
        health = client.get("/health")
        assert health.status_code == 503
        assert health.json()["error"]["code"] == "not_ready"
        assert client.get("/index").status_code == 200
        filename.write_text(original, encoding="utf-8")
        assert client.post("/questions/ask", json=payload).status_code == 200
        assert client.get("/health").status_code == 200
    with open_index(
        store, corpus, model, required_sources=NORTHSTAR_SOURCE_IDS
    ) as opened:
        assert opened.chunk_count == 22
