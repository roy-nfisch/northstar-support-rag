"""Offline CPU embeddings from the pinned MiniLM snapshot."""

from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

import numpy as np
import torch
from sentence_transformers import SentenceTransformer

from .ingestion import TOKEN_LIMIT
from .model_snapshot import DIMENSION, parse_manifest, verify_snapshot


def encoder_runtime() -> dict[str, str]:
    """Identify the installed libraries that can change encoded vectors."""
    packages = (
        "numpy",
        "safetensors",
        "sentence-transformers",
        "tokenizers",
        "torch",
        "transformers",
    )
    return {package: version(package) for package in packages}


class MiniLM:
    def __init__(self, manifest_path: Path, cache_dir: Path):
        """Read the model manifest and defer snapshot loading until first use."""
        manifest_bytes = manifest_path.read_bytes()
        manifest = parse_manifest(manifest_bytes)
        self.fingerprint = sha256(manifest_bytes).hexdigest()
        self.revision = manifest["revision"]
        self.directory = cache_dir / self.revision
        self._manifest_path = manifest_path
        self._manifest = manifest
        self._model = None

    def validate_manifest(self) -> None:
        """Raise ValueError if the manifest bytes changed since construction."""
        if (
            sha256(self._manifest_path.read_bytes()).hexdigest()
            != self.fingerprint
        ):
            raise ValueError(
                "The MiniLM manifest changed. Rebuild and reopen the index."
            )

    def _load(self) -> SentenceTransformer:
        """Validate the local snapshot and cache its CPU-only encoder on first use."""
        if self._model is not None:
            return self._model
        verify_snapshot(self.directory, self._manifest)

        if torch.version.cuda is not None or torch.version.hip is not None:
            raise ValueError("Expected a CPU-only PyTorch build")
        model = SentenceTransformer(
            str(self.directory),
            device="cpu",
            local_files_only=True,
            trust_remote_code=False,
            token=False,
            model_kwargs={"use_safetensors": True, "use_kernels": False},
        )
        if model.max_seq_length != TOKEN_LIMIT:
            raise ValueError(
                "Pinned MiniLM does not match the expected input limit"
            )
        self._model = model
        return model

    def token_count(self, text: str) -> int:
        """Count WordPieces including special tokens without truncating the text."""
        tokenizer = self._load().tokenizer
        return len(
            tokenizer(
                text, add_special_tokens=True, truncation=False, verbose=False
            )["input_ids"]
        )

    def encode(self, inputs: list[str]) -> list[list[float]]:
        """Encode inputs as finite, normalized 384-dimensional CPU vectors.

        Args:
            inputs: Texts that fit the pinned token limit, including special tokens.

        Returns:
            One vector per input, in the same order.

        Raises:
            ValueError: An input is too long, the snapshot or encoder runtime is
                invalid, or the model returns invalid vectors.
            OSError: Local snapshot files cannot be read.
        """
        if any(self.token_count(text) > TOKEN_LIMIT for text in inputs):
            raise ValueError(
                "Encoder input exceeds the pinned MiniLM token limit"
            )
        vectors = self._load().encode(
            inputs, normalize_embeddings=True, show_progress_bar=False
        )
        if (
            vectors.shape != (len(inputs), DIMENSION)
            or not np.isfinite(vectors).all()
        ):
            raise ValueError("MiniLM returned invalid embeddings")
        return vectors.tolist()
