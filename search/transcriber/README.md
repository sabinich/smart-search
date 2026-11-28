# GigaAM v3 transcriber for Forge

Server-side speech recognition for the storefront search box and the configurator
brief field. The browser only records audio; recognition is done here.

- Model: `gigaam-v3-ctc` (the smallest GigaAM v3 ASR model) in ONNX INT8, ~225 MB.
- Runtime: `onnx-asr` + ONNX Runtime CPU, no PyTorch, ~320 MB RAM at inference.
- Input: any format ffmpeg understands (WebM/Opus from MediaRecorder, OGG, MP4, WAV).
- Endpoint: `POST /transcribe` with multipart field `file` → `{"text": "..."}`.
- Health: `GET /health`.
- Max upload: 6 MB; audio truncated to 25 seconds.

The weights are downloaded at image build time and baked into `/models/gigaam-v3-ctc`,
so the container runs on the internal `app` network without internet access.

## Deploy on Forge

Copy this directory to `/opt/forge-infra/transcriber/` and add the service to
`/opt/forge-infra/docker-compose.yml`:

```yaml
  transcriber:
    build:
      context: ./transcriber
    image: gigaam-transcribe:v3-ctc
    container_name: forge-transcriber
    restart: unless-stopped
    read_only: true
    cpus: 1.5
    mem_limit: 1200m
    security_opt: [no-new-privileges:true]
    cap_drop: [ALL]
    environment:
      OMP_NUM_THREADS: "2"
    tmpfs:
      - /tmp:rw,size=64m
    networks: [app]
    healthcheck:
      test: ["CMD", "python", "-c", "import json,urllib.request; assert json.load(urllib.request.urlopen(\"http://127.0.0.1:9877/health\",timeout=4))[\"ready\"]"]
      interval: 20s
      timeout: 8s
      start_period: 60s
      retries: 3
```

Add an upstream and an exact route to `nginx/nginx.conf` before `location /`:

```nginx
    upstream transcribe_app {
        server transcriber:9877;
    }
...
        location = /api/v1/transcribe {
            proxy_pass http://transcribe_app/transcribe;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
            client_max_body_size 8m;
            proxy_read_timeout 60s;
        }
```

Then:

```sh
cd /opt/forge-infra
docker compose build transcriber
docker compose up -d transcriber
docker compose exec -T nginx nginx -t && docker compose restart nginx
curl -fsS http://127.0.0.1/api/v1/transcribe -X POST -F file=@voice.webm
```

## Sources

- [GigaAM v3](https://github.com/salute-developers/GigaAM)
- [ONNX GigaAM v3 models](https://huggingface.co/istupakov/gigaam-v3-onnx)
- [onnx-asr](https://github.com/istupakov/onnx-asr)
