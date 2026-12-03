from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, HttpUrl


JobStatus = Literal["queued", "running", "finished", "failed", "expired"]


class CreateJobRequest(BaseModel):
    url: HttpUrl


class JobOutput(BaseModel):
    filename: str
    size_bytes: int
    mime_type: str


class JobProgress(BaseModel):
    stage: str
    percent: float | None = None
    downloaded_bytes: int | None = None
    total_bytes: int | None = None
    speed_bytes: float | None = None
    eta_seconds: int | None = None


class JobInfo(BaseModel):
    id: str
    url: HttpUrl
    status: JobStatus
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None

    title: str | None = None
    duration_seconds: int | None = None
    thumbnail_url: str | None = None
    extractor: str | None = None

    progress: JobProgress | None = None
    outputs: list[JobOutput] = []
