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

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "data/knowledge_base"
MANIFEST = ROOT / "config/minilm.json"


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
    monkeypatch.setattr("northstar_rag.__main__.MiniLM", lambda *_: embedder)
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
    assert (summary["document_count"], summary["chunk_count"]) == (10, 22)
    with index.open_index(
        tmp_path, CORPUS, model, required_sources=NORTHSTAR_SOURCE_IDS
    ) as opened:
        assert opened.inspect() == summary
        hits = opened.search(
            "The API throttled my client. "
            "How should it space out the next attempts?"
        )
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
