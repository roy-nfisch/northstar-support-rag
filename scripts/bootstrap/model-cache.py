#!/usr/bin/env python3
"""Prepare the pinned public MiniLM files separately from the RAG application.

``download`` stages public files and publishes them only after verification.
``verify`` checks an existing snapshot without network access or ML packages.
``check`` uses the locked CPU environment to load it and encode two short inputs.

Downloads use the standard library, not Hugging Face credentials or login caches.
Use a private cache directory with one writer during preparation and transfer.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
MODEL_FILES = {
    "1_Pooling/config.json", "README.md", "config.json", "config_sentence_transformers.json",
    "model.safetensors", "modules.json", "sentence_bert_config.json", "special_tokens_map.json",
    "tokenizer.json", "tokenizer_config.json", "vocab.txt",
}
DOWNLOAD_HOSTS = {"huggingface.co", "us.aws.cdn.hf.co"}


def load_manifest(path):
    """Read the JSON manifest and return validated model/file metadata.

    Require a full commit ID, the supported MiniLM file list, bounded file sizes
    and SHA-256 hashes. Invalid metadata raises ValueError before any download.
    File-read and JSON errors propagate to the command-line error handler.
    """
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or set(data) != {"model_id", "revision", "dimension", "files"}:
        raise ValueError("Invalid model manifest fields")
    if data["model_id"] != "sentence-transformers/all-MiniLM-L6-v2" or data["dimension"] != 384:
        raise ValueError("Expected the MiniLM model and 384 dimensions")
    if not isinstance(data["revision"], str) or not re.fullmatch(r"[0-9a-f]{40}", data["revision"]):
        raise ValueError("Model revision must be a full commit ID")
    if not isinstance(data["files"], dict) or set(data["files"]) != MODEL_FILES:
        raise ValueError("Manifest must list exactly the supported MiniLM files")
    for spec in data["files"].values():
        if not isinstance(spec, dict) or set(spec) != {"size", "sha256"}:
            raise ValueError("Each file needs size and SHA-256")
        if type(spec["size"]) is not int or not 0 < spec["size"] <= 100_000_000:
            raise ValueError("Invalid model file size")
        if not isinstance(spec["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", spec["sha256"]):
            raise ValueError("Invalid model file SHA-256")
    return data


def verify(directory, manifest):
    """Return directory only when its layout and bytes match the manifest.

    Inspect exact entries and reject symbolic links and special files, then check
    sizes and hashes.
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
            raise ValueError(f"Model cache file is missing, linked or not regular: {name}")
        if path.stat().st_size != spec["size"]:
            raise ValueError(f"Model cache size mismatch: {name}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != spec["sha256"]:
            raise ValueError(f"Model cache checksum mismatch: {name}")
    return directory


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Stop urllib's automatic redirects and their unbounded body reads.

    open_public handles the resulting HTTPError responses with a hop limit.
    """

    def redirect_request(self, request, response, code, message, headers, new_url):
        """Return None so urllib leaves this redirect for open_public to handle."""
        return None


def validate_download_url(url):
    """Reject URLs outside the reviewed HTTPS hosts and port 443.

    Embedded credentials are also refused. Both initial and redirected URLs
    pass this check before a request is sent. Invalid URLs raise ValueError.
    """
    target = urllib.parse.urlsplit(url)
    if target.scheme != "https" or target.hostname not in DOWNLOAD_HOSTS or target.username or target.password or target.port not in (None, 443):
        raise ValueError("Unreviewed model download URL refused")


def open_public(url, deadline):
    """Return an open public response after at most five redirects.

    deadline is a monotonic-clock timestamp shared with the body download.
    Redirect responses are closed without reading their bodies. TLS uses the
    normal certificate checks. The caller owns the returned response and closes it.
    """
    opener = urllib.request.build_opener(NoRedirect())
    for attempt in range(6):
        validate_download_url(url)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError("Model download exceeded its time limit")
        try:
            return opener.open(url, timeout=min(30, remaining))
        except urllib.error.HTTPError as error:
            location = error.headers.get("Location")
            error.close()
            if error.code not in (301, 302, 303, 307, 308):
                raise
            if not location or attempt == 5:
                raise ValueError("Missing model redirect location or too many redirects") from None
            url = urllib.parse.urljoin(url, location)


def download_file(url, destination, expected_size):
    """Stream a public URL into a new destination file without using credentials.

    Refuse more than expected_size bytes. Use 30-second socket timeouts and
    check a five-minute deadline between reads, including EOF. This is not a
    hard wall-clock cancellation guarantee. Failures may leave a partial file.
    prepare owns staging cleanup and the final size/checksum verification.
    """
    # urllib does not load HF_TOKEN, netrc or the Hugging Face login cache.
    deadline = time.monotonic() + 300
    written = 0
    with open_public(url, deadline) as response, destination.open("xb") as output:
        while True:
            if time.monotonic() > deadline:
                raise ValueError("Model download exceeded its time limit")
            # One underlying read, not a fill-the-buffer wait on a trickling peer.
            # Deadline checks occur between socket operations (timeout: 30s).
            chunk = response.read1(min(1_048_576, expected_size - written + 1))
            if time.monotonic() > deadline:
                raise ValueError("Model download exceeded its time limit")
            if not chunk:
                break
            written += len(chunk)
            if written > expected_size:
                raise ValueError("Model download exceeded its size limit")
            output.write(chunk)


def prepare(cache_dir, manifest):
    """Return cache_dir/revision, downloading it only when it does not exist.

    Download into an adjacent temporary directory, verify every file, then rename
    it into place. Failed staging is cleaned up. An existing snapshot must pass
    verification and is never silently repaired. Use one preparation writer.
    """
    destination = cache_dir / manifest["revision"]
    if destination.exists() or destination.is_symlink():
        return verify(destination, manifest)
    cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".minilm-part-", dir=cache_dir) as temporary:
        staging = Path(temporary)
        for name, spec in manifest["files"].items():
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            url = f'https://huggingface.co/{manifest["model_id"]}/resolve/{manifest["revision"]}/{name}'
            download_file(url, target, spec["size"])
        verify(staging, manifest)
        if destination.exists() or destination.is_symlink():
            return verify(destination, manifest)
        staging.rename(destination)
    return destination


def check_cpu(directory, manifest):
    """Verify the snapshot and smoke-test local CPU encoding with locked packages.

    Set process-wide offline/no-token flags before importing the ML libraries.
    Load only local Safetensors with remote code disabled. Return normally for
    two finite vectors of the expected size, otherwise raise an error. This
    checks environment readiness, not retrieval or answer quality.
    """
    verify(directory, manifest)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      HF_HUB_DISABLE_IMPLICIT_TOKEN="1", HF_HUB_DISABLE_TELEMETRY="1")
    import numpy as np
    import torch
    from sentence_transformers import SentenceTransformer

    if torch.version.cuda is not None or getattr(torch.version, "hip", None) is not None:
        raise ValueError("Expected a CPU-only PyTorch build")
    model = SentenceTransformer(str(directory), device="cpu", local_files_only=True,
                               trust_remote_code=False, token=False,
                               model_kwargs={"use_safetensors": True})
    vectors = model.encode(["A support question.", "A second support question."],
                           normalize_embeddings=True, show_progress_bar=False)
    if str(model.device) != "cpu" or vectors.shape != (2, manifest["dimension"]) or not np.isfinite(vectors).all():
        raise ValueError("CPU embedding smoke check failed")


def main(argv=None):
    """Run the selected cache operation and print a short result or safe error.

    Accept an optional argument list for tests. Error output omits response
    bodies and signed redirect URLs. No sandbox policy or credentials are changed.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("download", "verify", "check"))
    parser.add_argument("--manifest", type=Path, default=ROOT / "config/minilm.json")
    parser.add_argument("--cache-dir", type=Path, default=ROOT / "storage/models/minilm")
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        directory = args.cache_dir / manifest["revision"]
        if args.mode == "download":
            directory = prepare(args.cache_dir, manifest)
        else:
            verify(directory, manifest)
            if args.mode == "check":
                check_cpu(directory, manifest)
        print(f"MiniLM {args.mode} passed: {directory}")
    except (OSError, ValueError) as error:
        # Never echo HTTP response bodies or signed redirect URLs.
        message = str(error) if isinstance(error, ValueError) else type(error).__name__
        parser.exit(1, f"Model cache stopped: {message}\n")


if __name__ == "__main__":
    main()
