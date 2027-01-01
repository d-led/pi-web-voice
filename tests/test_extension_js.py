"""Node-backed unit tests for the Wilhelm extension JS modules and bundle."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from pi_web_voice.assets_bundle import (
    EXTENSION_MODULE_ORDER,
    EXTENSION_MODULES_DIR,
    build_extension_js,
)

_DOM_HARNESS = Path(__file__).resolve().parent / "extension_dom_harness.cjs"


def _run_node_harness(
    tmp_path: Path,
    name: str,
    harness: str,
    expected_marker: str,
    *,
    extra_args: list[str] | None = None,
) -> None:
    bundle_file = tmp_path / "wilhelm-extension.js"
    bundle_file.write_bytes(build_extension_js())
    harness_file = tmp_path / name
    harness_file.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        ["node", str(harness_file), str(bundle_file), str(_DOM_HARNESS), *(extra_args or ())],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert expected_marker in proc.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_extension_js_appends_to_composer_and_gracefully_steers(tmp_path):
    harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { createFakeElClass } = require(process.argv[3]);

const docCaptureListeners = new Map();
const FakeEl = createFakeElClass({ docCaptureListeners });

const body = new FakeEl("body");
const topBar = new FakeEl("div", { class: "top-bar" });
const toolsBtn = new FakeEl("button", { "data-top-panel-button": "tools", title: "Tool definitions", "aria-label": "Tool definitions", textContent: "Tools" });
const topBarAfter = new FakeEl("div", { class: "top-bar-spacer" });
topBar.appendChild(toolsBtn);
topBar.appendChild(topBarAfter);
body.appendChild(topBar);
const shell = new FakeEl("fieldset", { class: "chat-input-shell" });
const row = new FakeEl("div", { class: "chat-composer-row" });
const textarea = new FakeEl("textarea", { class: "chat-input-textarea" });
row.appendChild(textarea);
shell.appendChild(row);
const bottomControls = new FakeEl("div", { class: "chat-bottom-controls" });
const soundBtn = new FakeEl("button", {
  "aria-label": "Enable completion sound",
  title: "Enable completion sound",
});
soundBtn.style.height = "28px";
soundBtn.style.width = "28px";
const bottomAfter = new FakeEl("button", { "aria-label": "Other control", textContent: "More" });
bottomControls.appendChild(soundBtn);
bottomControls.appendChild(bottomAfter);
shell.appendChild(bottomControls);
body.appendChild(shell);

// Keep track of submitted messages + simulated composer attachments.
let composerAttachments = ["screenshot.png"];
let submissions = [];

function makeComposerMode(mode) {
  for (const ch of row.children) {
    if (ch !== textarea) {
      ch.parentElement = null;
      ch.isConnected = false;
    }
  }
  row.children = [textarea];
  if (mode === "idle") {
    const sendBtn = new FakeEl("button", { "aria-label": "Send", title: "Send", textContent: "Send" });
    sendBtn.addEventListener("click", () => {
      submissions.push({ kind: "send", text: textarea.value, attachments: [...composerAttachments] });
      textarea.value = "";
      composerAttachments = [];
    });
    row.appendChild(sendBtn);
    return { sendBtn };
  }
  const stopBtn = new FakeEl("button", { "aria-label": "Stop", title: "Stop agent" });
  stopBtn.addEventListener("click", () => submissions.push({ kind: "stop" }));
  const steerBtn = new FakeEl("button", { "aria-label": "Steer", title: "Deliver after current tool" });
  steerBtn.appendChild(new FakeEl("span", { class: "chat-composer-run-label", textContent: "Steer" }));
  steerBtn.addEventListener("click", () => {
    submissions.push({ kind: "steer", text: textarea.value, attachments: [...composerAttachments] });
    textarea.value = "";
    composerAttachments = [];
  });
  const followUpBtn = new FakeEl("button", {
    "aria-label": "Follow-up",
    "aria-keyshortcuts": "Alt+Enter",
    title: "Queue this message",
  });
  followUpBtn.appendChild(new FakeEl("span", { class: "chat-composer-run-label", textContent: "Follow-up" }));
  followUpBtn.addEventListener("click", () => {
    submissions.push({ kind: "followup", text: textarea.value, attachments: [...composerAttachments] });
    textarea.value = "";
    composerAttachments = [];
  });
  row.appendChild(stopBtn);
  row.appendChild(steerBtn);
  row.appendChild(followUpBtn);
  return { stopBtn, steerBtn, followUpBtn };
}

const fetchCalls = [];
let nextFinalSttResolver = null;
const sandbox = {
  console,
  setTimeout,
  clearTimeout,
  setInterval: () => 1,
  clearInterval: () => {},
  performance: { now: () => Date.now() },
  Event: class Event { constructor(type) { this.type = type; } },
  InputEvent: class InputEvent { constructor(type, opts) { this.type = type; Object.assign(this, opts); } },
  KeyboardEvent: class KeyboardEvent { constructor(type, opts) { this.type = type; Object.assign(this, opts); } },
  Blob: class Blob { constructor(parts, opts) { this.parts = parts; this.type = opts?.type || ""; } },
  FormData: class FormData {
    constructor() { this.fields = new Map(); }
    append(k, v) { this.fields.set(k, v); }
    get(k) { return this.fields.get(k); }
  },
  AbortController: class AbortController {
    constructor() { this.signal = { aborted: false }; }
    abort() { this.signal.aborted = true; }
  },
  HTMLTextAreaElement: { prototype: {} },
  navigator: {},
  innerWidth: 1280,
  innerHeight: 800,
  addEventListener: () => {},
  fetch: async (url, init) => {
    fetchCalls.push({ url, init });
    if (url === "/wk/api/stt/transcribe" && init?.body?.get?.("partial") === "true") {
      return {
        ok: true,
        status: 200,
        json: async () => ({ text: "streaming live words", display_text: "streaming live words", partial: true }),
      };
    }
    if (url === "/wk/api/stt/transcribe" && nextFinalSttResolver) {
      const fn = nextFinalSttResolver;
      nextFinalSttResolver = null;
      return fn(init);
    }
    if (url === "/wk/api/tts/compress") {
      const reqBody = JSON.parse(init?.body || "{}");
      return {
        ok: true,
        status: 200,
        json: async () => ({
          text: "Compressed final answer.",
          compressed: true,
          language: reqBody.voice || "en",
          source: "pi_web_llm",
        }),
      };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  },
  document: {
    readyState: "complete",
    body,
    activeElement: null,
    createElement: (tag) => {
      const el = new FakeEl(tag);
      // Allow dock/drawer querySelector lookups to find real children first, then dummy elements safely.
      el.querySelector = (sel) => FakeEl.prototype.querySelector.call(el, sel) || new FakeEl("button");
      el.querySelectorAll = (sel) => FakeEl.prototype.querySelectorAll.call(el, sel);
      return el;
    },
    querySelector: (sel) => body.querySelector(sel),
    querySelectorAll: (sel) => body.querySelectorAll(sel),
    addEventListener: (type, fn, capture) => {
      if (capture) {
        if (!docCaptureListeners.has(type)) docCaptureListeners.set(type, []);
        docCaptureListeners.get(type).push(fn);
      }
    },
  },
  window: null,
};
sandbox.window = sandbox;
sandbox.localStorage = { getItem: () => null, setItem: () => {} };
const sessionStore = new Map();
sandbox.sessionStorage = {
  getItem: (k) => (sessionStore.has(k) ? sessionStore.get(k) : null),
  setItem: (k, v) => sessionStore.set(k, String(v)),
  removeItem: (k) => sessionStore.delete(k),
};
const windowListeners = new Map();
sandbox.addEventListener = (type, fn) => {
  if (!windowListeners.has(type)) windowListeners.set(type, []);
  windowListeners.get(type).push(fn);
};
sandbox.removeEventListener = (type, fn) => {
  const list = windowListeners.get(type);
  if (!list) return;
  const idx = list.indexOf(fn);
  if (idx !== -1) list.splice(idx, 1);
};
let lastAssignedUrl = null;
sandbox.location = {
  assign: (url) => { lastAssignedUrl = url; },
  reload: () => {},
};
let audioCtxState = "running";
let audioCtxResumes = 0;
sandbox.navigator.mediaDevices = {
  getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }),
};
sandbox.AudioContext = class FakeAudioContext {
  constructor() { this.state = audioCtxState; }
  createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
  createAnalyser() {
    return { fftSize: 1024, smoothingTimeConstant: 0, getFloatTimeDomainData() {} };
  }
  async resume() {
    audioCtxResumes += 1;
    if (audioCtxState === "running") this.state = "running";
  }
  close() {}
};

vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), sandbox);

(async () => {
  const ext = sandbox.__wkHostExtension;
  assert.ok(ext, "__wkHostExtension should be registered");
  assert.equal(ext.state.languageChoice, "en");
  assert.equal(ext.state.voiceChoice, "en");

  // 1. mergeComposerText appends cleanly without overwriting existing draft.
  assert.equal(ext.mergeComposerText("", "hello"), "hello");
  assert.equal(ext.mergeComposerText("Look at this:", "fix it"), "Look at this: fix it");
  assert.equal(ext.mergeComposerText("Line 1\n", "Line 2"), "Line 1\nLine 2");

  // 2. Idle submission appends to existing draft and preserves composer attachments.
  makeComposerMode("idle");
  textarea.value = "Check this image:";
  composerAttachments = ["diagram.png"];
  ext.state.isStreaming = false;
  ext.state.activeSessionId = "sess-1";
  const okIdle = await ext.submitPromptToPiWeb("explain the bug");
  assert.equal(okIdle, true);
  assert.deepEqual(submissions, [
    { kind: "send", text: "Check this image: explain the bug", attachments: ["diagram.png"] },
  ]);

  // 3. Streaming submission defaults to graceful steer through composer (keeps draft + attachments, no abort).
  submissions = [];
  fetchCalls.length = 0;
  makeComposerMode("streaming");
  textarea.value = "Also check:";
  composerAttachments = ["trace.png"];
  ext.state.isStreaming = true;
  ext.state.bargeInMode = "steer";
  const okSteer = await ext.submitPromptToPiWeb("the timeout handling");
  assert.equal(okSteer, true);
  assert.deepEqual(submissions, [
    { kind: "steer", text: "Also check: the timeout handling", attachments: ["trace.png"] },
  ]);
  assert.equal(
    fetchCalls.some((c) => typeof c.init?.body === "string" && c.init.body.includes('"abort"')),
    false,
    "Default steer mode must NOT abort the running command"
  );
  assert.equal(ext.state.suppressTtsUntilNextMessage, true);

  // 4. While suppressTtsUntilNextMessage is active, trailing tokens from the interrupted
  //    message do not resume speaking; the next assistant message_start re-enables TTS.
  const spoken = [];
  ext.ttsQueue.enqueue = (s) => spoken.push(s);
  ext.handleAgentEvent("sess-1", {
    type: "message_update",
    assistantMessageEvent: { type: "text_delta", delta: "Trailing old sentence. " },
  });
  ext.handleAgentEvent("sess-1", {
    type: "message_end",
    message: { role: "assistant" },
  });
  assert.deepEqual(spoken, [], "Old interrupted message must stay silent");

  ext.handleAgentEvent("sess-1", {
    type: "message_start",
    message: { role: "assistant" },
  });
  ext.handleAgentEvent("sess-1", {
    type: "message_update",
    assistantMessageEvent: { type: "text_delta", delta: "New steered reply. " },
  });
  assert.deepEqual(spoken, ["New steered reply."]);

  // 5. Follow-up mode clicks Follow-up button while preserving draft + attachments.
  submissions = [];
  makeComposerMode("streaming");
  textarea.value = "Next task:";
  composerAttachments = ["spec.png"];
  ext.state.isStreaming = true;
  const okFollow = await ext.submitPromptToPiWeb("update docs", { bargeInMode: "followup" });
  assert.equal(okFollow, true);
  assert.deepEqual(submissions, [
    { kind: "followup", text: "Next task: update docs", attachments: ["spec.png"] },
  ]);

  // 6. Live streaming dictation appends progressively into chat composer before sending,
  //    preserving pre-existing typed text, attachments, and concurrent @file uploads.
  submissions = [];
  makeComposerMode("idle");
  ext.state.isStreaming = false;
  textarea.value = "Please review:";
  composerAttachments = ["diagram.png"];
  const liveSession = ext.beginDictationSession({ fromContinuous: true, mimeType: "audio/webm" });

  // Stream partial #1 -> appears in composer immediately after existing draft
  ext.applyDictationToComposer(liveSession, "the login");
  assert.equal(textarea.value, "Please review: the login");
  assert.deepEqual(composerAttachments, ["diagram.png"]);
  assert.equal(textarea._selStart, textarea.value.length);

  // Simulate async non-image file upload inserting "@auth.ts" at the end while speaking
  textarea.value = textarea.value + " @auth.ts";

  // Stream partial #2 -> keeps BOTH pre-existing text AND "@auth.ts", updates streamed words
  ext.applyDictationToComposer(liveSession, "the login flow");
  assert.equal(textarea.value, "Please review: @auth.ts the login flow");
  assert.deepEqual(composerAttachments, ["diagram.png"]);

  // Final submission replaces only the streamed suffix and sends combined text + attachments
  const okStreamed = await ext.submitPromptToPiWeb("the login flow carefully.", {
    dictationSession: liveSession,
  });
  ext.stopDictationPolling(liveSession);
  assert.equal(okStreamed, true);
  assert.deepEqual(submissions, [
    {
      kind: "send",
      text: "Please review: @auth.ts the login flow carefully.",
      attachments: ["diagram.png"],
    },
  ]);

  // 7. Cancelling a recording reverts ONLY the streamed voice tail and keeps typed draft + attachments.
  makeComposerMode("idle");
  textarea.value = "Keep this draft";
  composerAttachments = ["mockup.png"];
  const cancelSession = ext.beginDictationSession({ fromContinuous: true, mimeType: "audio/webm" });
  ext.applyDictationToComposer(cancelSession, "accidental noise");
  assert.equal(textarea.value, "Keep this draft accidental noise");
  ext.revertDictationSession(cancelSession);
  ext.stopDictationPolling(cancelSession);
  assert.equal(textarea.value, "Keep this draft");
  assert.deepEqual(composerAttachments, ["mockup.png"]);

  // 8. streamPartialTranscript sends partial=true and streams words into composer during recording.
  fetchCalls.length = 0;
  makeComposerMode("idle");
  textarea.value = "Draft:";
  composerAttachments = ["chart.png"];
  ext.state.recording = true;
  ext.state.recordingCancelled = false;
  ext.state.mediaChunks = [new Uint8Array([1, 2]), new Uint8Array([3, 4])];
  const pollSession = ext.beginDictationSession({ fromContinuous: true, mimeType: "audio/webm" });
  await ext.streamPartialTranscript(pollSession);
  ext.stopDictationPolling(pollSession);
  ext.state.recording = false;
  ext.state.mediaChunks = [];
  assert.equal(textarea.value, "Draft: streaming live words");
  assert.deepEqual(composerAttachments, ["chart.png"]);
  assert.equal(
    fetchCalls.some((c) => c.url === "/wk/api/stt/transcribe" && c.init?.body?.get?.("partial") === "true"),
    true,
    "Partial streaming pass must post partial=true to /wk/api/stt/transcribe"
  );

  // 9. When side chat textarea is also mounted earlier in DOM, findComposerTextarea prefers main composer.
  const sideChatTextarea = new FakeEl("textarea", {
    class: "chat-input-textarea",
    "aria-label": "Ask in side chat",
  });
  body.children.unshift(sideChatTextarea);
  sideChatTextarea.parentElement = body;
  assert.equal(ext.findComposerTextarea(), textarea);
  body.children.shift();

  // 10. Continuous mode persists across new-session navigation & pagehide, and clears on explicit toggle off.
  assert.equal(ext.vad.active, false);
  await ext.toggleContinuous();
  assert.equal(ext.vad.active, true);
  assert.equal(sessionStore.get("wk_continuous_mode_v1"), "1");

  // Starting a new session navigates and keeps the preference enabled.
  ext.state.activeSessionCwd = "/workspace";
  lastAssignedUrl = null;
  const startedNew = await ext.startNewSessionInPiWeb("");
  assert.equal(startedNew, true);
  assert.equal(lastAssignedUrl, "/?cwd=%2Fworkspace");
  assert.equal(sessionStore.get("wk_continuous_mode_v1"), "1");

  // pagehide stops the active audio stream without clearing sessionStorage.
  for (const fn of windowListeners.get("pagehide") || []) fn({});
  assert.equal(ext.vad.active, false);
  assert.equal(sessionStore.get("wk_continuous_mode_v1"), "1");

  // Fresh page load with wk_continuous_mode_v1=1 automatically restores continuous mode on buildUi().
  const prevTopHost = topBar.querySelector("#wk-top-host");
  if (prevTopHost) {
    const idx = topBar.children.indexOf(prevTopHost);
    if (idx !== -1) topBar.children.splice(idx, 1);
    prevTopHost.parentElement = null;
    prevTopHost.isConnected = false;
  }
  const reloadSandbox = { ...sandbox };
  reloadSandbox.window = reloadSandbox;
  reloadSandbox.__wkExtensionLoaded = false;
  audioCtxState = "suspended";
  audioCtxResumes = 0;
  const reloadListeners = new Map();
  reloadSandbox.addEventListener = (type, fn) => {
    if (!reloadListeners.has(type)) reloadListeners.set(type, []);
    reloadListeners.get(type).push(fn);
  };
  reloadSandbox.removeEventListener = (type, fn) => {
    const list = reloadListeners.get(type);
    if (!list) return;
    const idx = list.indexOf(fn);
    if (idx !== -1) list.splice(idx, 1);
  };
  vm.createContext(reloadSandbox);
  vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), reloadSandbox);
  await new Promise((r) => setTimeout(r, 20));
  const ext2 = reloadSandbox.__wkHostExtension;
  assert.equal(ext2.vad.active, true, "Continuous mode should auto-restore on new session page load");
  assert.equal(audioCtxResumes, 1, "Suspended AudioContext should attempt immediate resume");

  // When AudioContext remains suspended after load, a user gesture resumes it and clears the listener.
  audioCtxState = "running";
  for (const fn of [...(reloadListeners.get("pointerdown") || [])]) fn({});
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(audioCtxResumes, 2, "Gesture listener should resume suspended AudioContext");
  assert.equal((reloadListeners.get("pointerdown") || []).length, 0, "Resume listener should detach after resume");

  // bfcache pageshow also restores continuous mode when still enabled.
  for (const fn of reloadListeners.get("pagehide") || []) fn({});
  assert.equal(ext2.vad.active, false);
  for (const fn of reloadListeners.get("pageshow") || []) fn({ persisted: true });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(ext2.vad.active, true, "bfcache restore should re-enable continuous mode");

  // Explicitly toggling continuous mode OFF clears the preference.
  await ext2.toggleContinuous();
  assert.equal(ext2.vad.active, false);
  assert.equal(sessionStore.has("wk_continuous_mode_v1"), false);

  // 11. Talk button is mounted inside .chat-composer-row (no floating voice dock, no redundant
  //     "Stop & send" button), and clicking Send while recording stops recording, waits for final
  //     STT transcription (despite lag), and only then submits the complete transcript.
  assert.equal(body.querySelector("#wk-voice-dock"), null, "Floating voice dock must be removed completely");
  const { sendBtn: idleSendBtn } = makeComposerMode("idle");
  textarea.value = "";
  idleSendBtn.disabled = true; // Pi Web disables Send when textarea is empty
  composerAttachments = ["voice-note.png"];
  submissions = [];
  assert.equal(ext.ensureComposerVoiceButtons(), true);
  const composerVoice = row.querySelector("#wk-composer-voice");
  assert.ok(composerVoice, "Inline composer voice cluster must be mounted inside .chat-composer-row");
  const inlineTalk = composerVoice.querySelector("#wk-composer-talk");
  const inlineCancel = composerVoice.querySelector("#wk-composer-cancel");
  assert.ok(inlineTalk, "Inline Talk button must exist");
  assert.ok(inlineCancel, "Inline Cancel button must exist");
  assert.equal(inlineTalk.children[0].textContent, "Talk");
  assert.equal(inlineCancel.style.display, "none");

  const detectedButtons = ext.findComposerButtons(textarea, { includeDisabled: true });
  assert.equal(detectedButtons.sendBtn, idleSendBtn, "Built-in Send button must be found");
  assert.notEqual(detectedButtons.sendBtn, inlineTalk, "Inline Talk button must never be mistaken for Send");
  assert.notEqual(detectedButtons.sendBtn, inlineCancel, "Inline Cancel button must never be mistaken for Send");

  // Fake MediaRecorder that emits one audio chunk when stopped.
  class FakeMediaRecorder {
    static isTypeSupported() { return true; }
    constructor() { this.state = "inactive"; this.ondataavailable = null; this.onstop = null; }
    start() { this.state = "recording"; }
    stop() {
      this.state = "inactive";
      if (this.ondataavailable) this.ondataavailable({ data: { size: 4, bytes: new Uint8Array([1, 2, 3, 4]) } });
      if (this.onstop) void this.onstop();
    }
  }
  sandbox.MediaRecorder = FakeMediaRecorder;
  reloadSandbox.MediaRecorder = FakeMediaRecorder;

  // Prepare a delayed final STT response to simulate speech recognition lag.
  let resolveStt = null;
  nextFinalSttResolver = () =>
    new Promise((resolve) => {
      resolveStt = () =>
        resolve({
          ok: true,
          status: 200,
          json: async () => ({
            text: "complete recognized sentence",
            prompt_text: "complete recognized sentence",
          }),
        });
    });

  // Start recording via Talk button.
  inlineTalk.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(ext.state.recording, true, "Clicking Talk starts recording");
  assert.equal(inlineTalk.style.display, "none", "No redundant Stop & send button should be shown while recording");
  assert.equal(inlineCancel.style.display, "inline-flex", "Cancel button should be shown while recording");
  assert.equal(idleSendBtn.disabled, false, "Send button must be unlocked while recording even if input is empty");
  assert.equal(idleSendBtn.classList.contains("wk-send-armed"), true, "Send button must be armed while recording");
  assert.equal(idleSendBtn.classList.contains("wk-recording"), true, "Send button shows active recording state");
  assert.equal(idleSendBtn.getAttribute("title"), "Finish recording and send (Ctrl+Space)");

  // Simulate laggy partial transcript already sitting in the textarea.
  ext.applyDictationToComposer(ext.state.dictation, "complete");
  assert.equal(textarea.value, "complete");

  // Clicking Send MUST NOT immediately send the partial text "complete"; it must stop recording & wait for STT.
  idleSendBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(submissions, [], "Send must NOT immediately send laggy partial text before STT finishes");
  assert.equal(ext.state.recording, false, "Recording stops after clicking Send");
  assert.equal(ext.state.transcribing, true, "Extension waits for final STT before submitting");
  assert.equal(idleSendBtn.classList.contains("wk-transcribing"), true, "Send shows waiting/transcribing state");
  assert.equal(idleSendBtn.getAttribute("aria-busy"), "true");
  assert.equal(inlineTalk.style.display, "inline-flex");
  assert.equal(inlineTalk.disabled, true, "Talk is disabled while transcribing");
  assert.equal(inlineCancel.style.display, "none");

  // Clicking Send or pressing Enter a second time while transcribing must also be swallowed.
  idleSendBtn.click();
  textarea.dispatchEvent({ key: "Enter", shiftKey: false, isComposing: false, type: "keydown" });
  await new Promise((r) => setTimeout(r, 15));
  assert.deepEqual(submissions, [], "Duplicate Send/Enter during transcription must be ignored");

  // Once final STT resolves, the complete transcript is submitted with attachments preserved.
  assert.ok(resolveStt, "Final /wk/api/stt/transcribe request must have been issued");
  resolveStt();
  await new Promise((r) => setTimeout(r, 60));
  assert.deepEqual(submissions, [
    { kind: "send", text: "complete recognized sentence", attachments: ["voice-note.png"] },
  ]);
  assert.equal(ext.state.transcribing, false);
  assert.equal(ext.ttsQueue._muted, false, "TTS must be unmuted after successful transcription");
  assert.equal(inlineTalk.disabled, false, "Talk is re-enabled after submit completes");
  assert.equal(inlineTalk.children[0].textContent, "Talk");
  assert.equal(idleSendBtn.classList.contains("wk-send-armed"), false, "Send armed class cleared after submit");
  assert.equal(idleSendBtn.getAttribute("aria-busy"), null);
  assert.equal(idleSendBtn.getAttribute("title"), "Send", "Original Send title restored");
  assert.equal(idleSendBtn.disabled, true, "Previously-disabled Send returns to disabled when textarea is empty");

  // 11b. Cancelling a recording on an empty composer restores disabled Send & Talk cleanly.
  idleSendBtn.disabled = true;
  textarea.value = "";
  submissions = [];
  inlineTalk.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(ext.state.recording, true);
  assert.equal(idleSendBtn.disabled, false);
  inlineCancel.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(ext.state.recording, false);
  assert.deepEqual(submissions, []);
  assert.equal(inlineTalk.style.display, "inline-flex");
  assert.equal(inlineTalk.disabled, false);
  assert.equal(idleSendBtn.disabled, true, "Cancelling on empty composer re-disables Send");
  assert.equal(idleSendBtn.classList.contains("wk-send-armed"), false);

  // 11c. Pressing Enter in the composer while recording waits for final STT instead of sending partial text.
  textarea.value = "Draft:";
  composerAttachments = ["doc.png"];
  idleSendBtn.disabled = false;
  submissions = [];
  nextFinalSttResolver = () =>
    new Promise((resolve) => {
      resolveStt = () =>
        resolve({
          ok: true,
          status: 200,
          json: async () => ({ text: "sent via enter", prompt_text: "sent via enter" }),
        });
    });
  inlineTalk.click();
  await new Promise((r) => setTimeout(r, 20));
  ext.applyDictationToComposer(ext.state.dictation, "sent via");
  textarea.dispatchEvent({ key: "Enter", shiftKey: false, isComposing: false, type: "keydown" });
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(submissions, [], "Enter during recording must wait for final STT");
  resolveStt();
  await new Promise((r) => setTimeout(r, 60));
  assert.deepEqual(submissions, [
    { kind: "send", text: "Draft: sent via enter", attachments: ["doc.png"] },
  ]);

  // 11d. During streaming, clicking Steer while recording waits for STT and steers,
  //      while clicking Stop (abort agent) is NOT intercepted.
  const { stopBtn: streamStopBtn, steerBtn: streamSteerBtn, followUpBtn: streamFollowBtn } = makeComposerMode("streaming");
  ext.state.isStreaming = true;
  ext.state.bargeInMode = "steer";
  textarea.value = "";
  composerAttachments = [];
  submissions = [];
  nextFinalSttResolver = () =>
    new Promise((resolve) => {
      resolveStt = () =>
        resolve({
          ok: true,
          status: 200,
          json: async () => ({ text: "focus on tests", prompt_text: "focus on tests" }),
        });
    });
  inlineTalk.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(streamSteerBtn.classList.contains("wk-recording"), true);
  assert.equal(streamFollowBtn.classList.contains("wk-send-armed"), true);
  assert.equal(streamStopBtn.classList.contains("wk-send-armed"), false, "Agent Stop button must not be hijacked");
  streamStopBtn.click();
  assert.deepEqual(submissions, [{ kind: "stop" }], "Agent Stop button still fires immediately");
  submissions = [];
  streamSteerBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(submissions, [], "Steer waits for final STT before submitting");
  resolveStt();
  await new Promise((r) => setTimeout(r, 60));
  assert.deepEqual(submissions, [{ kind: "steer", text: "focus on tests", attachments: [] }]);
  ext.state.isStreaming = false;

  // 12. Concise voice mode suppresses intermediate messages and speaks only the compressed
  //     final assistant message once on turn completion.
  const conciseSpoken = [];
  ext.ttsQueue.enqueue = (s) => conciseSpoken.push(s);
  fetchCalls.length = 0;
  ext.state.speakEnabled = true;
  ext.state.conciseVoice = true;
  ext.state.suppressTtsUntilNextMessage = false;
  ext.handleAgentEvent("sess-1", { type: "agent_start" });
  // Intermediate pre-tool assistant message must NOT be spoken.
  ext.handleAgentEvent("sess-1", { type: "message_start", message: { role: "assistant" } });
  ext.handleAgentEvent("sess-1", {
    type: "message_update",
    assistantMessageEvent: { type: "text_delta", delta: "Let me check the files first. " },
  });
  ext.handleAgentEvent("sess-1", { type: "message_end", message: { role: "assistant" } });
  assert.deepEqual(conciseSpoken, [], "Intermediate message must stay silent in concise mode");

  // Final assistant message streams silently, then compresses & speaks once on agent_end/agent_settled.
  ext.handleAgentEvent("sess-1", { type: "message_start", message: { role: "assistant" } });
  ext.handleAgentEvent("sess-1", {
    type: "message_update",
    assistantMessageEvent: { type: "text_delta", delta: "Here is a very long detailed final explanation." },
  });
  ext.handleAgentEvent("sess-1", { type: "message_end", message: { role: "assistant" } });
  assert.deepEqual(conciseSpoken, [], "Final message must wait until turn completes before compressing");

  ext.handleAgentEvent("sess-1", { type: "agent_end" });
  // Subsequent duplicate completion events (prompt_done / agent_settled) must not double-speak.
  ext.handleAgentEvent("sess-1", { type: "agent_settled" });
  await new Promise((r) => setTimeout(r, 20));
  const compressCalls = fetchCalls.filter((c) => c.url === "/wk/api/tts/compress");
  assert.equal(compressCalls.length, 1, "Final message must be sent to /wk/api/tts/compress exactly once");
  assert.equal(
    JSON.parse(compressCalls[0].init.body).text,
    "Here is a very long detailed final explanation."
  );
  assert.deepEqual(conciseSpoken, ["Compressed final answer."]);

  // 13. Host settings and Continuous buttons are placed right after Tools on upper panel (no floating dock).
  assert.equal(body.querySelector("#wk-voice-dock"), null, "Floating voice dock must not exist");
  // Test against a clean top bar (simulating a single loaded extension instance on the page).
  topBar.children = [toolsBtn, topBarAfter];
  toolsBtn.parentElement = topBar;
  topBarAfter.parentElement = topBar;
  assert.equal(ext2.ensureTopHostButton(), true);
  assert.equal(
    topBar.children[0],
    toolsBtn,
    "Tools button should stay first in the upper panel"
  );
  const topHostBtn = topBar.children[1];
  assert.ok(topHostBtn && topHostBtn.id === "wk-top-host", "Host button must appear right after Tools");
  const topContBtn = topBar.children[2];
  assert.ok(topContBtn && topContBtn.id === "wk-top-cont", "Continuous button must appear right after Host");
  assert.equal(topBar.children[3], topBarAfter, "Following upper panel elements must stay after Continuous");
  assert.equal(topHostBtn.getAttribute("aria-pressed"), "false");
  topHostBtn.click();
  assert.equal(topHostBtn.getAttribute("aria-pressed"), "true", "Clicking Host opens drawer and sets aria-pressed");
  assert.equal(topHostBtn.classList.contains("active"), true);
  topHostBtn.click();
  assert.equal(topHostBtn.getAttribute("aria-pressed"), "false", "Clicking Host again closes drawer");

  // 14. Speak icon button is placed right after Enable completion sound on bottom panel (no floating dock).
  assert.equal(body.querySelector("#wk-voice-dock"), null, "Floating voice dock must not exist");
  bottomControls.children = [soundBtn, bottomAfter];
  soundBtn.parentElement = bottomControls;
  bottomAfter.parentElement = bottomControls;
  assert.equal(ext2.ensureBottomSpeakButton(), true);
  assert.equal(bottomControls.children[0], soundBtn);
  const bottomSpeakBtn = bottomControls.children[1];
  assert.ok(
    bottomSpeakBtn && bottomSpeakBtn.id === "wk-bottom-speak",
    "Speak button must appear right after Enable completion sound"
  );
  assert.equal(bottomControls.children[2], bottomAfter);
  assert.equal(bottomSpeakBtn.textContent, "", "Speak toggle must be icon-only with no text label");
  assert.equal(bottomSpeakBtn.innerHTML.includes("<svg"), true, "Speak ON must render an SVG icon");
  assert.equal(bottomSpeakBtn.innerHTML.includes("<line "), false, "Speak ON icon must not show a slash");
  assert.equal(bottomSpeakBtn.getAttribute("aria-label"), "Disable spoken replies");
  assert.equal(bottomSpeakBtn.style.height, "28px");
  assert.equal(bottomSpeakBtn.style.width, "28px");
  ext2.state.speakEnabled = true;
  bottomSpeakBtn.click();
  assert.equal(ext2.state.speakEnabled, false);
  assert.equal(bottomSpeakBtn.textContent, "");
  assert.equal(bottomSpeakBtn.innerHTML.includes("<line "), true, "Speak OFF icon must show a slash");
  assert.equal(bottomSpeakBtn.getAttribute("aria-label"), "Enable spoken replies");
  assert.equal(bottomSpeakBtn.getAttribute("aria-pressed"), "false");
  assert.equal(bottomSpeakBtn.classList.contains("wk-muted"), true);
  bottomSpeakBtn.click();
  assert.equal(ext2.state.speakEnabled, true);
  assert.equal(bottomSpeakBtn.textContent, "");
  assert.equal(bottomSpeakBtn.innerHTML.includes("<line "), false);
  assert.equal(bottomSpeakBtn.getAttribute("aria-pressed"), "true");
  assert.equal(bottomSpeakBtn.classList.contains("wk-muted"), false);

  // 15. Replay button is placed as a small loudspeaker icon right after Copy message on every message.
  assert.equal(body.querySelector("#wk-voice-dock"), null, "Floating voice dock must not exist");
  // Build a user message and an assistant message matching @agegr/pi-web structure.
  const userMsg = new FakeEl("div", { class: "user-message-wrap" });
  const userText = new FakeEl("div", { class: "markdown-body markdown-user-message", textContent: "Hello assistant" });
  const userActions = new FakeEl("div", { class: "msg-actions" });
  const userCopyBtn = new FakeEl("button", { title: "Copy message", textContent: "Copy" });
  userCopyBtn.style.opacity = "0";
  userCopyBtn.style.pointerEvents = "none";
  const userEditWrap = new FakeEl("div", { class: "edit-wrap" });
  userActions.appendChild(userCopyBtn);
  userActions.appendChild(userEditWrap);
  userMsg.appendChild(userText);
  userMsg.appendChild(userActions);
  body.appendChild(userMsg);

  const asstMsg = new FakeEl("div", { "data-message-role": "assistant" });
  const asstDetails = new FakeEl("details");
  asstDetails.appendChild(new FakeEl("div", { class: "markdown-body", textContent: "Hidden thinking" }));
  const asstBody = new FakeEl("div", { class: "markdown-body", textContent: "Final answer text." });
  const asstActions = new FakeEl("div", { class: "msg-actions" });
  const asstCopyBtn = new FakeEl("button", { title: "Copy message", textContent: "Copy" });
  asstCopyBtn.style.opacity = "1";
  asstCopyBtn.style.pointerEvents = "auto";
  const asstTime = new FakeEl("span", { textContent: "12:00" });
  asstActions.appendChild(asstCopyBtn);
  asstActions.appendChild(asstTime);
  asstMsg.appendChild(asstDetails);
  asstMsg.appendChild(asstBody);
  asstMsg.appendChild(asstActions);
  body.appendChild(asstMsg);

  assert.equal(ext2.ensureMessageReplayButtons(), 2, "Should mount Replay icon on both messages");
  assert.equal(ext2.ensureMessageReplayButtons(), 0, "Should be idempotent on repeated calls");
  const userReplay = userActions.children[1];
  assert.equal(userReplay.getAttribute("data-wk-replay"), "1", "User Replay icon must be right after Copy message");
  assert.equal(userActions.children[2], userEditWrap);
  assert.equal(userReplay.style.opacity, "0", "Replay icon mirrors hidden Copy button opacity");
  assert.equal(userReplay.innerHTML.includes("<svg"), true, "Replay button must render a loudspeaker SVG icon");

  const asstReplay = asstActions.children[1];
  assert.equal(asstReplay.getAttribute("data-wk-replay"), "1", "Assistant Replay icon must be right after Copy message");
  assert.equal(asstActions.children[2], asstTime);
  assert.equal(asstReplay.style.opacity, "1", "Replay icon mirrors visible Copy button opacity");

  const replayed = [];
  let replayActive = false;
  let replayCleared = 0;
  Object.defineProperty(ext2.ttsQueue, "hasActiveOrQueued", {
    get: () => replayActive,
    configurable: true,
  });
  ext2.ttsQueue.replayStream = (text) => {
    replayed.push([text]);
    replayActive = true;
    return true;
  };
  ext2.ttsQueue.clear = () => {
    replayCleared += 1;
    replayActive = false;
  };

  // First click starts replaying user message; button stays visible with stop state.
  userReplay.click();
  assert.deepEqual(replayed, [["Hello assistant"]]);
  assert.equal(userReplay.getAttribute("aria-pressed"), "true");
  assert.equal(userReplay.getAttribute("aria-label"), "Stop replay");
  assert.equal(userReplay.classList.contains("wk-replaying"), true);
  assert.equal(userReplay.style.opacity, "1", "Active replay button stays visible even if copy button is hidden");

  // Second click on the same Replay button stops speaking and restores icon/opacity.
  userReplay.click();
  assert.equal(replayCleared, 1, "Second click on same Replay button must stop TTS playback");
  assert.equal(userReplay.getAttribute("aria-pressed"), "false");
  assert.equal(userReplay.getAttribute("aria-label"), "Replay message");
  assert.equal(userReplay.classList.contains("wk-replaying"), false);
  assert.equal(userReplay.style.opacity, "0");

  // Clicking a different message switches replay to that message.
  userReplay.click();
  assert.equal(userReplay.getAttribute("aria-pressed"), "true");
  asstReplay.click();
  assert.deepEqual(replayed, [["Hello assistant"], ["Hello assistant"], ["Final answer text."]]);
  assert.equal(userReplay.getAttribute("aria-pressed"), "false");
  assert.equal(asstReplay.getAttribute("aria-pressed"), "true");
  // Second click on assistant message stops it.
  asstReplay.click();
  assert.equal(replayCleared, 2);
  assert.equal(asstReplay.getAttribute("aria-pressed"), "false");

  // 16. Floating voice dock is completely removed and Continuous button works on the upper panel.
  assert.equal(body.querySelector("#wk-voice-dock"), null, "Floating panel must be completely removed");
  assert.equal(ext2.vad.active, false);
  topContBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(ext2.vad.active, true, "Clicking upper-panel Continuous button enables VAD");
  assert.equal(topContBtn.getAttribute("aria-pressed"), "true");
  assert.equal(topContBtn.classList.contains("active"), true);
  topContBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(ext2.vad.active, false, "Clicking upper-panel Continuous button again disables VAD");
  assert.equal(topContBtn.getAttribute("aria-pressed"), "false");
  assert.equal(topContBtn.classList.contains("active"), false);

  console.log("JS_EXTENSION_TESTS_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_harness(tmp_path, "harness.cjs", harness, "JS_EXTENSION_TESTS_OK")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_replay_switch_while_speaking_keeps_stop_icon_and_can_stop(tmp_path):
    harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { createFakeElClass } = require(process.argv[3]);
const FakeEl = createFakeElClass({ stubQuerySelector: true });

const body = new FakeEl("body");
const head = new FakeEl("head");
const document = {
  body,
  head,
  documentElement: { style: {} },
  readyState: "complete",
  createElement: (tag) => new FakeEl(tag),
  getElementById: () => null,
  querySelectorAll: (sel) => body.querySelectorAll(sel),
  querySelector: () => null,
  addEventListener: () => {},
  removeEventListener: () => {},
};

const createdAudio = [];
let nextUrlId = 0;
class FakeAudio {
  constructor(url) {
    this.url = url;
    this._src = url;
    this.paused = true;
    this.ended = false;
    this.listeners = new Map();
    this.pauseCalls = 0;
    this.playCalls = 0;
    createdAudio.push(this);
  }
  get src() { return this._src; }
  set src(v) {
    this._src = v;
    if (v === "") {
      // Simulate real browsers firing an async media error when src is cleared.
      setTimeout(() => this.emit("error"), 0);
    }
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }
  emit(type) {
    for (const fn of [...(this.listeners.get(type) || [])]) fn();
  }
  play() {
    this.playCalls += 1;
    this.paused = false;
    return Promise.resolve();
  }
  pause() {
    this.pauseCalls += 1;
    this.paused = true;
  }
}

const fetchCalls = [];
const sandbox = {
  window: null,
  document,
  navigator: {},
  location: { origin: "http://127.0.0.1:7860", pathname: "/", reload() {} },
  console,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  addEventListener: () => {},
  removeEventListener: () => {},
  Promise,
  AbortController,
  URL: {
    createObjectURL: () => `blob:fake-${++nextUrlId}`,
    revokeObjectURL: () => {},
  },
  Audio: FakeAudio,
  EventSource: class { constructor() {} addEventListener() {} close() {} },
  fetch: async (url, init) => {
    const bodyText = init?.body ? JSON.parse(init.body).text : "";
    fetchCalls.push(bodyText);
    if (url === "/wk/api/tts/synthesize" || url === "/wk/api/tts/stream") {
      return {
        ok: true,
        status: 200,
        headers: { get: (k) => (String(k).toLowerCase() === "content-type" ? "audio/wav" : "en") },
        blob: async () => ({ text: bodyText }),
      };
    }
    return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({}) };
  },
  localStorage: { getItem: () => null, setItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), sandbox);
const ext = sandbox.__wkHostExtension;

function addAssistantMessage(text) {
  const wrap = new FakeEl("div", { "data-message-role": "assistant" });
  wrap.appendChild(new FakeEl("div", { class: "markdown-body", textContent: text }));
  const actions = new FakeEl("div");
  const copyBtn = new FakeEl("button", { title: "Copy message", textContent: "Copy" });
  copyBtn.style.opacity = "1";
  actions.appendChild(copyBtn);
  wrap.appendChild(actions);
  body.appendChild(wrap);
  ext.ensureMessageReplayButtons();
  return actions.children[1];
}

const flush = () => new Promise((r) => setTimeout(r, 15));

(async () => {
  const prevReplay = addAssistantMessage("Previous message spoken here.");
  const lastReplay = addAssistantMessage("Last message spoken here.");

  // 1. Replay the last message; wait until its FakeAudio is actively playing.
  lastReplay.click();
  await flush();
  assert.equal(createdAudio.length, 1);
  assert.equal(lastReplay.getAttribute("aria-pressed"), "true");
  assert.equal(lastReplay.getAttribute("aria-label"), "Stop replay");
  assert.equal(lastReplay.classList.contains("wk-replaying"), true);
  assert.equal(ext.ttsQueue.hasActiveOrQueued, true);

  // 2. While the last message is still playing, click Replay on the previous message.
  prevReplay.click();
  await flush();
  assert.equal(createdAudio.length, 2, "Should stop previous audio and start the new replay");
  assert.equal(createdAudio[0].pauseCalls >= 1, true, "First message audio must be stopped");
  assert.equal(createdAudio[1].paused, false, "Previous message audio should still be playing");
  assert.equal(ext.ttsQueue.hasActiveOrQueued, true, "Queue must stay active after old drain exits");
  assert.equal(lastReplay.getAttribute("aria-pressed"), "false");
  assert.equal(lastReplay.getAttribute("aria-label"), "Replay message");
  assert.equal(prevReplay.getAttribute("aria-pressed"), "true", "Previous message icon must switch to Stop replay");
  assert.equal(prevReplay.getAttribute("aria-label"), "Stop replay");
  assert.equal(prevReplay.classList.contains("wk-replaying"), true);

  // 3. Clicking Stop replay on the previous message stops it cleanly instead of restarting.
  prevReplay.click();
  await flush();
  assert.equal(createdAudio.length, 2, "Second click must stop playback, not spawn a new audio");
  assert.equal(createdAudio[1].paused, true, "Active audio must be paused");
  assert.equal(ext.ttsQueue.hasActiveOrQueued, false);
  assert.equal(prevReplay.getAttribute("aria-pressed"), "false");
  assert.equal(prevReplay.getAttribute("aria-label"), "Replay message");
  assert.equal(prevReplay.classList.contains("wk-replaying"), false);

  console.log("REPLAY_SWITCH_TEST_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_harness(tmp_path, "replay_switch.cjs", harness, "REPLAY_SWITCH_TEST_OK")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_replay_streams_pcm_and_caches_last_10_audios(tmp_path):
    harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { createFakeElClass } = require(process.argv[3]);
const FakeEl = createFakeElClass({ stubQuerySelector: true });

const body = new FakeEl("body");
const document = {
  body,
  head: new FakeEl("head"),
  documentElement: { style: {} },
  readyState: "complete",
  createElement: (tag) => new FakeEl(tag),
  getElementById: () => null,
  querySelectorAll: () => [],
  querySelector: () => null,
  addEventListener: () => {},
  removeEventListener: () => {},
};

const scheduledSources = [];
let ctxClosed = 0;
let readerCancelled = 0;
class FakeAudioContext {
  constructor() {
    this.state = "running";
    this.currentTime = 0;
    this.destination = {};
  }
  resume() { return Promise.resolve(); }
  suspend() { return Promise.resolve(); }
  close() { ctxClosed += 1; }
  createBuffer(channels, length, sampleRate) {
    const chData = Array.from({ length: channels }, () => new Float32Array(length));
    return {
      numberOfChannels: channels,
      length,
      sampleRate,
      duration: length / sampleRate,
      getChannelData: (c) => chData[c],
    };
  }
  createBufferSource() {
    const src = {
      buffer: null,
      onended: null,
      startedAt: null,
      stopped: false,
      connect() {},
      start(when) {
        src.startedAt = when;
        scheduledSources.push(src);
        // Simulate playback ending promptly after start.
        setTimeout(() => {
          if (!src.stopped && src.onended) src.onended();
        }, 5);
      },
      stop() { src.stopped = true; },
    };
    return src;
  }
}

const createdAudioBlobs = [];
class FakeAudio {
  constructor(url) {
    this.url = url;
    this.paused = true;
    this.ended = false;
    this.listeners = new Map();
    createdAudioBlobs.push(url);
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) { this.listeners.get(type)?.delete(fn); }
  play() {
    this.paused = false;
    setTimeout(() => {
      this.ended = true;
      for (const fn of [...(this.listeners.get("ended") || [])]) fn();
    }, 5);
    return Promise.resolve();
  }
  pause() { this.paused = true; }
}

const blobRegistry = new Map();
let blobId = 0;
let streamFetchCount = 0;
let pendingChunkResolver = null;
let stallAfterFirstChunk = false;

function makePcmStreamResponse(chunks) {
  let idx = 0;
  return {
    ok: true,
    status: 200,
    headers: {
      get: (k) => {
        const lower = String(k).toLowerCase();
        if (lower === "content-type") return "audio/pcm";
        if (lower === "x-audio-sample-rate") return "22050";
        if (lower === "x-audio-channels") return "1";
        if (lower === "x-audio-sample-width") return "2";
        if (lower === "x-detected-language") return "en";
        return null;
      },
    },
    body: {
      getReader: () => ({
        async read() {
          if (idx === 1 && stallAfterFirstChunk) {
            return await new Promise((resolve) => {
              pendingChunkResolver = resolve;
            });
          }
          if (idx >= chunks.length) return { value: undefined, done: true };
          return { value: chunks[idx++], done: false };
        },
        async cancel() {
          readerCancelled += 1;
          if (pendingChunkResolver) {
            const r = pendingChunkResolver;
            pendingChunkResolver = null;
            r({ value: undefined, done: true });
          }
        },
      }),
    },
  };
}

class FakeBlob {
  constructor(parts, opts = {}) {
    this.parts = parts;
    this.type = opts.type || "";
    const arrays = parts.map((p) => {
      if (ArrayBuffer.isView(p)) return new Uint8Array(p.buffer, p.byteOffset, p.byteLength);
      if (p && typeof p.byteLength === "number") return new Uint8Array(p);
      return new Uint8Array(0);
    });
    const total = arrays.reduce((a, b) => a + b.byteLength, 0);
    const out = new Uint8Array(total);
    let off = 0;
    for (const a of arrays) { out.set(a, off); off += a.byteLength; }
    this.bytes = out;
    this.size = total;
  }
}

const sandbox = {
  window: null,
  document,
  navigator: {},
  location: { origin: "http://127.0.0.1:7860", pathname: "/", reload() {} },
  console,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  addEventListener: () => {},
  removeEventListener: () => {},
  Promise,
  AbortController,
  AudioContext: FakeAudioContext,
  Blob: FakeBlob,
  URL: {
    createObjectURL: (blob) => {
      const url = `blob:cached-${++blobId}`;
      blobRegistry.set(url, blob);
      return url;
    },
    revokeObjectURL: () => {},
  },
  Audio: FakeAudio,
  EventSource: class { constructor() {} addEventListener() {} close() {} },
  fetch: async (url) => {
    if (url === "/wk/api/tts/stream") {
      streamFetchCount += 1;
      // Split across an odd byte boundary (5 bytes + 3 bytes = 8 bytes = 4 Int16 frames).
      return makePcmStreamResponse([
        new Uint8Array([0x00, 0x10, 0x00, 0x20, 0x00]),
        new Uint8Array([0x30, 0x00, 0x40]),
      ]);
    }
    return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({}) };
  },
  localStorage: { getItem: () => null, setItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), sandbox);
const ext = sandbox.__wkHostExtension;
const wait = (ms = 35) => new Promise((r) => setTimeout(r, ms));

(async () => {
  assert.equal(ext.REPLAY_CACHE_MAX, 10);

  // 1. Streaming starts playing chunk #1 BEFORE chunk #2 arrives, and aborting does NOT cache.
  stallAfterFirstChunk = true;
  ext.replayMessageText("Stalled large message.");
  await wait(25);
  assert.equal(streamFetchCount, 1);
  assert.equal(scheduledSources.length, 1, "Chunk #1 must start playing before stream completes");
  assert.equal(scheduledSources[0].buffer.length, 2, "Odd trailing byte must be held back until next chunk");
  assert.equal(ext.ttsQueue.replayCacheSize, 0, "Incomplete stream must not be cached yet");

  // Abort mid-stream -> cancels reader, closes context, leaves cache empty.
  ext.ttsQueue.clear();
  await wait(20);
  assert.equal(readerCancelled >= 1, true, "Stopping mid-stream must cancel reader");
  assert.equal(ctxClosed >= 1, true, "Stopping mid-stream must close AudioContext");
  assert.equal(ext.ttsQueue.replayCacheSize, 0, "Aborted stream must not be cached");

  // 2. Full stream merges odd-byte boundary cleanly and caches a valid RIFF/WAVE Blob.
  stallAfterFirstChunk = false;
  scheduledSources.length = 0;
  ext.replayMessageText("Streamed message.");
  await wait(45);
  assert.equal(streamFetchCount, 2);
  assert.equal(scheduledSources.length, 2, "Both PCM chunks should be scheduled");
  assert.equal(scheduledSources[0].buffer.length, 2);
  assert.equal(scheduledSources[1].buffer.length, 2, "Carried byte merges with chunk #2");
  assert.equal(ext.ttsQueue.replayCacheSize, 1);

  // 3. Replaying the same message hits cache with ZERO fetch calls and plays valid WAV Blob.
  ext.replayMessageText("Streamed message.");
  await wait(30);
  assert.equal(streamFetchCount, 2, "Cache hit must not hit /wk/api/tts/stream");
  assert.equal(createdAudioBlobs.length, 1);
  const cachedBlob = blobRegistry.get(createdAudioBlobs[0]);
  const magic = String.fromCharCode(...cachedBlob.bytes.slice(0, 4));
  const waveTag = String.fromCharCode(...cachedBlob.bytes.slice(8, 12));
  assert.equal(magic, "RIFF");
  assert.equal(waveTag, "WAVE");
  assert.equal(cachedBlob.size, 44 + 8);

  // 4. Changing voice generates a new cache key and misses.
  ext.state.voiceChoice = "de";
  ext.replayMessageText("Streamed message.");
  await wait(40);
  assert.equal(streamFetchCount, 3, "Different voice must miss cache");
  assert.equal(ext.ttsQueue.replayCacheSize, 2);

  // 5. LRU keeps strictly the last 10 rendered audios and evicts oldest on 11th.
  ext.state.voiceChoice = "en";
  for (let i = 1; i <= 10; i++) {
    ext.replayMessageText(`Audio ${i}`);
    await wait(30);
  }
  assert.equal(ext.ttsQueue.replayCacheSize, 10, "Cache size must cap at 10");

  // Access Audio 1 (MRU) so Audio 2 becomes LRU.
  const beforeHit = streamFetchCount;
  ext.replayMessageText("Audio 1");
  await wait(30);
  assert.equal(streamFetchCount, beforeHit, "Audio 1 should be a cache hit");

  // Insert Audio 11 -> evicts Audio 2 while Audio 1 remains cached.
  ext.replayMessageText("Audio 11");
  await wait(30);
  assert.equal(ext.ttsQueue.replayCacheSize, 10);

  const beforeCheck1 = streamFetchCount;
  ext.replayMessageText("Audio 1");
  await wait(30);
  assert.equal(streamFetchCount, beforeCheck1, "MRU Audio 1 must still be cached");

  const beforeCheck2 = streamFetchCount;
  ext.replayMessageText("Audio 2");
  await wait(30);
  assert.equal(streamFetchCount, beforeCheck2 + 1, "LRU Audio 2 must have been evicted");

  console.log("REPLAY_STREAM_AND_CACHE_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_harness(tmp_path, "replay_stream_cache.cjs", harness, "REPLAY_STREAM_AND_CACHE_OK")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_extract_message_text_and_js_splitter_preserve_blocks(tmp_path):
    harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { createFakeElClass, textNode } = require(process.argv[3]);
const FakeEl = createFakeElClass({ stubQuerySelector: true });

const body = new FakeEl("body");
const sandbox = {
  window: null,
  document: {
    body,
    head: new FakeEl("head"),
    documentElement: { style: {} },
    readyState: "complete",
    createElement: (t) => new FakeEl(t),
    getElementById: () => null,
    querySelectorAll: () => [],
    querySelector: () => null,
    addEventListener: () => {},
    removeEventListener: () => {},
  },
  navigator: {},
  location: { origin: "http://127.0.0.1:7860", pathname: "/", reload() {} },
  console,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  addEventListener: () => {},
  removeEventListener: () => {},
  fetch: async () => ({ ok: true, status: 200, headers: { get: () => null }, json: async () => ({}) }),
  localStorage: { getItem: () => null, setItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), sandbox);
const ext = sandbox.__wkHostExtension;

// 1. Rendered HTML message with headings, paragraphs, lists, and a huge <pre> code block.
const md = new FakeEl("div", { class: "markdown-body" }, [
  new FakeEl("h2", {}, [textNode("Summary")]),
  new FakeEl("p", {}, [textNode("First paragraph sentence.")]),
  new FakeEl("ul", {}, [
    new FakeEl("li", {}, [textNode("First bullet item")]),
    new FakeEl("li", {}, [textNode("Second bullet item")]),
  ]),
  new FakeEl("pre", {}, [textNode("const x = 1;\nconst y = 2;\n// lots of code")]),
  new FakeEl("p", {}, [textNode("Closing note.")]),
]);
const copyBtn = new FakeEl("button", { title: "Copy message" });
const actions = new FakeEl("div", {}, [copyBtn]);
const asstRoot = new FakeEl("div", { "data-message-role": "assistant" }, [md, actions]);
const extracted = ext.extractMessageText(copyBtn);
assert.equal(
  extracted,
  "Summary\n\nFirst paragraph sentence.\n\nFirst bullet item\n\nSecond bullet item\n\n(code omitted)\n\nClosing note."
);
assert.equal(extracted.includes("const x = 1"), false, "Raw <pre> code must not be spoken");

// 2. JS SentenceSplitter splits on earliest boundary (sentence before \n\n) and single-newline Markdown blocks.
const sp = new ext.SentenceSplitter();
const emitted = sp.feed("First sentence. Second sentence.\n\n# Heading\n- Bullet one\n- Bullet two");
const all = [...emitted, ...sp.flush()];
assert.deepEqual(all, [
  "First sentence.",
  "Second sentence.",
  "# Heading",
  "- Bullet one",
  "- Bullet two",
]);

console.log("EXTRACT_AND_SPLITTER_OK");
"""
    _run_node_harness(tmp_path, "extract_splitter.cjs", harness, "EXTRACT_AND_SPLITTER_OK")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_shared_worker_agent_events_trigger_spoken_replies(tmp_path):
    harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { createFakeElClass } = require(process.argv[3]);
