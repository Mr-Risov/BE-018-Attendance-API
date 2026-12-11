"""Runtime configuration. Validates settings fail-fast at startup."""
from dataclasses import dataclass, field
import os
from pathlib import Path
from zoneinfo import ZoneInfo

_VALID_ENVS = frozenset({"development", "test", "staging", "production"})


def _parse_csv(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _parse_optional_bool(raw: str | None) -> bool | None:
    if raw is None or raw.strip() == "":
        return None
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value: {raw!r}")


@dataclass(frozen=True)
class Settings:
    database_path: Path = field(default_factory=lambda: Path(os.getenv("ATTENDANCE_DB_PATH", "data/attendance.db")))
    timezone: str = field(default_factory=lambda: os.getenv("ATTENDANCE_TIMEZONE", "Asia/Kolkata"))
    env: str = field(default_factory=lambda: os.getenv("ATTENDANCE_ENV", "development").strip().lower())
    api_key: str | None = field(default_factory=lambda: os.getenv("ATTENDANCE_API_KEY") or None)
    db_timeout_seconds: float = field(default_factory=lambda: float(os.getenv("ATTENDANCE_DB_TIMEOUT_SECONDS", "1.5")))
    rate_limit_per_minute: int = field(default_factory=lambda: int(os.getenv("ATTENDANCE_RATE_LIMIT_PER_MINUTE", "120")))
    max_body_bytes: int = field(default_factory=lambda: int(os.getenv("ATTENDANCE_MAX_BODY_BYTES", "16384")))
    cors_origins: tuple[str, ...] = field(default_factory=lambda: _parse_csv(os.getenv("ATTENDANCE_CORS_ORIGINS", "")))
    allowed_hosts: tuple[str, ...] = field(default_factory=lambda: _parse_csv(os.getenv("ATTENDANCE_ALLOWED_HOSTS", "")))
    docs_enabled: bool | None = field(default_factory=lambda: _parse_optional_bool(os.getenv("ATTENDANCE_DOCS_ENABLED")))
    log_dir: Path = field(default_factory=lambda: Path(os.getenv("ATTENDANCE_LOG_DIR", "logs")))
    log_max_bytes: int = field(default_factory=lambda: int(os.getenv("ATTENDANCE_LOG_MAX_BYTES", str(5 * 1024 * 1024))))
    log_backup_count: int = field(default_factory=lambda: int(os.getenv("ATTENDANCE_LOG_BACKUP_COUNT", "5")))

    def __post_init__(self) -> None:
        ZoneInfo(self.timezone)  # Fail at startup if configuration is invalid.
        if str(self.database_path) == ":memory:":
            raise ValueError("Use a file-backed database for persistence")
        if self.env not in _VALID_ENVS:
            raise ValueError(f"ATTENDANCE_ENV must be one of {sorted(_VALID_ENVS)}")
        if self.db_timeout_seconds <= 0:
            raise ValueError("ATTENDANCE_DB_TIMEOUT_SECONDS must be positive")
        if self.rate_limit_per_minute < 0:
            raise ValueError("ATTENDANCE_RATE_LIMIT_PER_MINUTE must be >= 0")
        if self.max_body_bytes <= 0:
            raise ValueError("ATTENDANCE_MAX_BODY_BYTES must be positive")
        if self.log_max_bytes <= 0:
            raise ValueError("ATTENDANCE_LOG_MAX_BYTES must be positive")
        if self.log_backup_count < 0:
            raise ValueError("ATTENDANCE_LOG_BACKUP_COUNT must be >= 0")
        if self.env == "production" and not self.api_key:
            raise ValueError("ATTENDANCE_API_KEY must be set when ATTENDANCE_ENV=production")

    @property
    def is_docs_enabled(self) -> bool:
        if self.docs_enabled is not None:
            return self.docs_enabled
        return self.env != "production"
