# VideoDownloader

Personal, ad-free social video downloader.

## Dev (Docker)

Prereqs: Docker Desktop (WSL2 backend recommended).

```bash
docker compose up --build
```

Open:

- http://localhost:8000

## Notes

- V1: Vimeo only.
- Files are stored under `/data` in the container and deleted after the TTL.
