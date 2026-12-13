"""FastAPI application factory for the local Northstar service."""

from .routes import create_app

__all__ = ["create_app"]
