from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    download_dir: Path
    data_dir: Path
    max_concurrent: int
    port: int
    host: str
    default_output_template: str
    probe_timeout: int
    max_log_lines: int
    max_retries_hint: str

    @property
    def db_path(self) -> Path:
        return self.data_dir / "ytdlp_web.db"

    @property
    def cookies_path(self) -> Path:
        return self.data_dir / "cookies.txt"


def load_config() -> Config:
    download_dir = Path(os.getenv("DOWNLOAD_DIR", "/downloads")).resolve()
    data_dir = Path(os.getenv("DATA_DIR", "/data")).resolve()
    max_concurrent_raw = int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "2"))
    max_concurrent = max(1, min(8, max_concurrent_raw))
    port = int(os.getenv("PORT", "8080"))
    host = os.getenv("HOST", "0.0.0.0")
    default_output_template = os.getenv(
        "DEFAULT_OUTPUT_TEMPLATE",
        "%(title)s [%(id)s].%(ext)s",
    )
    probe_timeout = max(10, int(os.getenv("PROBE_TIMEOUT", "60")))
    max_log_lines = max(50, int(os.getenv("MAX_LOG_LINES", "200")))

    return Config(
        download_dir=download_dir,
        data_dir=data_dir,
        max_concurrent=max_concurrent,
        port=port,
        host=host,
        default_output_template=default_output_template,
        probe_timeout=probe_timeout,
        max_log_lines=max_log_lines,
        max_retries_hint="Retry after updating yt-dlp or cookies if needed.",
    )
