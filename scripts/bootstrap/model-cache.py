#!/usr/bin/env python3
"""Prepare the pinned public MiniLM files separately from the RAG application.

``download`` stages public files and publishes them only after verification.
``verify`` checks an existing snapshot without network access or ML packages.
``check`` uses the locked CPU environment to load it and encode two short inputs.

Downloads use the standard library, not Hugging Face credentials or login caches.
Use a private cache directory with one writer during preparation and transfer.
"""

import argparse
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Bootstrap runs from a checkout before the Python package is installed.
sys.path.insert(0, str(ROOT / "src"))
from northstar_rag.model_snapshot import (  # noqa: E402
    MODEL_FILES as MODEL_FILES,
    load_manifest,
    verify_snapshot as verify,
)

DOWNLOAD_HOSTS = {"huggingface.co", "us.aws.cdn.hf.co"}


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
                               model_kwargs={"use_safetensors": True, "use_kernels": False})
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
