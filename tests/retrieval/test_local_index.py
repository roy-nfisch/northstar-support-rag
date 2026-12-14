import json
import os
import shutil
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from northstar_rag import index
from northstar_rag.__main__ import main
from northstar_rag.embedding import MiniLM
from northstar_rag.ingestion import NORTHSTAR_SOURCE_IDS
from northstar_rag.model_snapshot import DIMENSION, MODEL_FILES
from northstar_rag.pipeline import AnswerStatus, RAGPipeline
from northstar_rag.settings import AnswerSettings

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "data/knowledge_base"
MANIFEST = ROOT / "config/minilm.json"
SETTINGS = ROOT / "config/calibration.json"


@pytest.fixture
def small_index(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "source.md").write_text(
        "# A title\n\nA policy condition.\n", encoding="utf-8"
    )
    embedder = SimpleNamespace(
        revision="a" * 40,
        fingerprint="test-model",
        token_count=lambda value: len(value.split()),
        validate_manifest=lambda: None,
        encode=lambda texts: [[1.0] + [0.0] * (DIMENSION - 1) for _ in texts],
    )
    return tmp_path / "index", corpus, embedder


@pytest.mark.integration
def test_rebuild_keeps_counts_and_refuses_stale_inputs(small_index):
    root, corpus, embedder = small_index
    assert index.rebuild_index(root, corpus, embedder) == index.rebuild_index(
        root, corpus, embedder
    )
    before = (root / "active").read_text()
    (corpus / "source.md").write_text(
        "# A title\n\nA changed policy condition.\n", encoding="utf-8"
    )
    with (
        pytest.raises(ValueError, match="stale"),
        index.open_index(root, corpus, embedder),
    ):
        pytest.fail("A stale index opened")
    assert (root / "active").read_text() == before


@pytest.mark.integration
def test_evaluation_identity_verifies_stored_vectors_on_rebuild(small_index):
    root, corpus, embedder = small_index
    index.rebuild_index(root, corpus, embedder)
    with index.open_index(root, corpus, embedder) as opened:
        before = opened.evaluation_identity()
    # Same dimensions, model, input manifest and point count, different vector.
    embedder.encode = lambda texts: [
        [0.0, 1.0] + [0.0] * (DIMENSION - 2) for _ in texts
    ]
    index.rebuild_index(root, corpus, embedder)
    with index.open_index(root, corpus, embedder) as opened:
        after = opened.evaluation_identity()
    assert before[:2] == after[:2]
    assert before[2] != after[2]


@pytest.mark.integration
def test_encoder_runtime_change_requires_rebuild(small_index, monkeypatch):
    root, corpus, embedder = small_index
    index.rebuild_index(root, corpus, embedder)
    pointer = (root / "active").read_text()
    changed = index.encoder_runtime() | {"torch": "a-new-encoder-version"}
    with index.open_index(root, corpus, embedder) as opened:
        previous_identity = opened.validate_current()
        monkeypatch.setattr(index, "encoder_runtime", lambda: changed)
        with pytest.raises(ValueError, match="stale"):
            opened.validate_current()
    with (
        pytest.raises(ValueError, match="stale"),
        index.open_index(root, corpus, embedder),
    ):
        pytest.fail("Index opened after encoder libraries changed")
    assert (root / "active").read_text() == pointer
    index.rebuild_index(root, corpus, embedder)
    with index.open_index(root, corpus, embedder) as opened:
        assert opened.validate_current() != previous_identity


@pytest.mark.integration
def test_index_without_encoder_runtime_requires_rebuild(small_index):
    root, corpus, embedder = small_index
    index.rebuild_index(root, corpus, embedder)
    pointer = (root / "active").read_text()
    manifest_path = root / pointer.strip() / "manifest.json"
    metadata = json.loads(manifest_path.read_text())
    metadata["inputs"]["index_schema"] = 1
    metadata["inputs"].pop("encoder_runtime")
    manifest_path.write_text(json.dumps(metadata), encoding="utf-8")
    with (
        pytest.raises(ValueError, match="stale"),
        index.open_index(root, corpus, embedder),
    ):
        pytest.fail("Legacy index opened without encoder identity")
    assert (root / "active").read_text() == pointer
    index.rebuild_index(root, corpus, embedder)
    with index.open_index(root, corpus, embedder) as opened:
        assert opened.inspect()["chunk_count"] == 1


@pytest.mark.integration
def test_failed_validation_preserves_previous_index(small_index, monkeypatch):
    root, corpus, embedder = small_index
    previous = index.rebuild_index(root, corpus, embedder)
    pointer = (root / "active").read_text()

    def fail_validation(*_args):
        raise ValueError("simulated failed validation")

    with monkeypatch.context() as patch:
        patch.setattr(index, "_validate_database", fail_validation)
        with pytest.raises(ValueError, match="failed validation"):
            index.rebuild_index(root, corpus, embedder)
    assert (root / "active").read_text() == pointer
    assert len(list(root.glob("build-*"))) == 1
    with index.open_index(root, corpus, embedder) as opened:
        assert opened.inspect() == previous


