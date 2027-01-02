"""The server's request log, without sign-in tokens.

WebSockets and plain links carry the token in their address (``?token=``), and
uvicorn logs addresses whole: anyone who may read the log could sign in with it. A
terminal's address also has the id its browser comes back with (``?browser=``).
"""

from __future__ import annotations

import logging
import re

_TOKEN = re.compile(r"([?&](?:token|browser)=)[^&\s\"]+")
# HTTP requests, and (oddly) WebSocket ones.
_LOGGERS = ("uvicorn.access", "uvicorn.error")


class HideTokens(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _TOKEN.sub(r"\1***", a) if isinstance(a, str) else a for a in record.args
            )
        return True


def hide_tokens() -> None:
    for name in _LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, HideTokens) for f in logger.filters):
            logger.addFilter(HideTokens())
