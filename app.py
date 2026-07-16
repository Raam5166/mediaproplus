#!/usr/bin/env python3
"""
MediaPro Plus — PWA media toolkit with streaming downloads (no permanent storage).

- Progressive Web App (installable on Android / iPhone)
- yt-dlp downloads streamed to the client, temp files cleaned immediately
- Optional Whisper transcripts (disabled by default on free hosts)
- Render.com / free-tier friendly via env vars
"""

from __future__ import annotations

import atexit
import io
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    after_this_request,
    jsonify,
    render_template,
    request,
    send_file,
)
from werkzeug.utils import secure_filename
import yt_dlp

load_dotenv()

# ---------------------------------------------------------------------------
# Optional dependencies
# ---------------------------------------------------------------------------

try:
    from youtube_transcript_api import YouTubeTranscriptApi
    from youtube_transcript_api.formatters import SRTFormatter, WebVTTFormatter

    YT_TRANSCRIPT_OK = True
except ImportError:
    YT_TRANSCRIPT_OK = False

ENABLE_WHISPER = os.environ.get("ENABLE_WHISPER", "0").strip() in ("1", "true", "yes", "on")
WHISPER_MODEL_SIZE = os.environ.get("WHISPER_MODEL", "base").strip() or "base"
WHISPER_AVAILABLE = False
if ENABLE_WHISPER:
    try:
        from faster_whisper import WhisperModel

        WHISPER_AVAILABLE = True
    except ImportError:
        print("[MediaPro Plus] ENABLE_WHISPER=1 but faster-whisper not installed.")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
TMP_ROOT = Path(os.environ.get("MEDIAPRO_TMP", tempfile.gettempdir())) / "mediaproplus"
TMP_ROOT.mkdir(parents=True, exist_ok=True)

APP_SECRET = os.environ.get("MEDIAPRO_SECRET") or os.urandom(24).hex()
MAX_CONTENT = int(os.environ.get("MAX_UPLOAD_MB", "100")) * 1024 * 1024
TOKEN_TTL_SEC = int(os.environ.get("TOKEN_TTL_SEC", "600"))  # 10 minutes
PORT = int(os.environ.get("PORT", "5000"))
HOST = os.environ.get("HOST", "0.0.0.0")
DEBUG = os.environ.get("FLASK_DEBUG", "0") in ("1", "true", "yes")

app = Flask(__name__)
app.secret_key = APP_SECRET
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT

# One-time download tokens: token -> {path, filename, mimetype, created, delete_parent}
_tokens: dict[str, dict[str, Any]] = {}
_tokens_lock = threading.Lock()
_whisper_model: Optional[Any] = None

