from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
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


@dataclass(frozen=True)
class YoutubeFormatInfo:
    format_id: str
    ext: str | None
    resolution: str | None
    fps: float | None
    vcodec: str | None
    acodec: str | None
    filesize: int | None
    tbr: float | None
    format_note: str | None


@dataclass(frozen=True)
class YoutubeProbeResult:
    is_playlist: bool
    title: str | None
    duration_seconds: int | None
    thumbnail_url: str | None
    extractor: str | None
    formats: list[YoutubeFormatInfo]


@dataclass(frozen=True)
class YoutubeListResultEntry:
    id: str
    title: str | None
    url: str
    duration_seconds: int | None
    thumbnail_url: str | None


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


def probe_youtube_url(url: str, *, cookies_file: str | None = None) -> YoutubeProbeResult:
    """Probe a YouTube URL.

    - For single videos: returns available formats.
    - For playlists/channels: returns metadata (formats empty).
    """

    url = _normalize_url(url)
    opts = _base_ydl_opts(cookies_file=cookies_file)

    # Step 1: quick check for playlist/channel without enumerating everything.
    quick_opts = {
        **opts,
        "noplaylist": False,
        "playlistend": 1,
        "extract_flat": "in_playlist",
    }

    with yt_dlp.YoutubeDL(quick_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not isinstance(info, dict):
        raise UnsupportedUrlError("Unsupported URL")

    extractor = info.get("extractor")
    is_playlist = info.get("_type") == "playlist"

    if is_playlist:
        return YoutubeProbeResult(
            is_playlist=True,
            title=info.get("title"),
            duration_seconds=None,
            thumbnail_url=info.get("thumbnail"),
            extractor=extractor,
            formats=[],
        )

    # Step 2: full extraction to get formats for a single video.
    with yt_dlp.YoutubeDL(opts) as ydl:
        info2 = ydl.extract_info(url, download=False)

    if not isinstance(info2, dict):
        raise UnsupportedUrlError("Unsupported URL")

    formats: list[YoutubeFormatInfo] = []
    for f in info2.get("formats") or []:
        if not isinstance(f, dict):
            continue
        format_id = f.get("format_id")
        if not format_id:
            continue

        resolution = f.get("resolution")
        if not resolution:
            # Build a readable resolution (e.g. 1920x1080 or 1080p)
            height = f.get("height")
            width = f.get("width")
            if isinstance(width, int) and isinstance(height, int):
                resolution = f"{width}x{height}"
            elif isinstance(height, int):
                resolution = f"{height}p"

        formats.append(
            YoutubeFormatInfo(
                format_id=str(format_id),
                ext=f.get("ext"),
                resolution=resolution,
                fps=f.get("fps") if isinstance(f.get("fps"), (int, float)) else None,
                vcodec=f.get("vcodec"),
                acodec=f.get("acodec"),
                filesize=f.get("filesize") if isinstance(f.get("filesize"), int) else None,
                tbr=f.get("tbr") if isinstance(f.get("tbr"), (int, float)) else None,
                format_note=f.get("format_note"),
            )
        )

    return YoutubeProbeResult(
        is_playlist=False,
        title=info2.get("title"),
        duration_seconds=_coerce_duration_seconds(info2.get("duration")),
        thumbnail_url=info2.get("thumbnail"),
        extractor=info2.get("extractor") or extractor,
        formats=formats,
    )


def _normalize_youtube_channel_videos_url(url: str) -> str:
    """Best-effort normalization for channel URLs.

    For channel home pages like:
      - https://www.youtube.com/@handle
      - https://www.youtube.com/channel/<id>

    yt-dlp may enumerate mixed tabs. Appending `/videos` makes it more likely
    to list the latest uploads.
    """

    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if "youtube.com" not in host:
        return url

    qs = parse_qs(parsed.query)
    if "v" in qs or "list" in qs:
        return url

    path = parsed.path.rstrip("/")
    if path.startswith("/watch") or path.startswith("/playlist"):
        return url

    if path.endswith(("/videos", "/streams", "/shorts", "/playlists")):
        return url

    if path.startswith(("/@", "/channel/", "/c/", "/user/")):
        return urlunparse(parsed._replace(path=f"{path}/videos"))

    return url


def list_youtube_entries(
    url: str,
    *,
    filter: str = "last10",
    limit: int | None = None,
    cookies_file: str | None = None,
) -> list[YoutubeListResultEntry]:
    url = _normalize_url(url)
    url = _normalize_youtube_channel_videos_url(url)

    filter_to_days: dict[str, int | None] = {
        "last10": None,
        "24h": 1,
        "7d": 7,
        "1m": 30,
        "6m": 182,
        "1y": 365,
    }

    days = filter_to_days.get(filter)
    if days is None:
        effective_limit = limit or 10
        scan_limit = max(effective_limit, 10)
    else:
        # Keep UI manageable by default when filtering by time.
        effective_limit = limit or 50
        scan_limit = max(effective_limit, 200)
        scan_limit = min(scan_limit, 2000)

    opts = _base_ydl_opts(cookies_file=cookies_file)
    opts.update(
        {
            "noplaylist": False,
            "playlistend": scan_limit,
            "extract_flat": "in_playlist",
            "skip_download": True,
        }
    )

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not isinstance(info, dict):
        raise UnsupportedUrlError("Unsupported URL")

    entries = info.get("entries")
    if not isinstance(entries, list):
        return []

    # Some yt-dlp extracts do not provide upload_date/timestamp when extract_flat is enabled.
    # If we're trying to filter by time and no date info is available, fall back to a
    # non-flat extraction (still skip download) for a limited number of entries.
    if days is not None:
        has_dates = False
        for e in entries:
            if not isinstance(e, dict):
                continue
            if e.get("upload_date") is not None or e.get("timestamp") is not None:
                has_dates = True
                break

        if not has_dates:
            opts2 = dict(opts)
            opts2.pop("extract_flat", None)
            with yt_dlp.YoutubeDL(opts2) as ydl:
                info2 = ydl.extract_info(url, download=False)
            if isinstance(info2, dict) and isinstance(info2.get("entries"), list):
                entries = info2["entries"]

    cutoff_date: int | None = None
    cutoff_ts: int | None = None
    if days is not None:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=days)
        cutoff_ts = int(cutoff.timestamp())
        cutoff_date = int(cutoff.strftime("%Y%m%d"))

    results: list[YoutubeListResultEntry] = []
    for e in entries:
        if not isinstance(e, dict):
            continue

        if cutoff_date is not None:
            upload_date = e.get("upload_date")
            ts = e.get("timestamp")

            if isinstance(upload_date, str) and upload_date.isdigit() and len(upload_date) == 8:
                try:
                    if int(upload_date) < cutoff_date:
                        continue
                except Exception:
                    pass
            elif isinstance(ts, (int, float)) and cutoff_ts is not None:
                if int(ts) < cutoff_ts:
                    continue

        vid_id = e.get("id") or e.get("url")
        if not vid_id or not isinstance(vid_id, str):
            continue

        raw_url = e.get("url")
        if isinstance(raw_url, str) and raw_url.startswith("http"):
            video_url = raw_url
        else:
            video_url = f"https://www.youtube.com/watch?v={vid_id}"

        thumb = e.get("thumbnail")
        if not thumb and vid_id:
            thumb = f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"

        results.append(
            YoutubeListResultEntry(
                id=vid_id,
                title=e.get("title") if isinstance(e.get("title"), str) else None,
                url=video_url,
                duration_seconds=_coerce_duration_seconds(e.get("duration")),
                thumbnail_url=thumb if isinstance(thumb, str) else None,
            )
        )

        if len(results) >= effective_limit:
            break

    return results


