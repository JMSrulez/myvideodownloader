# VideoDownloader

Personal, ad-free social video downloader.

## Dev (Docker)

Prereqs: Docker Desktop (WSL2 backend recommended).

```bash
docker compose up --build
```

Open:

- http://localhost:8089

## Cookies (optional)

Some videos require a logged-in session even if they look "public".

The app normalizes Vimeo share links to the player URL (e.g. `player.vimeo.com/...`) automatically,
which fixes many "login required" errors.

For X, the app normalizes `x.com` links to `twitter.com`.

If you see errors asking to login, export browser cookies in Netscape format (common tools: "Get cookies.txt" extension),
then mount them into the container and set `YTDLP_COOKIES_FILE`.

Example (create `cookies/cookies.txt` locally):

- in `docker-compose.yml`, uncomment:
  - `YTDLP_COOKIES_FILE: /cookies/cookies.txt`
  - `./cookies/cookies.txt:/cookies/cookies.txt:ro`

## Notes

- V1: Vimeo + YouTube + X + LinkedIn.
- Extra YouTube tab: MP3 audio-only, native format selection, and channel/playlist downloads (10 latest selectable).
- LinkedIn: short links like `lnkd.in/...` are expanded server-side before yt-dlp runs (best effort).
- X reliability: when `curl-cffi` is installed, you can opt-in to yt-dlp impersonation with `YTDLP_IMPERSONATE` (e.g. `chrome`).
- MP4 is forced: first try remux to MP4, otherwise recode to MP4.
- Files are stored under `/data` in the container and deleted after the TTL.