ALLOWED_UPLOAD_EXT = {
    ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus",
    ".webm", ".mp4", ".mkv", ".mov", ".avi",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def has_nvidia_gpu() -> bool:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return False
    try:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        r = subprocess.run([smi, "-L"], capture_output=True, text=True, timeout=6, creationflags=flags)
        return r.returncode == 0 and bool(r.stdout.strip())
    except Exception:
        return False


def get_whisper_model():
    global _whisper_model
    if not WHISPER_AVAILABLE:
        return None
    if _whisper_model is not None:
        return _whisper_model
    use_gpu = has_nvidia_gpu() and os.environ.get("WHISPER_DEVICE", "auto") != "cpu"
    device = "cuda" if use_gpu else "cpu"
    compute = "float16" if use_gpu else "int8"
    print(f"[MediaPro Plus] Loading Whisper {WHISPER_MODEL_SIZE} on {device}...")
    _whisper_model = WhisperModel(WHISPER_MODEL_SIZE, device=device, compute_type=compute)
    return _whisper_model


def detect_platform(url: str) -> str:
    u = (url or "").lower()
    if any(x in u for x in ("youtube.com", "youtu.be", "youtube-nocookie.com", "music.youtube.com")):
        return "youtube"
    if any(x in u for x in ("instagram.com", "instagr.am")):
        return "instagram"
    if any(x in u for x in ("facebook.com", "fb.watch", "fb.com")):
        return "facebook"
    if any(x in u for x in ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com")):
        return "tiktok"
    if any(x in u for x in ("twitter.com", "x.com", "t.co")):
        return "twitter"
    return "unknown"


def extract_youtube_id(url: str) -> Optional[str]:
    for pattern in (
        r"(?:v=|/v/|embed/|shorts/|live/)([0-9A-Za-z_-]{11})",
        r"(?:youtu\.be/)([0-9A-Za-z_-]{11})",
    ):
        m = re.search(pattern, url or "")
        if m:
            return m.group(1)
    return None


def extract_instagram_username(url: str) -> Optional[str]:
    clean = (url or "").split("?")[0].split("#")[0].rstrip("/")
    m = re.search(r"(?:instagram\.com|instagr\.am)/([A-Za-z0-9._]+)/?", clean, re.I)
    if not m:
        return None
    user = m.group(1)
    if user.lower() in {"p", "reel", "reels", "stories", "tv", "explore", "accounts"}:
        return None
    return user


def is_instagram_single(url: str) -> bool:
    lower = (url or "").lower()
    return any(x in lower for x in ("/p/", "/reel/", "/reels/", "/stories/", "/tv/"))


def parse_time(t: Optional[str]) -> float:
    if not t:
        return 0.0
    parts = str(t).strip().split(":")
    try:
        if len(parts) == 1:
            return float(parts[0])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except (ValueError, TypeError):
        return 0.0
    return 0.0


def format_timestamp(seconds: float, srt: bool = False) -> str:
    seconds = max(0.0, float(seconds or 0))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    out = f"{h:02d}:{m:02d}:{s:06.3f}"
    return out.replace(".", ",") if srt else out


def sanitize_filename(name: str, max_len: int = 120) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "file").strip(" .")
    return (cleaned or "file")[:max_len]


def quality_format(quality: str) -> str:
    q = (quality or "best").lower()
    mapping = {
        "best": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best",
        "4k": "bestvideo[height<=2160]+bestaudio/best[height<=2160]",
        "1080p": "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
        "720p": "bestvideo[height<=720]+bestaudio/best[height<=720]",
        "480p": "bestvideo[height<=480]+bestaudio/best[height<=480]",
        "360p": "bestvideo[height<=360]+bestaudio/best[height<=360]",
    }
    return mapping.get(q, mapping["best"])


def new_job_dir() -> Path:
    d = TMP_ROOT / uuid.uuid4().hex
    d.mkdir(parents=True, exist_ok=True)
    return d


def cleanup_path(path: Path) -> None:
    try:
        if path.is_file():
            path.unlink(missing_ok=True)
            parent = path.parent
            if parent.is_dir() and parent != TMP_ROOT and not any(parent.iterdir()):
                parent.rmdir()
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass


def register_token(path: Path, filename: str, mimetype: str = "application/octet-stream") -> str:
    token = uuid.uuid4().hex
    with _tokens_lock:
        _tokens[token] = {
            "path": str(path),
            "filename": filename,
            "mimetype": mimetype,
            "created": time.time(),
            "job_dir": str(path.parent) if path.parent != TMP_ROOT else None,
        }
    return token


def purge_expired_tokens() -> None:
    now = time.time()
    dead: list[str] = []
    with _tokens_lock:
        for tok, meta in list(_tokens.items()):
            if now - meta["created"] > TOKEN_TTL_SEC:
                dead.append(tok)
        for tok in dead:
            meta = _tokens.pop(tok, None)
            if meta:
                cleanup_path(Path(meta["path"]))
                if meta.get("job_dir"):
                    cleanup_path(Path(meta["job_dir"]))


def token_reaper() -> None:
    while True:
        time.sleep(60)
        try:
            purge_expired_tokens()
        except Exception:
            pass


_reaper = threading.Thread(target=token_reaper, daemon=True, name="token-reaper")
_reaper.start()


@atexit.register
def _wipe_tmp():
    shutil.rmtree(TMP_ROOT, ignore_errors=True)


def guess_mime(path: Path) -> str:
    ext = path.suffix.lower()
    return {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mkv": "video/x-matroska",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".wav": "audio/wav",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".txt": "text/plain; charset=utf-8",
        ".srt": "application/x-subrip",
        ".vtt": "text/vtt; charset=utf-8",
        ".zip": "application/zip",
    }.get(ext, "application/octet-stream")


def find_media_files(folder: Path) -> list[Path]:
    skip = {".part", ".ytdl", ".json", ".temp"}
    files = []
    for p in folder.rglob("*"):
        if p.is_file() and p.suffix.lower() not in skip and not p.name.startswith("."):
            files.append(p)
    return files


def ydl_download(
    url: str,
    out_dir: Path,
    *,
    quality: str = "best",
    audio_only: bool = False,
    noplaylist: bool = True,
    playlistend: Optional[int] = None,
    outtmpl: Optional[str] = None,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    template = outtmpl or str(out_dir / "%(title).100B [%(id)s].%(ext)s")
    opts: dict[str, Any] = {
        "outtmpl": template,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": noplaylist,
        "retries": 3,
        "fragment_retries": 3,
        "overwrites": True,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
            )
        },
    }
    if playlistend is not None:
        opts["playlistend"] = playlistend
        opts["ignoreerrors"] = True

    if audio_only:
        opts["format"] = "bestaudio/best/bestvideo+bestaudio/best"
        opts["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "320"}
        ]
    else:
        opts["format"] = quality_format(quality)
        opts["merge_output_format"] = "mp4"

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    return info or {}


