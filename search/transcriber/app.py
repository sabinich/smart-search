"""Small HTTP transcriber for the Forge storefront (GigaAM v3 CTC, ONNX INT8, CPU).

Accepts an uploaded audio blob from MediaRecorder, decodes it to 16 kHz mono
with ffmpeg and recognizes it with onnx-asr. The model is baked into the image
so the internal ``app`` Docker network does not need internet access.
"""

import asyncio
import logging
import os
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
import onnx_asr
import onnxruntime as ort
from fastapi import FastAPI, File, HTTPException, UploadFile

MODEL = os.getenv("GIGAAM_MODEL", "gigaam-v3-ctc")
MODEL_DIR = Path(os.getenv("GIGAAM_MODEL_DIR", "/models/gigaam-v3-ctc"))
MAX_BYTES = 6 * 1024 * 1024
MAX_SECONDS = 25
SAMPLE_RATE = 16_000
THREADS = max(1, int(os.getenv("OMP_NUM_THREADS", "2")))

log = logging.getLogger("gigaam-stt")
model = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global model
    options = ort.SessionOptions()
    options.intra_op_num_threads = THREADS
    options.inter_op_num_threads = 1
    log.info("Loading %s from %s (int8, CPU)", MODEL, MODEL_DIR)
    model = onnx_asr.load_model(
        MODEL,
        str(MODEL_DIR),
        quantization="int8",
        providers=["CPUExecutionProvider"],
        sess_options=options,
    )
    yield


app = FastAPI(title="GigaAM v3 STT", docs_url=None, redoc_url=None, lifespan=lifespan)


def decode(data: bytes) -> np.ndarray:
    """Decode any ffmpeg-supported container into 16 kHz mono float32."""
    result = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-loglevel", "error", "-threads", "1",
            "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-acodec", "pcm_s16le",
            "-ar", str(SAMPLE_RATE), "pipe:1",
        ],
        input=data,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError("ffmpeg failed to decode audio")
    audio = np.frombuffer(result.stdout, dtype="<i2").astype(np.float32) / 32768.0
    if not audio.size:
        raise ValueError("empty audio")
    return audio[: SAMPLE_RATE * MAX_SECONDS]


@app.get("/health")
def health():
    return {"status": "ok", "model": MODEL, "ready": model is not None}


@app.post("/transcribe")
async def transcribe(file: UploadFile = File(...)):
    if model is None:
        raise HTTPException(503, "model is still loading")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "audio is too large")
    if not data:
        raise HTTPException(400, "empty audio")
    try:
        audio = await asyncio.to_thread(decode, data)
    except (ValueError, subprocess.TimeoutExpired, OSError):
        raise HTTPException(400, "invalid audio") from None
    text = await asyncio.to_thread(model.recognize, audio)
    return {"text": str(text).strip()[:1000], "model": MODEL}
