"""Publish immutable evaluation records on the local filesystem."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def publish(path: Path, data: bytes) -> None:
    """Publish complete bytes atomically without replacing an existing file.

    Args:
        path: Destination whose parent directories are created when needed.
        data: Complete file contents to publish.

    Raises:
        FileExistsError: The destination already exists, including concurrent claims.
        OSError: Writing or linking the temporary file fails.

    A temporary file in the destination directory is cleaned up on exit.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            os.link(temp.name, path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(temp.name).unlink(missing_ok=True)
