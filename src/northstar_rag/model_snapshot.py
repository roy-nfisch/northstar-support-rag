"""Validate the pinned manifest and snapshot using the standard library."""

import json
import re
from hashlib import file_digest
from pathlib import Path

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
DIMENSION = 384
MODEL_FILES = {
    "1_Pooling/config.json",
    "README.md",
    "config.json",
    "config_sentence_transformers.json",
    "model.safetensors",
    "modules.json",
    "sentence_bert_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.txt",
}


def parse_manifest(raw: bytes) -> dict:
    """Decode the JSON manifest and return validated model/file metadata.

    Require a full commit ID, the supported file list, bounded file sizes,
    and SHA-256 hashes. Reject invalid metadata before any download.
    """
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {
        "model_id",
        "revision",
        "dimension",
        "files",
    }:
        raise ValueError("Invalid model manifest fields")
    if data["model_id"] != MODEL_ID or data["dimension"] != DIMENSION:
        raise ValueError("Expected the MiniLM model and 384 dimensions")
    if not isinstance(data["revision"], str) or not re.fullmatch(
        r"[0-9a-f]{40}", data["revision"]
    ):
        raise ValueError("Model revision must be a full commit ID")
    if (
        not isinstance(data["files"], dict)
        or set(data["files"]) != MODEL_FILES
    ):
        raise ValueError(
            "Manifest must list exactly the supported MiniLM files"
        )
    for spec in data["files"].values():
        if not isinstance(spec, dict) or set(spec) != {"size", "sha256"}:
            raise ValueError("Each file needs size and SHA-256")
        if (
            type(spec["size"]) is not int
            or not 0 < spec["size"] <= 100_000_000
        ):
            raise ValueError("Invalid model file size")
        if not isinstance(spec["sha256"], str) or not re.fullmatch(
            r"[0-9a-f]{64}", spec["sha256"]
        ):
            raise ValueError("Invalid model file SHA-256")
    return data


def load_manifest(path: Path) -> dict:
    """Read and validate the model manifest at the selected path."""
    return parse_manifest(path.read_bytes())


def verify_snapshot(directory: Path, manifest: dict) -> Path:
    """Return directory only when its layout and bytes match the manifest.

    Check the exact layout, file types, sizes, and hashes.
    This function never downloads or repairs files. Drift raises ValueError and
    unreadable files raise OSError. The caller must prevent concurrent changes.
    """
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Model cache is missing or is a link")
    expected_root = {name.split("/", 1)[0] for name in manifest["files"]}
    if {path.name for path in directory.iterdir()} != expected_root:
        raise ValueError("Model cache has missing or unexpected files")
    pooling = directory / "1_Pooling"
    if pooling.is_symlink() or not pooling.is_dir():
        raise ValueError("Model pooling directory is missing or is a link")
    if {path.name for path in pooling.iterdir()} != {"config.json"}:
        raise ValueError("Model pooling directory has unexpected contents")
    for name, spec in manifest["files"].items():
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(
                f"Model cache file is missing, linked or not regular: {name}"
            )
        if path.stat().st_size != spec["size"]:
            raise ValueError(f"Model cache size mismatch: {name}")
        with path.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        if digest != spec["sha256"]:
            raise ValueError(f"Model cache checksum mismatch: {name}")
    return directory
