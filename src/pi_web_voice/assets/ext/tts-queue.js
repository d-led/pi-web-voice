  // Prefetched Local TTS Queue + Streaming PCM Replay + 10-Audio LRU Cache
  const REPLAY_CACHE_MAX = 10;
  const REPLAY_CACHE_MAX_ITEM_BYTES = 20 * 1024 * 1024;

  function buildWavBlobFromPcmChunks(chunks, totalBytes, sampleRate, channels, sampleWidth) {
    const header = new ArrayBuffer(44);
    const view = new DataView(header);
    const writeStr = (offset, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
    };
    const safeRate = Math.max(1, Number(sampleRate) || 22050);
    const safeCh = Math.max(1, Number(channels) || 1);
    const safeWidth = Math.max(1, Number(sampleWidth) || 2);
    const byteRate = safeRate * safeCh * safeWidth;
    const blockAlign = safeCh * safeWidth;
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + totalBytes, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true); // PCM
    view.setUint16(22, safeCh, true);
    view.setUint32(24, safeRate, true);
    view.setUint32(28, byteRate, true);
    view.setUint16(32, blockAlign, true);
    view.setUint16(34, safeWidth * 8, true);
    writeStr(36, "data");
    view.setUint32(40, totalBytes, true);
    return new Blob([header, ...chunks], { type: "audio/wav" });
  }

  function buildReplayCacheKey(text, config = {}) {
    const trimmed = String(text || "").trim();
    const voiceChoice = config.voiceChoice || "en";
    const engine = config.engine || "piper";
    return JSON.stringify([
      trimmed,
      voiceChoice,
      engine,
      config.enVoice || "",
      config.deVoice || "",
      config.ruVoice || "",
      voiceChoice === "auto" ? config.fallbackLang || "en" : "",
    ]);
  }

  class TtsQueue {
    constructor(onStatus, onPlaybackChange, onClear) {
      this._onStatus = onStatus || (() => {});
      this._onPlaybackChange = onPlaybackChange || (() => {});
      this._onClear = onClear || (() => {});
      this._queue = [];
      this._playing = false;
      this._muted = false;
      this._enabled = true;
      this._currentAudio = null;
      this._currentUrl = null;
      this._streamState = null;
      this._resolveCurrentPlay = null;
      this._controllers = new Set();
      this._replayCache = new Map();
      this._generation = 0;
      this._drainId = 0;
      this._fallbackLang = "en";
      this._voiceChoice = "en";
    }

    setConfig({ enabled, voiceChoice, fallbackLang }) {
      if (typeof enabled === "boolean") {
        this._enabled = enabled;
        if (!enabled) this.clear();
      }
      if (typeof voiceChoice === "string") this._voiceChoice = voiceChoice;
      if (typeof fallbackLang === "string" && fallbackLang) this._fallbackLang = fallbackLang;
    }

    get isPlaying() {
      if (!this._playing || this._muted) return false;
      if (this._currentAudio && !this._currentAudio.paused) return true;
      if (this._streamState && !this._streamState.cancelled) return true;
      return false;
    }

    get hasActiveOrQueued() {
      return this._playing || this._queue.length > 0;
    }

    get replayCacheSize() {
      return this._replayCache.size;
    }

    _getCachedReplay(key) {
      if (!key || !this._replayCache.has(key)) return null;
      const blob = this._replayCache.get(key);
      this._replayCache.delete(key);
      this._replayCache.set(key, blob);
      return blob;
    }

    _putCachedReplay(key, blob) {
      if (!key || !blob) return;
      if (typeof blob.size === "number" && blob.size > REPLAY_CACHE_MAX_ITEM_BYTES) return;
      if (this._replayCache.has(key)) {
        this._replayCache.delete(key);
      }
      this._replayCache.set(key, blob);
      while (this._replayCache.size > REPLAY_CACHE_MAX) {
        const oldestKey = this._replayCache.keys().next().value;
        this._replayCache.delete(oldestKey);
      }
    }

    enqueue(text, fallbackLang, { force = false } = {}) {
      if (!force && !this._enabled) return;
      const trimmed = String(text || "").trim();
      if (!trimmed) return;
      const item = {
        gen: this._generation,
        force,
        text: trimmed,
        blobPromise: this._fetchAudio(trimmed, fallbackLang || this._fallbackLang),
      };
      this._queue.push(item);
      this._onPlaybackChange();
      if (!this._playing && !this._muted) void this._drain();
    }

    replay(sentences, fallbackLang) {
      this.clear();
      for (const s of sentences || []) {
        this.enqueue(s, fallbackLang, { force: true });
      }
    }

    replayStream(text, fallbackLang, { cacheKey } = {}) {
      const trimmed = String(text || "").trim();
      if (!trimmed) return false;
      this.clear();
      const gen = this._generation;
      const drainId = ++this._drainId;
      this._playing = true;
      this._onPlaybackChange();

      const cached = this._getCachedReplay(cacheKey);
      if (cached) {
        void (async () => {
          try {
            await this._playBlob(cached, gen, true);
          } finally {
            if (this._drainId === drainId) {
              this._playing = false;
              this._onPlaybackChange();
              if (!this._muted && this._queue.length) void this._drain();
              else if (!this._muted) this._onStatus("Ready");
            }
          }
        })();
        return true;
      }

      const ctrl = typeof AbortController === "function" ? new AbortController() : null;
      if (ctrl) this._controllers.add(ctrl);
      this._onStatus("Synthesizing…");

      void (async () => {
        try {
          const res = await fetch("/wk/api/tts/stream", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            signal: ctrl ? ctrl.signal : undefined,
            body: JSON.stringify({
              text: trimmed,
              voice: this._voiceChoice,
              fallback_language: fallbackLang || this._fallbackLang,
            }),
          });
          if (gen !== this._generation || this._drainId !== drainId) return;
          if (res.status === 204 || !res.ok) return;
          const detected = res.headers?.get?.("X-Detected-Language");
          if (detected) this._fallbackLang = detected;

          const ct = String(res.headers?.get?.("Content-Type") || "").toLowerCase();
          const AudioCtx = window.AudioContext || window.webkitAudioContext;
          if (
            ct.includes("audio/pcm") &&
            res.body &&
            typeof res.body.getReader === "function" &&
            typeof AudioCtx === "function"
          ) {
            await this._streamPcmResponse(res, AudioCtx, { gen, drainId, cacheKey });
            return;
          }

          const blob = await res.blob();
          if (gen !== this._generation || this._drainId !== drainId || !blob) return;
          this._putCachedReplay(cacheKey, blob);
          await this._playBlob(blob, gen, true);
        } catch (e) {
          // Aborted or network failure — stop cleanly without caching partial audio.
        } finally {
          if (ctrl) this._controllers.delete(ctrl);
          if (this._drainId === drainId) {
            this._playing = false;
            this._onPlaybackChange();
            if (!this._muted && this._queue.length) void this._drain();
            else if (!this._muted) this._onStatus("Ready");
          }
        }
      })();
      return true;
    }

    async _streamPcmResponse(res, AudioCtx, { gen, drainId, cacheKey }) {
      const sampleRate = Number(res.headers?.get?.("X-Audio-Sample-Rate")) || 22050;
      const channels = Math.max(1, Number(res.headers?.get?.("X-Audio-Channels")) || 1);
      const sampleWidth = Math.max(1, Number(res.headers?.get?.("X-Audio-Sample-Width")) || 2);
      const frameBytes = channels * sampleWidth;

      const ctx = new AudioCtx();
      if (ctx.state === "suspended" && typeof ctx.resume === "function") {
        ctx.resume().catch(() => {});
      }
      const reader = res.body.getReader();
      let resolveDone = null;
      const streamState = {
        ctx,
        reader,
        sources: new Set(),
        cancelled: false,
        resolveDone: null,
      };
      this._streamState = streamState;

      const pcmChunks = [];
      let totalBytes = 0;
      let carry = new Uint8Array(0);
      let nextStartTime = Number(ctx.currentTime || 0);
      let startedSpeaking = false;
      let pendingSources = 0;
      let readFinished = false;
      let streamCompleted = false;

      const donePromise = new Promise((resolve) => {
        resolveDone = resolve;
        streamState.resolveDone = resolve;
      });
      const maybeFinishPlayback = () => {
        if (streamState.cancelled || (readFinished && pendingSources === 0)) {
          if (resolveDone) {
            const r = resolveDone;
            resolveDone = null;
            streamState.resolveDone = null;
            r();
          }
        }
      };

      try {
        while (true) {
          if (streamState.cancelled || gen !== this._generation || this._drainId !== drainId) {
            try {
              await reader.cancel();
            } catch (e) {}
            return;
          }
          const { value, done } = await reader.read();
          if (done) {
            streamCompleted =
              !streamState.cancelled && gen === this._generation && this._drainId === drainId;
            readFinished = true;
            break;
          }
          if (!value || !value.byteLength) continue;
          if (streamState.cancelled || gen !== this._generation || this._drainId !== drainId) {
            try {
              await reader.cancel();
            } catch (e) {}
            return;
          }

          const chunkBytes =
            value instanceof Uint8Array
              ? value
              : new Uint8Array(value.buffer || value, value.byteOffset || 0, value.byteLength);
          const copy = chunkBytes.slice();
          pcmChunks.push(copy);
          totalBytes += copy.byteLength;

          let merged;
          if (carry.byteLength > 0) {
            merged = new Uint8Array(carry.byteLength + copy.byteLength);
            merged.set(carry, 0);
            merged.set(copy, carry.byteLength);
          } else {
            merged = copy;
          }
          const alignedLen = merged.byteLength - (merged.byteLength % frameBytes);
          carry = alignedLen < merged.byteLength ? merged.slice(alignedLen) : new Uint8Array(0);
          if (alignedLen <= 0) continue;

          const frameCount = alignedLen / frameBytes;
          const audioBuf = ctx.createBuffer(channels, frameCount, sampleRate);
          const dv = new DataView(merged.buffer, merged.byteOffset, alignedLen);
          for (let ch = 0; ch < channels; ch++) {
            const channelData = audioBuf.getChannelData(ch);
            for (let i = 0; i < frameCount; i++) {
              const byteOff = (i * channels + ch) * sampleWidth;
              if (sampleWidth === 2) {
                channelData[i] = dv.getInt16(byteOff, true) / 32768.0;
              } else {
                channelData[i] = (dv.getUint8(byteOff) - 128) / 128.0;
              }
            }
          }

          const src = ctx.createBufferSource();
          src.buffer = audioBuf;
          src.connect(ctx.destination);
          streamState.sources.add(src);
          pendingSources += 1;
          src.onended = () => {
            streamState.sources.delete(src);
            pendingSources = Math.max(0, pendingSources - 1);
            maybeFinishPlayback();
          };
          const now = Number(ctx.currentTime || 0);
          const startAt = Math.max(now, nextStartTime);
          nextStartTime = startAt + Number(audioBuf.duration || frameCount / sampleRate);
          src.start(startAt);

          if (!startedSpeaking) {
            startedSpeaking = true;
            this._onStatus("Speaking…");
            this._onPlaybackChange();
          }
        }

        if (streamCompleted && totalBytes > 0) {
          const wavBlob = buildWavBlobFromPcmChunks(
            pcmChunks,
            totalBytes,
            sampleRate,
            channels,
            sampleWidth
          );
          this._putCachedReplay(cacheKey, wavBlob);
        }
        maybeFinishPlayback();
        await donePromise;
      } finally {
        if (this._streamState === streamState) {
          this._stopStreamState(streamState);
          this._streamState = null;
        }
      }
    }

    _stopStreamState(streamState) {
      if (!streamState) return;
      streamState.cancelled = true;
      try {
        streamState.reader?.cancel?.()?.catch?.(() => {});
      } catch (e) {}
      for (const src of streamState.sources) {
        try {
          src.onended = null;
          src.stop();
        } catch (e) {}
      }
      streamState.sources.clear();
      try {
        streamState.ctx?.close?.();
      } catch (e) {}
      if (streamState.resolveDone) {
        const r = streamState.resolveDone;
        streamState.resolveDone = null;
        r();
      }
    }

    playBlobNow(blob) {
      if (!blob) return;
      this.clear();
      this._queue.push({
        gen: this._generation,
        force: true,
        text: "",
        blobPromise: Promise.resolve(blob),
      });
      void this._drain();
    }

    mute() {
      this._muted = true;
      if (this._currentAudio) {
        try {
          this._currentAudio.pause();
        } catch (e) {}
      }
      if (this._streamState?.ctx?.suspend) {
        try {
          this._streamState.ctx.suspend().catch?.(() => {});
        } catch (e) {}
      }
      this._onPlaybackChange();
    }

    unmute() {
      if (!this._muted) return;
      this._muted = false;
      if (this._streamState?.ctx?.resume && !this._streamState.cancelled) {
        try {
          this._streamState.ctx.resume().catch?.(() => {});
        } catch (e) {}
        this._onPlaybackChange();
        return;
      }
      if (this._currentAudio && this._currentAudio.paused && !this._currentAudio.ended) {
        this._currentAudio.play().catch(() => {});
        this._onPlaybackChange();
        return;
      }
      if (!this._playing && this._queue.length) void this._drain();
      this._onPlaybackChange();
    }

    clear() {
      this._onClear();
      this._generation += 1;
      this._drainId += 1;
      this._queue.length = 0;
      for (const ctrl of this._controllers) {
        try {
          ctrl.abort();
        } catch (e) {}
      }
      this._controllers.clear();
      this._stopCurrentAudio();
      this._playing = false;
      this._onPlaybackChange();
    }

    _stopCurrentAudio() {
      const resolvePlay = this._resolveCurrentPlay;
      this._resolveCurrentPlay = null;
      if (this._streamState) {
        const st = this._streamState;
        this._streamState = null;
        this._stopStreamState(st);
      }
      if (this._currentAudio) {
        try {
          this._currentAudio.pause();
          this._currentAudio.src = "";
        } catch (e) {}
        this._currentAudio = null;
      }
      if (this._currentUrl) {
        try {
          URL.revokeObjectURL(this._currentUrl);
        } catch (e) {}
        this._currentUrl = null;
      }
      if (resolvePlay) resolvePlay();
    }

    async _fetchAudio(text, fallbackLang) {
      const ctrl = typeof AbortController === "function" ? new AbortController() : null;
      if (ctrl) this._controllers.add(ctrl);
      try {
        const res = await fetch("/wk/api/tts/synthesize", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          signal: ctrl ? ctrl.signal : undefined,
          body: JSON.stringify({
            text,
            voice: this._voiceChoice,
            fallback_language: fallbackLang,
          }),
        });
        if (res.status === 204 || !res.ok) return null;
        const detected = res.headers.get("X-Detected-Language");
        if (detected) this._fallbackLang = detected;
        return await res.blob();
      } catch (e) {
        return null;
      } finally {
        if (ctrl) this._controllers.delete(ctrl);
      }
    }

    async _drain() {
      if (this._playing) return;
      const drainId = ++this._drainId;
      this._playing = true;
      this._onPlaybackChange();
      const startGen = this._generation;
      try {
        while (
          this._queue.length &&
          this._generation === startGen &&
          this._drainId === drainId
        ) {
          if (this._muted) break;
          const item = this._queue.shift();
          if (!item || item.gen !== this._generation) continue;
          if (!item.force && !this._enabled) continue;
          const blob = await item.blobPromise;
          if (!blob || item.gen !== this._generation || this._drainId !== drainId) continue;
          if (!item.force && !this._enabled) continue;
          if (this._muted) {
            this._queue.unshift({
              gen: item.gen,
              force: item.force,
              text: item.text,
              blobPromise: Promise.resolve(blob),
            });
            break;
          }
          await this._playBlob(blob, startGen, item.force);
        }
      } finally {
        if (this._drainId === drainId) {
          this._playing = false;
          this._onPlaybackChange();
          if (!this._muted && !this._queue.length) this._onStatus("Ready");
        }
      }
    }

    _playBlob(blob, gen, force) {
      return new Promise((resolve) => {
        if (gen !== this._generation || (!force && !this._enabled)) {
          resolve();
          return;
        }
        this._stopCurrentAudio();
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        this._currentAudio = audio;
        this._currentUrl = url;
        this._onStatus("Speaking…");
        this._onPlaybackChange();

        let done = false;
        const finish = () => {
          if (done) return;
          done = true;
          audio.removeEventListener?.("ended", finish);
          audio.removeEventListener?.("error", finish);
          if (this._resolveCurrentPlay === finish) this._resolveCurrentPlay = null;
          if (this._currentAudio === audio) this._stopCurrentAudio();
          resolve();
        };
        this._resolveCurrentPlay = finish;
        audio.addEventListener("ended", finish, { once: true });
        audio.addEventListener("error", finish, { once: true });
        audio.play().catch(finish);
      });
    }
  }