def ffmpeg_trim(src: Path, dest: Path, start: Optional[str], end: Optional[str]) -> Path:
    if not has_ffmpeg():
        raise RuntimeError("FFmpeg required for trim. Install FFmpeg or omit start/end times.")
    ss = parse_time(start)
    ee = parse_time(end) if end else None
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    if ss > 0:
        cmd += ["-ss", str(ss)]
    if ee is not None and ee > ss:
        cmd += ["-t", str(ee - ss)]
    if dest.suffix.lower() == ".mp3":
        cmd += ["-vn", "-acodec", "libmp3lame", "-b:a", "320k", str(dest)]
    else:
        cmd += [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dest),
        ]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
    if r.returncode != 0 or not dest.exists():
        raise RuntimeError(f"Trim failed: {(r.stderr or '')[:300]}")
    return dest


def package_for_client(files: list[Path], job_dir: Path, zip_name: str = "media.zip") -> tuple[Path, str, str]:
    """Return single file or a zip of many files."""
    if not files:
        raise RuntimeError("No media file produced.")
    if len(files) == 1:
        p = files[0]
        return p, p.name, guess_mime(p)
    zpath = job_dir / zip_name
    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, arcname=f.name)
    return zpath, zip_name, "application/zip"


def content_disposition(filename: str) -> str:
    # RFC 5987 for unicode filenames
    ascii_name = re.sub(r"[^\x20-\x7e]", "_", filename) or "download.bin"
    utf8_name = quote(filename)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"


# ---------------------------------------------------------------------------
# Routes — pages & PWA
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html", app_name="MediaPro Plus")


@app.route("/health")
def health():
    return jsonify(
        {
            "status": "ok",
            "app": "MediaPro Plus",
            "ffmpeg": has_ffmpeg(),
            "whisper": WHISPER_AVAILABLE,
            "whisper_model": WHISPER_MODEL_SIZE if WHISPER_AVAILABLE else None,
            "gpu": has_nvidia_gpu(),
            "storage": "ephemeral-stream",
            "token_ttl_sec": TOKEN_TTL_SEC,
        }
    )


@app.route("/sw.js")
def service_worker():
    # Serve SW from root so scope covers entire origin
    return send_file(BASE_DIR / "static" / "sw.js", mimetype="application/javascript")


@app.route("/manifest.webmanifest")
@app.route("/manifest.json")
def manifest():
    return send_file(BASE_DIR / "static" / "manifest.json", mimetype="application/manifest+json")


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@app.route("/api/detect", methods=["POST"])
def api_detect():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"error": "No URL"}), 400
    platform = detect_platform(url)
    return jsonify(
        {
            "platform": platform,
            "video_id": extract_youtube_id(url) if platform == "youtube" else None,
            "supported": platform != "unknown",
        }
    )


@app.route("/api/info", methods=["POST"])
def api_info():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"error": "No URL"}), 400
    platform = detect_platform(url)
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}) as ydl:
            info = ydl.extract_info(url, download=False)
        return jsonify(
            {
                "success": True,
                "platform": platform,
                "title": info.get("title"),
                "uploader": info.get("uploader") or info.get("channel"),
                "duration": info.get("duration"),
                "thumbnail": info.get("thumbnail"),
                "view_count": info.get("view_count"),
                "id": info.get("id"),
            }
        )
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 400


