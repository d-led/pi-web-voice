  // Pi Web Composer DOM Adapter, Live Dictation Session & Send-Button Arming
  const LIVE_STT_INTERVAL_MS = 650;
  const SEND_LABEL_RE = /send|отправ|senden|傳送|发送|إرسال|전송|送信/i;
  const STEER_LABEL_RE = /steer|вклинить|引導|引导|توجيه|끼워넣기/i;
  const FOLLOWUP_LABEL_RE = /follow[- ]?up|в\s*очередь|後續|后续|متابعة|대기열/i;
  const STOP_LABEL_RE = /\bstop\b|стоп|停止|إيقاف|중지/i;

  function isVisibleComposerTextarea(el) {
    if (!el || el.disabled || el.closest("#wk-host-drawer")) return false;
    const fieldset = el.closest("fieldset");
    if (fieldset && fieldset.disabled) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 40 && rect.height > 12;
  }

  function findComposerTextarea() {
    const allExact = [...document.querySelectorAll("textarea.chat-input-textarea")].filter(
      isVisibleComposerTextarea
    );
    if (allExact.length) {
      const active = allExact.find((el) => el === document.activeElement);
      if (active) return active;
      const main = allExact.find((el) => Boolean(el.closest(".chat-input-shell")));
      if (main) return main;
      return allExact[0];
    }
    const candidates = [...document.querySelectorAll("textarea")].filter((el) => {
      if (!isVisibleComposerTextarea(el)) return false;
      const rect = el.getBoundingClientRect();
      return rect.width > 80 && rect.height > 16;
    });
    candidates.sort((a, b) => b.getBoundingClientRect().top - a.getBoundingClientRect().top);
    return candidates[0] || null;
  }

  function setReactTextareaValue(textarea, value) {
    const next = String(value ?? "");
    const prev = String(textarea.value ?? "");
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
    if (setter) setter.call(textarea, next);
    else textarea.value = next;
    // Ensure React's internal _valueTracker sees a change even if value was mutated directly.
    if (textarea._valueTracker && prev !== next) {
      try {
        textarea._valueTracker.setValue(prev);
      } catch (e) {}
    }
    // Keep caret at the end so @file / #session / /command popups do not open mid-draft.
    try {
      if (typeof textarea.setSelectionRange === "function") {
        textarea.setSelectionRange(next.length, next.length);
      }
    } catch (e) {}
    const inputEvt =
      typeof InputEvent === "function"
        ? new InputEvent("input", { bubbles: true, inputType: "insertText", data: next })
        : new Event("input", { bubbles: true });
    textarea.dispatchEvent(inputEvt);
    textarea.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function mergeComposerText(existingValue, dictatedText) {
    const existing = String(existingValue || "");
    const dictated = String(dictatedText || "").trim();
    if (!dictated) return existing;
    if (!existing.trim()) return dictated;
    return /\s$/.test(existing) ? existing + dictated : `${existing} ${dictated}`;
  }

  function resolveSessionTextarea(session) {
    if (
      session?.textarea &&
      (session.textarea.isConnected === undefined || session.textarea.isConnected) &&
      isVisibleComposerTextarea(session.textarea)
    ) {
      return session.textarea;
    }
    const found = findComposerTextarea();
    if (session && found) session.textarea = found;
    return found;
  }

  function reconcileDictationBase(session, currentValue) {
    const current = String(currentValue || "");
    if (session.appliedFull === null) {
      session.baseText = current;
      return;
    }
    if (current === session.appliedFull) return;
    const basePrefix = session.baseText.trim() ? session.baseText : "";
    const prevSuffix =
      basePrefix && session.appliedFull.startsWith(basePrefix)
        ? session.appliedFull.slice(basePrefix.length)
        : session.appliedFull;
    if (prevSuffix && current.endsWith(prevSuffix)) {
      session.baseText = current.slice(0, current.length - prevSuffix.length);
      return;
    }
    if (session.appliedFull && current.startsWith(session.appliedFull)) {
      const extra = current.slice(session.appliedFull.length);
      session.baseText = mergeComposerText(session.baseText, extra);
      return;
    }
    session.baseText = current;
  }

  function applyDictationToComposer(session, voiceText) {
    const textarea = resolveSessionTextarea(session);
    if (!textarea) return null;
    const current = String(textarea.value || "");
    reconcileDictationBase(session, current);
    const cleaned = String(voiceText || "").trim();
    const merged = mergeComposerText(session.baseText, cleaned);
    if (merged !== current) {
      setReactTextareaValue(textarea, merged);
    }
    session.streamedText = cleaned;
    session.appliedFull = merged;
    return textarea;
  }

  function revertDictationSession(session) {
    if (!session || session.appliedFull === null) return;
    const textarea = resolveSessionTextarea(session);
    if (!textarea) return;
    const current = String(textarea.value || "");
    reconcileDictationBase(session, current);
    if (session.baseText !== current) {
      setReactTextareaValue(textarea, session.baseText);
    }
    session.streamedText = "";
    session.appliedFull = null;
  }

  function stopDictationPolling(session) {
    if (!session) return;
    if (session.timer !== null) {
      window.clearInterval(session.timer);
      session.timer = null;
    }
    if (session.abortCtrl) {
      try {
        session.abortCtrl.abort();
      } catch (e) {}
      session.abortCtrl = null;
    }
    session.inFlight = false;
  }

  function findComposerButtons(textarea, { includeDisabled = false } = {}) {
    const containers = [
      textarea.closest(".chat-composer-row"),
      textarea.parentElement,
      textarea.parentElement?.parentElement,
    ].filter((el, idx, arr) => Boolean(el) && arr.indexOf(el) === idx);

    const btnSel = includeDisabled ? "button" : "button:not([disabled])";
    let buttons = [];
    for (const container of containers) {
      const found = [...container.querySelectorAll(btnSel)].filter(
        (btn) => !btn.closest("#wk-host-drawer") && !btn.closest("#wk-composer-voice")
      );
      if (found.length) {
        buttons = found;
        break;
      }
    }
    if (!buttons.length) return { sendBtn: null, steerBtn: null, followUpBtn: null };

    const labelOf = (btn) => {
      const aria =
        btn.getAttribute("data-wk-orig-aria-label") !== null
          ? btn.getAttribute("data-wk-orig-aria-label")
          : btn.getAttribute("aria-label") || "";
      const title =
        btn.getAttribute("data-wk-orig-title") !== null
          ? btn.getAttribute("data-wk-orig-title")
          : btn.getAttribute("title") || "";
      return `${aria} ${title} ${btn.textContent || ""}`.trim();
    };

    const followUpBtn =
      buttons.find((btn) => (btn.getAttribute("aria-keyshortcuts") || "").includes("Alt+Enter")) ||
      buttons.find((btn) => FOLLOWUP_LABEL_RE.test(labelOf(btn))) ||
      null;

    const steerBtn =
      buttons.find(
        (btn) => btn !== followUpBtn && Boolean(btn.querySelector(".chat-composer-run-label"))
      ) ||
      buttons.find((btn) => btn !== followUpBtn && STEER_LABEL_RE.test(labelOf(btn))) ||
      null;

    const sendBtn =
      buttons.find((btn) => {
        if (btn === steerBtn || btn === followUpBtn) return false;
        const lbl = labelOf(btn);
        return SEND_LABEL_RE.test(lbl) && !STOP_LABEL_RE.test(lbl);
      }) ||
      textarea
        .closest("form")
        ?.querySelector(
          includeDisabled ? 'button[type="submit"]' : 'button[type="submit"]:not([disabled])'
        ) ||
      null;

    return { sendBtn, steerBtn, followUpBtn };
  }

  function dispatchComposerEnter(textarea, { altKey = false } = {}) {
    textarea.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Enter",
        code: "Enter",
        keyCode: 13,
        which: 13,
        altKey,
        bubbles: true,
        cancelable: true,
      })
    );
  }

  function createComposerController({
    getSessionId,
    isStreaming,
    getBargeInMode,
    isRecording,
    isTranscribing,
    onSuppressTts,
    onAbortActiveReply,
    onStatus,
    onRequestPartialTranscript,
  }) {
    let dictationGen = 0;
    let dictation = null;
    let programmaticSubmit = false;
    const armedComposerButtons = new Set();

    function beginDictationSession({ fromContinuous = false, mimeType = "" } = {}) {
      if (dictation) stopDictationPolling(dictation);
      dictationGen += 1;
      const textarea = findComposerTextarea();
      const session = {
        gen: dictationGen,
        fromContinuous: Boolean(fromContinuous),
        mimeType: mimeType || "audio/webm",
        textarea,
        baseText: textarea ? String(textarea.value || "") : "",
        appliedFull: null,
        streamedText: "",
        lastChunkCount: 0,
        inFlight: false,
        abortCtrl: null,
        timer: null,
      };
      dictation = session;
      session.timer = window.setInterval(() => {
        void onRequestPartialTranscript(session);
      }, LIVE_STT_INTERVAL_MS);
      return session;
    }

    function endDictationSession(session) {
      stopDictationPolling(session);
      if (dictation === session) dictation = null;
    }

    function activeTextarea() {
      return (dictation && resolveSessionTextarea(dictation)) || findComposerTextarea();
    }

    function restoreComposerButton(btn, textarea) {
      btn.classList.remove("wk-send-armed", "wk-recording", "wk-transcribing");
      removeElAttr(btn, "data-wk-send-armed");
      removeElAttr(btn, "aria-busy");
      if (btn.getAttribute("data-wk-orig-title") !== null) {
        const origTitle = btn.getAttribute("data-wk-orig-title");
        if (origTitle) btn.setAttribute("title", origTitle);
        else removeElAttr(btn, "title");
        removeElAttr(btn, "data-wk-orig-title");
      }
      if (btn.getAttribute("data-wk-orig-aria-label") !== null) {
        const origLabel = btn.getAttribute("data-wk-orig-aria-label");
        if (origLabel) btn.setAttribute("aria-label", origLabel);
        else removeElAttr(btn, "aria-label");
        removeElAttr(btn, "data-wk-orig-aria-label");
      }
      if (btn.getAttribute("data-wk-unlocked-disabled") === "1") {
        removeElAttr(btn, "data-wk-unlocked-disabled");
        if (!String(textarea?.value || "").trim()) {
          btn.disabled = true;
        }
      }
    }

    function syncSendButtonState() {
      const recording = isRecording();
      const transcribing = isTranscribing();
      const textarea = activeTextarea();
      if (!recording && !transcribing) {
        for (const btn of armedComposerButtons) {
          restoreComposerButton(btn, textarea);
        }
        armedComposerButtons.clear();
        return;
      }
      if (!textarea) return;

      const { sendBtn, steerBtn, followUpBtn } = findComposerButtons(textarea, {
        includeDisabled: true,
      });
      const streamingUi = isStreaming() || Boolean(steerBtn) || Boolean(followUpBtn);
      const primaryBtn = streamingUi
        ? getBargeInMode() === "followup"
          ? followUpBtn || steerBtn
          : steerBtn || followUpBtn
        : sendBtn;

      const targets = [];
      for (const [btn, kind] of [
        [sendBtn, "send"],
        [steerBtn, "steer"],
        [followUpBtn, "followup"],
      ]) {
        if (btn && !targets.some((t) => t.btn === btn)) targets.push({ btn, kind });
      }

      const activeSet = new Set(targets.map((t) => t.btn));
      for (const prev of [...armedComposerButtons]) {
        if (!activeSet.has(prev)) {
          restoreComposerButton(prev, textarea);
          armedComposerButtons.delete(prev);
        }
      }

      for (const { btn, kind } of targets) {
        if (btn.getAttribute("data-wk-orig-title") === null) {
          btn.setAttribute("data-wk-orig-title", btn.getAttribute("title") || "");
        }
        if (btn.getAttribute("data-wk-orig-aria-label") === null) {
          btn.setAttribute("data-wk-orig-aria-label", btn.getAttribute("aria-label") || "");
        }
        btn.setAttribute("data-wk-send-armed", "1");
        btn.classList.add("wk-send-armed");
        if (recording) {
          btn.classList.remove("wk-transcribing");
          removeElAttr(btn, "aria-busy");
          if (btn === primaryBtn) btn.classList.add("wk-recording");
          else btn.classList.remove("wk-recording");
          const verb =
            kind === "steer" ? "steer" : kind === "followup" ? "queue follow-up" : "send";
          btn.setAttribute("title", `Finish recording and ${verb} (Ctrl+Space)`);
          if (btn.disabled) {
            btn.disabled = false;
            btn.setAttribute("data-wk-unlocked-disabled", "1");
          }
        } else {
          btn.classList.remove("wk-recording");
          btn.classList.add("wk-transcribing");
          btn.setAttribute("aria-busy", "true");
          btn.setAttribute("title", "Transcribing speech before sending…");
        }
        armedComposerButtons.add(btn);
      }
    }

    function clickOrEnter(textarea, btn, { altKey = false, status = "" } = {}) {
      programmaticSubmit = true;
      try {
        if (btn) btn.click();
        else dispatchComposerEnter(textarea, { altKey });
      } finally {
        programmaticSubmit = false;
      }
      if (status) onStatus(status);
      return true;
    }

    async function waitForComposerAction(textarea, { mode = "steer", timeoutMs = 260 } = {}) {
      const started = performance.now();
      // Always yield at least once so React flushes state & updates button onClick closures.
      await new Promise((r) => setTimeout(r, 25));
      while (true) {
        const buttons = findComposerButtons(textarea);
        const hasTarget =
          isStreaming() || buttons.steerBtn || buttons.followUpBtn
            ? Boolean(mode === "followup" ? buttons.followUpBtn : buttons.steerBtn)
            : Boolean(buttons.sendBtn);
        if (hasTarget || performance.now() - started >= timeoutMs) {
          return buttons;
        }
        await new Promise((r) => setTimeout(r, 20));
      }
    }

    async function submitPromptToPiWeb(
      promptText,
      { bargeInMode = getBargeInMode(), dictationSession = null } = {}
    ) {
      const text = String(promptText || "").trim();
      if (!text) return false;

      const mode = bargeInMode === "followup" || bargeInMode === "abort" ? bargeInMode : "steer";
      let textarea = dictationSession
        ? resolveSessionTextarea(dictationSession)
        : findComposerTextarea();

      // If a composer exists in the DOM but is briefly busy (e.g. fieldset disabled), wait rather than
      // bypassing the composer and losing typed text or attachments.
      if (!textarea && document.querySelector("textarea.chat-input-textarea")) {
        for (let i = 0; i < 10 && !textarea; i++) {
          await new Promise((r) => setTimeout(r, 25));
          textarea = findComposerTextarea();
        }
      }

      if (textarea) {
        textarea.focus();
        if (dictationSession) {
          applyDictationToComposer(dictationSession, text);
        } else {
          setReactTextareaValue(textarea, mergeComposerText(textarea.value, text));
        }

        let { sendBtn, steerBtn, followUpBtn } = await waitForComposerAction(textarea, { mode });
        if (isStreaming() || steerBtn || followUpBtn) {
          if (mode === "abort") {
            await onAbortActiveReply();
            for (let i = 0; i < 16; i++) {
              await new Promise((r) => setTimeout(r, 50));
              ({ sendBtn } = findComposerButtons(textarea));
              if (sendBtn && !isStreaming()) break;
            }
            return clickOrEnter(textarea, sendBtn, { status: "Sent to Pi" });
          }

          onSuppressTts(true);
          if (mode === "followup") {
            return clickOrEnter(textarea, followUpBtn, {
              altKey: true,
              status: "Queued follow-up",
            });
          }
          return clickOrEnter(textarea, steerBtn, { status: "Steered Pi" });
        }
        return clickOrEnter(textarea, sendBtn);
      }

      const sessionId = getSessionId();
      if (sessionId) {
        if (isStreaming() && mode === "abort") {
          await onAbortActiveReply();
        }
        const streamingBehavior =
          isStreaming() && mode !== "abort" ? (mode === "followup" ? "followUp" : "steer") : null;
        if (streamingBehavior) onSuppressTts(true);
        const ok = await requestSendPrompt(sessionId, text, streamingBehavior);
        if (ok && streamingBehavior) {
          onStatus(mode === "followup" ? "Queued follow-up" : "Steered Pi");
        }
        return ok;
      }
      return false;
    }

    return {
      beginDictationSession,
      endDictationSession,
      activeTextarea,
      syncSendButtonState,
      submitPromptToPiWeb,
      get dictation() {
        return dictation;
      },
      set dictation(val) {
        dictation = val;
      },
      get dictationGen() {
        return dictationGen;
      },
      get programmaticSubmit() {
        return programmaticSubmit;
      },
    };
  }
