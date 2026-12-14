"""Construct the local embedder and assemble the selected answer generator."""

from collections.abc import Callable
from pathlib import Path
from threading import Event

from .embedding import MiniLM
from .openai_generation import OpenAIGenerator, openshell_transport
from .pipeline import Answer, RAGPipeline
from .retrieval import Retriever
from .settings import AnswerSettings, OpenAISettings


def create_embedder(manifest: Path, cache: Path) -> MiniLM:
    """Construct an embedder that validates and loads MiniLM on first use."""
    return MiniLM(manifest, cache)


def create_pipeline(
    retriever: Retriever, *, openai: OpenAIGenerator | None = None
) -> RAGPipeline:
    """Use local extraction unless the caller supplies an OpenAI generator."""
    if openai is None:
        return RAGPipeline(retriever)
    return RAGPipeline(retriever, openai, openai=openai.settings)


def prepare_openai_ask(
    retriever: Retriever, settings: OpenAISettings, stop: Event, deadline: float
) -> tuple[Callable[[str, AnswerSettings], Answer], OpenAIGenerator]:
    """Create a live ask callable and its per-run provider accounting.

    Args:
        retriever: Open index shared with the local pipeline.
        settings: Approved model, request limits and reservation budget.
        stop: Cooperative cancellation event shared with the caller.
        deadline: Absolute monotonic-clock deadline for this run.

    Returns:
        A tuple of the pipeline ask callable and its generator, which tracks
        provider attempts and conservative reservations. Setup sends no request.

    Raises:
        ValueError: OpenShell opt-in, placeholder or proxy settings are invalid.
    """
    generator = OpenAIGenerator(settings, openshell_transport(), stop, deadline)
    return create_pipeline(retriever, openai=generator).ask, generator
