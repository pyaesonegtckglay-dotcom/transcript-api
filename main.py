"""
Transcript API
==============

A small FastAPI service that:
  1. Downloads a video/audio from a URL with yt-dlp
  2. Extracts the audio track with ffmpeg (via yt-dlp postprocessor)
  3. Transcribes the audio with faster-whisper
  4. Returns the transcript as JSON

Designed to be called from an n8n "HTTP Request" node.

Endpoints
---------
GET  /                -> service info
GET  /health          -> health check (used by Render + n8n to verify the
                          service is awake before sending a real job)
POST /transcript      -> { "url": "<video url>", "language": "en" (optional),
                            "model_size": "base" (optional),
                            "task": "transcribe" | "translate" (optional) }
                         returns transcript text + segments with timestamps
"""

import os
import shutil
import tempfile
import time
import uuid
from typing import Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

app = FastAPI(
    title="Transcript API",
    description="yt-dlp + ffmpeg + faster-whisper video/audio transcription service",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
DEFAULT_MODEL_SIZE = os.environ.get("WHISPER_MODEL", "base")
COMPUTE_TYPE = os.environ.get("WHISPER_COMPUTE_TYPE", "int8")
API_KEY = os.environ.get("API_KEY", "")  # optional shared-secret for n8n

# faster-whisper models are lazily loaded & cached per model_size
_MODEL_CACHE = {}


def get_model(model_size: str):
    from faster_whisper import WhisperModel

    if model_size not in _MODEL_CACHE:
        _MODEL_CACHE[model_size] = WhisperModel(
            model_size, device="cpu", compute_type=COMPUTE_TYPE
        )
    return _MODEL_CACHE[model_size]


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class TranscriptRequest(BaseModel):
    url: str = Field(..., description="Video or audio URL (YouTube, TikTok, direct file, etc.)")
    language: Optional[str] = Field(
        default=None, description="Force source language (e.g. 'en'). Auto-detected if omitted."
    )
    model_size: Optional[str] = Field(
        default=None, description="tiny | base | small | medium | large-v3 (default: base)"
    )
    task: Optional[str] = Field(
        default="transcribe", description="'transcribe' or 'translate' (to English)"
    )


class SegmentOut(BaseModel):
    start: float
    end: float
    text: str


class TranscriptResponse(BaseModel):
    url: str
    language: str
    duration: float
    text: str
    segments: list[SegmentOut]
    model_size: str
    processing_time_seconds: float


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def download_audio(url: str, workdir: str) -> str:
    """Download best audio from `url` into `workdir`, converted to wav via ffmpeg.
    Returns the absolute path to the resulting audio file."""
    import yt_dlp

    out_template = os.path.join(workdir, "audio.%(ext)s")
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": out_template,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "wav",
                "preferredquality": "192",
            }
        ],
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])

    wav_path = os.path.join(workdir, "audio.wav")
    if not os.path.exists(wav_path):
        # fall back: find any file yt-dlp produced
        for f in os.listdir(workdir):
            if f.startswith("audio."):
                wav_path = os.path.join(workdir, f)
                break
    if not os.path.exists(wav_path):
        raise RuntimeError("yt-dlp/ffmpeg failed to produce an audio file")
    return wav_path


def require_api_key(provided: Optional[str]):
    if API_KEY and provided != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.get("/")
def root():
    return {
        "service": "transcript-api",
        "status": "ok",
        "endpoints": {
            "health": "GET /health",
            "transcript": "POST /transcript",
        },
        "default_model": DEFAULT_MODEL_SIZE,
    }


@app.get("/health")
def health():
    return {"status": "healthy", "timestamp": time.time()}


@app.post("/transcript", response_model=TranscriptResponse)
def transcript(req: TranscriptRequest, x_api_key: Optional[str] = Header(default=None)):
    require_api_key(x_api_key)

    if not req.url:
        raise HTTPException(status_code=400, detail="'url' is required")

    model_size = req.model_size or DEFAULT_MODEL_SIZE
    workdir = tempfile.mkdtemp(prefix=f"tr_{uuid.uuid4().hex[:8]}_")
    start_time = time.time()

    try:
        audio_path = download_audio(req.url, workdir)

        model = get_model(model_size)
        segments_gen, info = model.transcribe(
            audio_path,
            language=req.language,
            task=req.task or "transcribe",
            vad_filter=True,
        )

        segments = []
        full_text_parts = []
        for seg in segments_gen:
            segments.append(
                SegmentOut(start=seg.start, end=seg.end, text=seg.text.strip())
            )
            full_text_parts.append(seg.text.strip())

        elapsed = time.time() - start_time

        return TranscriptResponse(
            url=req.url,
            language=info.language,
            duration=info.duration,
            text=" ".join(full_text_parts).strip(),
            segments=segments,
            model_size=model_size,
            processing_time_seconds=round(elapsed, 2),
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Transcription failed: {exc}") from exc
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
