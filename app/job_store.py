from __future__ import annotations

import asyncio
import logging
import mimetypes
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from yt_dlp.utils import DownloadError

from .downloader import (
    UnsupportedUrlError,
    download_best_to_mp4,
    download_youtube,
    download_youtube_urls,
    probe_url,
    probe_youtube_url,
)
from .models import JobInfo, JobOutput, JobProgress, Platform


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _safe_join(base: Path, filename: str) -> Path:
    base_resolved = base.resolve()
    candidate = (base_resolved / filename).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as e:
        raise ValueError("Invalid file path") from e
    return candidate


def _human_yt_dlp_error(e: DownloadError) -> str:
    # yt-dlp wraps most messages as: "ERROR: ..."
    msg = str(e)
    msg = msg.replace("ERROR: ", "").strip()
    msg_lower = msg.lower()

    if "only works when logged-in" in msg_lower:
        return (
            "Vimeo demande une session connectée pour cette vidéo. "
            "Exporte tes cookies (format Netscape) et monte-les dans le conteneur, puis définis YTDLP_COOKIES_FILE."
        )

    if "twitter" in msg_lower or "x.com" in msg_lower:
        if "login" in msg_lower or "account" in msg_lower or "cookies" in msg_lower:
            return (
                "X/Twitter demande une session connectée pour ce post. "
                "Exporte tes cookies (format Netscape) et monte-les dans le conteneur, puis définis YTDLP_COOKIES_FILE."
            )

    return msg or "yt-dlp error"


@dataclass
class _Job:
    id: str
    url: str
    platform: Platform | None = None
    created_at: datetime
    status: str = "queued"
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None

    title: str | None = None
    duration_seconds: int | None = None
    thumbnail_url: str | None = None
    extractor: str | None = None

    # YouTube-only options
    youtube_mode: str | None = None
    youtube_format: str | None = None
    youtube_max_videos: int | None = None
    youtube_urls: list[str] | None = None

    progress: JobProgress | None = None
    outputs: list[JobOutput] = field(default_factory=list)

    def as_model(self) -> JobInfo:
        return JobInfo(
            id=self.id,
            url=self.url,
            status=self.status,  # type: ignore[arg-type]
            platform=self.platform,
            created_at=self.created_at,
            started_at=self.started_at,
            finished_at=self.finished_at,
            error=self.error,
            title=self.title,
            duration_seconds=self.duration_seconds,
            thumbnail_url=self.thumbnail_url,
            extractor=self.extractor,
            progress=self.progress,
            outputs=self.outputs,
        )


