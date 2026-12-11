"""Persistent rotating file logging for access, errors, and security events."""
from dataclasses import dataclass
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


@dataclass(frozen=True)
class AppLoggers:
    access: logging.Logger
    error: logging.Logger
    security: logging.Logger


def _configure_rotating_logger(
    name: str,
    file_path: Path,
    level: int,
    max_bytes: int,
    backup_count: int,
    also_stream: bool = True,
) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.setLevel(level)
    logger.propagate = False

    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        existing.close()

    formatter = logging.Formatter(_FORMAT)

    file_handler = RotatingFileHandler(
        file_path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    if also_stream:
        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(level)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    return logger


def configure_logging(log_dir: Path, max_bytes: int = 5 * 1024 * 1024, backup_count: int = 5) -> AppLoggers:
    """Initialize rotating log files for normal traffic, errors, and security/attack events."""
    log_dir.mkdir(parents=True, exist_ok=True)
    access_logger = _configure_rotating_logger(
        "attendance.access",
        log_dir / "app.log",
        logging.INFO,
        max_bytes,
        backup_count,
    )
    error_logger = _configure_rotating_logger(
        "attendance.error",
        log_dir / "error.log",
        logging.WARNING,
        max_bytes,
        backup_count,
    )
    security_logger = _configure_rotating_logger(
        "attendance.security",
        log_dir / "security.log",
        logging.WARNING,
        max_bytes,
        backup_count,
    )
    return AppLoggers(access=access_logger, error=error_logger, security=security_logger)
