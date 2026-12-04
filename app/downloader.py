from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.parse import parse_qs, urlparse, urlunparse

import os
import logging
from urllib.request import Request, urlopen

import yt_dlp


class UnsupportedUrlError(RuntimeError):
    pass


Platform = Literal["vimeo", "youtube", "x", "linkedin"]


def _coerce_duration_seconds(value: Any) -> int | None:
    if value is None:
        return None

    # yt-dlp returns seconds; some extractors may return floats.
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return None

    return None


def _platform_from_extractor(info: dict[str, Any]) -> Platform | None:
    extractor = (info.get("extractor") or "").lower()
    extractor_key = (info.get("extractor_key") or "").lower()

    if "vimeo" in extractor or "vimeo" in extractor_key:
        return "vimeo"

    # Covers youtube, youtube:tab, youtube:shorts, etc.
    if "youtube" in extractor or "youtube" in extractor_key:
        return "youtube"

    # X (formerly Twitter)
    if "twitter" in extractor or "twitter" in extractor_key:
        return "x"

    # LinkedIn
    if "linkedin" in extractor or "linkedin" in extractor_key:
        return "linkedin"

    return None


def _platform_from_url(url: str) -> Platform | None:
    parsed = urlparse(url)
    host = parsed.netloc.lower()

    if "vimeo.com" in host:
        return "vimeo"

    if "youtube.com" in host or host == "youtu.be":
        return "youtube"

    if "twitter.com" in host or "x.com" in host:
        return "x"

    if "linkedin.com" in host or "lnkd.in" in host:
        return "linkedin"

    return None


def _has_curl_cffi() -> bool:
    try:
        import curl_cffi  # noqa: F401
    except Exception:
        return False
    return True


def _extract_vimeo_id_hash(url: str) -> tuple[str | None, str | None]:
    parsed = urlparse(url)
    host = parsed.netloc.lower()

    path_parts = [p for p in parsed.path.split("/") if p]

    video_id: str | None = None
    video_hash: str | None = None

    # https://vimeo.com/<id>/<hash>
    if host.endswith("vimeo.com") and path_parts:
        if path_parts[0].isdigit():
            video_id = path_parts[0]
            if len(path_parts) >= 2 and path_parts[1]:
                video_hash = path_parts[1]

    # https://player.vimeo.com/video/<id>?h=<hash>
    if host == "player.vimeo.com" and len(path_parts) >= 2:
        if path_parts[0] == "video" and path_parts[1].isdigit():
            video_id = path_parts[1]

    qs = parse_qs(parsed.query)
    if "h" in qs and qs["h"]:
        video_hash = qs["h"][0]

    return video_id, video_hash


def normalize_vimeo_url(url: str) -> str:
    """Normalize various Vimeo share URLs into the player URL.

    This avoids a common failure mode where `vimeo.com/<id>` extraction requires a login,
    while the player URL works fine for unlisted/private-link shares.
    """

    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if "vimeo.com" not in host:
        return url

    video_id, video_hash = _extract_vimeo_id_hash(url)
    if not video_id:
        return url

    player = f"https://player.vimeo.com/video/{video_id}"
    if video_hash:
        player = f"{player}?h={video_hash}"
    return player


def _extract_x_status_id(url: str) -> str | None:
    parsed = urlparse(url)
    path_parts = [p for p in parsed.path.split("/") if p]

    # /<user>/status/<id>
    if len(path_parts) >= 3 and path_parts[-2] == "status" and path_parts[-1].isdigit():
        return path_parts[-1]

    # /i/status/<id>
    if len(path_parts) >= 3 and path_parts[-2] == "status" and path_parts[-3] == "i" and path_parts[-1].isdigit():
        return path_parts[-1]

    return None


def normalize_x_url(url: str) -> str:
    """Normalize x.com/twitter.com URLs.

    - Convert x.com to twitter.com
    - Normalize status URLs to https://twitter.com/i/status/<id>
      (often more robust than /<user>/status/<id>)
    """

    parsed = urlparse(url)
    host = parsed.netloc.lower()

    if host == "x.com" or host.endswith(".x.com"):
        parsed = parsed._replace(netloc=host.replace("x.com", "twitter.com"))

    if parsed.netloc.lower().endswith("twitter.com"):
        status_id = _extract_x_status_id(urlunparse(parsed))
        if status_id:
            parsed = parsed._replace(path=f"/i/status/{status_id}")

    return urlunparse(parsed)


def _expand_redirects(url: str, *, timeout_seconds: float = 10.0) -> str:
    """Best-effort URL expansion for short links (e.g. lnkd.in).

    We only need the final URL; urllib follows redirects automatically.
    """

    req = Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
        method="GET",
    )

    with urlopen(req, timeout=timeout_seconds) as resp:  # nosec - controlled URL from user input
        return resp.geturl()


def normalize_linkedin_url(url: str) -> str:
    """Normalize LinkedIn URLs.

    - Expand lnkd.in short links to their final destination (best effort)
    """

    parsed = urlparse(url)
    host = parsed.netloc.lower()

    if host == "lnkd.in" or host.endswith(".lnkd.in"):
        try:
            return _expand_redirects(url)
        except Exception:
            # If expansion fails, keep original URL and let yt-dlp try.
            return url

    return url


@dataclass(frozen=True)
class ProbeResult:
    platform: Platform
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

    # Helps with X/Twitter reliability; only enabled if curl_cffi is installed.
    #
    # Note: recent yt-dlp versions expect an `ImpersonateTarget` object in python API
    # (the CLI parses strings into this type). Passing a raw string can crash yt-dlp
    # at init time with an AssertionError.
    # Opt-in: only enable if user sets YTDLP_IMPERSONATE.
    # Default is disabled because a mismatched yt-dlp/impersonate API can break all downloads.
    impersonate_str = os.environ.get("YTDLP_IMPERSONATE")
    if _has_curl_cffi() and impersonate_str is not None:
        impersonate_str = impersonate_str.strip()
        if impersonate_str:
            try:
                from yt_dlp.networking.impersonate import ImpersonateTarget

                try:
                    target = ImpersonateTarget.from_str(impersonate_str)  # type: ignore[attr-defined]
                except Exception:
                    target = ImpersonateTarget(client=impersonate_str)

                opts["impersonate"] = target
                logging.getLogger("downloader").debug(
                    "yt-dlp impersonate enabled: %s (%s)",
                    impersonate_str,
                    type(target),
                )
            except Exception:
                # If we cannot build a compatible target object, disable impersonation
                # instead of breaking all downloads.
                logging.getLogger("downloader").debug(
                    "yt-dlp impersonate requested but could not be enabled: %s",
                    impersonate_str,
                    exc_info=True,
                )

    return opts


def _normalize_url(url: str) -> str:
    url = normalize_vimeo_url(url)
    url = normalize_x_url(url)
    url = normalize_linkedin_url(url)
    return url


def probe_url(url: str, *, cookies_file: str | None = None) -> ProbeResult:
    url = _normalize_url(url)

    ydl_opts = _base_ydl_opts(cookies_file=cookies_file)

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not isinstance(info, dict):
        raise UnsupportedUrlError("Unsupported URL")

    platform = _platform_from_extractor(info) or _platform_from_url(url)
    if platform is None:
        raise UnsupportedUrlError("Only Vimeo, YouTube, X and LinkedIn URLs are supported for now")

    return ProbeResult(
        platform=platform,
        title=info.get("title"),
        duration_seconds=_coerce_duration_seconds(info.get("duration")),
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
    url = _normalize_url(url)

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
