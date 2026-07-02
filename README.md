# Transcript API

A minimal FastAPI service for the pipeline:

```
N8N (Hugging Face) -> HTTP Request -> [this service on Render]
                                          |
                                yt-dlp -> ffmpeg -> faster-whisper
                                          |
                                     Transcript JSON
                                          |
                                     back to N8N
```

## Endpoints

- `GET /` — service info
- `GET /health` — health check
- `POST /transcript` — body: `{"url": "<video url>"}` → returns transcript JSON

### Request body

```json
{
  "url": "https://www.youtube.com/watch?v=XXXXXXXX",
  "language": "en",        // optional, auto-detected if omitted
  "model_size": "base",    // optional: tiny | base | small | medium | large-v3
  "task": "transcribe"     // optional: transcribe | translate
}
```

### Response

```json
{
  "url": "...",
  "language": "en",
  "duration": 123.4,
  "text": "full transcript text ...",
  "segments": [{"start": 0.0, "end": 3.2, "text": "..."}],
  "model_size": "base",
  "processing_time_seconds": 12.3
}
```

Optional auth: set the `API_KEY` env var on Render, then send header
`x-api-key: <value>` from n8n.

## Local run

```bash
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

## Deploy to Render

This repo includes `render.yaml` (Blueprint). Render's native Python
runtime already ships with `ffmpeg` preinstalled, so no Docker/Dockerfile
is required.

1. Push this folder to a GitHub repo.
2. In Render Dashboard → New → Blueprint → select the repo.
3. Render reads `render.yaml` and creates the `transcript-api` web service
   automatically (free plan).
4. Once live, your endpoint is `https://<service>.onrender.com/transcript`.

### n8n HTTP Request node config

- Method: `POST`
- URL: `https://<service>.onrender.com/transcript`
- Body: JSON `{"url": "{{ $json.videoUrl }}"}`
- (optional) Header `x-api-key: <your API_KEY>`

Note: the Render **free** plan spins down after inactivity, so the first
request after idle time can take ~30-60s to cold start. Call `GET /health`
first from n8n (with retry) if you need to "wake" the service before the
real transcript request.
