from __future__ import annotations

import os
from dataclasses import dataclass


def _get_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _get_str(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


@dataclass(frozen=True)
class Settings:
    data_dir: str
    max_concurrent_jobs: int
    job_ttl_seconds: int
    log_level: str
    yt_dlp_cookies_file: str | None


def get_settings() -> Settings:
    return Settings(
        data_dir=os.environ.get("DATA_DIR", "/data"),
        max_concurrent_jobs=_get_int("MAX_CONCURRENT_JOBS", 2),
        job_ttl_seconds=_get_int("JOB_TTL_SECONDS", 15 * 60),
        log_level=os.environ.get("LOG_LEVEL", "INFO"),
        yt_dlp_cookies_file=_get_str("YTDLP_COOKIES_FILE"),
    )
