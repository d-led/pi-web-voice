  // Hands-free Continuous VAD Monitor (1.2s Pre-Roll + Barge-In Margin)
  const VAD_CFG = {
    TICK_MS: 50,
    CALIBRATE_MS: 300,
    START_HOLD_MS: 140,
    SILENCE_MS: 1000,
    PRE_SEND_MS: 250,
    SEND_COOLDOWN_MS: 650,
    PLAYBACK_GRACE_MS: 400,
    BARGE_IN_HOLD_MS: 240,
    BARGE_IN_MARGIN_DB: 6,
    PRE_ROLL_MS: 1200,
    RECORD_TAIL_MS: 200,
    MIN_NOISE_DB: -75,
    MAX_NOISE_DB: -35,
    MIN_THRESHOLD_DB: -50,
    MAX_THRESHOLD_DB: -22,
    NOISE_MARGIN_DB: 14,
  };

  class ContinuousVad {
    constructor({ isRecording, isBusy, usesPreRoll, isPlaying, onSpeechStart, onSpeechEnd, onStatus }) {
      this._isRecording = isRecording;
      this._isBusy = isBusy || (() => false);
      this._usesPreRoll = usesPreRoll;
      this._isPlaying = isPlaying;
      this._onSpeechStart = onSpeechStart;
      this._onSpeechEnd = onSpeechEnd;
      this._onStatus = onStatus;
      this._active = false;
      this._startPromise = null;
      this._startToken = 0;
      this._stream = null;
      this._ctx = null;
      this._source = null;
      this._analyser = null;
      this._preRollStream = null;
      this._buf = null;
      this._timer = null;
      this._resumeHandler = null;
      this._resetTracking(0);
    }

    get active() {
      return this._active;
    }

    get preRollStream() {
      return this._preRollStream;
    }

    _resetTracking(now) {
      this._noiseDb = -60;
      this._thresholdDb = -46;
      this._calibratedUntil = now + VAD_CFG.CALIBRATE_MS;
      this._calibrateMinDb = null;
      this._voicedSince = 0;
      this._lastVoicedAt = now;
      this._lastPlaybackAt = -1e9;
      this._playbackActive = false;
      this._recordingStartedAt = 0;
      this._hadVoice = false;
      this._cooldownUntil = 0;
    }

    onSessionChanged() {
      if (!this._active || this._isRecording()) return;
      this._cooldownUntil = 0;
      this._lastPlaybackAt = -1e9;
      this._playbackActive = false;
      this._calibrateMinDb = null;
      this._calibratedUntil = 0;
      this._voicedSince = 0;
      this._hadVoice = false;
    }

    onRecordingStart(fromContinuous) {
      const now = performance.now();
      this._recordingStartedAt = now;
      this._hadVoice = Boolean(fromContinuous);
      this._lastVoicedAt = now;
    }

    onManualStop() {
      if (!this._active) return;
      this._hadVoice = false;
      this._voicedSince = 0;
      this._cooldownUntil = performance.now() + VAD_CFG.SEND_COOLDOWN_MS;
    }

    async start() {
      if (this._active) return true;
      if (this._startPromise) return this._startPromise;
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        this._onStatus("Mic API unavailable");
        return false;
      }
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) {
        this._onStatus("Web Audio API unavailable");
        return false;
      }

      const token = ++this._startToken;
      const promise = (async () => {
        let stream = null;
        let ctx = null;
        let source = null;
        let committed = false;
        try {
          stream = await navigator.mediaDevices.getUserMedia({
            audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
          });
          if (token !== this._startToken) return false;

          ctx = new AudioCtx();
          source = ctx.createMediaStreamSource(stream);
          const analyser = ctx.createAnalyser();
          analyser.fftSize = 1024;
          analyser.smoothingTimeConstant = 0;
          source.connect(analyser);

          let preRollStream = null;
          if (
            typeof ctx.createDelay === "function" &&
            typeof ctx.createMediaStreamDestination === "function"
          ) {
            const delay = ctx.createDelay((VAD_CFG.PRE_ROLL_MS + 100) / 1000);
            delay.delayTime.value = VAD_CFG.PRE_ROLL_MS / 1000;
            const dest = ctx.createMediaStreamDestination();
            source.connect(delay);
            delay.connect(dest);
            preRollStream = dest.stream;
          }
          if (ctx.state === "suspended" && typeof ctx.resume === "function") {
            try {
              await ctx.resume();
            } catch (e) {}
          }
          if (token !== this._startToken) return false;

          this._stream = stream;
          this._ctx = ctx;
          this._source = source;
          this._analyser = analyser;
          this._preRollStream = preRollStream;
          this._buf = new Float32Array(analyser.fftSize);
          this._resetTracking(performance.now());
          this._active = true;
          committed = true;
          this._timer = window.setInterval(() => this._tick(), VAD_CFG.TICK_MS);
          this._attachResumeListener(ctx);
          this._onStatus("Continuous listening on");
          return true;
        } catch (err) {
          if (token === this._startToken) {
            this._onStatus(`Continuous mic error: ${err?.message || err}`);
          }
          return false;
        } finally {
          if (!committed) {
            if (stream) {
              try {
                stream.getTracks().forEach((t) => t.stop());
              } catch (e) {}
            }
            try {
              source?.disconnect();
            } catch (e) {}
            try {
              ctx?.close?.();
            } catch (e) {}
          }
        }
      })();
      this._startPromise = promise;
      try {
        return await promise;
      } finally {
        if (this._startPromise === promise) this._startPromise = null;
      }
    }

    _attachResumeListener(ctx) {
      this._clearResumeListener();
      if (ctx?.state !== "suspended" || typeof ctx.resume !== "function") return;
      const resume = () => {
        if (!this._active || this._ctx !== ctx || ctx.state !== "suspended") {
          this._clearResumeListener();
          return;
        }
        ctx.resume()
          .catch(() => {})
          .finally(() => {
            if (ctx.state !== "suspended") this._clearResumeListener();
          });
      };
      this._resumeHandler = resume;
      window.addEventListener?.("pointerdown", resume);
      window.addEventListener?.("keydown", resume);
    }

    _clearResumeListener() {
      if (!this._resumeHandler) return;
      window.removeEventListener?.("pointerdown", this._resumeHandler);
      window.removeEventListener?.("keydown", this._resumeHandler);
      this._resumeHandler = null;
    }

    stop() {
      if (!this._active && !this._startPromise) return;
      this._startToken += 1;
      this._startPromise = null;
      if (!this._active) return;
      this._active = false;
      this._clearResumeListener();
      if (this._timer !== null) {
        window.clearInterval(this._timer);
        this._timer = null;
      }
      try {
        this._source?.disconnect();
      } catch (e) {}
      try {
        this._stream?.getTracks().forEach((t) => t.stop());
      } catch (e) {}
      try {
        this._ctx?.close();
      } catch (e) {}
      this._stream = null;
      this._ctx = null;
      this._source = null;
      this._analyser = null;
      this._preRollStream = null;
      this._buf = null;
      this._onStatus("Continuous listening off");
    }

    _tick() {
      if (!this._active || !this._analyser || !this._buf) return;
      const now = performance.now();
      this._analyser.getFloatTimeDomainData(this._buf);
      let sum = 0;
      for (let i = 0; i < this._buf.length; i++) sum += this._buf[i] * this._buf[i];
      const db = 20 * Math.log10(Math.max(Math.sqrt(sum / this._buf.length), 1e-8));

      if (this._isRecording()) {
        const voiceThreshold = this._thresholdDb - 4;
        const silenceMs = this._usesPreRoll()
          ? Math.max(VAD_CFG.SILENCE_MS, VAD_CFG.PRE_ROLL_MS + VAD_CFG.RECORD_TAIL_MS)
          : VAD_CFG.SILENCE_MS;
        if (db > voiceThreshold) {
          this._hadVoice = true;
          this._lastVoicedAt = now;
        } else if (
          this._hadVoice &&
          now - this._lastVoicedAt >= silenceMs &&
          now - this._recordingStartedAt >= VAD_CFG.PRE_SEND_MS
        ) {
          this._hadVoice = false;
          this._cooldownUntil = now + VAD_CFG.SEND_COOLDOWN_MS;
          this._voicedSince = 0;
          this._onSpeechEnd();
        }
        return;
      }

      if (this._isBusy()) {
        this._voicedSince = 0;
        return;
      }

      if (now < this._cooldownUntil) return;

      const playing = this._isPlaying();
      if (playing !== this._playbackActive) {
        this._playbackActive = playing;
        this._voicedSince = 0;
      }
      if (playing) {
        this._lastPlaybackAt = now;
        this._calibrateMinDb = null;
      } else if (now - this._lastPlaybackAt < VAD_CFG.PLAYBACK_GRACE_MS) {
        this._calibrateMinDb =
          this._calibrateMinDb === null ? db : Math.min(this._calibrateMinDb, db);
        this._voicedSince = 0;
        return;
      }

      if (!playing && now < this._calibratedUntil) {
        this._calibrateMinDb =
          this._calibrateMinDb === null ? db : Math.min(this._calibrateMinDb, db);
        this._voicedSince = 0;
        return;
      }
      if (!playing && this._calibrateMinDb !== null) {
        this._noiseDb = clamp(this._calibrateMinDb, VAD_CFG.MIN_NOISE_DB, VAD_CFG.MAX_NOISE_DB);
        this._thresholdDb = clamp(
          this._noiseDb + VAD_CFG.NOISE_MARGIN_DB,
          VAD_CFG.MIN_THRESHOLD_DB,
          VAD_CFG.MAX_THRESHOLD_DB
        );
        this._calibrateMinDb = null;
      }

      const thresh = playing ? this._thresholdDb + VAD_CFG.BARGE_IN_MARGIN_DB : this._thresholdDb;
      const hold = playing ? VAD_CFG.BARGE_IN_HOLD_MS : VAD_CFG.START_HOLD_MS;
      const voiced = db > thresh;

      if (!playing && (!voiced || !this._voicedSince)) {
        const alpha = db < this._noiseDb ? 0.25 : 0.01;
        this._noiseDb = clamp(
          this._noiseDb + (db - this._noiseDb) * alpha,
          VAD_CFG.MIN_NOISE_DB,
          VAD_CFG.MAX_NOISE_DB
        );
        this._thresholdDb = clamp(
          this._noiseDb + VAD_CFG.NOISE_MARGIN_DB,
          VAD_CFG.MIN_THRESHOLD_DB,
          VAD_CFG.MAX_THRESHOLD_DB
        );
      }

      if (voiced) {
        if (!this._voicedSince) this._voicedSince = now;
        this._lastVoicedAt = now;
        if (now - this._voicedSince >= hold) {
          this._voicedSince = 0;
          this._onSpeechStart();
        }
      } else if (this._voicedSince && now - this._lastVoicedAt > 200) {
        this._voicedSince = 0;
      }
    }
  }
