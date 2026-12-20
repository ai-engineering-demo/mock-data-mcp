"""Application settings. The only module that reads environment variables."""

import os
from dataclasses import dataclass
from pathlib import Path

VALID_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

# Defaults mirror .env.example; any set value is validated.
DEFAULTS = {
    "MOCK_PORT": "8000",
    "MAX_ROWS": "500",
    "SAMPLE_MAX_ROWS": "20",
    "QUERY_TIMEOUT_S": "5",
    "LOG_LEVEL": "INFO",
    "MOCK_DATA_MODE": "course",
    "PORTFOLIO_DIR": str(Path(__file__).resolve().parents[1] / "outputs" / "portfolio"),
}


class ConfigError(ValueError):
    """Raised when an environment variable is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    mock_port: int
    max_rows: int
    sample_max_rows: int
    query_timeout_s: int
    log_level: str
    data_mode: str
    portfolio_dir: Path


def _read(name: str) -> str:
    return os.environ.get(name, DEFAULTS[name]).strip()


def _int(name: str, minimum: int, maximum: int | None = None) -> int:
    raw = _read(name)
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from None
    if value < minimum or (maximum is not None and value > maximum):
        upper = "" if maximum is None else f"..{maximum}"
        raise ConfigError(f"{name} must be in range {minimum}{upper}, got {value}")
    return value


def load_settings() -> Settings:
    """Read and validate all settings from the environment."""
    log_level = _read("LOG_LEVEL").upper()
    mode = _read("MOCK_DATA_MODE")
    if mode not in ("course", "portfolio"):
        raise ConfigError("MOCK_DATA_MODE must be course or portfolio")
    if not _read("PORTFOLIO_DIR"):
        raise ConfigError("PORTFOLIO_DIR cannot be empty")
    if log_level not in VALID_LOG_LEVELS:
        raise ConfigError(f"LOG_LEVEL must be one of {VALID_LOG_LEVELS}, got {log_level!r}")
    return Settings(
        mock_port=_int("MOCK_PORT", 1024, 65535),
        max_rows=_int("MAX_ROWS", 1),
        sample_max_rows=_int("SAMPLE_MAX_ROWS", 1),
        query_timeout_s=_int("QUERY_TIMEOUT_S", 1),
        log_level=log_level,
        data_mode=mode,
        portfolio_dir=Path(_read("PORTFOLIO_DIR")),
    )


settings = load_settings()
