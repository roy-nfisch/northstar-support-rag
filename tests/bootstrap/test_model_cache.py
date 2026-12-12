"""Cache contracts without model downloads. Real CPU loading is opt-in."""

import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from unittest.mock import patch
import urllib.error
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("model_cache", ROOT / "scripts/bootstrap/model-cache.py")
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)


@pytest.fixture
def snapshot(tmp_path):
    contents = {name: name.encode() for name in cache.MODEL_FILES}
    manifest = {"model_id": "sentence-transformers/all-MiniLM-L6-v2", "revision": "a" * 40,
                "dimension": 384, "files": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                                           for name, data in contents.items()}}
    return tmp_path, manifest, contents


def stage(snapshot):
    root, manifest, contents = snapshot
    directory = root / manifest["revision"]
    for name, data in contents.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return directory


@pytest.mark.unit
@pytest.mark.parametrize("change", ["revision", "path", "hash", "size"])
def test_manifest_rejects_unpinned_or_unsafe_files(snapshot, change):
    root, original, _ = snapshot
    manifest = copy.deepcopy(original)
    if change == "revision":
        manifest["revision"] = "main"
    elif change == "path":
        manifest["files"]["../escape"] = manifest["files"].pop("config.json")
    elif change == "hash":
        manifest["files"]["config.json"]["sha256"] = "not-a-hash"
    else:
        manifest["files"]["config.json"]["size"] = 0
    path = root / "manifest.json"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        cache.load_manifest(path)


@pytest.mark.unit
def test_checked_in_manifest_has_upstream_weight_hash():
    manifest = cache.load_manifest(ROOT / "config/minilm.json")
    assert manifest["files"]["model.safetensors"]["sha256"] == "53aa51172d142c89d9012cce15ae4d6cc0ca6895895114379cacb4fab128d9db"


@pytest.mark.unit
@pytest.mark.parametrize("damage", ["missing", "changed", "extra", "empty_directory", "symlink"])
def test_cache_rejects_missing_changed_or_unexpected_files(snapshot, damage):
    _, manifest, _ = snapshot
    directory = stage(snapshot)
    target = directory / "config.json"
    if damage == "missing":
        target.unlink()
    elif damage == "changed":
        target.write_bytes(b"x" * target.stat().st_size)
    elif damage == "extra":
        (directory / "pytorch_model.bin").write_bytes(b"unapproved")
    elif damage == "empty_directory":
        (directory / "unapproved").mkdir()
    else:
        target.unlink()
        target.symlink_to(directory / "modules.json")
    with pytest.raises(ValueError):
        cache.verify(directory, manifest)


@pytest.mark.unit
def test_cache_scan_errors_are_not_suppressed(snapshot, monkeypatch):
    _, manifest, _ = snapshot
    directory = stage(snapshot)
    original = Path.iterdir

    def scan(path):
        if path == directory / "1_Pooling":
            raise PermissionError("Cannot inspect model directory")
        return original(path)

    monkeypatch.setattr(Path, "iterdir", scan)
    with pytest.raises(PermissionError):
        cache.verify(directory, manifest)


@pytest.mark.unit
def test_valid_cache_is_reused_without_network(snapshot):
    root, manifest, _ = snapshot
    directory = stage(snapshot)
    with patch.object(cache, "download_file") as download:
        assert cache.prepare(root, manifest) == directory
    download.assert_not_called()


@pytest.mark.unit
def test_invalid_existing_cache_is_not_repaired(snapshot):
    root, manifest, _ = snapshot
    directory = stage(snapshot)
    (directory / "config.json").write_bytes(b"broken")
    with patch.object(cache, "download_file") as download, pytest.raises(ValueError):
        cache.prepare(root, manifest)
    download.assert_not_called()
    assert (directory / "config.json").read_bytes() == b"broken"


@pytest.mark.unit
@pytest.mark.parametrize("failure", ["interrupted", "wrong_checksum"])
def test_failed_download_never_publishes_and_cleans_staging(snapshot, failure):
    root, manifest, contents = snapshot

    def download(url, path, size):
        if failure == "interrupted":
            path.write_bytes(b"partial")
            raise OSError("network unavailable")
        path.write_bytes(b"x" * size)

    with patch.object(cache, "download_file", side_effect=download), pytest.raises((ValueError, OSError)):
        cache.prepare(root, manifest)
    assert list(root.iterdir()) == []


@pytest.mark.unit
def test_success_publishes_only_after_full_verification(snapshot):
    root, manifest, contents = snapshot

    def download(url, path, size):
        assert not (root / manifest["revision"]).exists()
        name = url.split(f'/resolve/{manifest["revision"]}/', 1)[1]
        assert url == f'https://huggingface.co/{manifest["model_id"]}/resolve/{manifest["revision"]}/{name}'
        path.write_bytes(contents[name])

    with patch.object(cache, "download_file", side_effect=download):
        directory = cache.prepare(root, manifest)
    assert cache.verify(directory, manifest) == directory
    assert list(root.iterdir()) == [directory]


@pytest.mark.unit
@pytest.mark.parametrize("url", ["http://huggingface.co/file", "https://unreviewed.example/file",
                                "https://user:password@huggingface.co/file"])
