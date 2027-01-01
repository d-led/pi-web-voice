  // Top-Panel Host & Continuous, Bottom Speak, Composer Talk & Message Replay Chrome Mounting
  const COMPLETION_SOUND_LABELS = new Set([
    "enable completion sound",
    "disable completion sound",
    "включить звук завершения",
    "выключить звук завершения",
    "activer le son de complétion",
    "désactiver le son de complétion",
    "开启完成提示音",
    "关闭完成提示音",
    "開啟完成提示音",
    "關閉完成提示音",
    "완료 알림음 켜기",
    "완료 알림음 끄기",
    "تفعيل صوت الاكتمال",
    "تعطيل صوت الاكتمال",
  ]);

  const SPEAK_ON_ICON_SVG =
    '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M2 10v3"></path>' +
    '<path d="M6 6v11"></path>' +
    '<path d="M10 3v18"></path>' +
    '<path d="M14 8v7"></path>' +
    '<path d="M18 5v13"></path>' +
    '<path d="M22 10v3"></path>' +
    "</svg>";

  const SPEAK_OFF_ICON_SVG =
    '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M2 10v3"></path>' +
    '<path d="M6 6v11"></path>' +
    '<path d="M10 3v18"></path>' +
    '<path d="M14 8v7"></path>' +
    '<path d="M18 5v13"></path>' +
    '<path d="M22 10v3"></path>' +
    '<line x1="2" y1="2" x2="22" y2="22"></line>' +
    "</svg>";

  const REPLAY_ICON_SVG =
    '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon>' +
    '<path d="M15.54 8.46a5 5 0 0 1 0 7.07"></path>' +
    '<path d="M19.07 4.93a10 10 0 0 1 0 14.14"></path>' +
    "</svg>";

  const REPLAY_STOP_ICON_SVG =
    '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"></rect>' +
    "</svg>";

  const INFO_ICON_SVG =
    '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<circle cx="12" cy="12" r="10"></circle>' +
    '<line x1="12" y1="16" x2="12" y2="12"></line>' +
    '<line x1="12" y1="8" x2="12.01" y2="8"></line>' +
    "</svg>";

  function isCompletionSoundButton(el) {
    if (!el || el.tagName !== "BUTTON") return false;
    if (el.closest("#wk-host-drawer") || el.closest("#wk-composer-voice")) {
      return false;
    }
    const aria = String(el.getAttribute("aria-label") || "").trim().toLowerCase();
    const title = String(el.getAttribute("title") || "").trim().toLowerCase();
    return (
      COMPLETION_SOUND_LABELS.has(aria) ||
      COMPLETION_SOUND_LABELS.has(title) ||
      /completion\s+sound/i.test(aria) ||
      /completion\s+sound/i.test(title)
    );
  }

  function findCompletionSoundButton() {
    for (const btn of document.querySelectorAll("button")) {
      if (isCompletionSoundButton(btn)) return btn;
    }
    return null;
  }

  function findToolsButton() {
    const exact = [...document.querySelectorAll('button[data-top-panel-button="tools"]')].filter(
      (btn) => !btn.closest("#wk-host-drawer")
    );
    if (exact.length) return exact[0];
    const mobile = [
      ...document.querySelectorAll('button[data-mobile-toolbar-action="tools"]'),
    ].filter((btn) => !btn.closest("#wk-host-drawer"));
    if (mobile.length) return mobile[0];
    return null;
  }

  function findMainComposerRow() {
    const textarea = findComposerTextarea();
    if (textarea) {
      const row = textarea.closest(".chat-composer-row");
      if (row && !row.closest("#wk-host-drawer")) return row;
    }
    const rows = [...document.querySelectorAll(".chat-composer-row")].filter(
      (el) => !el.closest("#wk-host-drawer")
    );
    return rows.find((el) => Boolean(el.closest(".chat-input-shell"))) || rows[0] || null;
  }

  function applyTopPanelButtonLayout(els, toolsBtn, isMobile) {
    if (!els?.btn) return;
    els.btn.classList.toggle("wk-mobile", isMobile);
    if (isMobile) {
      els.btn.style.width = toolsBtn.style?.width || "40px";
      if (els.label) els.label.style.display = "none";
      if (els.icon) {
        els.icon.setAttribute("width", "16");
        els.icon.setAttribute("height", "16");
      }
    } else {
      els.btn.style.width = "";
      if (els.label) els.label.style.display = "";
      if (els.icon) {
        els.icon.setAttribute("width", "12");
        els.icon.setAttribute("height", "12");
      }
    }
  }

  function hasUnmountedCopyMessageButton() {
    for (const btn of document.querySelectorAll("button")) {
      if (!isCopyMessageButton(btn)) continue;
      if (btn.nextElementSibling?.getAttribute?.("data-wk-replay") !== "1") return true;
    }
    return false;
  }

  function createChromeMount({
    isSpeakEnabled,
    isRecording,
    isTranscribing,
    isVadActive,
    hasActivePlayback,
    onStopReplay,
    onReplayMessage,
    onStatus,
    getDrawer,
    getVersionModal,
    syncSendButtons,
    getActiveComposerTextarea,
  }) {
    const replayStyleObservers = new Set();
    const observedCopyBtns = typeof WeakSet === "function" ? new WeakSet() : null;
    const replayBtnMeta = typeof WeakMap === "function" ? new WeakMap() : null;
    const replayBtns = new Set();
    let activeReplayBtn = null;
    let composerObserver = null;
    let lastStatusText = "Ready";

    const topHostBtn = document.createElement("button");
    topHostBtn.type = "button";
    topHostBtn.id = "wk-top-host";
    topHostBtn.className = "wk-top-host-btn";
    topHostBtn.setAttribute("data-top-panel-button", "wk-host");
    topHostBtn.setAttribute("aria-label", "Host settings");
    topHostBtn.setAttribute("aria-pressed", "false");
    topHostBtn.title = "Voice, Docker Sandbox, Host Browser & Auth (Alt+H)";
    topHostBtn.innerHTML =
      '<svg class="wk-host-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0" aria-hidden="true">' +
      '<circle cx="12" cy="12" r="3"></circle>' +
      '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"></path>' +
      "</svg>";
    const topHostIcon = topHostBtn.querySelector("svg");
    const topHostLabel = document.createElement("span");
    topHostLabel.className = "top-bar-label";
    topHostLabel.textContent = "Host";
    topHostBtn.appendChild(topHostLabel);
    const topHostEls = { btn: topHostBtn, icon: topHostIcon, label: topHostLabel };

    const topContBtn = document.createElement("button");
    topContBtn.type = "button";
    topContBtn.id = "wk-top-cont";
    topContBtn.className = "wk-top-cont-btn";
    topContBtn.setAttribute("data-top-panel-button", "wk-continuous");
    topContBtn.setAttribute("aria-label", "Continuous listening");
    topContBtn.setAttribute("aria-pressed", "false");
    topContBtn.title = "Hands-free Continuous VAD (Alt+C)";
    topContBtn.innerHTML =
      '<svg class="wk-cont-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0" aria-hidden="true">' +
      '<circle cx="12" cy="12" r="2"></circle>' +
      '<path d="M16.24 7.76a6 6 0 0 1 0 8.49m-8.48-.01a6 6 0 0 1 0-8.49m11.31-2.82a10 10 0 0 1 0 14.14m-14.14 0a10 10 0 0 1 0-14.14"></path>' +
      "</svg>";
    const topContIcon = topContBtn.querySelector("svg");
    const topContLabel = document.createElement("span");
    topContLabel.className = "top-bar-label";
    topContLabel.textContent = "Continuous";
    topContBtn.appendChild(topContLabel);
    const topContEls = { btn: topContBtn, icon: topContIcon, label: topContLabel };

    const bottomSpeakBtn = document.createElement("button");
    bottomSpeakBtn.type = "button";
    bottomSpeakBtn.id = "wk-bottom-speak";

    const versionInfoBtn = document.createElement("button");
    versionInfoBtn.type = "button";
    versionInfoBtn.id = "wk-version-btn";
    versionInfoBtn.className = "wk-version-btn";
    versionInfoBtn.setAttribute("aria-label", "Version info");
    versionInfoBtn.setAttribute("aria-haspopup", "dialog");
    versionInfoBtn.setAttribute("aria-expanded", "false");
    versionInfoBtn.title = "Component versions, Docker builds & CI pipelines";
    versionInfoBtn.innerHTML = INFO_ICON_SVG;

    const composerWrap = document.createElement("span");
    composerWrap.id = "wk-composer-voice";
    composerWrap.className = "wk-composer-voice";
    const composerTalkBtn = document.createElement("button");
    composerTalkBtn.type = "button";
    composerTalkBtn.id = "wk-composer-talk";
    composerTalkBtn.className = "wk-composer-btn wk-primary";
    composerTalkBtn.title = "Record voice (Ctrl+Space)";
    composerTalkBtn.setAttribute("aria-label", "Talk");
    composerTalkBtn.innerHTML =
      '<svg class="wk-mic-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<rect x="9" y="2" width="6" height="12" rx="3"></rect>' +
      '<path d="M5 10v2a7 7 0 0 0 14 0v-2"></path>' +
      '<line x1="12" y1="19" x2="12" y2="22"></line>' +
      "</svg>";
    const composerTalkLabel = document.createElement("span");
    composerTalkLabel.className = "wk-composer-talk-label";
    composerTalkLabel.textContent = "Talk";
    composerTalkBtn.appendChild(composerTalkLabel);

    const composerCancelBtn = document.createElement("button");
    composerCancelBtn.type = "button";
    composerCancelBtn.id = "wk-composer-cancel";
    composerCancelBtn.className = "wk-composer-btn wk-composer-cancel";
    composerCancelBtn.style.display = "none";
    composerCancelBtn.title = "Cancel recording (Esc)";
    composerCancelBtn.setAttribute("aria-label", "Cancel recording");
    composerCancelBtn.textContent = "Cancel";

    composerWrap.appendChild(composerTalkBtn);
    composerWrap.appendChild(composerCancelBtn);

    function renderBottomSpeakButton() {
      const enabled = Boolean(isSpeakEnabled());
      bottomSpeakBtn.className = "wk-bottom-speak-btn" + (enabled ? "" : " wk-muted");
      bottomSpeakBtn.setAttribute("aria-pressed", enabled ? "true" : "false");
      const label = enabled ? "Disable spoken replies" : "Enable spoken replies";
      bottomSpeakBtn.setAttribute("aria-label", label);
      bottomSpeakBtn.title = `${label} (Alt+M)`;
      bottomSpeakBtn.textContent = "";
      bottomSpeakBtn.innerHTML = enabled ? SPEAK_ON_ICON_SVG : SPEAK_OFF_ICON_SVG;
    }

    function ensureBottomSpeakButton() {
      const soundBtn = findCompletionSoundButton();
      if (!soundBtn || !soundBtn.parentElement) return false;
      if (soundBtn.style?.height) {
        bottomSpeakBtn.style.height = soundBtn.style.height;
        versionInfoBtn.style.height = soundBtn.style.height;
      }
      if (soundBtn.style?.width) {
        bottomSpeakBtn.style.width = soundBtn.style.width;
        versionInfoBtn.style.width = soundBtn.style.width;
      }
      const parent = soundBtn.parentElement;
      if (
        bottomSpeakBtn.parentElement !== parent ||
        bottomSpeakBtn.previousElementSibling !== soundBtn ||
        !bottomSpeakBtn.isConnected
      ) {
        parent.insertBefore(bottomSpeakBtn, soundBtn.nextSibling);
      }
      if (versionInfoBtn.parentElement !== parent || !versionInfoBtn.isConnected) {
        parent.appendChild(versionInfoBtn);
      }
      return true;
    }

    function syncReplayVisibility(copyBtn, replayBtn) {
      if (!copyBtn || !replayBtn) return;
      if (replayBtn === activeReplayBtn) {
        replayBtn.style.opacity = "1";
        replayBtn.style.pointerEvents = "auto";
        return;
      }
      const op = copyBtn.style?.opacity;
      const pe = copyBtn.style?.pointerEvents;
      if (op === "0") {
        replayBtn.style.opacity = "0";
        replayBtn.style.pointerEvents = "none";
      } else if (op !== undefined && op !== "") {
        replayBtn.style.opacity = op;
        replayBtn.style.pointerEvents = pe || "auto";
      } else {
        replayBtn.style.opacity = "";
        replayBtn.style.pointerEvents = "";
      }
    }

    function setReplayButtonVisual(btn, isReplaying) {
      if (!btn) return;
      btn.className = "wk-msg-replay-btn" + (isReplaying ? " wk-replaying" : "");
      btn.setAttribute("aria-pressed", isReplaying ? "true" : "false");
      const label = isReplaying ? "Stop replay" : "Replay message";
      btn.setAttribute("aria-label", label);
      btn.title = label;
      btn.innerHTML = isReplaying ? REPLAY_STOP_ICON_SVG : REPLAY_ICON_SVG;
      const copyBtn = replayBtnMeta ? replayBtnMeta.get(btn) : null;
      if (copyBtn) syncReplayVisibility(copyBtn, btn);
    }

    function syncReplayButtonsState() {
      if (activeReplayBtn && !hasActivePlayback()) {
        activeReplayBtn = null;
      }
      for (const btn of replayBtns) {
        if (btn.isConnected === false) {
          replayBtns.delete(btn);
          continue;
        }
        setReplayButtonVisual(btn, btn === activeReplayBtn);
      }
    }

    function createMessageReplayButton(copyBtn) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("data-wk-replay", "1");
      if (replayBtnMeta) replayBtnMeta.set(btn, copyBtn);
      replayBtns.add(btn);
      setReplayButtonVisual(btn, false);
      btn.addEventListener("click", (evt) => {
        if (evt && typeof evt.preventDefault === "function") evt.preventDefault();
        if (evt && typeof evt.stopPropagation === "function") evt.stopPropagation();
        if (activeReplayBtn === btn && hasActivePlayback()) {
          activeReplayBtn = null;
          onStopReplay();
          syncReplayButtonsState();
          onStatus("Ready");
          return;
        }
        const started = onReplayMessage(extractMessageText(copyBtn));
        activeReplayBtn = started ? btn : null;
        syncReplayButtonsState();
      });
      if (
        typeof MutationObserver === "function" &&
        (!observedCopyBtns || !observedCopyBtns.has(copyBtn))
      ) {
        const obs = new MutationObserver(() => syncReplayVisibility(copyBtn, btn));
        try {
          obs.observe(copyBtn, { attributes: true, attributeFilter: ["style"] });
          replayStyleObservers.add(obs);
          if (observedCopyBtns) observedCopyBtns.add(copyBtn);
        } catch (e) {}
      }
      return btn;
    }

    function ensureMessageReplayButtons() {
      let added = 0;
      for (const btn of document.querySelectorAll("button")) {
        if (!isCopyMessageButton(btn)) continue;
        const parent = btn.parentElement;
        if (!parent) continue;
        if (btn.nextElementSibling?.getAttribute?.("data-wk-replay") === "1") {
          syncReplayVisibility(btn, btn.nextElementSibling);
          continue;
        }
        const replayBtn = createMessageReplayButton(btn);
        parent.insertBefore(replayBtn, btn.nextSibling);
        added += 1;
      }
      return added;
    }

    function ensureTopHostButton() {
      const toolsBtn = findToolsButton();
      if (!toolsBtn || !toolsBtn.parentElement) return false;
      const isMobile = Boolean(toolsBtn.getAttribute("data-mobile-toolbar-action"));
      applyTopPanelButtonLayout(topHostEls, toolsBtn, isMobile);
      const parent = toolsBtn.parentElement;
      if (
        topHostBtn.parentElement !== parent ||
        topHostBtn.previousElementSibling !== toolsBtn ||
        !topHostBtn.isConnected
      ) {
        parent.insertBefore(topHostBtn, toolsBtn.nextSibling);
      }
      applyTopPanelButtonLayout(topContEls, toolsBtn, isMobile);
      if (
        topContBtn.parentElement !== parent ||
        topContBtn.previousElementSibling !== topHostBtn ||
        !topContBtn.isConnected
      ) {
        parent.insertBefore(topContBtn, topHostBtn.nextSibling);
      }
      return true;
    }

    function ensureComposerVoiceButtons() {
      const row = findMainComposerRow();
      if (!row) return false;
      if (composerWrap.parentElement !== row || !composerWrap.isConnected) {
        row.appendChild(composerWrap);
      }
      return true;
    }

    function updateStatusTitle(text) {
      lastStatusText = String(text || "Ready");
      topContBtn.title =
        lastStatusText !== "Ready"
          ? `Hands-free Continuous VAD (Alt+C) — ${lastStatusText}`
          : "Hands-free Continuous VAD (Alt+C)";
    }

    function updateDockButtons() {
      ensureComposerVoiceButtons();
      ensureTopHostButton();
      ensureBottomSpeakButton();
      renderBottomSpeakButton();
      syncReplayButtonsState();
      syncSendButtons();

      const recording = isRecording();
      const transcribing = isTranscribing();
      const vadActive = isVadActive();

      composerTalkLabel.textContent = "Talk";
      composerTalkBtn.className = "wk-composer-btn wk-primary";
      composerTalkBtn.setAttribute("aria-label", "Talk");
      if (recording) {
        composerTalkBtn.style.display = "none";
        composerTalkBtn.disabled = false;
        composerTalkBtn.title = "Record voice (Ctrl+Space)";
        composerCancelBtn.style.display = "inline-flex";
      } else if (transcribing) {
        composerTalkBtn.style.display = "inline-flex";
        composerTalkBtn.disabled = true;
        composerTalkBtn.title = "Transcribing speech before sending…";
        composerCancelBtn.style.display = "none";
      } else {
        composerTalkBtn.style.display = "inline-flex";
        composerTalkBtn.disabled = false;
        composerTalkBtn.title = "Record voice (Ctrl+Space)";
        composerCancelBtn.style.display = "none";
      }

      topContBtn.classList.toggle("active", Boolean(vadActive));
      topContBtn.classList.toggle("wk-recording", Boolean(recording));
      topContBtn.setAttribute("aria-pressed", vadActive ? "true" : "false");
      topContLabel.textContent = vadActive ? "Continuous ●" : "Continuous";
      topContBtn.title =
        lastStatusText && lastStatusText !== "Ready"
          ? `Hands-free Continuous VAD (Alt+C) — ${lastStatusText}`
          : "Hands-free Continuous VAD (Alt+C)";
    }

    function startObserver() {
      if (typeof MutationObserver !== "function") return;
      let mountScheduled = false;
      const scheduleMount = () => {
        if (mountScheduled) return;
        mountScheduled = true;
        const run = () => {
          mountScheduled = false;
          ensureComposerVoiceButtons();
          ensureTopHostButton();
          ensureBottomSpeakButton();
          ensureMessageReplayButtons();
          const drawer = getDrawer();
          if (drawer) drawer.ensureMounted();
          const versionModal = typeof getVersionModal === "function" ? getVersionModal() : null;
          if (versionModal) versionModal.ensureMounted();
          if (isRecording() || isTranscribing()) syncSendButtons();
        };
        if (typeof window.requestAnimationFrame === "function") {
          window.requestAnimationFrame(run);
        } else {
          setTimeout(run, 0);
        }
      };
      composerObserver = new MutationObserver(() => {
        const needComposer =
          !composerWrap.isConnected ||
          !composerWrap.parentElement?.classList?.contains("chat-composer-row");
        const needTopHost =
          !topHostBtn.isConnected ||
          topHostBtn.previousElementSibling?.getAttribute?.("data-top-panel-button") !== "tools" ||
          !topContBtn.isConnected ||
          topContBtn.previousElementSibling !== topHostBtn;
        const needBottomSpeak =
          !bottomSpeakBtn.isConnected ||
          !isCompletionSoundButton(bottomSpeakBtn.previousElementSibling) ||
          !versionInfoBtn.isConnected;
        const drawer = getDrawer();
        const needDrawer = Boolean(
          drawer &&
            ((!drawer.backdrop.isConnected || drawer.backdrop.parentElement !== document.body) ||
              (!drawer.drawer.isConnected || drawer.drawer.parentElement !== document.body))
        );
        const versionModal = typeof getVersionModal === "function" ? getVersionModal() : null;
        const needVersionModal = Boolean(
          versionModal &&
            ((!versionModal.backdrop.isConnected ||
              versionModal.backdrop.parentElement !== document.body) ||
              (!versionModal.modal.isConnected ||
                versionModal.modal.parentElement !== document.body))
        );
        let needSendArm = false;
        if (isRecording() || isTranscribing()) {
          const ta = getActiveComposerTextarea();
          if (ta) {
            const { sendBtn, steerBtn, followUpBtn } = findComposerButtons(ta, {
              includeDisabled: true,
            });
            needSendArm = [sendBtn, steerBtn, followUpBtn].some(
              (b) => b && b.getAttribute("data-wk-send-armed") !== "1"
            );
          }
        }
        if (
          needComposer ||
          needTopHost ||
          needBottomSpeak ||
          needDrawer ||
          needVersionModal ||
          needSendArm ||
          hasUnmountedCopyMessageButton()
        ) {
          scheduleMount();
        }
      });
      composerObserver.observe(document.body, { childList: true, subtree: true });
    }

    function disconnectObservers() {
      if (composerObserver) {
        try {
          composerObserver.disconnect();
        } catch (e) {}
        composerObserver = null;
      }
      for (const obs of replayStyleObservers) {
        try {
          obs.disconnect();
        } catch (e) {}
      }
      replayStyleObservers.clear();
    }

    function setHostActive(open) {
      topHostBtn.classList.toggle("active", open);
      topHostBtn.setAttribute("aria-pressed", open ? "true" : "false");
    }

    function setVersionActive(open) {
      versionInfoBtn.classList.toggle("active", open);
      versionInfoBtn.setAttribute("aria-expanded", open ? "true" : "false");
    }

    // Initial mount
    ensureTopHostButton();
    renderBottomSpeakButton();
    ensureBottomSpeakButton();
    ensureMessageReplayButtons();
    ensureComposerVoiceButtons();

    return {
      topHostBtn,
      topContBtn,
      bottomSpeakBtn,
      versionInfoBtn,
      composerTalkBtn,
      composerCancelBtn,
      ensureTopHostButton,
      ensureBottomSpeakButton,
      ensureComposerVoiceButtons,
      ensureMessageReplayButtons,
      setHostActive,
      setVersionActive,
      updateStatusTitle,
      updateDockButtons,
      startObserver,
      disconnectObservers,
    };
  }