ProgressCallback = Callable[[dict[str, Any]], None]


def download_best_to_mp4(
    *,
    url: str,
    job_dir: Path,
    progress_cb: ProgressCallback,
    cookies_file: str | None = None,
    outtmpl: str | None = None,
    extra_ydl_opts: dict[str, Any] | None = None,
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
            outtmpl=outtmpl,
            extra_ydl_opts=extra_ydl_opts,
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
            outtmpl=outtmpl,
            extra_ydl_opts=extra_ydl_opts,
        )


def _download(
    *,
    url: str,
    job_dir: Path,
    progress_cb: ProgressCallback,
    mode: str,
    cookies_file: str | None,
    outtmpl: str | None,
    extra_ydl_opts: dict[str, Any] | None,
) -> None:
    outtmpl = outtmpl or str(job_dir / "download.%(ext)s")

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

    if extra_ydl_opts:
        ydl_opts.update(extra_ydl_opts)

    if mode == "remux":
        ydl_opts["remuxvideo"] = "mp4"
    elif mode == "recode":
        ydl_opts["recodevideo"] = "mp4"
    else:
        raise ValueError(f"Unknown mode: {mode}")

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])


def download_youtube(
    *,
    url: str,
    job_dir: Path,
    progress_cb: ProgressCallback,
    mode: str,
    format_selector: str | None = None,
    max_videos: int | None = None,
    cookies_file: str | None = None,
) -> None:
    """Download from YouTube with extra options.

    mode:
      - "mp4": best quality, forced MP4 (remux then recode fallback)
      - "mp3": audio-only MP3
      - "native": download using the selected yt-dlp format selector
    """

    url = _normalize_url(url)
    job_dir.mkdir(parents=True, exist_ok=True)

    is_playlist = max_videos is not None and max_videos > 1

    if is_playlist:
        outtmpl = str(job_dir / "%(playlist_index)02d-%(id)s-%(title).80s.%(ext)s")
        playlist_opts: dict[str, Any] = {
            "noplaylist": False,
            "playlistend": max_videos,
        }
    else:
        outtmpl = str(job_dir / "%(id)s-%(title).100s.%(ext)s")
        playlist_opts = {
            "noplaylist": True,
        }

    if mode == "mp4":
        download_best_to_mp4(
            url=url,
            job_dir=job_dir,
            progress_cb=progress_cb,
            cookies_file=cookies_file,
            outtmpl=outtmpl,
            extra_ydl_opts=playlist_opts,
        )
        return

    ydl_opts = _base_ydl_opts(cookies_file=cookies_file)
    ydl_opts.update(
        {
            "outtmpl": {"default": outtmpl},
            "progress_hooks": [progress_cb],
            "concurrent_fragment_downloads": 4,
            "retries": 3,
            "fragment_retries": 3,
            **playlist_opts,
        }
    )

    if mode == "mp3":
        ydl_opts["format"] = "bestaudio/best"
        ydl_opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "0",
            }
        ]
    elif mode == "native":
        if not format_selector:
            format_selector = "bv*+ba/b"
        ydl_opts["format"] = format_selector
    else:
        raise ValueError(f"Unknown youtube mode: {mode}")

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])


def download_youtube_urls(
    *,
    urls: list[str],
    job_dir: Path,
    progress_cb: ProgressCallback,
    mode: str,
    format_selector: str | None = None,
    cookies_file: str | None = None,
) -> None:
    """Download a list of individual YouTube video URLs into one job dir."""

    for u in urls:
        download_youtube(
            url=u,
            job_dir=job_dir,
            progress_cb=progress_cb,
            mode=mode,
            format_selector=format_selector,
            max_videos=None,
            cookies_file=cookies_file,
        )
