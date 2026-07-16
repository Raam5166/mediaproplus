# MediaPro Plus

**PWA** media toolkit: install on Android / iPhone, stream downloads **straight to the device**, and **do not keep files permanently on the server**.

Built for personal + shared use, and ready for free hosts like **Render.com**.

---

## What’s different from classic MediaPro

| Classic MediaPro | MediaPro Plus |
|------------------|---------------|
| Saves to `downloads/` folders | Ephemeral temp only |
| Library of server files | No server library |
| Local Windows focus | PWA + mobile + free hosting |
| Whisper large-v3 default | Whisper **off** by default (free tier safe) |

### Flow

1. You paste a link → server prepares media in a **temp folder**  
2. You get a **one-time** `/api/file/<token>` link  
3. Browser saves the file **to your phone/PC**  
4. Temp file is **deleted** after stream (or after TTL ~10 min)

---

## Project structure

```
mediaproplus/
├── app.py                 # Flask API + streaming
├── requirements.txt
├── Procfile               # Gunicorn (Render)
├── render.yaml            # Render blueprint
├── .env.example
├── run.ps1 / run.bat
├── templates/index.html
└── static/
    ├── manifest.json
    ├── sw.js              # also served as /sw.js
    ├── css/style.css
    ├── js/app.js
    └── icons/icon-192.png, icon-512.png
```

---

## Local testing (Windows)

### 1. Prerequisites

- Python **3.10+**
- **FFmpeg** on PATH (`winget install FFmpeg`)

### 2. Run

```powershell
cd C:\Users\aman0\Music\mediaproplus
.\run.ps1
```

Or:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

### 3. Open

- PC: **http://127.0.0.1:5000**
- Phone (same Wi‑Fi): **http://YOUR_PC_IP:5000**  
  (find IP: `ipconfig` → IPv4)

### 4. Install as PWA

| Device | Steps |
|--------|--------|
| **Android** | Chrome → ⋮ → **Install app** / Add to Home screen |
| **iPhone** | **Safari** (required) → Share → **Add to Home Screen** |
| **Desktop** | Chrome/Edge install icon in address bar |

### 5. Smoke checks

1. Paste a YouTube URL → **Prepare & download** → file should hit your Downloads folder  
2. Refresh offline shell: UI still loads (cached); API needs network  
3. DevTools → Application → Manifest + Service Worker should be registered  

> **HTTPS note:** iOS “Add to Home Screen” works best over **HTTPS** (or localhost). For pure LAN HTTP, Android is more flexible than iPhone.

---

## Environment variables

| Variable | Default | Meaning |
|----------|---------|---------|
| `PORT` | `5000` | HTTP port (Render sets this) |
| `HOST` | `0.0.0.0` | Bind address |
| `MEDIAPRO_SECRET` | random | Flask secret |
| `MEDIAPRO_TMP` | system temp | Temp root |
| `TOKEN_TTL_SEC` | `600` | One-time link lifetime |
| `ENABLE_WHISPER` | `0` | `1` to enable Whisper |
| `WHISPER_MODEL` | `base` | tiny/base/small… |
| `MAX_UPLOAD_MB` | `100` | Upload size limit |
| `FLASK_DEBUG` | `0` | Dev reload |

Copy `.env.example` → `.env` for local overrides.

---

## Deploy on Render.com (free)

### Important limits (free tier)

- **No GPU** — keep `ENABLE_WHISPER=0`
- **Request timeouts** — long 4K / big profile ZIPs may fail; prefer 720p/1080p and small max items
- **Ephemeral disk** — perfect for stream mode (we already delete temps)
- **FFmpeg** — required for MP3/trim/merge. Free native Python images may **not** include FFmpeg; options:
  - Use a **Docker** deploy with `ffmpeg` installed, or  
  - A host that provides FFmpeg in the buildpack

### Steps

1. Push this folder to a **GitHub** repo.  
2. [Render Dashboard](https://dashboard.render.com) → **New** → **Web Service**.  
3. Connect the repo.  
4. Settings:
   - **Runtime:** Python  
   - **Build:** `pip install -r requirements.txt`  
   - **Start:** `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 300`  
5. Environment:
   - `MEDIAPRO_SECRET` = random string  
   - `ENABLE_WHISPER` = `0`  
   - `TOKEN_TTL_SEC` = `600`  
6. Deploy → open `https://your-service.onrender.com`  
7. On phone: open HTTPS URL → **Install / Add to Home Screen**.

Or use **Blueprint**: New → Blueprint → select `render.yaml`.

### Optional Docker (with FFmpeg)

If native Render lacks FFmpeg, add a `Dockerfile`:

```dockerfile
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 300
```

---

## API overview

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/` | PWA UI |
| GET | `/health` | Status |
| GET | `/sw.js` | Service worker |
| GET | `/manifest.webmanifest` | PWA manifest |
| POST | `/api/detect` | Platform detect |
| POST | `/api/info` | Metadata |
| POST | `/api/prepare` | Prepare media / transcript / thumb → one-time URL |
| GET | `/api/file/<token>` | **Stream file once**, then delete |
| POST | `/api/instagram/single` | Single IG media → stream URL |
| POST | `/api/instagram/profile` | Profile ZIP → stream URL |
| POST | `/api/transcript/upload` | Upload file for Whisper (if enabled) |

---

## Legal / safety

- Personal use only. Respect copyright and site Terms of Service.  
- Do not expose an open downloader on the public internet without auth.  
- For shared friends/family, put **Basic Auth** or a secret path in front (Cloudflare Access, etc.).

---

## Troubleshooting

| Issue | Fix |
|-------|-----|
| Install not offered | Need HTTPS (or localhost); use Chrome/Safari |
| Download starts then 410 | Link already used or expired — prepare again |
| MP3/trim fails | Install FFmpeg |
| Whisper errors on Render | Keep `ENABLE_WHISPER=0` or use a larger paid plan + `faster-whisper` |
| Free host spins down | First request is slow after idle — normal on free tiers |

---

**MediaPro Plus** — installable, mobile-first, stream-to-device, free-host friendly.
