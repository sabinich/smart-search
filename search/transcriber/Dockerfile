FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    OMP_NUM_THREADS=2

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --disable-pip-version-check \
      "onnx-asr[cpu,hub]" \
      "fastapi>=0.115,<1" \
      "uvicorn[standard]>=0.30,<1" \
      python-multipart

# Bake the smallest GigaAM v3 model (CTC, int8) into the image. The internal
# Docker network is isolated, so no model is downloaded at container startup.
RUN python -c 'import onnx_asr; onnx_asr.load_model("gigaam-v3-ctc", "/models/gigaam-v3-ctc", quantization="int8", providers=["CPUExecutionProvider"])'

COPY app.py /app/app.py
WORKDIR /app
EXPOSE 9877

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "9877", "--workers", "1", "--log-level", "warning"]
