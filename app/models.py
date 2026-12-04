from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl


JobStatus = Literal["queued", "running", "finished", "failed", "expired"]
Platform = Literal["vimeo", "youtube", "x", "linkedin"]


class CreateJobRequest(BaseModel):
    url: HttpUrl


class YoutubeProbeRequest(BaseModel):
    url: HttpUrl


class YoutubeFormat(BaseModel):
    format_id: str
    ext: str | None = None
    resolution: str | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    filesize: int | None = None
    tbr: float | None = None
    format_note: str | None = None


class YoutubeProbeResponse(BaseModel):
    is_playlist: bool
    title: str | None = None
    duration_seconds: int | None = None
    thumbnail_url: str | None = None
    extractor: str | None = None
    formats: list[YoutubeFormat] = []


class YoutubeListRequest(BaseModel):
    url: HttpUrl
    filter: Literal["last10", "24h", "7d", "1m", "6m", "1y"] = "last10"
    limit: int | None = Field(default=None, ge=1, le=200)


class YoutubeListEntry(BaseModel):
    id: str
    title: str | None = None
    url: HttpUrl
    duration_seconds: int | None = None
    thumbnail_url: str | None = None


class YoutubeListResponse(BaseModel):
    entries: list[YoutubeListEntry] = []


class CreateYoutubeJobRequest(BaseModel):
    url: HttpUrl
    mode: Literal["mp4", "mp3", "native"] = "mp4"
    format: str | None = None
    max_videos: int | None = Field(default=None, ge=1, le=50)
    urls: list[HttpUrl] | None = None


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
    platform: Platform | None = None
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