@app.route("/api/prepare", methods=["POST"])
def api_prepare():
    """
    Download media to a temp dir and return a one-time streaming URL.
    Nothing is kept permanently — token expires and files are deleted after download or TTL.
    """
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    quality = (data.get("quality") or "best").strip()
    audio_only = bool(data.get("audio_only")) or quality == "audio" or data.get("type") == "audio"
    start_time = (data.get("start_time") or "").strip() or None
    end_time = (data.get("end_time") or "").strip() or None
    download_type = (data.get("type") or "video").strip().lower()

    if not url:
        return jsonify({"success": False, "error": "URL required"}), 400

    platform = detect_platform(url)
    if download_type == "thumbnail":
        return _prepare_thumbnail(url)
    if download_type == "transcript":
        return _prepare_transcript_url(
            url,
            lang=data.get("lang") or "auto",
            fmt=data.get("format") or "txt",
            mode=data.get("mode") or "auto",
        )

    if platform == "unknown":
        return jsonify({"success": False, "error": "Unsupported platform"}), 400

    job = new_job_dir()
    try:
        if audio_only and not has_ffmpeg():
            cleanup_path(job)
            return jsonify({"success": False, "error": "FFmpeg required for MP3 extraction"}), 500

        info = ydl_download(url, job, quality=quality, audio_only=audio_only, noplaylist=True)
        files = find_media_files(job)
        # Prefer non-image
        media = [f for f in files if f.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".vtt", ".srt")]
        if not media:
            media = files

        title = sanitize_filename((info or {}).get("title") or "media")
        vid = (info or {}).get("id") or "file"

        if start_time or end_time:
            if not media:
                raise RuntimeError("Nothing to trim")
            src = media[0]
            ext = ".mp3" if audio_only or src.suffix.lower() == ".mp3" else ".mp4"
            dest = job / f"{title}_{vid}_trim{ext}"
            ffmpeg_trim(src, dest, start_time, end_time)
            # remove originals larger than trim result if different
            for f in list(media):
                if f.resolve() != dest.resolve():
                    f.unlink(missing_ok=True)
            media = [dest]

        path, filename, mime = package_for_client(media, job, zip_name=f"{title}.zip")
        # Prefer friendly names
        if path.suffix.lower() == ".mp3":
            filename = f"{title}.mp3"
        elif path.suffix.lower() == ".mp4":
            filename = f"{title}.mp4"

        token = register_token(path, filename, mime)
        return jsonify(
            {
                "success": True,
                "message": "Ready — file will stream to your device (not stored on server).",
                "platform": platform,
                "title": (info or {}).get("title"),
                "filename": filename,
                "filesize": path.stat().st_size if path.exists() else None,
                "download_url": f"/api/file/{token}",
                "expires_in": TOKEN_TTL_SEC,
                "trimmed": bool(start_time or end_time),
            }
        )
    except Exception as exc:
        cleanup_path(job)
        return jsonify({"success": False, "error": str(exc)}), 500


