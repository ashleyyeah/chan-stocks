"""FastAPI backend for the Chan-Stocks analysis pipeline."""

from chan_stocks.api.server import app, create_app

__all__ = ["app", "create_app"]