const FakeEl = createFakeElClass({ stubQuerySelector: true });

const body = new FakeEl("body");
const sentToWorker = [];
let lastWorkerPort = null;

class FakePort {
  constructor() {
    this.listeners = new Map();
    this.onmessage = null;
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  postMessage(msg) {
    sentToWorker.push(msg);
  }
  emitFromWorker(data) {
    const evt = { data };
    if (this.onmessage) this.onmessage(evt);
    for (const fn of this.listeners.get("message") || []) fn(evt);
  }
}

class FakeSharedWorker {
  constructor(url, options) {
    this.url = url;
    this.options = options;
    this.port = new FakePort();
    lastWorkerPort = this.port;
  }
}

const ttsRequests = [];
const sandbox = {
  window: null,
  document: {
    body,
    head: new FakeEl("head"),
    documentElement: { style: {} },
    readyState: "complete",
    createElement: (t) => new FakeEl(t),
    getElementById: () => null,
    querySelectorAll: () => [],
    querySelector: () => null,
    addEventListener: () => {},
    removeEventListener: () => {},
  },
  navigator: {},
  location: { origin: "http://127.0.0.1:7860", pathname: "/", reload() {} },
  console,
  setTimeout,
  clearTimeout,
  setInterval: () => 1,
  clearInterval: () => {},
  addEventListener: () => {},
  removeEventListener: () => {},
  SharedWorker: FakeSharedWorker,
  EventSource: class FakeEventSource {
    constructor() { throw new Error("EventSource should not be used when SharedWorker is available"); }
  },
  AbortController: class AbortController {
    constructor() { this.signal = { aborted: false }; }
    abort() { this.signal.aborted = true; }
  },
  Audio: class FakeAudio {
    constructor() { this.paused = false; this.ended = false; this._listeners = new Map(); }
    addEventListener(t, fn) { this._listeners.set(t, fn); }
    removeEventListener(t) { this._listeners.delete(t); }
    pause() { this.paused = true; }
    async play() {
      this.ended = true;
      const fn = this._listeners.get("ended");
      if (fn) fn();
    }
  },
  URL: {
    createObjectURL: () => "blob:fake",
    revokeObjectURL: () => {},
  },
  fetch: async (url, init) => {
    if (url === "/wk/api/tts/synthesize") {
      ttsRequests.push(JSON.parse(init.body));
      return {
        ok: true,
        status: 200,
        headers: { get: (k) => (k === "X-Detected-Language" ? "en" : null) },
        blob: async () => ({ size: 12 }),
      };
    }
    return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({}) };
  },
  localStorage: { getItem: () => null, setItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), sandbox);