class JobStore:
    def __init__(
        self,
        *,
        data_dir: Path,
        ttl_seconds: int,
        max_concurrent_jobs: int,
        cookies_file: str | None,
    ) -> None:
        self._data_dir = data_dir
        self._jobs_dir = data_dir / "jobs"
        self._ttl = timedelta(seconds=ttl_seconds)
        self._jobs: dict[str, _Job] = {}
        self._lock = asyncio.Lock()
        self._sem = asyncio.Semaphore(max_concurrent_jobs)
        self._log = logging.getLogger("jobs")
        self._cookies_file = cookies_file

    @property
    def jobs_dir(self) -> Path:
        return self._jobs_dir

    def job_dir(self, job_id: str) -> Path:
        return self._jobs_dir / job_id

    async def create_job(self, *, job_id: str, url: str) -> _Job:
        try:
            probe = await asyncio.to_thread(probe_url, url, cookies_file=self._cookies_file)
        except UnsupportedUrlError:
            raise
        except DownloadError as e:
            raise UnsupportedUrlError(_human_yt_dlp_error(e)) from e

        job = _Job(id=job_id, url=url, created_at=_utcnow())
        job.platform = probe.platform
        job.title = probe.title
        job.duration_seconds = probe.duration_seconds
        job.thumbnail_url = probe.thumbnail_url
        job.extractor = probe.extractor
        job.progress = JobProgress(stage="queued")

        async with self._lock:
            self._jobs[job_id] = job

        asyncio.create_task(self._run_job(job_id))
        return job

    async def create_youtube_job(
        self,
        *,
        job_id: str,
        url: str,
        mode: str,
        format_selector: str | None,
        max_videos: int | None,
        urls: list[str] | None = None,
    ) -> _Job:
        try:
            probe = await asyncio.to_thread(probe_youtube_url, url, cookies_file=self._cookies_file)
        except UnsupportedUrlError:
            raise
        except DownloadError as e:
            raise UnsupportedUrlError(_human_yt_dlp_error(e)) from e

        job = _Job(id=job_id, url=url, created_at=_utcnow())
        job.platform = "youtube"
        job.title = probe.title
        job.duration_seconds = probe.duration_seconds
        job.thumbnail_url = probe.thumbnail_url
        job.extractor = probe.extractor
        job.youtube_mode = mode
        job.youtube_format = format_selector
        job.youtube_max_videos = max_videos
        job.youtube_urls = urls
        job.progress = JobProgress(stage="queued")

        async with self._lock:
            self._jobs[job_id] = job

        asyncio.create_task(self._run_job(job_id))
        return job

    async def get(self, job_id: str) -> _Job | None:
        async with self._lock:
            return self._jobs.get(job_id)

    async def list_outputs(self, job_id: str) -> list[JobOutput]:
        job_path = self.job_dir(job_id)
        if not job_path.exists():
            return []

        outputs: list[JobOutput] = []
        for path in job_path.iterdir():
            if not path.is_file():
                continue
            if path.name.endswith((".part", ".ytdl", ".tmp")):
                continue

            mime_type, _ = mimetypes.guess_type(path.name)
            outputs.append(
                JobOutput(
                    filename=path.name,
                    size_bytes=path.stat().st_size,
                    mime_type=mime_type or "application/octet-stream",
                )
            )

        outputs.sort(key=lambda o: o.filename)
        return outputs

    async def get_download_path(self, job_id: str, filename: str) -> Path:
        base = self.job_dir(job_id)
        path = _safe_join(base, filename)
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(filename)
        return path

    async def cleanup_loop(self, *, interval_seconds: int = 30) -> None:
        self._jobs_dir.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                await self._cleanup_once()
            except Exception:
                self._log.exception("cleanup failed")
            await asyncio.sleep(interval_seconds)

    async def _cleanup_once(self) -> None:
        now = _utcnow()
        async with self._lock:
            job_items = list(self._jobs.items())

        for job_id, job in job_items:
            if job.status == "running":
                continue

            expire_from = job.finished_at or job.created_at
            if now - expire_from < self._ttl:
                continue

            await self._expire_job(job_id)

    async def _expire_job(self, job_id: str) -> None:
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "expired"

        path = self.job_dir(job_id)
        try:
            if path.exists():
                shutil.rmtree(path)
        except Exception:
            self._log.exception("failed to delete job dir", extra={"job_id": job_id, "path": str(path)})

    async def _run_job(self, job_id: str) -> None:
        loop = asyncio.get_running_loop()

        async with self._sem:
            async with self._lock:
                job = self._jobs.get(job_id)
                if job is None:
                    return
                job.status = "running"
                job.started_at = _utcnow()
                job.progress = JobProgress(stage="starting")

            job_dir = self.job_dir(job_id)
            job_dir.mkdir(parents=True, exist_ok=True)

            def hook(data: dict[str, Any]) -> None:
                status = data.get("status")
                if status == "downloading":
                    downloaded = data.get("downloaded_bytes")
                    total = data.get("total_bytes") or data.get("total_bytes_estimate")
                    percent: float | None = None
                    if isinstance(downloaded, (int, float)) and isinstance(total, (int, float)) and total:
                        percent = float(downloaded) / float(total) * 100.0

                    progress = JobProgress(
                        stage="downloading",
                        percent=percent,
                        downloaded_bytes=int(downloaded) if isinstance(downloaded, (int, float)) else None,
                        total_bytes=int(total) if isinstance(total, (int, float)) else None,
                        speed_bytes=float(data.get("speed")) if isinstance(data.get("speed"), (int, float)) else None,
                        eta_seconds=int(data.get("eta")) if isinstance(data.get("eta"), (int, float)) else None,
                    )
                elif status == "finished":
                    progress = JobProgress(stage="postprocess")
                else:
                    return

                loop.call_soon_threadsafe(asyncio.create_task, self._set_progress(job_id, progress))

            try:
                if job.platform == "youtube" and job.youtube_mode:
                    if job.youtube_urls:
                        await asyncio.to_thread(
                            download_youtube_urls,
                            urls=job.youtube_urls,
                            job_dir=job_dir,
                            progress_cb=hook,
                            mode=job.youtube_mode,
                            format_selector=job.youtube_format,
                            cookies_file=self._cookies_file,
                        )
                    else:
                        await asyncio.to_thread(
                            download_youtube,
                            url=job.url,
                            job_dir=job_dir,
                            progress_cb=hook,
                            mode=job.youtube_mode,
                            format_selector=job.youtube_format,
                            max_videos=job.youtube_max_videos,
                            cookies_file=self._cookies_file,
                        )
                else:
                    await asyncio.to_thread(
                        download_best_to_mp4,
                        url=job.url,
                        job_dir=job_dir,
                        progress_cb=hook,
                        cookies_file=self._cookies_file,
                    )
                outputs = await self.list_outputs(job_id)
                async with self._lock:
                    job = self._jobs.get(job_id)
                    if job is None:
                        return
                    job.outputs = outputs
                    job.status = "finished"
                    job.finished_at = _utcnow()
                    job.progress = JobProgress(stage="finished", percent=100.0)
            except UnsupportedUrlError as e:
                self._log.warning("job failed (unsupported)", extra={"job_id": job_id, "url": job.url, "error": str(e)})
                await self._fail(job_id, str(e))
            except DownloadError as e:
                err = _human_yt_dlp_error(e)
                self._log.warning("job failed (yt-dlp)", extra={"job_id": job_id, "url": job.url, "error": err})
                await self._fail(job_id, err)
            except Exception as e:
                self._log.exception("job failed (exception)", extra={"job_id": job_id, "url": job.url})
                await self._fail(job_id, f"Download failed: {e}")

    async def _set_progress(self, job_id: str, progress: JobProgress) -> None:
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            if job.status != "running":
                return
            job.progress = progress

    async def _fail(self, job_id: str, error: str) -> None:
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "failed"
            job.error = error
            job.finished_at = _utcnow()
            job.progress = JobProgress(stage="failed")