@pytest.mark.integration
def test_manifest_change_during_rebuild_preserves_previous_index(
    small_index, tmp_path, monkeypatch
):
    root, corpus, stub = small_index
    manifest_path = tmp_path / "minilm.json"
    original_manifest = MANIFEST.read_bytes()
    manifest_path.write_bytes(original_manifest)
    model = MiniLM(manifest_path, tmp_path / "models")
    monkeypatch.setattr(model, "token_count", stub.token_count)
    monkeypatch.setattr(model, "encode", stub.encode)
    previous = index.rebuild_index(root, corpus, model)
    pointer = (root / "active").read_text()

    def encode_and_change_manifest(texts):
        vectors = stub.encode(texts)
        changed = json.loads(original_manifest)
        changed["revision"] = "b" * 40
        manifest_path.write_text(json.dumps(changed), encoding="utf-8")
        return vectors

    monkeypatch.setattr(model, "encode", encode_and_change_manifest)
    with pytest.raises(ValueError, match="MiniLM manifest changed"):
        index.rebuild_index(root, corpus, model)
    assert (root / "active").read_text() == pointer
    assert len(list(root.glob("build-*"))) == 1
    assert not (root / ".active.pending").exists()
    manifest_path.write_bytes(original_manifest)
    with index.open_index(root, corpus, model) as opened:
        assert opened.inspect() == previous


@pytest.mark.integration
@pytest.mark.parametrize("explicit_path", [False, True])
def test_missing_shipped_source_preserves_active_index(
    tmp_path, small_index, explicit_path, monkeypatch, capsys
):
    root, _, embedder = small_index
    corpus = tmp_path / "data/knowledge_base"
    shutil.copytree(CORPUS, corpus)
    before = index.rebuild_index(
        root, corpus, embedder, required_sources=NORTHSTAR_SOURCE_IDS
    )
    pointer = (root / "active").read_text()
    missing_source = corpus / "billing-refunds.md"
    contents = missing_source.read_bytes()
    missing_source.unlink()
    argv = [
        "northstar_rag",
        "rebuild",
        "--index",
        str(root),
        "--manifest",
        str(MANIFEST),
    ]
    if explicit_path:
        argv.extend(("--corpus", str(corpus)))
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        monkeypatch.chdir(outside)
    else:
        monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 1
    error_text = capsys.readouterr().err
    assert "Missing required corpus sources: billing-refunds.md" in error_text
    assert (root / "active").read_text() == pointer
    assert len(list(root.glob("build-*"))) == 1
    missing_source.write_bytes(contents)
    with index.open_index(
        root, corpus, embedder, required_sources=NORTHSTAR_SOURCE_IDS
    ) as opened:
        assert opened.inspect() == before


@pytest.mark.integration
def test_explicit_custom_corpus_still_rebuilds(
    small_index, monkeypatch, capsys
):
    root, corpus, embedder = small_index
    (corpus / "source.md").rename(corpus / "policy.md")
    (corpus / "policy-refunds.md").write_text(
        "# Refunds\n\nKeep the original receipt.\n", encoding="utf-8"
    )
    monkeypatch.setattr("northstar_rag.__main__.create_embedder", lambda *_: embedder)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "northstar_rag",
            "rebuild",
            "--index",
            str(root),
            "--custom-corpus",
            str(corpus),
        ],
    )
    main()
    summary = json.loads(capsys.readouterr().out)
    assert summary["document_count"] == summary["chunk_count"] == 2
    with index.open_index(root, corpus, embedder) as opened:
        hits = opened.search("Policy", top_k=2)
    assert {hit.chunk.document_id for hit in hits} == {
        "policy",
        "policy-refunds",
    }


@pytest.mark.integration
def test_runtime_rejects_an_extra_empty_snapshot_directory(tmp_path):
    manifest = json.loads(MANIFEST.read_bytes())
    snapshot = tmp_path / manifest["revision"]
    for name in MODEL_FILES:
        file = snapshot / name
        file.parent.mkdir(parents=True, exist_ok=True)
        content = name.encode()
        file.write_bytes(content)
        manifest["files"][name] = {
            "size": len(content),
            "sha256": sha256(content).hexdigest(),
        }
    (snapshot / "unexpected").mkdir()
    manifest_path = tmp_path / "minilm.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    model = MiniLM(manifest_path, tmp_path)
    with pytest.raises(ValueError, match="missing or unexpected files"):
        model.token_count("An offline query.")