const ext = sandbox.__wkHostExtension;
ext.state.speakEnabled = true;

(async () => {
  const worker = new sandbox.SharedWorker("http://127.0.0.1:7860/_next/static/chunks/pi-web-streams.js", {
    name: "pi-web-streams",
  });
  assert.equal(worker instanceof FakeSharedWorker, true);
  const port = worker.port;
  assert.equal(port, lastWorkerPort);

  // Open an agent events stream and an unrelated stream through the SharedWorker port.
  port.postMessage({ open: 1, url: "/api/agent/sess-1/events?holder=tab-1&outputDeltas=1&deferImages=1" });
  port.postMessage({ open: 2, url: "/api/sessions/events" });
  assert.equal(sentToWorker.length, 2);
  assert.equal(ext.state.activeSessionId, "sess-1");

  // Unrelated stream messages must be ignored.
  port.emitFromWorker({
    stream: 2,
    kind: "message",
    type: "message",
    data: JSON.stringify({
      type: "message_update",
      assistantMessageEvent: { type: "text_delta", delta: "Should not speak." },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(ttsRequests.length, 0);

  // Assistant streaming events on stream 1 must trigger TTS synthesis.
  port.emitFromWorker({ stream: 1, kind: "open" });
  port.emitFromWorker({
    stream: 1,
    kind: "message",
    type: "message",
    data: JSON.stringify({ type: "message_start", message: { role: "assistant" } }),
  });
  port.emitFromWorker({
    stream: 1,
    kind: "message",
    type: "message",
    data: JSON.stringify({
      type: "message_update",
      assistantMessageEvent: { type: "text_delta", delta: "Something! " },
    }),
  });
  port.emitFromWorker({
    stream: 1,
    kind: "message",
    type: "message",
    data: JSON.stringify({
      type: "message_update",
      assistantMessageEvent: { type: "text_delta", delta: "What's on your mind?" },
    }),
  });
  port.emitFromWorker({
    stream: 1,
    kind: "message",
    type: "message",
    data: JSON.stringify({ type: "message_end", message: { role: "assistant" } }),
  });
  port.emitFromWorker({
    stream: 1,
    kind: "message",
    type: "message",
    data: JSON.stringify({ type: "agent_settled" }),
  });

  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(
    ttsRequests.map((r) => r.text),
    ["Something!", "What's on your mind?"]
  );

  // Opening a new agent stream supersedes the old one; late events from stream 1 are ignored.
  port.postMessage({ open: 3, url: "/api/agent/sess-2/events?holder=tab-1&outputDeltas=1" });
  assert.equal(ext.state.activeSessionId, "sess-2");
  port.emitFromWorker({
    stream: 1,
    kind: "message",
    type: "message",
    data: JSON.stringify({
      type: "message_update",
      assistantMessageEvent: { type: "text_delta", delta: "Stale session reply." },
    }),
  });
  port.emitFromWorker({
    stream: 1,
    kind: "message",
    type: "message",
    data: JSON.stringify({ type: "agent_end" }),
  });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(ttsRequests.length, 2);

  // Closing stream 3 stops forwarding further events from it.
  port.postMessage({ close: 3 });
  port.emitFromWorker({
    stream: 3,
    kind: "message",
    type: "message",
    data: JSON.stringify({
      type: "message_update",
      assistantMessageEvent: { type: "text_delta", delta: "After close." },
    }),
  });
  port.emitFromWorker({
    stream: 3,
    kind: "message",
    type: "message",
    data: JSON.stringify({ type: "agent_end" }),
  });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(ttsRequests.length, 2);

  // If React hydration detaches #wk-drawer-backdrop / #wk-host-drawer, ensureDrawerMounted re-attaches them.
  const drawerEl = body.children.find((ch) => ch.id === "wk-host-drawer");
  const backdropEl = body.children.find((ch) => ch.id === "wk-drawer-backdrop");
  assert.ok(drawerEl && backdropEl, "Drawer and backdrop must be mounted initially");
  drawerEl.parentElement = null;
  drawerEl.isConnected = false;
  backdropEl.parentElement = null;
  backdropEl.isConnected = false;
  body.children = body.children.filter((ch) => ch !== drawerEl && ch !== backdropEl);
  assert.equal(ext.ensureDrawerMounted(), true);
  assert.equal(drawerEl.parentElement, body);
  assert.equal(backdropEl.parentElement, body);
  assert.equal(ext.ensureDrawerMounted(), false);

  console.log("SHARED_WORKER_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_harness(tmp_path, "shared_worker.cjs", harness, "SHARED_WORKER_OK")


def test_extension_module_order_matches_files_and_rejects_unknown():
    actual = sorted(p.name for p in EXTENSION_MODULES_DIR.glob("*.js"))
    assert actual == sorted(EXTENSION_MODULE_ORDER)
    bundle = build_extension_js()
    assert bundle.startswith(b"/* Wilhelm")
    assert b"window.__wkHostExtension" in bundle
    with pytest.raises(ValueError, match="Unknown extension module"):
        build_extension_js(["../gateway.py"])


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_pure_modules_load_in_isolation(tmp_path):
    splitter_src = (EXTENSION_MODULES_DIR / "sentence-splitter.js").read_text(encoding="utf-8")
    msg_src = (EXTENSION_MODULES_DIR / "message-text.js").read_text(encoding="utf-8")
    dom_src = (EXTENSION_MODULES_DIR / "dom-utils.js").read_text(encoding="utf-8")
    harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { createFakeElClass, textNode } = require(process.argv[3]);
const FakeEl = createFakeElClass();

// Load pure modules without main.js, document.body bootstrap, or shared state.
const ctx = vm.createContext({
  window: {},
  String, Array, Set, RegExp, Math, Object, JSON,
  console,
});
vm.runInContext(fs.readFileSync(process.argv[4], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[5], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[6], "utf8"), ctx);

const { SentenceSplitter, extractSpeakableElementText, escapeHtml, clamp } = vm.runInContext(
  "({ SentenceSplitter, extractSpeakableElementText, escapeHtml, clamp })",
  ctx
);
assert.equal(clamp(20, 0, 10), 10);
assert.equal(escapeHtml('<b>"x"</b>'), "&lt;b&gt;&quot;x&quot;&lt;/b&gt;");

const splitter = new SentenceSplitter();
assert.deepEqual([...splitter.feed("Dr. Smith said hello. Next")], ["Dr. Smith said hello."]);
assert.deepEqual([...splitter.flush()], ["Next"]);

const el = new FakeEl("div", {}, [
  new FakeEl("p", {}, [textNode("First")]),
  new FakeEl("pre", {}, [textNode("secret code()")]),
  new FakeEl("p", {}, [textNode("Second")]),
]);
assert.equal(extractSpeakableElementText(el), "First\n\n(code omitted)\n\nSecond");
console.log("PURE_MODULES_ISOLATED_OK");
"""
    s_file = tmp_path / "sentence-splitter.js"
    m_file = tmp_path / "message-text.js"
    d_file = tmp_path / "dom-utils.js"
    s_file.write_text(splitter_src, encoding="utf-8")
    m_file.write_text(msg_src, encoding="utf-8")
    d_file.write_text(dom_src, encoding="utf-8")
    _run_node_harness(
        tmp_path,
        "isolated_pure.cjs",
        harness,
        "PURE_MODULES_ISOLATED_OK",
        extra_args=[str(s_file), str(m_file), str(d_file)],
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_tts_queue_on_clear_hook_and_adapter_callbacks(tmp_path):
    tts_src = (EXTENSION_MODULES_DIR / "tts-queue.js").read_text(encoding="utf-8")
    adapter_src = (EXTENSION_MODULES_DIR / "pi-web-adapter.js").read_text(encoding="utf-8")
    harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const events = [];
const fetchCalls = [];
class FakeEventSource {
  constructor(url) {
    this.url = url;
    this._listeners = new Map();
  }
  addEventListener(t, fn) {
    if (!this._listeners.has(t)) this._listeners.set(t, []);
    this._listeners.get(t).push(fn);
  }
  emit(t, evt) {
    for (const fn of this._listeners.get(t) || []) fn(evt);
  }
}
FakeEventSource.CONNECTING = 0;
FakeEventSource.OPEN = 1;
FakeEventSource.CLOSED = 2;

const win = {
  EventSource: FakeEventSource,
  fetch: async (url, init) => { fetchCalls.push({ url, init }); return { ok: true }; },
};
const ctx = vm.createContext({
  window: win,
  fetch: win.fetch,
  document: { querySelectorAll: () => [] },
  apiJson: async () => ({ ok: true, data: {} }),
  Set, Map, JSON, String, Number, Math, Array, Object, Promise, Error, decodeURIComponent,
  console,
});
vm.runInContext(fs.readFileSync(process.argv[4], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[5], "utf8"), ctx);

const { TtsQueue, buildReplayCacheKey, installAgentEventInterceptors } = vm.runInContext(
  "({ TtsQueue, buildReplayCacheKey, installAgentEventInterceptors })",
  ctx
);

let cleared = 0;
const q = new TtsQueue(() => {}, () => {}, () => { cleared += 1; });
q.clear();
assert.equal(cleared, 1);
assert.notEqual(
  buildReplayCacheKey("hi", { voiceChoice: "en", engine: "piper" }),
  buildReplayCacheKey("hi", { voiceChoice: "de", engine: "piper" })
);

installAgentEventInterceptors({
  onStreamOpen: (sid) => events.push(["open", sid]),
  onEvent: (sid, payload) => events.push(["event", sid, payload.type]),
  onCwd: (cwd) => events.push(["cwd", cwd]),
  onCommand: (cmd) => events.push(["cmd", cmd.type]),
});

const es = new win.EventSource("/api/agent/abc-1/events");
es.emit("message", { data: JSON.stringify({ type: "agent_start" }) });

(async () => {
  await win.fetch("/api/agent/abc-1", {
    method: "POST",
    body: JSON.stringify({ type: "abort", cwd: "/repo" }),
  });
  assert.deepEqual(events, [
    ["open", "abc-1"],
    ["event", "abc-1", "agent_start"],
    ["cwd", "/repo"],
    ["cmd", "abort"],
  ]);
  assert.equal(fetchCalls.length, 1);
  console.log("BOUNDARY_CALLBACKS_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    t_file = tmp_path / "tts-queue.js"
    a_file = tmp_path / "pi-web-adapter.js"
    t_file.write_text(tts_src, encoding="utf-8")
    a_file.write_text(adapter_src, encoding="utf-8")
    _run_node_harness(
        tmp_path,
        "boundary_callbacks.cjs",
        harness,
        "BOUNDARY_CALLBACKS_OK",
        extra_args=[str(t_file), str(a_file)],
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_extension_js_version_modal_opens_renders_and_closes(tmp_path):
    harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { createFakeElClass } = require(process.argv[3]);

const FakeEl = createFakeElClass({ stubQuerySelector: true });
const body = new FakeEl("body");
const bottomControls = new FakeEl("div", { class: "chat-bottom-controls" });
const soundBtn = new FakeEl("button", { "aria-label": "Enable completion sound", title: "Enable completion sound" });
soundBtn.style.height = "28px";
soundBtn.style.width = "28px";
const bottomAfter = new FakeEl("button", { "aria-label": "Other control", textContent: "More" });
bottomControls.appendChild(soundBtn);
bottomControls.appendChild(bottomAfter);
body.appendChild(bottomControls);

const windowListeners = new Map();
const fetchCalls = [];
const sandbox = {
  console,
  URL,
  setTimeout,
  clearTimeout,
  setInterval: () => 0,
  clearInterval: () => {},
  document: {
    readyState: "complete",
    body,
    createElement: (tag) => new FakeEl(tag),
    querySelectorAll: (sel) => {
      if (sel === "button") return [soundBtn, bottomAfter];
      return [];
    },
    addEventListener: () => {},
  },
  location: { origin: "http://127.0.0.1:7860", href: "http://127.0.0.1:7860/" },
  navigator: {},
  fetch: async (url) => {
    fetchCalls.push(url);
    if (url === "/wk/api/version") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          generated_at: "2027-01-01T18:00:00Z",
          components: [
            {
              id: "pi-web-voice",
              label: "Pi Web Voice (gateway)",
              status: "ok",
              version: "0.1.0",
              git_commit: "904f15f1234567890abcdef1234567890abcdef1",
              docker_image: "ghcr.io/zubtsov/pi-web-voice",
              docker_tag: "latest",
              build_source: "ci",
              commit_url: "https://github.com/zubtsov/pi-web-voice/commit/904f15f1234567890abcdef1234567890abcdef1",
              pipeline_url: "https://github.com/zubtsov/pi-web-voice/actions/workflows/publish.yml",
              build_run_id: "53164",
              build_run_url: "https://github.com/zubtsov/pi-web-voice/actions/runs/53164",
              repo_url: "https://github.com/zubtsov/pi-web-voice",
            },
            {
              id: "evil",
              label: "<script>alert(1)</script>",
              status: "error",
              pipeline_url: "javascript:alert(1)",
            },
          ],
        }),
      };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  },
  addEventListener: (type, fn) => {
    const arr = windowListeners.get(type) || [];
    arr.push(fn);
    windowListeners.set(type, arr);
  },
};
sandbox.window = sandbox;
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), sandbox);

(async () => {
  // Bottom controls keep soundBtn (0), bottomSpeakBtn (1), bottomAfter (2), versionBtn (3).
  assert.equal(bottomControls.children[0], soundBtn);
  assert.equal(bottomControls.children[2], bottomAfter);
  const versionBtn = bottomControls.children[3];
  assert.equal(versionBtn.id, "wk-version-btn");

  const modal = body.children.find((el) => el.id === "wk-version-modal");
  const backdrop = body.children.find((el) => el.id === "wk-version-backdrop");
  assert.ok(modal, "version modal must be mounted on body");
  assert.ok(backdrop, "version backdrop must be mounted on body");
  assert.equal(modal.classList.contains("open"), false);

  const modalBody = modal.querySelector("#wk-version-body");
  const closeBtn = modal.querySelector("#wk-version-close");
  assert.ok(modalBody && closeBtn);

  // Open via version button click.
  versionBtn.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(modal.classList.contains("open"), true);
  assert.equal(backdrop.classList.contains("open"), true);
  assert.equal(versionBtn.getAttribute("aria-expanded"), "true");
  assert.ok(fetchCalls.includes("/wk/api/version"));
  assert.ok(modalBody.innerHTML.includes("904f15f"));
  assert.ok(modalBody.innerHTML.includes("publish.yml"));
  assert.ok(modalBody.innerHTML.includes("Build #53164"));
  assert.ok(!modalBody.innerHTML.includes("<script>"), "label must be HTML-escaped");
  assert.ok(!modalBody.innerHTML.includes("javascript:"), "unsafe links must be stripped");

  // Close via close button.
  closeBtn.click();
  assert.equal(modal.classList.contains("open"), false);
  assert.equal(versionBtn.getAttribute("aria-expanded"), "false");

  // Reopen and close via Escape key.
  versionBtn.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(modal.classList.contains("open"), true);
  for (const fn of windowListeners.get("keydown") || []) {
    fn({ key: "Escape", preventDefault: () => {} });
  }
  assert.equal(modal.classList.contains("open"), false);

  // Reopen and close via backdrop click.
  versionBtn.click();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(modal.classList.contains("open"), true);
  backdrop.click();
  assert.equal(modal.classList.contains("open"), false);

  console.log("VERSION_MODAL_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    _run_node_harness(tmp_path, "version_modal.cjs", harness, "VERSION_MODAL_OK")
