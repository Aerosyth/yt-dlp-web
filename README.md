# yt-dlp Web

A clean, self-hostable web frontend for [yt-dlp](https://github.com/yt-dlp/yt-dlp) packaged as a multi-arch Docker image (`linux/amd64` and `linux/arm64`).

## Features

- **Format Inspector** — Paste a URL and press **Inspect** to preview thumbnail, uploader, duration, available resolutions, and every stream/format ID before downloading.
- **Download Queue** — Live real-time queue via Server-Sent Events (SSE) with progress %, download speed, ETA, priority ("Move to top"), cancel, retry, batch URL enqueue, and expandable logs.
- **Quality & Container Controls** — Video (`Best`, `4K`, `1440p`, `1080p`, `720p`, `480p`, `360p` in `MP4`, `MKV`, `WebM`), Audio-only (`MP3`, `M4A`, `FLAC`, `Opus`, `WAV`), or custom `yt-dlp` format selectors.
- **Media Library** — Browse downloaded files inside `/downloads`, stream them inline in a built-in player modal, save to your device, or delete from disk.
- **Persistent Settings & Cookies** — SQLite-backed settings for concurrent downloads, default format/quality, output templates, rate limits, subtitles, metadata/thumbnail embedding, SponsorBlock removal, and optional `cookies.txt` upload.
- **Dark / Light Theme** — Zero external CDN dependencies; works offline on your LAN.
- **Includes `ffmpeg` + `nodejs`** — Ready for stream merging, audio extraction, and JS challenge extraction out of the box.

## Quick Start (Docker Run)

```bash
docker run -d \
  --name yt-dlp-web \
  --restart unless-stopped \
  -p 8080:8080 \
  -e MAX_CONCURRENT_DOWNLOADS=2 \
  -v $(pwd)/downloads:/downloads \
  -v $(pwd)/data:/data \
  ghcr.io/aerosyth/yt-dlp-web:latest
```

Then open **http://localhost:8080**.

## Docker Compose

```yaml
services:
  yt-dlp-web:
    image: ghcr.io/aerosyth/yt-dlp-web:latest
    container_name: yt-dlp-web
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      - MAX_CONCURRENT_DOWNLOADS=2
      - DEFAULT_OUTPUT_TEMPLATE=%(title)s [%(id)s].%(ext)s
      - TZ=UTC
    volumes:
      - ./downloads:/downloads
      - ./data:/data
```

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `DOWNLOAD_DIR` | `/downloads` | Directory where downloaded media files are saved |
| `DATA_DIR` | `/data` | Directory for the SQLite queue database and optional `cookies.txt` |
| `MAX_CONCURRENT_DOWNLOADS` | `2` | Initial max parallel downloads (1–8; editable in Settings UI) |
| `DEFAULT_OUTPUT_TEMPLATE` | `%(title)s [%(id)s].%(ext)s` | Initial `yt-dlp` output template |
| `PROBE_TIMEOUT` | `60` | Timeout in seconds for URL metadata inspection |
| `PORT` | `8080` | Web server port |

## Local Development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
DOWNLOAD_DIR=./downloads DATA_DIR=./data uvicorn app.main:get_default_app --factory --reload --port 8080
```

Run tests:

```bash
pytest
```

## Security Note

This app does not include built-in user authentication. Run it on a trusted local network or place it behind a reverse proxy with authentication (such as Authelia, Authentik, Caddy, or Nginx) if exposing it beyond your LAN.
