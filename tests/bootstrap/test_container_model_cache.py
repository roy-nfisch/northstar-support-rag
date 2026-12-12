"""Container model staging preserves the private source cache."""

import os
import runpy
import shutil
import stat
from hashlib import sha256
from pathlib import Path

import pytest

from northstar_rag.model_snapshot import MODEL_FILES, verify_snapshot

ROOT = Path(__file__).resolve().parents[2]
stage_snapshot = runpy.run_path(
    str(ROOT / "scripts/bootstrap/container-model-cache.py")
)["stage_snapshot"]


@pytest.fixture
def private_snapshot(tmp_path):
    source = tmp_path / "private-cache" / ("a" * 40)
    files = {}
    for name in MODEL_FILES:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        content = name.encode()
        path.write_bytes(content)
        path.chmod(0o600)
        files[name] = {
            "size": len(content),
            "sha256": sha256(content).hexdigest(),
        }
    source.chmod(0o700)
    (source / "1_Pooling").chmod(0o700)
    manifest = {"revision": source.name, "files": files}
    return source, manifest


@pytest.mark.unit
def test_stages_public_readable_files_without_changing_source(
    tmp_path, private_snapshot
):
    source, manifest = private_snapshot
    output = tmp_path / "container-models"
    output.mkdir(mode=0o700)
    staged = stage_snapshot(source, output, manifest)
    assert stage_snapshot(source, output, manifest) == staged
    verify_snapshot(staged, manifest)
    assert stat.S_IMODE(output.stat().st_mode) == 0o755
    assert stat.S_IMODE(staged.stat().st_mode) == 0o755
    assert stat.S_IMODE((staged / "1_Pooling").stat().st_mode) == 0o755
    for name in manifest["files"]:
        assert stat.S_IMODE((staged / name).stat().st_mode) == 0o644
        assert stat.S_IMODE((source / name).stat().st_mode) == 0o600
    assert stat.S_IMODE(source.stat().st_mode) == 0o700
    assert stat.S_IMODE((source / "1_Pooling").stat().st_mode) == 0o700


@pytest.mark.unit
def test_refuses_to_change_source_permissions(private_snapshot):
    source, manifest = private_snapshot
    with pytest.raises(ValueError, match="separate from the source"):
        stage_snapshot(source, source.parent, manifest)
    assert stat.S_IMODE(source.stat().st_mode) == 0o700


@pytest.mark.unit
def test_refuses_a_directory_with_other_contents(tmp_path, private_snapshot):
    source, manifest = private_snapshot
    output = tmp_path / "shared"
    output.mkdir(mode=0o700)
    (output / "private.txt").write_text("private")
    with pytest.raises(ValueError, match="dedicated directory"):
        stage_snapshot(source, output, manifest)
    assert stat.S_IMODE(output.stat().st_mode) == 0o700


@pytest.mark.unit
def test_refuses_to_repair_a_changed_staged_file(tmp_path, private_snapshot):
    source, manifest = private_snapshot
    output = tmp_path / "container-models"
    staged = stage_snapshot(source, output, manifest)
    file = staged / "config.json"
    file.write_text("damaged")
    with pytest.raises(ValueError, match="mismatch"):
        stage_snapshot(source, output, manifest)
    assert file.read_text() == "damaged"


@pytest.mark.unit
def test_refuses_a_staged_tree_hard_linked_to_the_source(
    tmp_path, private_snapshot
):
    source, manifest = private_snapshot
    output = tmp_path / "container-models"
    output.mkdir(mode=0o700)
    shutil.copytree(source, output / source.name, copy_function=os.link)
    with pytest.raises(ValueError, match="must not have hard links"):
        stage_snapshot(source, output, manifest)
    assert stat.S_IMODE(output.stat().st_mode) == 0o700
    for name in manifest["files"]:
        assert stat.S_IMODE((source / name).stat().st_mode) == 0o600
