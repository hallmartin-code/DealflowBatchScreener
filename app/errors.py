"""User-facing exceptions. Messages are written for an investor, not a developer."""

from __future__ import annotations


class ScreenerError(Exception):
    """Base class for expected, explainable failures."""


class IngestError(ScreenerError):
    """A file could not be read."""


class UnsupportedFormatError(IngestError):
    """The file type is not supported."""


class ValidationFailure(ScreenerError):
    """An upload or input failed a safety or quality check."""


class LLMUnavailableError(ScreenerError):
    """The optional language model is disabled, unconfigured, or failed."""
