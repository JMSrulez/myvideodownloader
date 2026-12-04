from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from .downloader import UnsupportedUrlError, list_youtube_entries, probe_youtube_url
from .job_store import JobStore
from .models import (
    CreateJobRequest,
    CreateYoutubeJobRequest,
    JobInfo,
    YoutubeFormat,
    YoutubeListRequest,
    YoutubeListResponse,
    YoutubeProbeRequest,
    YoutubeProbeResponse,
)
from .settings import get_settings


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


settings = get_settings()
_configure_logging(settings.log_level)

log = logging.getLogger("api")

job_store = JobStore(
    data_dir=Path(settings.data_dir),
    ttl_seconds=settings.job_ttl_seconds,
    max_concurrent_jobs=settings.max_concurrent_jobs,
    cookies_file=settings.yt_dlp_cookies_file,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    cleanup_task: asyncio.Task[None] | None = None
    try:
        job_store.jobs_dir.mkdir(parents=True, exist_ok=True)
        cleanup_task = asyncio.create_task(job_store.cleanup_loop())
        yield
    finally:
        if cleanup_task:
            cleanup_task.cancel()


app = FastAPI(title="VideoDownloader", lifespan=lifespan)

web_dir = Path(__file__).parent / "web"
app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")


@app.get("/favicon.ico")
async def favicon() -> Response:
    # Avoid noisy 404s; you can add a real icon later.
    return Response(status_code=204)


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    html = (web_dir / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html)


@app.post("/api/jobs", response_model=JobInfo)
async def create_job(payload: CreateJobRequest) -> JobInfo:
    job_id = uuid.uuid4().hex
    url = str(payload.url)

    try:
        job = await job_store.create_job(job_id=job_id, url=url)
    except UnsupportedUrlError as e:
        log.warning("create_job rejected", extra={"job_id": job_id, "url": url, "error": str(e)})
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        # This is an actual server error: keep it visible in logs.
        log.exception("create_job failed", extra={"job_id": job_id, "url": url})
        raise HTTPException(status_code=500, detail="Internal server error")

    return job.as_model()


@app.post("/api/youtube/probe", response_model=YoutubeProbeResponse)
async def youtube_probe(payload: YoutubeProbeRequest) -> YoutubeProbeResponse:
    url = str(payload.url)

    try:
        probe = await asyncio.to_thread(probe_youtube_url, url, cookies_file=settings.yt_dlp_cookies_file)
    except UnsupportedUrlError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        log.exception("youtube_probe failed", extra={"url": url})
        raise HTTPException(status_code=500, detail="Internal server error")

    return YoutubeProbeResponse(
        is_playlist=probe.is_playlist,
        title=probe.title,
        duration_seconds=probe.duration_seconds,
        thumbnail_url=probe.thumbnail_url,
        extractor=probe.extractor,
        formats=[
            YoutubeFormat(
                format_id=f.format_id,
                ext=f.ext,
                resolution=f.resolution,
                fps=f.fps,
                vcodec=f.vcodec,
                acodec=f.acodec,
                filesize=f.filesize,
                tbr=f.tbr,
                format_note=f.format_note,
            )
            for f in probe.formats
        ],
    )


@app.post("/api/youtube/list", response_model=YoutubeListResponse)
async def youtube_list(payload: YoutubeListRequest) -> YoutubeListResponse:
    url = str(payload.url)

    try:
        entries = await asyncio.to_thread(
            list_youtube_entries,
            url,
            filter=payload.filter,
            limit=payload.limit,
            cookies_file=settings.yt_dlp_cookies_file,
        )
    except UnsupportedUrlError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        log.exception("youtube_list failed", extra={"url": url})
        raise HTTPException(status_code=500, detail="Internal server error")

    log.info(
        "youtube_list ok",
        extra={
            "url": url,
            "filter": payload.filter,
            "limit": payload.limit,
            "count": len(entries),
        },
    )

    return YoutubeListResponse(
        entries=[
            {
                "id": e.id,
                "title": e.title,
                "url": e.url,
                "duration_seconds": e.duration_seconds,
                "thumbnail_url": e.thumbnail_url,
            }
            for e in entries
        ]
    )


@app.post("/api/youtube/jobs", response_model=JobInfo)
async def create_youtube_job(payload: CreateYoutubeJobRequest) -> JobInfo:
    job_id = uuid.uuid4().hex
    url = str(payload.url)

    if payload.mode == "native" and not payload.format:
        raise HTTPException(status_code=400, detail="Missing format for native mode")

    try:
        job = await job_store.create_youtube_job(
            job_id=job_id,
            url=url,
            mode=payload.mode,
            format_selector=payload.format,
            max_videos=payload.max_videos,
            urls=[str(u) for u in payload.urls] if payload.urls else None,
        )
    except UnsupportedUrlError as e:
        log.warning("create_youtube_job rejected", extra={"job_id": job_id, "url": url, "error": str(e)})
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        log.exception("create_youtube_job failed", extra={"job_id": job_id, "url": url})
        raise HTTPException(status_code=500, detail="Internal server error")

    return job.as_model()


@app.get("/api/jobs/{job_id}", response_model=JobInfo)
async def get_job(job_id: str) -> JobInfo:
    job = await job_store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if job.status == "finished":
        job.outputs = await job_store.list_outputs(job_id)
    return job.as_model()


@app.get("/api/jobs/{job_id}/download")
async def download(job_id: str, file: str) -> FileResponse:
    job = await job_store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if job.status != "finished":
        raise HTTPException(status_code=400, detail="job not finished")

    try:
        path = await job_store.get_download_path(job_id, file)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="file not found")
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid file")

    return FileResponse(path=str(path), filename=path.name)
