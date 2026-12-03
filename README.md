# VideoDownloader

Personal, ad-free social video downloader.

## Dev (Docker)

Prereqs: Docker Desktop (WSL2 backend recommended).

```bash
docker compose up --build
```

Open:

- http://localhost:8000

## Vimeo cookies (optional)

Some Vimeo videos require a logged-in session even if they look "public".

The app normalizes Vimeo share links to the player URL (e.g. `player.vimeo.com/...`) automatically,
which fixes many "login required" errors.

If you still see an error like:

- `The web client only works when logged-in`

Export browser cookies in Netscape format (common tools: "Get cookies.txt" extension),
then mount them into the container and set `YTDLP_COOKIES_FILE`.

Example (create `cookies/cookies.txt` locally):

- in `docker-compose.yml`, uncomment:
  - `YTDLP_COOKIES_FILE: /cookies/cookies.txt`
  - `./cookies/cookies.txt:/cookies/cookies.txt:ro`

## Notes

- V1: Vimeo only.
- MP4 is forced: first try remux to MP4, otherwise recode to MP4.
- Files are stored under `/data` in the container and deleted after the TTL.
