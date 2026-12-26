"""Compatibility import for ASGI servers that expect a ``main:app`` module."""

from financial_graphrag.api import app

__all__ = ["app"]
