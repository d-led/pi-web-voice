"""Node-backed unit tests for ``assets/wilhelm-extension.js`` composer & steering behavior."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

_EXT_JS = (
    Path(__file__).resolve().parents[1] / "src" / "pi_web_voice" / "assets" / "wilhelm-extension.js"
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_extension_js_appends_to_composer_and_gracefully_steers():
    harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

// Minimal DOM harness implementing just what wilhelm-extension.js uses.
class FakeEl {
  constructor(tag, attrs = {}) {
    this.tagName = tag.toUpperCase();
    this.attrs = { ...attrs };
    this.children = [];
    this.parentElement = null;
    this.style = {};
    this.classList = {
      _set: new Set((attrs.class || "").split(/\s+/).filter(Boolean)),
      add(...xs) { xs.forEach((x) => this._set.add(x)); },
      remove(...xs) { xs.forEach((x) => this._set.delete(x)); },
      toggle(x, force) {
        const has = this._set.has(x);
        const next = force === undefined ? !has : Boolean(force);
        if (next) this._set.add(x); else this._set.delete(x);
        return next;
      },
      contains(x) { return this._set.has(x); },
    };
    this.id = attrs.id || "";
    this.value = attrs.value || "";
    this.disabled = Boolean(attrs.disabled);
    this.checked = Boolean(attrs.checked);
    this.textContent = attrs.textContent || "";
    this.innerHTML = "";
    this.listeners = new Map();
    this.clicked = 0;
    this.isConnected = true;
    this._selStart = 0;
    this._selEnd = 0;
  }
  setSelectionRange(start, end) {
    this._selStart = start;
    this._selEnd = end;
  }
  appendChild(child) {
    child.parentElement = this;
    this.children.push(child);
    return child;
  }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "id") this.id = String(v); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatchEvent(evt) {
    for (const fn of this.listeners.get(evt.type) || []) fn(evt);
    return true;
  }
  focus() { this._focused = true; }
  click() {
    this.clicked += 1;
    this.dispatchEvent({ type: "click" });
  }
  getBoundingClientRect() { return { left: 0, top: 0, width: 300, height: 40 }; }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (sel.startsWith("#") && cur.id === sel.slice(1)) return cur;
      if (sel.startsWith(".") && cur.classList.contains(sel.slice(1))) return cur;
      if (sel === "form" && cur.tagName === "FORM") return cur;
      if (sel === "fieldset" && cur.tagName === "FIELDSET") return cur;
      cur = cur.parentElement;
    }
    return null;
  }
  matches(sel) {
    if (sel === 'button[aria-keyshortcuts*="Alt+Enter"]') {
      return this.tagName === "BUTTON" && (this.getAttribute("aria-keyshortcuts") || "").includes("Alt+Enter");
    }
    return false;
  }
  querySelectorAll(sel) {
    const out = [];
    const visit = (node) => {
      for (const ch of node.children) {
        if (sel === "button:not([disabled])") {
          if (ch.tagName === "BUTTON" && !ch.disabled) out.push(ch);
        } else if (sel === ".chat-composer-run-label") {
          if (ch.classList.contains("chat-composer-run-label")) out.push(ch);
        } else if (sel === "textarea.chat-input-textarea") {
          if (ch.tagName === "TEXTAREA" && ch.classList.contains("chat-input-textarea")) out.push(ch);
        } else if (sel === "textarea") {
          if (ch.tagName === "TEXTAREA") out.push(ch);
        } else if (sel.startsWith("#")) {
          if (ch.id === sel.slice(1)) out.push(ch);
        }
        visit(ch);
      }
    };
    visit(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const body = new FakeEl("body");
const shell = new FakeEl("fieldset", { class: "chat-input-shell" });
const row = new FakeEl("div", { class: "chat-composer-row" });
const textarea = new FakeEl("textarea", { class: "chat-input-textarea" });
row.appendChild(textarea);
shell.appendChild(row);
body.appendChild(shell);

// Keep track of submitted messages + simulated composer attachments.
let composerAttachments = ["screenshot.png"];
let submissions = [];

function makeComposerMode(mode) {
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
    return { ok: true, status: 200, json: async () => ({}) };
  },
  document: {
    readyState: "complete",
    body,
    activeElement: null,
    createElement: (tag) => {
      const el = new FakeEl(tag);
      // Allow dock/drawer querySelector lookups to find dummy elements safely.
      el.querySelector = () => new FakeEl("button");
      el.querySelectorAll = () => [];
      return el;
    },
    querySelector: (sel) => body.querySelector(sel),
    querySelectorAll: (sel) => body.querySelectorAll(sel),
    addEventListener: () => {},
  },
  window: null,
};
sandbox.window = sandbox;
sandbox.localStorage = { getItem: () => null, setItem: () => {} };
sandbox.location = { assign: () => {}, reload: () => {} };

vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);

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

  console.log("JS_EXTENSION_TESTS_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        ["node", "-e", harness, str(_EXT_JS)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert "JS_EXTENSION_TESTS_OK" in proc.stdout
