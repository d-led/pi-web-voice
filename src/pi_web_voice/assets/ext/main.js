  // Composition root: wires modules together and preserves window.__wkHostExtension
  const session = {
    activeSessionId: null,
    activeSessionCwd: null,
    activeEventSource: null,
    isStreaming: false,
    speakEnabled: true,
    conciseVoice: false,
    bargeInMode: "steer",
    suppressTtsUntilNextMessage: false,
    voiceChoice: "en",
    languageChoice: "en",
    engineLanguages: ["en", "de", "ru"],
    fallbackLang: "en",
    sttLoaded: false,
    lastAssistantText: "",
    lastSpokenText: "",
    turnAssistantText: "",
    turnHasSpoken: false,
    compressGen: 0,
    compressAbortCtrl: null,
    currentAssistantBuffer: "",
    splitter: new SentenceSplitter(),
    settings: null,
    statusPayload: null,
  };

  let chrome = null;
  let hostDrawer = null;
  let versionModal = null;

  const setStatus = (text) => {
    if (chrome) chrome.updateStatusTitle(text);
  };
  const updateDockButtons = () => {
    if (chrome) chrome.updateDockButtons();
  };

  function cancelPendingCompression() {
    session.compressGen += 1;
    if (session.compressAbortCtrl) {
      try {
        session.compressAbortCtrl.abort();
      } catch (e) {}
      session.compressAbortCtrl = null;
    }
  }

  const ttsQueue = new TtsQueue(setStatus, updateDockButtons, cancelPendingCompression);

  async function speakConciseReply(finalText) {
    const trimmed = String(finalText || "").trim();
    if (!trimmed || !session.speakEnabled) return;
    cancelPendingCompression();
    const gen = session.compressGen;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    session.compressAbortCtrl = ctrl;
    setStatus("Summarizing reply…");
    try {
      const res = await fetch("/wk/api/tts/compress", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: ctrl ? ctrl.signal : undefined,
        body: JSON.stringify({
          text: trimmed,
          voice: session.voiceChoice,
          fallback_language: session.fallbackLang,
          session_id: session.activeSessionId || "",
          cwd: session.activeSessionCwd || "",
        }),
      });
      if (gen !== session.compressGen || !session.speakEnabled) return;
      let spoken = trimmed;
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        if (typeof data?.text === "string" && data.text.trim()) {
          spoken = data.text.trim();
        }
        if (typeof data?.language === "string" && data.language) {
          session.fallbackLang = data.language;
        }
      }
      if (gen !== session.compressGen || !session.speakEnabled) return;
      session.lastSpokenText = spoken;
      ttsQueue.enqueue(spoken, session.fallbackLang);
    } catch (e) {
      if (gen !== session.compressGen || !session.speakEnabled) return;
      if (e && e.name === "AbortError") return;
      session.lastSpokenText = trimmed;
      ttsQueue.enqueue(trimmed, session.fallbackLang);
    } finally {
      if (session.compressAbortCtrl === ctrl) session.compressAbortCtrl = null;
      if (gen === session.compressGen && !ttsQueue.hasActiveOrQueued) {
        setStatus("Ready");
      }
    }
  }

  let recorder = null;
  const vad = new ContinuousVad({
    isRecording: () => Boolean(recorder?.recording),
    isBusy: () => Boolean(recorder?.transcribing),
    usesPreRoll: () => Boolean(recorder?.recordingUsesPreRoll),
    isPlaying: () => ttsQueue.isPlaying,
    onSpeechStart: () => void recorder?.startRecording({ fromContinuous: true }),
    onSpeechEnd: () => recorder?.stopRecording({ cancel: false }),
    onStatus: setStatus,
  });

  async function abortActiveReply() {
    ttsQueue.clear();
    await requestAbortSession(session.activeSessionId);
    session.isStreaming = false;
    updateDockButtons();
    setStatus("Stopped");
  }

  async function startNewSessionInPiWeb(firstPrompt) {
    if (vad.active) saveContinuousPref(true);
    ttsQueue.clear();
    vad.onSessionChanged();
    const cwd = await fetchActiveCwd(session.activeSessionId, session.activeSessionCwd);
    if (cwd) session.activeSessionCwd = cwd;
    const trimmed = String(firstPrompt || "").trim();

    if (cwd && trimmed) {
      const { sessionId } = await requestNewSession({ cwd, firstPrompt: trimmed });
      if (sessionId) {
        session.activeSessionId = sessionId;
        window.location.assign(`/?session=${encodeURIComponent(sessionId)}`);
        return true;
      }
    }
    if (cwd && !trimmed) {
      window.location.assign(`/?cwd=${encodeURIComponent(cwd)}`);
      return true;
    }
    return clickNewSessionControl();
  }

  const composer = createComposerController({
    getSessionId: () => session.activeSessionId,
    isStreaming: () => session.isStreaming,
    getBargeInMode: () => session.bargeInMode,
    isRecording: () => Boolean(recorder?.recording),
    isTranscribing: () => Boolean(recorder?.transcribing),
    onSuppressTts: (val) => {
      session.suppressTtsUntilNextMessage = Boolean(val);
    },
    onAbortActiveReply: abortActiveReply,
    onStatus: setStatus,
    onRequestPartialTranscript: (dictSession) => recorder?.streamPartialTranscript(dictSession),
  });

  recorder = createVoiceRecorder({
    getConfig: () => session,
    isSttLoading: () => Boolean(session.statusPayload?.stt?.loading),
    onSttLoaded: (loaded) => {
      session.sttLoaded = Boolean(loaded);
    },
    onDetectedTtsLang: (lang) => {
      session.fallbackLang = lang;
    },
    onNewSession: startNewSessionInPiWeb,
    onBeforeSubmitFinal: () => {
      ttsQueue.clear();
      if (session.isStreaming) session.suppressTtsUntilNextMessage = true;
    },
    isStreaming: () => session.isStreaming,
    ttsQueue,
    vad,
    composer,
    onStatus: setStatus,
    onStateChange: updateDockButtons,
  });

  // Expose a single backwards-compatible state facade while keeping internals module-owned.
  const state = Object.defineProperties(session, {
    recording: {
      enumerable: true,
      get: () => recorder.recording,
      set: (v) => {
        recorder.recording = v;
      },
    },
    startingRecording: {
      enumerable: true,
      get: () => recorder.startingRecording,
    },
    transcribing: {
      enumerable: true,
      get: () => recorder.transcribing,
      set: (v) => {
        recorder.transcribing = v;
      },
    },
    recordingUsesPreRoll: {
      enumerable: true,
      get: () => recorder.recordingUsesPreRoll,
    },
    mediaChunks: {
      enumerable: true,
      get: () => recorder.mediaChunks,
      set: (v) => {
        recorder.mediaChunks = v;
      },
    },
    recordingCancelled: {
      enumerable: true,
      get: () => recorder.recordingCancelled,
      set: (v) => {
        recorder.recordingCancelled = v;
      },
    },
    dictation: {
      enumerable: true,
      get: () => composer.dictation,
      set: (v) => {
        composer.dictation = v;
      },
    },
  });

  function registerAgentStream(sessionId, streamToken) {
    session.activeEventSource = streamToken;
    if (sessionId !== session.activeSessionId) {
      session.activeSessionId = sessionId;
      ttsQueue.clear();
      vad.onSessionChanged();
    }
  }

  function handleAgentEvent(sessionId, payload, sourceEs) {
    if (!payload || typeof payload !== "object") return;
    // Ignore late events arriving from a superseded EventSource instance.
    if (sourceEs && session.activeEventSource && sourceEs !== session.activeEventSource) return;

    if (sessionId && sessionId !== session.activeSessionId) {
      session.activeSessionId = sessionId;
      ttsQueue.clear();
      vad.onSessionChanged();
    }

    switch (payload.type) {
      case "connected":
        session.isStreaming = Boolean(payload.isStreaming);
        if (!session.isStreaming) session.suppressTtsUntilNextMessage = false;
        updateDockButtons();
        return;
      case "session_replaced":
        if (payload.newSessionId) {
          session.activeSessionId = payload.newSessionId;
          session.suppressTtsUntilNextMessage = false;
          ttsQueue.clear();
          vad.onSessionChanged();
        }
        return;
      case "agent_start":
        session.turnAssistantText = "";
        session.turnHasSpoken = false;
        return;
      case "message_start":
        if (payload.message?.role === "assistant") {
          session.isStreaming = true;
          session.suppressTtsUntilNextMessage = false;
          session.turnHasSpoken = false;
          session.currentAssistantBuffer = "";
          session.splitter.reset();
          updateDockButtons();
        }
        return;
      case "message_update": {
        const ev = payload.assistantMessageEvent;
        if (ev?.type === "text_delta" && typeof ev.delta === "string" && ev.delta) {
          session.isStreaming = true;
          session.currentAssistantBuffer += ev.delta;
          if (!session.conciseVoice && !session.suppressTtsUntilNextMessage) {
            for (const s of session.splitter.feed(ev.delta)) {
              ttsQueue.enqueue(s, session.fallbackLang);
            }
          }
        }
        return;
      }
      case "message_end": {
        const msg = payload.message;
        if (msg?.role === "assistant") {
          if (!session.conciseVoice && !session.suppressTtsUntilNextMessage) {
            for (const tail of session.splitter.flush()) {
              ttsQueue.enqueue(tail, session.fallbackLang);
            }
          } else {
            session.splitter.reset();
          }
          const finalMsgText =
            session.currentAssistantBuffer.trim() || extractAssistantText(msg);
          if (finalMsgText) {
            session.lastAssistantText = finalMsgText;
            session.turnAssistantText = finalMsgText;
          }
        }
        return;
      }
      case "agent_settled":
      case "prompt_done":
      case "agent_end": {
        session.isStreaming = false;
        const suppressed = session.suppressTtsUntilNextMessage;
        session.suppressTtsUntilNextMessage = false;
        if (payload.aborted) {
          session.splitter.reset();
          session.turnAssistantText = "";
          session.turnHasSpoken = true;
          ttsQueue.clear();
          updateDockButtons();
          return;
        }
        if (session.conciseVoice) {
          session.splitter.reset();
          const finalText = (session.turnAssistantText || session.currentAssistantBuffer).trim();
          if (!suppressed && !session.turnHasSpoken && finalText && session.speakEnabled) {
            session.turnHasSpoken = true;
            session.turnAssistantText = "";
            session.currentAssistantBuffer = "";
            void speakConciseReply(finalText);
          }
        } else if (!suppressed) {
          for (const tail of session.splitter.flush()) {
            ttsQueue.enqueue(tail, session.fallbackLang);
          }
        } else {
          session.splitter.reset();
        }
        updateDockButtons();
        return;
      }
      default:
        return;
    }
  }

  installAgentEventInterceptors({
    onStreamOpen: registerAgentStream,
    onEvent: handleAgentEvent,
    onCwd: (cwd) => {
      session.activeSessionCwd = cwd;
    },
    onCommand: (parsed) => {
      if (parsed.type === "abort") {
        ttsQueue.clear();
        session.suppressTtsUntilNextMessage = false;
        session.isStreaming = false;
        updateDockButtons();
      } else {
        ttsQueue.clear();
        if (session.isStreaming || parsed.streamingBehavior || parsed.type !== "prompt") {
          session.suppressTtsUntilNextMessage = true;
        }
      }
    },
  });

  async function restoreContinuousIfEnabled() {
    if (!readContinuousPref() || vad.active) return false;
    const started = await vad.start();
    updateDockButtons();
    return started;
  }

  async function toggleContinuous() {
    if (vad.active) {
      saveContinuousPref(false);
      vad.stop();
    } else {
      const started = await vad.start();
      saveContinuousPref(started);
    }
    updateDockButtons();
  }

  function buildCurrentReplayCacheKey(text) {
    const vals = session.settings?.values || {};
    return buildReplayCacheKey(text, {
      voiceChoice: session.voiceChoice,
      fallbackLang: session.fallbackLang,
      engine: vals.tts_engine || session.statusPayload?.tts?.engine || "piper",
      enVoice: vals.en_voice || "",
      deVoice: vals.de_voice || "",
      ruVoice: vals.ru_voice || "",
    });
  }

  function replayMessageText(text) {
    const trimmed = String(text || "").trim();
    if (!trimmed) {
      setStatus("No message text to replay");
      return false;
    }
    return ttsQueue.replayStream(trimmed, session.fallbackLang, {
      cacheKey: buildCurrentReplayCacheKey(trimmed),
    });
  }

  function replayLastAssistantReply() {
    let text = (session.conciseVoice && session.lastSpokenText) || session.lastAssistantText;
    if (!text) {
      const nodes = document.querySelectorAll(
        '[data-role="assistant"], [data-message-role="assistant"], .prose, article'
      );
      for (let i = nodes.length - 1; i >= 0; i--) {
        const candidate = (nodes[i].textContent || "").trim();
        if (candidate && !nodes[i].closest("#wk-host-drawer")) {
          text = candidate;
          break;
        }
      }
    }
    if (!text) {
      setStatus("No assistant reply to replay yet");
      return;
    }
    replayMessageText(text);
  }

  function buildUi() {
    chrome = createChromeMount({
      isSpeakEnabled: () => session.speakEnabled,
      isRecording: () => recorder.recording,
      isTranscribing: () => recorder.transcribing,
      isVadActive: () => vad.active,
      hasActivePlayback: () => ttsQueue.hasActiveOrQueued,
      onStopReplay: () => ttsQueue.clear(),
      onReplayMessage: replayMessageText,
      onStatus: setStatus,
      getDrawer: () => hostDrawer,
      getVersionModal: () => versionModal,
      syncSendButtons: () => composer.syncSendButtonState(),
      getActiveComposerTextarea: () => composer.activeTextarea(),
    });

    const toggleSpeak = (next) => {
      session.speakEnabled = next;
      ttsQueue.setConfig({ enabled: next });
      updateDockButtons();
      void hostDrawer?.saveVoiceSettings({ speak: next });
    };

    versionModal = createVersionModal({
      onOpenChange: (open) => chrome.setVersionActive(open),
    });

    const openVersionModal = () => versionModal.setOpen(true);

    hostDrawer = createHostDrawer({
      onSettingsApplied: (settingsPayload, vals, engineLanguages) => {
        session.settings = settingsPayload;
        session.languageChoice = vals.language || "en";
        session.voiceChoice = vals.voice || "en";
        session.speakEnabled = vals.speak !== false;
        session.conciseVoice = Boolean(vals.concise_voice);
        session.bargeInMode = vals.barge_in_mode || "steer";
        session.engineLanguages = engineLanguages;
        ttsQueue.setConfig({ enabled: session.speakEnabled, voiceChoice: session.voiceChoice });
        updateDockButtons();
      },
      onStatusPayload: (data) => {
        session.statusPayload = data;
      },
      onSttLoaded: (loaded) => {
        session.sttLoaded = Boolean(loaded);
      },
      onPlayBlob: (blob) => ttsQueue.playBlobNow(blob),
      onStatus: setStatus,
      onToggleOpenChange: (open) => chrome.setHostActive(open),
      onToggleSpeak: toggleSpeak,
      onToggleConcise: (next) => {
        session.conciseVoice = Boolean(next);
        void hostDrawer.saveVoiceSettings({ concise_voice: session.conciseVoice });
      },
      onOpenVersions: openVersionModal,
    });

    chrome.startObserver();

    chrome.composerTalkBtn.addEventListener("click", () => {
      if (!recorder.recording && !recorder.transcribing) {
        void recorder.startRecording({ fromContinuous: false });
      }
    });
    chrome.composerCancelBtn.addEventListener("click", () =>
      recorder.stopRecording({ cancel: true })
    );
    chrome.topContBtn.addEventListener("click", () => void toggleContinuous());
    chrome.bottomSpeakBtn.addEventListener("click", () => toggleSpeak(!session.speakEnabled));
    chrome.versionInfoBtn.addEventListener("click", () =>
      versionModal.setOpen(!versionModal.isOpen())
    );
    chrome.topHostBtn.addEventListener("click", () => hostDrawer.setOpen(!hostDrawer.isOpen()));

    // Intercept composer Send / Steer / Follow-up clicks & Enter/submit while recording or
    // transcribing so laggy partial text is never sent immediately before final STT completes.
    document.addEventListener(
      "click",
      (evt) => {
        if (composer.programmaticSubmit) return;
        if (!recorder.recording && !recorder.transcribing) return;
        const target = evt.target;
        const btn = typeof target?.closest === "function" ? target.closest("button") : null;
        if (!btn) return;
        if (btn.closest("#wk-host-drawer") || btn.closest("#wk-composer-voice")) return;

        const textarea = composer.activeTextarea();
        if (!textarea) return;
        const { sendBtn, steerBtn, followUpBtn } = findComposerButtons(textarea, {
          includeDisabled: true,
        });

        let overrideBargeIn = null;
        if (btn === sendBtn) {
          overrideBargeIn = null;
        } else if (btn === steerBtn) {
          overrideBargeIn = "steer";
        } else if (btn === followUpBtn) {
          overrideBargeIn = "followup";
        } else {
          return;
        }

        evt.preventDefault();
        evt.stopPropagation();
        if (typeof evt.stopImmediatePropagation === "function") evt.stopImmediatePropagation();

        if (recorder.recording) {
          recorder.stopRecording({ cancel: false, bargeInMode: overrideBargeIn });
        }
      },
      true
    );

    document.addEventListener(
      "submit",
      (evt) => {
        if (composer.programmaticSubmit) return;
        if (!recorder.recording && !recorder.transcribing) return;
        const textarea = composer.activeTextarea();
        if (!textarea) return;
        const form = textarea.closest("form");
        if (!form || evt.target !== form) return;
        evt.preventDefault();
        evt.stopPropagation();
        if (typeof evt.stopImmediatePropagation === "function") evt.stopImmediatePropagation();
        if (recorder.recording) recorder.stopRecording({ cancel: false });
      },
      true
    );

    // Global keyboard shortcuts & typed-message barge-in
    document.addEventListener(
      "keydown",
      (evt) => {
        if (composer.programmaticSubmit) return;
        if (
          evt.key === "Enter" &&
          !evt.shiftKey &&
          !evt.isComposing &&
          evt.target?.tagName === "TEXTAREA" &&
          !evt.target.closest("#wk-host-drawer")
        ) {
          const composerTextarea = composer.activeTextarea();
          if ((recorder.recording || recorder.transcribing) && evt.target === composerTextarea) {
            evt.preventDefault();
            evt.stopPropagation();
            if (typeof evt.stopImmediatePropagation === "function") evt.stopImmediatePropagation();
            if (recorder.recording) {
              recorder.stopRecording({
                cancel: false,
                bargeInMode: evt.altKey ? "followup" : null,
              });
            }
            return;
          }
          if (String(evt.target.value || "").trim()) {
            ttsQueue.clear();
          }
        }
      },
      true
    );

    window.addEventListener("keydown", (evt) => {
      if (evt.ctrlKey && !evt.altKey && !evt.metaKey && evt.code === "Space") {
        evt.preventDefault();
        if (recorder.recording) recorder.stopRecording({ cancel: false });
        else void recorder.startRecording({ fromContinuous: false });
        return;
      }
      if (evt.key === "Escape" && versionModal?.isOpen()) {
        evt.preventDefault();
        versionModal.setOpen(false);
        return;
      }
      if (evt.key === "Escape" && recorder.recording) {
        evt.preventDefault();
        recorder.stopRecording({ cancel: true });
        return;
      }
      if (evt.altKey && !evt.ctrlKey && !evt.metaKey) {
        const key = evt.key.toLowerCase();
        if (key === "c") {
          evt.preventDefault();
          void toggleContinuous();
        } else if (key === "m") {
          evt.preventDefault();
          toggleSpeak(!session.speakEnabled);
        } else if (key === "r") {
          evt.preventDefault();
          replayLastAssistantReply();
        } else if (key === "s") {
          evt.preventDefault();
          void abortActiveReply();
        } else if (key === "h") {
          evt.preventDefault();
          hostDrawer.setOpen(!hostDrawer.isOpen());
        }
      }
    });

    window.addEventListener("pagehide", () => {
      hostDrawer.stopDockerLoginPoll();
      chrome.disconnectObservers();
      if (composer.dictation) stopDictationPolling(composer.dictation);
      vad.stop();
      ttsQueue.clear();
    });

    window.addEventListener("pageshow", (evt) => {
      if (evt?.persisted) void restoreContinuousIfEnabled();
    });

    window.__wkHostExtension = {
      startRecording: recorder.startRecording,
      stopRecording: recorder.stopRecording,
      abortActiveReply,
      toggleContinuous,
      restoreContinuousIfEnabled,
      startNewSessionInPiWeb,
      replayLastAssistantReply,
      replayMessageText,
      buildReplayCacheKey: buildCurrentReplayCacheKey,
      REPLAY_CACHE_MAX,
      extractMessageText,
      ensureMessageReplayButtons: chrome.ensureMessageReplayButtons,
      refreshHostStatus: hostDrawer.refreshStatus,
      ensureComposerVoiceButtons: chrome.ensureComposerVoiceButtons,
      syncComposerSendButtonState: composer.syncSendButtonState,
      ensureTopHostButton: chrome.ensureTopHostButton,
      ensureBottomSpeakButton: chrome.ensureBottomSpeakButton,
      ensureDrawerMounted: hostDrawer.ensureMounted,
      openVersionModal,
      closeVersionModal: () => versionModal.setOpen(false),
      findComposerTextarea,
      mergeComposerText,
      findComposerButtons,
      beginDictationSession: composer.beginDictationSession,
      applyDictationToComposer,
      revertDictationSession,
      stopDictationPolling,
      streamPartialTranscript: recorder.streamPartialTranscript,
      submitPromptToPiWeb: composer.submitPromptToPiWeb,
      handleAgentEvent,
      speakConciseReply,
      cancelPendingCompression,
      state,
      vad,
      ttsQueue,
      SentenceSplitter,
      ContinuousVad,
    };

    void hostDrawer.refreshStatus();
    void restoreContinuousIfEnabled();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", buildUi, { once: true });
  } else {
    buildUi();
  }
