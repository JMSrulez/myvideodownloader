from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from .downloader import UnsupportedUrlError
from .job_store import JobStore
from .models import CreateJobRequest, JobInfo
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
