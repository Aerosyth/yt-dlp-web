from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app
from app.ytdlp_service import (
    PROGRESS_PREFIX,
    build_ytdlp_command,
    compute_format_selector,
    parse_progress_line,
    safe_resolve_in_dir,
    sanitize_subfolder,
    validate_url,
)


def make_test_app(tmp_path: Path):
    dl = tmp_path / "downloads"
    data = tmp_path / "data"
    cfg = Config(
        download_dir=dl,
        data_dir=data,
        max_concurrent=1,
        port=8080,
        host="127.0.0.1",
        default_output_template="%(title)s [%(id)s].%(ext)s",
        probe_timeout=30,
        max_log_lines=100,
        max_retries_hint="hint",
    )
    return create_app(cfg), dl, data


def test_url_validation():
    assert validate_url("https://example.com/watch?v=123") == "https://example.com/watch?v=123"
    assert validate_url("http://example.org/video.mp4") == "http://example.org/video.mp4"
    for bad in ("", "file:///etc/passwd", "javascript:alert(1)", "-o evil", "https://example.com/\nfoo"):
        with pytest.raises(ValueError):
            validate_url(bad)


def test_path_traversal_guards(tmp_path: Path):
    dl = tmp_path / "downloads"
    dl.mkdir()
    assert sanitize_subfolder(dl, "Music/Rock") == (dl / "Music" / "Rock").resolve()
    assert sanitize_subfolder(dl, "") == dl.resolve()
    for bad in ("../etc", "a/../../b", "/etc/passwd"):
        if bad.startswith("/"):
            continue
        with pytest.raises(ValueError):
            sanitize_subfolder(dl, bad)

    f = dl / "sample.mp4"
    f.write_bytes(b"ok")
    assert safe_resolve_in_dir(dl, "sample.mp4") == f.resolve()
    with pytest.raises(ValueError):
        safe_resolve_in_dir(dl, "../secret.txt")


def test_format_selector_and_command_build(tmp_path: Path):
    assert "height<=1080" in compute_format_selector("video", "1080", "mp4", None)
    assert compute_format_selector("audio", "best", "mp3", None) == "bestaudio/best"
    assert compute_format_selector("custom", "best", "mp4", "137+140") == "137+140"

    dl = tmp_path / "downloads"
    dl.mkdir()
    cookies = tmp_path / "cookies.txt"
    cmd = build_ytdlp_command(
        {
            "url": "https://example.com/video",
            "mode": "audio",
            "quality": "best",
            "container": "mp3",
            "embed_metadata": True,
            "embed_thumbnail": True,
            "no_playlist": True,
        },
        {"default_output_template": "%(title)s.%(ext)s"},
        dl,
        cookies,
    )
    assert "-x" in cmd
    assert "--audio-format" in cmd
    assert "mp3" in cmd
    assert cmd[-2] == "--"
    assert cmd[-1] == "https://example.com/video"


def test_parse_progress_line():
    line = (
        f'{PROGRESS_PREFIX}{{"status":"downloading","downloaded":512,"total":1024,'
        '"total_est":null,"speed":2048,"eta":15}'
    )
    parsed = parse_progress_line(line)
    assert parsed is not None
    assert parsed["progress"] == 50.0
    assert parsed["speed"] == "2.0 KiB/s"
    assert parsed["eta"] == "00:15"
    assert parse_progress_line("regular output line") is None


def test_api_smoke(tmp_path: Path):
    app, dl, _data = make_test_app(tmp_path)
    with TestClient(app) as client:
        # Index & health
        assert client.get("/").status_code == 200
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        # Settings round-trip
        s = client.put("/api/settings", json={"max_concurrent": 3, "default_quality": "1080"})
        assert s.status_code == 200
        assert s.json()["max_concurrent"] == 3
        assert s.json()["default_quality"] == "1080"

        # Reject invalid URL
        bad = client.post("/api/jobs", json={"url": "file:///etc/passwd"})
        assert bad.status_code == 400

        # Reject traversal in files API
        assert client.get("/api/files/download?path=../etc/passwd").status_code == 400

        # Files listing
        sample = dl / "hello.mp4"
        sample.write_bytes(b"12345")
        files_res = client.get("/api/files")
        assert files_res.status_code == 200
        assert files_res.json()["count"] == 1
        assert client.get("/api/files/download?path=hello.mp4").content == b"12345"

        # Delete file
        assert client.delete("/api/files?path=hello.mp4").status_code == 200
        assert client.get("/api/files").json()["count"] == 0
