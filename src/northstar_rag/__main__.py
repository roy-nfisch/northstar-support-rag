"""Rebuild or inspect the local Northstar corpus index."""

import argparse
import json
from pathlib import Path

from .embedding import MiniLM
from .index import open_index, rebuild_index
from .ingestion import NORTHSTAR_SOURCE_IDS


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("rebuild", "inspect"))
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument(
        "--corpus",
        type=Path,
        default=Path("data/knowledge_base"),
        help="Path to the ten-source Northstar corpus",
    )
    inputs.add_argument(
        "--custom-corpus",
        type=Path,
        help="Path to a custom Markdown corpus",
    )
    parser.add_argument(
        "--manifest", type=Path, default=Path("config/minilm.json")
    )
    parser.add_argument(
        "--model-cache", type=Path, default=Path("storage/models/minilm")
    )
    parser.add_argument("--index", type=Path, default=Path("storage/index"))
    args = parser.parse_args()
    corpus = args.custom_corpus or args.corpus
    required_sources = (
        frozenset() if args.custom_corpus else NORTHSTAR_SOURCE_IDS
    )
    try:
        model = MiniLM(args.manifest, args.model_cache)
        if args.operation == "rebuild":
            summary = rebuild_index(
                args.index, corpus, model, required_sources=required_sources
            )
        else:
            with open_index(
                args.index, corpus, model, required_sources=required_sources
            ) as index:
                summary = index.inspect()
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        parser.exit(1, f"Index operation stopped: {error}\n")


if __name__ == "__main__":
    main()