@pytest.mark.integration
def test_other_process_ownership_blocks_rebuild_and_inspection(small_index):
    root, corpus, embedder = small_index
    index.rebuild_index(root, corpus, embedder)
    hold_lock = """
import fcntl
import sys

with open(sys.argv[1], "a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    print("locked", flush=True)
    sys.stdin.read()
"""
    with subprocess.Popen(
        [sys.executable, "-c", hold_lock, str(root / ".owner.lock")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as owner:
        try:
            assert owner.stdout.readline().strip() == "locked"
            owner_error = "Index already has an owner"
            with pytest.raises(RuntimeError, match=owner_error):
                index.rebuild_index(root, corpus, embedder)
            with (
                pytest.raises(RuntimeError, match=owner_error),
                index.open_index(root, corpus, embedder),
            ):
                pytest.fail("Index opened while another process held the lock")
        finally:
            owner.communicate(timeout=10)
        assert owner.returncode == 0


@pytest.mark.integration
@pytest.mark.skipif(
    not os.environ.get("RAG_MODEL_CACHE"),
    reason="Set RAG_MODEL_CACHE to the pinned snapshot",
)
def test_real_model_retrieves_the_evidence_bearing_paragraph(tmp_path):
    snapshot = Path(os.environ["RAG_MODEL_CACHE"])
    model = MiniLM(MANIFEST, snapshot.parent)
    assert model.directory == snapshot
    summary = index.rebuild_index(
        tmp_path, CORPUS, model, required_sources=NORTHSTAR_SOURCE_IDS
    )
    assert model._load()[0].auto_model.use_kernels is False
    assert (summary["document_count"], summary["chunk_count"]) == (10, 22)
    with index.open_index(
        tmp_path, CORPUS, model, required_sources=NORTHSTAR_SOURCE_IDS
    ) as opened:
        assert opened.inspect() == summary
        query = (
            "The API throttled my client. "
            "How should it space out the next attempts?"
        )
        hits = opened.search(query)
        pipeline = RAGPipeline(opened)
        settings = AnswerSettings.load(SETTINGS)
        answered = pipeline.ask(query, settings)
        assert answered.status == AnswerStatus.ANSWERED
        assert answered.citations == ("technical-api-limits",)
        assert "exponential backoff" in answered.answer
        unsupported = pipeline.ask(
            "Does the same API rate limit apply per organization?", settings
        )
        assert unsupported.status == AnswerStatus.ABSTAINED
        assert unsupported.reason == "inapplicable"
        multi_source = pipeline.ask(
            "Where can I request a password reset link, "
            "and how should a client receiving HTTP 429 retry?",
            settings,
        )
        assert multi_source.status == AnswerStatus.ANSWERED
        assert set(multi_source.citations) == {
            "account-password",
            "technical-api-limits",
        }
    assert len(hits) == 3
    assert [hit.score for hit in hits] == sorted(
        (hit.score for hit in hits), reverse=True
    )
    assert any(
        hit.chunk.document_id == "technical-api-limits"
        and hit.chunk.title == "API Rate Limits"
        and hit.chunk.position == hit.chunk.paragraph == 2
        and "exponential backoff" in hit.chunk.text
        for hit in hits
    )


@pytest.mark.integration
def test_ask_rechecks_an_already_open_index_after_corpus_change(small_index):
    root, corpus, embedder = small_index
    settings = AnswerSettings.load(SETTINGS)
    index.rebuild_index(root, corpus, embedder)
    with index.open_index(root, corpus, embedder) as opened:
        pipeline = RAGPipeline(opened)
        assert (
            pipeline.ask("What is the policy condition?", settings).status
            == AnswerStatus.ANSWERED
        )
        (corpus / "source.md").write_text(
            "# A title\n\nA changed policy condition.\n", encoding="utf-8"
        )
        result = pipeline.ask("What is the policy condition?", settings)
        assert result.status == AnswerStatus.OPERATIONAL_ERROR
        assert result.reason == "index_or_encoder_unavailable"
        assert "retrieval" not in result.trace.timings_ms


@pytest.mark.integration
@pytest.mark.parametrize("corrupt_file", [None, "manifest", "database"])
def test_ask_cli_prints_a_structured_result(
    small_index, monkeypatch, capsys, corrupt_file
):
    root, corpus, embedder = small_index
    index.rebuild_index(root, corpus, embedder)
    active = root / (root / "active").read_text().strip()
    if corrupt_file == "manifest":
        (active / "manifest.json").write_text("[]", encoding="utf-8")
    elif corrupt_file == "database":
        database = active / "qdrant/collection/northstar/storage.sqlite"
        database.write_bytes(b"not a SQLite database")
    monkeypatch.setattr("northstar_rag.__main__.create_embedder", lambda *_: embedder)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "northstar_rag",
            "ask",
            "What is the policy condition?",
            "--index",
            str(root),
            "--custom-corpus",
            str(corpus),
            "--settings",
            str(SETTINGS),
        ],
    )
    if corrupt_file:
        with pytest.raises(SystemExit) as stopped:
            main()
        assert stopped.value.code == 1
    else:
        main()
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert "cli_total" in result["trace"]["timings_ms"]
    if corrupt_file:
        assert result["status"] == "operational_error"
        assert result["reason"] == "index_unavailable"
        assert result["answer"] is None
        assert not captured.err
    else:
        assert result["status"] == "answered"
        assert result["answer"] == "A policy condition. [source]"
