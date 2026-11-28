(() => {
  "use strict";

  // Shared microphone capture + transcription helper. The audio is decoded and
  // recognized on the server by GigaAM v3, not by the browser Speech API.
  const DEFAULT_ENDPOINT = "/api/v1/transcribe";
  const MIME_TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];

  function tagged(message, code) {
    return Object.assign(new Error(message), { code });
  }

  function supported() {
    return Boolean(globalThis.navigator?.mediaDevices?.getUserMedia)
      && typeof globalThis.MediaRecorder === "function";
  }

  function pickMimeType() {
    if (typeof MediaRecorder.isTypeSupported !== "function") return "";
    return MIME_TYPES.find((type) => MediaRecorder.isTypeSupported(type)) || "";
  }

  class Recorder {
    constructor() {
      this.stream = null;
      this.recorder = null;
      this.chunks = [];
      this.timer = null;
      this.resolve = null;
      this.reject = null;
      this.cancelled = false;
      this.audioCtx = null;
      this.meterFrame = null;
      this.meterActive = false;
    }

    startMeter(stream, onLevel) {
      const AudioContext = globalThis.AudioContext || globalThis.webkitAudioContext;
      if (!onLevel || typeof AudioContext !== "function") return;
      try {
        const ctx = new AudioContext();
        const source = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = 0.8;
        source.connect(analyser);
        const samples = new Uint8Array(analyser.fftSize);
        const slow = matchMedia("(prefers-reduced-motion: reduce)").matches;
        let last = 0;
        this.audioCtx = ctx;
        this.meterActive = true;
        const tick = (now) => {
          if (!this.meterActive) return;
          if (now - last >= (slow ? 250 : 33)) {
            last = now;
            analyser.getByteTimeDomainData(samples);
            let sum = 0;
            for (const sample of samples) {
              const value = (sample - 128) / 128;
              sum += value * value;
            }
            onLevel(Math.min(1, Math.sqrt(sum / samples.length) * 4));
          }
          this.meterFrame = requestAnimationFrame(tick);
        };
        this.meterFrame = requestAnimationFrame(tick);
      } catch {
        // A level meter is optional; recording must still work.
      }
    }

    start({ maxMs = 15000, onLevel } = {}) {
      if (!supported()) return Promise.reject(tagged("unsupported", "unsupported"));
      this.cancel();
      this.cancelled = false;
      return new Promise((resolve, reject) => {
        navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true },
          video: false,
        }).then((stream) => {
          if (this.cancelled) {
            stream.getTracks().forEach((track) => track.stop());
            reject(tagged("aborted", "aborted"));
            return;
          }
          const mimeType = pickMimeType();
          const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
          this.stream = stream;
          this.startMeter(stream, onLevel);
          this.recorder = recorder;
          this.chunks = [];
          this.resolve = resolve;
          this.reject = reject;
          recorder.ondataavailable = (event) => {
            if (event.data && event.data.size) this.chunks.push(event.data);
          };
          recorder.onstop = () => {
            const blob = new Blob(this.chunks, { type: recorder.mimeType || mimeType || "audio/webm" });
            const done = this.resolve;
            const fail = this.reject;
            this.cleanup();
            if (!blob.size) fail?.(tagged("no speech", "no-speech"));
            else done?.(blob);
          };
          recorder.onerror = (event) => {
            const fail = this.reject;
            this.cleanup();
            fail?.(event.error || tagged("recording failed", "recording"));
          };
          recorder.start(200);
          this.timer = setTimeout(() => this.stop(), maxMs);
        }).catch((error) => {
          const code = error?.name === "NotAllowedError" || error?.name === "SecurityError"
            ? "not-allowed" : error?.name === "NotFoundError" ? "audio-capture" : "recording";
          reject(tagged(error?.message || "microphone unavailable", code));
        });
      });
    }

    stop() {
      clearTimeout(this.timer);
      this.timer = null;
      if (this.recorder && this.recorder.state !== "inactive") this.recorder.stop();
    }

    cancel() {
      this.cancelled = true;
      clearTimeout(this.timer);
      const fail = this.reject;
      this.cleanup();
      fail?.(tagged("aborted", "aborted"));
    }

    cleanup() {
      clearTimeout(this.timer);
      this.timer = null;
      this.meterActive = false;
      if (this.meterFrame) cancelAnimationFrame(this.meterFrame);
      this.meterFrame = null;
      this.audioCtx?.close().catch(() => {});
      this.audioCtx = null;
      this.stream?.getTracks().forEach((track) => track.stop());
      this.stream = null;
      this.recorder = null;
      this.chunks = [];
      this.resolve = null;
      this.reject = null;
      this.cancelled = false;
    }
  }

  async function transcribe(blob, { endpoint = DEFAULT_ENDPOINT, signal } = {}) {
    const form = new FormData();
    form.append("file", blob, "voice.webm");
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 45000);
    if (signal) signal.addEventListener("abort", () => controller.abort(), { once: true });
    try {
      const response = await fetch(endpoint, {
        method: "POST", body: form, credentials: "same-origin",
        cache: "no-store", signal: controller.signal,
      });
      if (!response.ok) {
        throw tagged("transcription failed", response.status === 413 ? "too-large" : "service");
      }
      const data = await response.json().catch(() => null);
      const text = typeof data?.text === "string" ? data.text.trim().slice(0, 1000) : "";
      if (!text) throw tagged("empty transcript", "no-speech");
      return text;
    } catch (error) {
      if (controller.signal.aborted && error?.name !== "AbortError") {
        throw tagged("transcription timed out", "service");
      }
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }

  globalThis.SoftlineVoice = { supported, Recorder, transcribe, DEFAULT_ENDPOINT };
})();
