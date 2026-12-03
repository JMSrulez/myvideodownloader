from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yt_dlp


class UnsupportedUrlError(RuntimeError):
    pass


def _is_vimeo_extractor(info: dict[str, Any]) -> bool:
    extractor = (info.get("extractor") or "").lower()
    extractor_key = (info.get("extractor_key") or "").lower()
    return "vimeo" in extractor or "vimeo" in extractor_key


@dataclass(frozen=True)
class ProbeResult:
    title: str | None
    duration_seconds: int | None
    thumbnail_url: str | None
    extractor: str | None


def _base_ydl_opts(*, cookies_file: str | None) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }

    if cookies_file:
        opts["cookiefile"] = cookies_file

    return opts


def probe_url(url: str, *, cookies_file: str | None = None) -> ProbeResult:
    ydl_opts = _base_ydl_opts(cookies_file=cookies_file)

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not isinstance(info, dict) or not _is_vimeo_extractor(info):
        raise UnsupportedUrlError("Only Vimeo URLs are supported for now")

    return ProbeResult(
        title=info.get("title"),
        duration_seconds=info.get("duration"),
        thumbnail_url=info.get("thumbnail"),
        extractor=info.get("extractor"),
    )


ProgressCallback = Callable[[dict[str, Any]], None]


def download_best_to_mp4(
    *,
    url: str,
    job_dir: Path,
    progress_cb: ProgressCallback,
    cookies_file: str | None = None,
) -> None:
    job_dir.mkdir(parents=True, exist_ok=True)

    # Attempt 1: best download + remux to MP4 if needed (fast path)
    try:
        _download(
            url=url,
            job_dir=job_dir,
            progress_cb=progress_cb,
            mode="remux",
            cookies_file=cookies_file,
        )
        return
    except Exception:
        # Attempt 2: best download + recode to MP4 (slow path)
        _download(
            url=url,
            job_dir=job_dir,
            progress_cb=progress_cb,
            mode="recode",
            cookies_file=cookies_file,
        )


def _download(
    *,
    url: str,
    job_dir: Path,
    progress_cb: ProgressCallback,
    mode: str,
    cookies_file: str | None,
) -> None:
    outtmpl = str(job_dir / "download.%(ext)s")

    ydl_opts = _base_ydl_opts(cookies_file=cookies_file)
    ydl_opts.update(
        {
            "format": "bv*+ba/b",
            "outtmpl": {"default": outtmpl},
            "progress_hooks": [progress_cb],
            "merge_output_format": "mp4",
            "concurrent_fragment_downloads": 4,
            "retries": 3,
            "fragment_retries": 3,
        }
    )

    if mode == "remux":
        ydl_opts["remuxvideo"] = "mp4"
    elif mode == "recode":
        ydl_opts["recodevideo"] = "mp4"
    else:
        raise ValueError(f"Unknown mode: {mode}")

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])
