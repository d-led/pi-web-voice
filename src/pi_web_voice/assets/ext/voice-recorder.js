  // Microphone Recording & Local STT Streaming / Final Transcription
  const LIVE_STT_MIN_CHUNKS = 2;

  function preferredRecorderMime() {
    if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
      return "";
    }
    for (const mime of [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/ogg;codecs=opus",
      "audio/mp4",
    ]) {
      if (MediaRecorder.isTypeSupported(mime)) return mime;
    }
    return "";
  }

  function buildSttFormData(blob, config, { partial = false } = {}) {
    const form = new FormData();
    const ext = blob.type.includes("ogg") ? "ogg" : blob.type.includes("mp4") ? "m4a" : "webm";
    form.append("audio", blob, `recording.${ext}`);
    form.append("language", config.languageChoice);
    form.append("voice", config.voiceChoice);
    form.append("speak", config.speakEnabled ? "true" : "false");
    if (partial) form.append("partial", "true");
    return form;
  }

  function createVoiceRecorder({
    getConfig,
    isSttLoading,
    onSttLoaded,
    onDetectedTtsLang,
    onNewSession,
    onBeforeSubmitFinal,
    isStreaming,
    ttsQueue,
    vad,
    composer,
    onStatus,
    onStateChange,
  }) {
    let recording = false;
    let startingRecording = false;
    let recordingStartToken = 0;
    let transcribing = false;
    let recordingUsesPreRoll = false;
    let mediaRecorder = null;
    let mediaChunks = [];
    let mediaStream = null;
    let recordingCancelled = false;
    let pendingBargeInMode = null;

    function stopMediaStream() {
      if (mediaStream) {
        try {
          mediaStream.getTracks().forEach((t) => t.stop());
        } catch (e) {}
        mediaStream = null;
      }
    }

    function releaseActiveRecording(dictationSession) {
      recording = false;
      recordingUsesPreRoll = false;
      mediaRecorder = null;
      mediaChunks = [];
      pendingBargeInMode = null;
      composer.endDictationSession(dictationSession);
      stopMediaStream();
    }

    async function streamPartialTranscript(session) {
      if (!session || session.inFlight) return;
      if (!recording || recordingCancelled || session.gen !== composer.dictationGen) return;
      if (isSttLoading()) return;
      if (mediaChunks.length < LIVE_STT_MIN_CHUNKS) return;
      if (mediaChunks.length <= session.lastChunkCount) return;

      const chunks = mediaChunks.slice();
      session.lastChunkCount = chunks.length;
      session.inFlight = true;
      const ctrl = typeof AbortController === "function" ? new AbortController() : null;
      session.abortCtrl = ctrl;

      try {
        const blob = new Blob(chunks, { type: session.mimeType || "audio/webm" });
        const res = await fetch("/wk/api/stt/transcribe", {
          method: "POST",
          body: buildSttFormData(blob, getConfig(), { partial: true }),
          signal: ctrl ? ctrl.signal : undefined,
        });
        if (!res.ok) return;
        const data = await res.json().catch(() => ({}));
        onSttLoaded(true);
        if (!recording || recordingCancelled || session.gen !== composer.dictationGen) return;
        const partialText = String(data.display_text || data.text || "").trim();
        if (partialText) {
          applyDictationToComposer(session, partialText);
        }
      } catch (e) {
        // Aborted or transient decode error on unfinalized partial blob — ignore cleanly.
      } finally {
        if (session.abortCtrl === ctrl) session.abortCtrl = null;
        session.inFlight = false;
      }
    }

    async function transcribeAndSend(blob, dictationSession = null, { bargeInMode = null } = {}) {
      transcribing = true;
      onStateChange();
      onStatus("Transcribing locally…");
      const startedAt = performance.now();
      let checkingStatus = false;
      let sttLoaded = Boolean(getConfig().sttLoaded);
      const progressTimer = window.setInterval(async () => {
        const elapsed = Math.round((performance.now() - startedAt) / 1000);
        if (!sttLoaded && !checkingStatus) {
          checkingStatus = true;
          try {
            const { ok, data: st } = await apiJson("/wk/api/status", { cache: "no-store" });
            if (ok && st.stt) {
              sttLoaded = Boolean(st.stt.loaded);
              onSttLoaded(sttLoaded);
              if (st.stt.loading) {
                onStatus(`Loading ${st.stt.model || "STT"} model… (${elapsed}s)`);
                return;
              }
            }
          } catch (e) {
          } finally {
            checkingStatus = false;
          }
        }
        onStatus(`Transcribing locally… (${elapsed}s)`);
      }, 1500);

      try {
        let data;
        try {
          const res = await fetch("/wk/api/stt/transcribe", {
            method: "POST",
            body: buildSttFormData(blob, getConfig(), { partial: false }),
          });
          data = await res.json().catch(() => ({}));
          if (!res.ok) {
            revertDictationSession(dictationSession);
            onStatus(data.error || "Transcription failed");
            ttsQueue.unmute();
            return;
          }
          onSttLoaded(true);
        } catch (err) {
          revertDictationSession(dictationSession);
          onStatus(`STT error: ${err}`);
          ttsQueue.unmute();
          return;
        } finally {
          window.clearInterval(progressTimer);
        }

        if (!data.text) {
          revertDictationSession(dictationSession);
          onStatus("Didn't hear anything");
          ttsQueue.unmute();
          return;
        }

        onBeforeSubmitFinal();
        if (data.tts_lang) onDetectedTtsLang(data.tts_lang);

        if (data.new_session) {
          revertDictationSession(dictationSession);
          onStatus("Starting new session…");
          await onNewSession(data.prompt_text || data.new_session_remainder);
          onStatus("New session started");
          return;
        }

        const ok = await composer.submitPromptToPiWeb(data.prompt_text || data.text, {
          bargeInMode: bargeInMode || getConfig().bargeInMode,
          dictationSession,
        });
        if (data.notes?.length) onStatus(data.notes[0]);
        else if (!ok) onStatus("Could not locate composer");
        else if (!isStreaming()) onStatus("Sent to Pi");
      } finally {
        transcribing = false;
        ttsQueue.unmute();
        onStateChange();
      }
    }

    async function startRecording({ fromContinuous = false } = {}) {
      if (recording || startingRecording || transcribing) return true;
      if (!navigator.mediaDevices?.getUserMedia) {
        onStatus("Mic API unavailable (open http://127.0.0.1)");
        return false;
      }
      startingRecording = true;
      const startToken = ++recordingStartToken;
      ttsQueue.mute();
      recordingCancelled = false;
      pendingBargeInMode = null;

      let stream = null;
      let usedPreRoll = false;
      if (fromContinuous && vad.preRollStream) {
        try {
          stream = vad.preRollStream.clone();
          usedPreRoll = true;
        } catch (e) {
          stream = null;
        }
      }
      if (!stream) {
        try {
          stream = await navigator.mediaDevices.getUserMedia({
            audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
          });
        } catch (err) {
          if (startToken === recordingStartToken) {
            startingRecording = false;
            ttsQueue.unmute();
            onStatus(`Mic error: ${err?.message || err}`);
          }
          return false;
        }
      }
      if (startToken !== recordingStartToken) {
        try {
          stream.getTracks().forEach((t) => t.stop());
        } catch (e) {}
        return false;
      }

      const mimeType = preferredRecorderMime();
      let recorder;
      try {
        recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      } catch (err) {
        stream.getTracks().forEach((t) => t.stop());
        if (startToken === recordingStartToken) {
          startingRecording = false;
          ttsQueue.unmute();
          onStatus(`Recorder error: ${err}`);
        }
        return false;
      }

      mediaStream = stream;
      mediaRecorder = recorder;
      mediaChunks = [];
      recording = true;
      startingRecording = false;
      recordingUsesPreRoll = usedPreRoll;
      const dictationSession = composer.beginDictationSession({
        fromContinuous,
        mimeType: mimeType || "audio/webm",
      });
      vad.onRecordingStart(fromContinuous);
      onStateChange();
      onStatus("Listening…");

      recorder.ondataavailable = (evt) => {
        if (evt.data && evt.data.size > 0) mediaChunks.push(evt.data);
      };

      recorder.onstop = async () => {
        const wasCancelled = recordingCancelled;
        const bargeIn = pendingBargeInMode;
        const chunks = mediaChunks.slice();
        releaseActiveRecording(dictationSession);

        if (wasCancelled) {
          revertDictationSession(dictationSession);
          onStateChange();
          onStatus("Recording cancelled");
          ttsQueue.unmute();
          return;
        }
        if (!chunks.length) {
          revertDictationSession(dictationSession);
          onStateChange();
          onStatus("Nothing recorded");
          ttsQueue.unmute();
          return;
        }
        transcribing = true;
        onStateChange();
        await transcribeAndSend(
          new Blob(chunks, { type: mimeType || "audio/webm" }),
          dictationSession,
          { bargeInMode: bargeIn }
        );
      };

      try {
        recorder.start(200);
      } catch (err) {
        releaseActiveRecording(dictationSession);
        revertDictationSession(dictationSession);
        ttsQueue.unmute();
        onStateChange();
        onStatus(`Recorder error: ${err?.message || err}`);
        return false;
      }
      return true;
    }

    function stopRecording({ cancel = false, bargeInMode = null } = {}) {
      if (startingRecording) {
        recordingStartToken += 1;
        startingRecording = false;
        recordingCancelled = true;
        ttsQueue.unmute();
        onStateChange();
        onStatus("Recording cancelled");
        return true;
      }
      if (!recording || !mediaRecorder) return false;
      recordingCancelled = cancel;
      pendingBargeInMode = cancel ? null : bargeInMode;
      if (composer.dictation) stopDictationPolling(composer.dictation);
      vad.onManualStop();
      try {
        if (mediaRecorder.state !== "inactive") mediaRecorder.stop();
      } catch (e) {}
      return true;
    }

    return {
      startRecording,
      stopRecording,
      streamPartialTranscript,
      get recording() {
        return recording;
      },
      set recording(val) {
        recording = Boolean(val);
      },
      get startingRecording() {
        return startingRecording;
      },
      get transcribing() {
        return transcribing;
      },
      set transcribing(val) {
        transcribing = Boolean(val);
      },
      get recordingUsesPreRoll() {
        return recordingUsesPreRoll;
      },
      get mediaChunks() {
        return mediaChunks;
      },
      set mediaChunks(val) {
        mediaChunks = val;
      },
      get recordingCancelled() {
        return recordingCancelled;
      },
      set recordingCancelled(val) {
        recordingCancelled = Boolean(val);
      },
    };
  }