def test_unreviewed_redirects_are_refused(url):
    with pytest.raises(ValueError, match="download URL"):
        cache.validate_download_url(url)


@pytest.mark.unit
def test_redirect_body_is_closed_without_reading(tmp_path):
    class RedirectBody(io.BytesIO):
        def read(self, *args):
            raise AssertionError("Redirect body must not be read")

    body = RedirectBody(b"not consumed")
    error = urllib.error.HTTPError("https://huggingface.co/start", 302, "Found",
                                   {"Location": "https://us.aws.cdn.hf.co/model"}, body)
    with patch.object(cache.urllib.request, "build_opener") as factory:
        response = factory.return_value.open.return_value
        response.__enter__.return_value = io.BytesIO(b"ok")
        factory.return_value.open.side_effect = [error, response]
        cache.download_file("https://huggingface.co/start", tmp_path / "file", 2)
    assert body.closed
    assert (tmp_path / "file").read_bytes() == b"ok"


@pytest.mark.unit
def test_redirect_hop_limit_is_finite(tmp_path):
    def redirect(*args, **kwargs):
        raise urllib.error.HTTPError("https://huggingface.co/start", 302, "Found",
                                     {"Location": "/again"}, io.BytesIO())

    with patch.object(cache.urllib.request, "build_opener") as factory:
        factory.return_value.open.side_effect = redirect
        with pytest.raises(ValueError, match="too many redirects"):
            cache.download_file("https://huggingface.co/start", tmp_path / "file", 1)
    assert factory.return_value.open.call_count == 6


@pytest.mark.unit
def test_download_has_no_auth_and_refuses_oversized_content(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "canary-not-a-real-token")
    with patch.object(cache.urllib.request, "build_opener") as factory:
        opener = factory.return_value
        opener.open.return_value.__enter__.return_value = io.BytesIO(b"too-large")
        with pytest.raises(ValueError, match="size"):
            cache.download_file("https://huggingface.co/public", tmp_path / "file", 2)
    opener.open.assert_called_once_with("https://huggingface.co/public", timeout=30)


@pytest.mark.unit
@pytest.mark.parametrize("body", [b"", b"x"])
def test_body_deadline_is_checked_after_reads_including_eof(tmp_path, body):
    with patch.object(cache.urllib.request, "build_opener") as factory, patch.object(cache.time, "monotonic", side_effect=[0, 0, 0, 301]):
        factory.return_value.open.return_value.__enter__.return_value = io.BytesIO(body)
        with pytest.raises(ValueError, match="time"):
            cache.download_file("https://huggingface.co/public", tmp_path / "file", 1)


@pytest.mark.integration
@pytest.mark.skipif(not os.environ.get("RAG_MODEL_CACHE"), reason="Set RAG_MODEL_CACHE to a verified snapshot directory")
def test_real_model_encodes_locally_on_cpu():
    manifest = cache.load_manifest(ROOT / "config/minilm.json")
    transformers = importlib.import_module("sentence_transformers")
    with patch.object(
        transformers, "SentenceTransformer", wraps=transformers.SentenceTransformer
    ) as factory:
        cache.check_cpu(Path(os.environ["RAG_MODEL_CACHE"]), manifest)
    assert factory.call_args.kwargs["model_kwargs"]["use_kernels"] is False


@pytest.mark.docker
@pytest.mark.skipif(not os.environ.get("RAG_MODEL_CACHE") or not os.environ.get("RAG_TOOLS_IMAGE"),
                    reason="Set RAG_MODEL_CACHE and RAG_TOOLS_IMAGE for the isolated Linux CPU check")
def test_real_model_in_non_root_container_without_network(tmp_path):
    manifest = cache.load_manifest(ROOT / "config/minilm.json")
    directory = cache.verify(Path(os.environ["RAG_MODEL_CACHE"]), manifest)
    image = os.environ["RAG_TOOLS_IMAGE"]
    assert re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9./:@_-]*", image)
    # Whitelist the context. Never send the checkout, .env, Git or host cache.
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copyfile(ROOT / name, tmp_path / name)
    shutil.copyfile(ROOT / "scripts/bootstrap/model-cache.py", tmp_path / "model-cache.py")
    for name in ("__init__.py", "model_snapshot.py"):
        shutil.copyfile(ROOT / "src/northstar_rag" / name, tmp_path / name)
    shutil.copyfile(ROOT / "config/minilm.json", tmp_path / "minilm.json")
    shutil.copytree(directory, tmp_path / "models" / manifest["revision"])
    subprocess.run(["docker", "build", "--file", str(ROOT / "tests/bootstrap/cpu-model.Dockerfile"),
                    "--build-arg", f"TOOLS_IMAGE={image}", "--iidfile", str(tmp_path / "image-id"), str(tmp_path)],
                   check=True, capture_output=True, text=True, timeout=600)
    image_id = (tmp_path / "image-id").read_text().strip()
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", image_id)
    subprocess.run(["docker", "run", "--rm", "--pull=never", "--network=none", "--cap-drop=ALL",
                    "--security-opt=no-new-privileges", image_id],
                   check=True, capture_output=True, text=True, timeout=120)
