#!/usr/bin/env python3
"""Stage a verified public model snapshot for a non-root container user."""

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Use the checkout's standard-library validator before package installation.
sys.path.insert(0, str(ROOT / "src"))
from northstar_rag.model_snapshot import (  # noqa: E402
    load_manifest,
    verify_snapshot,
)


def stage_snapshot(source: Path, output: Path, manifest: dict) -> Path:
    """Copy a verified model into a separate container-readable directory.

    Args:
        source: Existing pinned snapshot directory to verify and copy.
        output: Dedicated parent directory for the container snapshot.
        manifest: Validated model manifest defining the revision and allowlisted files.

    Returns:
        The verified snapshot path under output, with public files readable by
        the container user. Existing snapshots are verified before reuse.

    Raises:
        ValueError: Paths overlap or snapshot layout, bytes or links are invalid.
        OSError: Copying, reading or permission changes fail.
    """
    source = verify_snapshot(source, manifest)
    destination = output / manifest["revision"]
    resolved_source = source.resolve()
    resolved_destination = destination.resolve()
    if resolved_source.is_relative_to(
        resolved_destination
    ) or resolved_destination.is_relative_to(resolved_source):
        raise ValueError("Container staging must be separate from the source")
    if output.is_symlink():
        raise ValueError("Container staging directory must not be a link")
    output.mkdir(parents=True, exist_ok=True)
    if {path.name for path in output.iterdir()} - {manifest["revision"]}:
        raise ValueError(
            "Use a dedicated directory for the container snapshot"
        )
    if destination.exists():
        verify_snapshot(destination, manifest)
    else:
        with tempfile.TemporaryDirectory(dir=output) as scratch:
            staged = Path(scratch) / "snapshot"
            shutil.copytree(source, staged)
            verify_snapshot(staged, manifest)
            staged.rename(destination)
    if any(
        (destination / name).stat().st_nlink > 1 for name in manifest["files"]
    ):
        raise ValueError("Container snapshot files must not have hard links")
    # Only public, allowlisted model artifacts are made container-readable.
    destination.chmod(0o755)
    (destination / "1_Pooling").chmod(0o755)
    for name in manifest["files"]:
        (destination / name).chmod(0o644)
    output.chmod(0o755)
    return destination


def main() -> None:
    """Parse staging paths and print the prepared container snapshot or exit on error."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=ROOT / "config/minilm.json"
    )
    parser.add_argument(
        "--cache-dir", type=Path, default=ROOT / "storage/models/minilm"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "storage/container-models/minilm",
    )
    args = parser.parse_args()
    try:
        manifest = load_manifest(args.manifest)
        source = args.cache_dir / manifest["revision"]
        destination = stage_snapshot(source, args.output_dir, manifest)
    except (OSError, ValueError) as error:
        message = (
            str(error)
            if isinstance(error, ValueError)
            else type(error).__name__
        )
        parser.exit(1, f"Container snapshot staging stopped: {message}\n")
    print(destination)


if __name__ == "__main__":
    main()
