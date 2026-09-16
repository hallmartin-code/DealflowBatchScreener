"""Logging with a confidentiality filter.

Deck text and CRM notes can be confidential. Log records may carry them only when
``DBS_DEBUG_LOG_TEXT=true``; otherwise any record flagged ``confidential`` is dropped and long
free-text arguments are truncated.
"""

from __future__ import annotations

import logging
import os

_CONFIGURED = False
MAX_ARG_CHARS = 160


class ConfidentialFilter(logging.Filter):
    def __init__(self, allow_text: bool) -> None:
        super().__init__()
        self.allow_text = allow_text

    def filter(self, record: logging.LogRecord) -> bool:
        if self.allow_text:
            return True
        if getattr(record, "confidential", False):
            return False
        if isinstance(record.args, tuple):
            record.args = tuple(
                (a[:MAX_ARG_CHARS] + "…") if isinstance(a, str) and len(a) > MAX_ARG_CHARS else a
                for a in record.args
            )
        return True


def configure_logging(level: str | None = None, allow_text: bool | None = None) -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    level = level or os.environ.get("DBS_LOG_LEVEL", "INFO")
    if allow_text is None:
        allow_text = os.environ.get("DBS_DEBUG_LOG_TEXT", "").lower() in {"1", "true", "yes"}
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(ConfidentialFilter(allow_text))
    root = logging.getLogger("app")
    root.setLevel(level.upper())
    root.addHandler(handler)
    root.propagate = False
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(name if name.startswith("app") else f"app.{name}")
