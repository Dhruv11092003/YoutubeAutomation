"""Structured logging with secret redaction.

Every log line is JSON (one object per line) so GitHub Actions logs can be searched,
and every configured secret value is replaced with *** before it is written.
"""
from __future__ import annotations

import json
import logging
import sys
import time

from .settings import secret_values

_configured = False


class _Redactor(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        for s in secret_values():
            if s and s in msg:
                msg = msg.replace(s, "***")
        record.msg, record.args = msg, ()
        return True


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"t": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)), "lvl": record.levelname,
               "mod": record.name.replace("pipeline.", ""), "msg": record.getMessage()}
        extra = getattr(record, "data", None)
        if extra:
            text = json.dumps(extra, default=str)
            for s in secret_values():
                text = text.replace(s, "***")
            out["data"] = json.loads(text)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def setup(level: str = "INFO", json_lines: bool = True) -> None:
    global _configured
    if _configured:
        return
    h = logging.StreamHandler(sys.stdout)
    h.addFilter(_Redactor())
    h.setFormatter(_JsonFormatter() if json_lines else logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [h]
    root.setLevel(level)
    for noisy in ("urllib3", "httpx", "httpcore", "google_genai", "googleapiclient", "asyncio", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True


def get(name: str) -> logging.Logger:
    return logging.getLogger(name)


def event(logger: logging.Logger, msg: str, **data) -> None:
    logger.info(msg, extra={"data": data} if data else None)
