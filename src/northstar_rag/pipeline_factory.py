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
    """Return the live ask callable and its generator for attempts and reservations."""
    generator = OpenAIGenerator(settings, openshell_transport(), stop, deadline)
    return create_pipeline(retriever, openai=generator).ask, generator
