"""Structured logging. This runs headless 24/7, so the log is the only window into
what the agent did and the primary evidence for the demo and for debugging a breach.

Logs to stdout (captured by systemd/journald) and to a rotating file.
"""
from __future__ import annotations

import logging
import logging.handlers
import os

_CONFIGURED = False


def setup_logging(level: str = "INFO", logfile: str | None = "drawdown_governor.log") -> logging.Logger:
    global _CONFIGURED
    logger = logging.getLogger("dg")
    if _CONFIGURED:
        return logger

    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )

    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    if logfile:
        os.makedirs(os.path.dirname(logfile) or ".", exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            logfile, maxBytes=5_000_000, backupCount=5, encoding="utf-8"
        )
        fh.setFormatter(fmt)
        logger.addHandler(fh)

    logger.propagate = False
    _CONFIGURED = True
    return logger


def log() -> logging.Logger:
    return logging.getLogger("dg")