@app.route("/api/file/<token>", methods=["GET"])
def api_file(token: str):
    """Stream a prepared file once, then delete temp data."""
    purge_expired_tokens()
    with _tokens_lock:
        meta = _tokens.pop(token, None)

    if not meta:
        return jsonify({"error": "Link expired or already used. Prepare the download again."}), 410

    path = Path(meta["path"])
    if not path.exists():
        if meta.get("job_dir"):
            cleanup_path(Path(meta["job_dir"]))
        return jsonify({"error": "File missing"}), 404

    filename = meta["filename"]
    mimetype = meta["mimetype"]
    job_dir = meta.get("job_dir")

    @after_this_request
    def _cleanup(response):
        try:
            cleanup_path(path)
            if job_dir:
                cleanup_path(Path(job_dir))
        except Exception:
            pass
        return response

    # Stream in chunks — friendly for mobile
    def generate():
        try:
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(256 * 1024)
                    if not chunk:
                        break
                    yield chunk
        finally:
            cleanup_path(path)
            if job_dir:
                cleanup_path(Path(job_dir))

    return Response(
        generate(),
        mimetype=mimetype,
        headers={
            "Content-Disposition": content_disposition(filename),
            "Content-Length": str(path.stat().st_size),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _prepare_thumbnail(url: str):
    job = new_job_dir()
    try:
        ytid = extract_youtube_id(url)
        title = "thumbnail"
        out = None

        if ytid:
            import requests

            for cand in (
                f"https://i.ytimg.com/vi/{ytid}/maxresdefault.jpg",
                f"https://i.ytimg.com/vi/{ytid}/sddefault.jpg",
                f"https://i.ytimg.com/vi/{ytid}/hqdefault.jpg",
            ):
                r = requests.get(cand, timeout=15)
                if r.status_code == 200 and len(r.content) > 5000:
                    out = job / f"thumb_{ytid}.jpg"
                    out.write_bytes(r.content)
                    title = f"thumb_{ytid}"
                    break

        if out is None:
            with yt_dlp.YoutubeDL(
                {
                    "quiet": True,
                    "skip_download": True,
                    "writethumbnail": True,
                    "outtmpl": str(job / "%(title).80B [%(id)s]"),
                }
            ) as ydl:
                info = ydl.extract_info(url, download=True)
            title = sanitize_filename((info or {}).get("title") or "thumbnail")
            files = find_media_files(job)
            imgs = [f for f in files if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
            if not imgs and (info or {}).get("thumbnail"):
                import requests

                r = requests.get(info["thumbnail"], timeout=20)
                r.raise_for_status()
                out = job / f"{title}.jpg"
                out.write_bytes(r.content)
            elif imgs:
                out = imgs[0]
            else:
                raise RuntimeError("No thumbnail found")

        token = register_token(out, out.name, guess_mime(out))
        return jsonify(
            {
                "success": True,
                "title": title,
                "filename": out.name,
                "download_url": f"/api/file/{token}",
                "preview_url": f"/api/file/{token}",  # one-time — client should download not preview twice
                "expires_in": TOKEN_TTL_SEC,
            }
        )
    except Exception as exc:
        cleanup_path(job)
        return jsonify({"success": False, "error": str(exc)}), 500


def _prepare_transcript_url(url: str, lang: str = "auto", fmt: str = "txt", mode: str = "auto"):
    platform = detect_platform(url)
    video_id = extract_youtube_id(url)
    fmt = (fmt or "txt").lower()
    lang = (lang or "auto").lower()
    mode = (mode or "auto").lower()

    # Official YouTube captions (no heavy server storage)
    if mode in ("official", "auto") and platform == "youtube" and video_id and YT_TRANSCRIPT_OK:
        try:
            content, language = _official_captions(video_id, lang, fmt)
            job = new_job_dir()
            path = job / f"transcript_{video_id}.{fmt if fmt != 'txt' else 'txt'}"
            path.write_text(content, encoding="utf-8")
            token = register_token(path, path.name, guess_mime(path))
            preview = content if len(content) <= 4000 else content[:4000] + "\n..."
            return jsonify(
                {
                    "success": True,
                    "source": "youtube_official",
                    "platform": "youtube",
                    "language": language,
                    "text": preview,
                    "full_text": content,
                    "filename": path.name,
                    "download_url": f"/api/file/{token}",
                    "format": fmt,
                    "expires_in": TOKEN_TTL_SEC,
                }
            )
        except Exception as exc:
            if mode == "official":
                return jsonify({"success": False, "error": f"Captions unavailable: {exc}"}), 400

    if mode == "official":
        return jsonify({"success": False, "error": "Official captions only for YouTube."}), 400

    if not WHISPER_AVAILABLE:
        return jsonify(
            {
                "success": False,
                "error": (
                    "Whisper is disabled on this host. "
                    "Set ENABLE_WHISPER=1 and install faster-whisper, "
                    "or use YouTube official captions."
                ),
            }
        ), 503

    job = new_job_dir()
    try:
        info = ydl_download(url, job, audio_only=True, noplaylist=True)
        files = find_media_files(job)
        audio = next((f for f in files if f.suffix.lower() in (".mp3", ".m4a", ".wav", ".webm", ".opus")), None)
        if not audio and files:
            audio = files[0]
        if not audio:
            raise RuntimeError("Could not fetch audio for transcription")

        content, language, lang_prob = _whisper_file(audio, lang, fmt)
        out = job / f"whisper_{sanitize_filename(str((info or {}).get('id') or 'audio'))}.{fmt}"
        out.write_text(content, encoding="utf-8")
        # remove bulky media after transcript
        for f in files:
            if f.resolve() != out.resolve():
                f.unlink(missing_ok=True)

        token = register_token(out, out.name, guess_mime(out))
        preview = content if len(content) <= 4000 else content[:4000] + "\n..."
        return jsonify(
            {
                "success": True,
                "source": f"whisper_local ({platform})",
                "platform": platform,
                "language": language,
                "language_probability": lang_prob,
                "text": preview,
                "full_text": content,
                "filename": out.name,
                "download_url": f"/api/file/{token}",
                "format": fmt,
                "title": (info or {}).get("title"),
                "expires_in": TOKEN_TTL_SEC,
            }
        )
    except Exception as exc:
        cleanup_path(job)
        return jsonify({"success": False, "error": str(exc)}), 500


def _official_captions(video_id: str, lang: str, fmt: str) -> tuple[str, str]:
    api = YouTubeTranscriptApi()
    tlist = api.list(video_id)
    preferred = ["en", "hi", "pa"] if lang in ("auto", "") else [lang, "en"]
    transcript = None
    try:
        transcript = tlist.find_transcript(preferred)
    except Exception:
        try:
            transcript = tlist.find_generated_transcript(preferred)
        except Exception:
            transcript = list(tlist)[0]

    fetched = transcript.fetch()
    snippets = []
    for item in fetched:
        start = getattr(item, "start", None) or 0
        duration = getattr(item, "duration", None) or 0
        text = getattr(item, "text", None) or ""
        if isinstance(item, dict):
            start = item.get("start", 0)
            duration = item.get("duration", 0)
            text = item.get("text", "")
        snippets.append({"start": float(start), "duration": float(duration), "text": str(text).strip()})

    lang_code = getattr(transcript, "language_code", lang)
    if fmt == "srt":
        content = SRTFormatter().format_transcript(snippets)
    elif fmt == "vtt":
        content = WebVTTFormatter().format_transcript(snippets)
    else:
        lines = []
        for s in snippets:
            lines.append(
                f"[{format_timestamp(s['start'])} --> {format_timestamp(s['start'] + s['duration'])}] {s['text']}"
            )
        content = "\n".join(lines)
    return content, lang_code


def _whisper_file(path: Path, lang: str, fmt: str) -> tuple[str, str, float]:
    model = get_whisper_model()
    if model is None:
        raise RuntimeError("Whisper model unavailable")
    language = None if lang in ("auto", "", "none") else lang
    segments, winfo = model.transcribe(str(path), language=language, beam_size=5, vad_filter=True)
    segs = list(segments)
    detected = getattr(winfo, "language", language or "unknown")
    prob = float(getattr(winfo, "language_probability", 0) or 0)

    txt, srt, vtt = [], [], ["WEBVTT", ""]
    for i, seg in enumerate(segs, 1):
        text = (seg.text or "").strip()
        txt.append(f"[{format_timestamp(seg.start)} --> {format_timestamp(seg.end)}] {text}")
        srt.append(
            f"{i}\n{format_timestamp(seg.start, True)} --> {format_timestamp(seg.end, True)}\n{text}\n"
        )
        vtt.append(f"{format_timestamp(seg.start)} --> {format_timestamp(seg.end)}\n{text}\n")

    if fmt == "srt":
        return "\n".join(srt), detected, prob
    if fmt == "vtt":
        return "\n".join(vtt), detected, prob
    return "\n".join(txt), detected, prob


@app.route("/api/transcript/upload", methods=["POST"])
def api_transcript_upload():
    if not WHISPER_AVAILABLE:
        return jsonify(
            {
                "success": False,
                "error": "Whisper disabled. Set ENABLE_WHISPER=1 for local/server transcription.",
            }
        ), 503

    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"success": False, "error": "No file"}), 400

    lang = (request.form.get("lang") or "auto").strip()
    fmt = (request.form.get("format") or "txt").strip().lower()
    original = secure_filename(f.filename)
    ext = Path(original).suffix.lower()
    if ext not in ALLOWED_UPLOAD_EXT:
        return jsonify({"success": False, "error": f"Unsupported type {ext}"}), 400

    job = new_job_dir()
    try:
        src = job / original
        f.save(src)
        content, language, prob = _whisper_file(src, lang, fmt)
        out = job / f"upload_{Path(original).stem}.{fmt}"
        out.write_text(content, encoding="utf-8")
        src.unlink(missing_ok=True)
        token = register_token(out, out.name, guess_mime(out))
        preview = content if len(content) <= 4000 else content[:4000] + "\n..."
        return jsonify(
            {
                "success": True,
                "source": "whisper_upload",
                "uploaded_file": original,
                "language": language,
                "language_probability": round(prob, 3),
                "text": preview,
                "full_text": content,
                "filename": out.name,
                "download_url": f"/api/file/{token}",
                "format": fmt,
                "expires_in": TOKEN_TTL_SEC,
            }
        )
    except Exception as exc:
        cleanup_path(job)
        return jsonify({"success": False, "error": str(exc)}), 500


@app.route("/api/instagram/single", methods=["POST"])
def api_instagram_single():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url or "instagram" not in url.lower():
        return jsonify({"success": False, "error": "Instagram media URL required"}), 400

    job = new_job_dir()
    try:
        info = ydl_download(url, job, noplaylist=True)
        files = find_media_files(job)
        media = [f for f in files if f.suffix.lower() not in (".jpg", ".json")]
        if not media:
            media = files
        title = sanitize_filename((info or {}).get("title") or "instagram")
        path, filename, mime = package_for_client(media, job, zip_name=f"{title}.zip")
        token = register_token(path, filename, mime)
        return jsonify(
            {
                "success": True,
                "message": "Ready to stream to your device",
                "title": (info or {}).get("title"),
                "uploader": (info or {}).get("uploader"),
                "filename": filename,
                "download_url": f"/api/file/{token}",
                "expires_in": TOKEN_TTL_SEC,
            }
        )
    except Exception as exc:
        cleanup_path(job)
        return jsonify({"success": False, "error": str(exc)}), 500


@app.route("/api/instagram/profile", methods=["POST"])
def api_instagram_profile():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    max_items = max(1, min(int(data.get("max_items") or 20), 50))
    include_posts = data.get("include_posts", True)
    include_reels = data.get("include_reels", True)

    if not url:
        return jsonify({"success": False, "error": "Profile URL required"}), 400
    if is_instagram_single(url):
        return jsonify({"success": False, "error": "Use single post/reel section for media links"}), 400

    username = extract_instagram_username(url)
    if not username:
        return jsonify({"success": False, "error": "Could not parse username"}), 400

    job = new_job_dir()
    try:
        targets = []
        if include_posts:
            targets.append(f"https://www.instagram.com/{username}/")
        if include_reels:
            targets.append(f"https://www.instagram.com/{username}/reels/")
        if not targets:
            targets.append(f"https://www.instagram.com/{username}/")

        budget = max(1, max_items // max(1, len(targets)))
        for feed in targets:
            try:
                ydl_download(
                    feed,
                    job,
                    noplaylist=False,
                    playlistend=budget,
                    outtmpl=str(job / "%(id)s.%(ext)s"),
                )
            except Exception:
                continue

        files = find_media_files(job)
        media = [f for f in files if f.suffix.lower() not in (".json",)]
        if not media:
            cleanup_path(job)
            return jsonify(
                {
                    "success": False,
                    "error": "No files fetched (private profile, rate limit, or blocked).",
                }
            ), 400

        path, filename, mime = package_for_client(media, job, zip_name=f"{username}_profile.zip")
        token = register_token(path, filename, mime)
        return jsonify(
            {
                "success": True,
                "message": f"Packaged {len(media)} items for @{username}",
                "uploader": username,
                "file_count": len(media),
                "filename": filename,
                "download_url": f"/api/file/{token}",
                "expires_in": TOKEN_TTL_SEC,
            }
        )
    except Exception as exc:
        cleanup_path(job)
        return jsonify({"success": False, "error": str(exc)}), 500


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=" * 64)
    print("  MediaPro Plus — PWA + Streaming Downloads")
    print("=" * 64)
    print(f"  Temp dir   : {TMP_ROOT}")
    print(f"  FFmpeg     : {has_ffmpeg()}")
    print(f"  Whisper    : {WHISPER_AVAILABLE} ({WHISPER_MODEL_SIZE})")
    print(f"  Storage    : ephemeral (stream only)")
    print(f"  Open       : http://127.0.0.1:{PORT}")
    print("=" * 64)
    app.run(host=HOST, port=PORT, debug=DEBUG, threaded=True)
