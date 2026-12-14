"""Operate the local index, ask a support question, or serve Northstar."""

import argparse
import json
import logging
from dataclasses import asdict
from functools import partial
from pathlib import Path
from threading import Event
from time import perf_counter

import uvicorn
from pydantic import ValidationError

from .api import create_app
from .api.models import ServerSettings
from .evaluation import Evaluator
from .evaluation.models import EvaluationRequest
from .index import open_index, rebuild_index
from .ingestion import NORTHSTAR_SOURCE_IDS
from .pipeline import (
    Answer,
    AnswerStatus,
    AnswerTrace,
    question_text,
)
from .pipeline_factory import create_embedder, create_pipeline, prepare_openai_ask
from .settings import AnswerSettings, OpenAISettings

_LOG = logging.getLogger(__name__)


def _ask(
    args: argparse.Namespace, corpus: Path, sources: frozenset[str]
) -> None:
    """Print a local answer as JSON and exit nonzero for invalid input or errors."""
    started = perf_counter()
    if question_text(args.question) is None:
        result = Answer(
            AnswerStatus.INVALID_INPUT,
            AnswerTrace(),
            "empty_or_oversized_input",
        )
    else:
        stage = "settings_unavailable"
        try:
            settings = AnswerSettings.load(args.settings)
            stage = "index_unavailable"
            model = create_embedder(args.manifest, args.model_cache)
            with open_index(
                args.index, corpus, model, required_sources=sources
            ) as index:
                stage = "answering_failed"
                result = create_pipeline(index).ask(args.question, settings)
        except Exception as error:
            _LOG.debug("Local ask failed (%s)", type(error).__name__)
            result = Answer(
                AnswerStatus.OPERATIONAL_ERROR, AnswerTrace(), stage
            )
    result.trace.timings_ms["cli_total"] = (perf_counter() - started) * 1000
    print(json.dumps(asdict(result), indent=2, ensure_ascii=False))
    if result.status == AnswerStatus.INVALID_INPUT:
        raise SystemExit(2)
    if result.status in (
        AnswerStatus.INVALID_CITATION,
        AnswerStatus.OPERATIONAL_ERROR,
    ):
        raise SystemExit(1)


def _build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser without loading an index or starting any service."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation",
        choices=("rebuild", "inspect", "ask", "serve", "freeze", "evaluate"),
    )
    parser.add_argument("question", nargs="?", help="Support question for ask")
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
    parser.add_argument(
        "--settings", type=Path, help="Local extractive settings JSON"
    )
    parser.add_argument(
        "--live-config",
        type=Path,
        help="OpenAI comparison settings for freeze or evaluate",
    )
    parser.add_argument(
        "--openai-browser-config",
        type=Path,
        help="Operator-approved OpenAI settings for browser access with serve",
    )
    parser.add_argument(
        "--question-id", help="Run one approved live calibration case"
    )
    parser.add_argument(
        "--host", default="127.0.0.1", help="Listen on this address for serve"
    )
    parser.add_argument(
        "--port", type=int, default=8000, help="Listen on this port for serve"
    )
    parser.add_argument(
        "--case-dir", type=Path, default=Path("data/evaluation")
    )
    parser.add_argument("--frozen-dir", type=Path, default=Path("config/frozen"))
    parser.add_argument(
        "--run-dir", type=Path, default=Path("storage/reports/evaluations")
    )
    parser.add_argument(
        "--set", choices=("calibration", "final"), default="calibration"
    )
    parser.add_argument("--configuration-id", default="draft")
    return parser


def _run_index_command(
    args: argparse.Namespace,
    corpus: Path,
    required_sources: frozenset[str],
    parser: argparse.ArgumentParser,
) -> None:
    """Execute maintenance or evaluation and print the resulting JSON."""
    try:
        live = OpenAISettings.load(args.live_config) if args.live_config else None
        model = create_embedder(args.manifest, args.model_cache)
        if args.operation == "rebuild":
            summary = rebuild_index(
                args.index, corpus, model, required_sources=required_sources
            )
        else:
            with open_index(
                args.index, corpus, model, required_sources=required_sources
            ) as index:
                if args.operation in ("freeze", "evaluate"):
                    frozen_dir = args.frozen_dir
                    run_dir = args.run_dir
                    prepare_live_ask = None
                    if live is not None:
                        frozen_dir = frozen_dir / "openai"
                        run_dir = run_dir / "openai"

                        prepare_live_ask = partial(prepare_openai_ask, index, live)

                    evaluator = Evaluator(
                        create_pipeline(index).ask,
                        index.evaluation_identity,
                        settings_path=args.settings,
                        frozen_dir=frozen_dir,
                        run_dir=run_dir,
                        case_dir=args.case_dir,
                        timeout_seconds=120,
                        openai=live,
                        prepare_live_ask=prepare_live_ask,
                    )
                    if args.operation == "freeze":
                        print(json.dumps({"configuration_id": evaluator.freeze()}))
                    else:
                        selection = EvaluationRequest(
                            case_set=args.set, configuration_id=args.configuration_id
                        )
                        run = evaluator.run(
                            selection, Event(), question_id=args.question_id
                        )
                        print(run.model_dump_json(indent=2))
                        if run.status != "completed":
                            raise SystemExit(1)
                    return
                summary = index.inspect()
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        parser.exit(1, f"Index operation stopped: {error}\n")


def _serve(
    args: argparse.Namespace,
    corpus: Path,
    required_sources: frozenset[str],
    parser: argparse.ArgumentParser,
) -> None:
    """Validate server settings and run one API worker owning the local index."""
    try:
        settings = ServerSettings(
            host=args.host,
            port=args.port,
            corpus=corpus,
            required_sources=required_sources,
            manifest=args.manifest,
            model_cache=args.model_cache,
            index=args.index,
            answer_settings=args.settings,
            case_dir=args.case_dir,
            frozen_dir=args.frozen_dir,
            run_dir=args.run_dir,
            openai_browser_config=args.openai_browser_config,
        )
    except ValidationError:
        parser.error(
            "serve requires a port from 1 to 65535 and a host of "
            "127.0.0.1, ::1, localhost, or 0.0.0.0"
        )
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        workers=1,
        access_log=False,
        proxy_headers=False,
    )


def main() -> None:
    """Parse CLI arguments, validate operation-specific options and dispatch the command."""
    parser = _build_parser()
    args = parser.parse_intermixed_args()
    if args.operation != "ask" and args.question is not None:
        parser.error("a question is only used with ask")
    if args.live_config is not None:
        if args.operation not in ("freeze", "evaluate"):
            parser.error("--live-config requires freeze or evaluate")
        if args.settings is not None:
            parser.error("--live-config uses the fixed baseline retrieval settings")
    if args.openai_browser_config is not None and args.operation != "serve":
        parser.error("--openai-browser-config requires serve")
    if args.question_id is not None and (
        args.live_config is None
        or args.operation != "evaluate"
        or args.set != "calibration"
    ):
        parser.error("--question-id requires a live calibration evaluation")
    args.settings = args.settings or Path("config/calibration.json")
    corpus = args.custom_corpus or args.corpus
    required_sources = (
        frozenset() if args.custom_corpus else NORTHSTAR_SOURCE_IDS
    )
    if args.operation == "ask":
        _ask(args, corpus, required_sources)
    elif args.operation == "serve":
        _serve(args, corpus, required_sources, parser)
    else:
        _run_index_command(args, corpus, required_sources, parser)


if __name__ == "__main__":
    main()
