  // Pi Web protocol adapter: EventSource, SharedWorker, fetch hooks & REST helpers
  const AGENT_EVENTS_RE = /\/api\/agent\/([^/?#]+)\/events/;
  const AGENT_CMD_RE = /\/api\/agent\/(?:new|[^/?#]+)(?:$|\?)/;

  function extractAssistantText(msg) {
    if (!msg || !Array.isArray(msg.content)) return "";
    return msg.content
      .filter((b) => b?.type === "text" && typeof b.text === "string")
      .map((b) => b.text)
      .join(" ")
      .trim();
  }

  function installAgentEventInterceptors({ onStreamOpen, onEvent, onCommand, onCwd } = {}) {
    const notifyOpen = onStreamOpen || (() => {});
    const notifyEvent = onEvent || (() => {});
    const notifyCommand = onCommand || (() => {});
    const notifyCwd = onCwd || (() => {});

    // Intercept Pi Web's EventSource streams for /api/agent/<id>/events.
    if (typeof window.EventSource === "function") {
      const NativeEventSource = window.EventSource;

      function PatchedEventSource(url, init) {
        const es = new NativeEventSource(url, init);
        try {
          const match = String(url || "").match(AGENT_EVENTS_RE);
          if (match) {
            const sessionId = decodeURIComponent(match[1]);
            notifyOpen(sessionId, es);
            es.addEventListener("message", (evt) => {
              try {
                notifyEvent(sessionId, JSON.parse(evt.data), es);
              } catch (e) {}
            });
          }
        } catch (e) {}
        return es;
      }
      PatchedEventSource.prototype = NativeEventSource.prototype;
      PatchedEventSource.CONNECTING = NativeEventSource.CONNECTING;
      PatchedEventSource.OPEN = NativeEventSource.OPEN;
      PatchedEventSource.CLOSED = NativeEventSource.CLOSED;
      window.EventSource = PatchedEventSource;
    }

    // Intercept Pi Web's SharedWorker SSE multiplexer (pi-web-streams) for /api/agent/<id>/events.
    if (typeof window.SharedWorker === "function") {
      const NativeSharedWorker = window.SharedWorker;

      function PatchedSharedWorker(url, options) {
        const worker =
          arguments.length >= 2
            ? new NativeSharedWorker(url, options)
            : new NativeSharedWorker(url);
        try {
          const port = worker?.port;
          if (
            port &&
            typeof port.postMessage === "function" &&
            typeof port.addEventListener === "function"
          ) {
            const streams = new Map();
            let listening = false;
            const ensureListener = () => {
              if (listening) return;
              listening = true;
              port.addEventListener("message", (evt) => {
                const msg = evt?.data;
                if (!msg || typeof msg !== "object" || msg.stream === undefined) return;
                const entry = streams.get(msg.stream);
                if (!entry) return;
                if (msg.kind === "close") {
                  streams.delete(msg.stream);
                  return;
                }
                if (
                  msg.kind === "message" &&
                  (!msg.type || msg.type === "message") &&
                  typeof msg.data === "string"
                ) {
                  try {
                    notifyEvent(entry.sessionId, JSON.parse(msg.data), entry.token);
                  } catch (e) {}
                }
              });
            };
            const nativePostMessage = port.postMessage;
            port.postMessage = function patchedPostMessage(msg, ...rest) {
              try {
                if (msg && typeof msg === "object") {
                  if (typeof msg.url === "string" && msg.open !== undefined) {
                    const match = msg.url.match(AGENT_EVENTS_RE);
                    if (match) {
                      const sessionId = decodeURIComponent(match[1]);
                      const token = {};
                      streams.set(msg.open, { sessionId, token });
                      ensureListener();
                      notifyOpen(sessionId, token);
                    }
                  } else if (msg.close !== undefined) {
                    streams.delete(msg.close);
                  }
                }
              } catch (e) {}
              return nativePostMessage.call(this, msg, ...rest);
            };
          }
        } catch (e) {}
        return worker;
      }
      PatchedSharedWorker.prototype = NativeSharedWorker.prototype;
      window.SharedWorker = PatchedSharedWorker;
    }

    // Intercept Pi Web's fetch calls to /api/agent/* for instant abort/steer silence.
    if (typeof window.fetch === "function") {
      const nativeFetch = window.fetch.bind(window);

      window.fetch = async function patchedFetch(input, init) {
        try {
          const urlStr = typeof input === "string" ? input : input?.url || "";
          const method = (
            init?.method ||
            (typeof input !== "string" && input?.method) ||
            "GET"
          ).toUpperCase();
          if (
            method === "POST" &&
            AGENT_CMD_RE.test(urlStr) &&
            typeof init?.body === "string" &&
            !urlStr.includes("/wk/api/")
          ) {
            const parsed = JSON.parse(init.body);
            if (parsed && typeof parsed === "object") {
              if (typeof parsed.cwd === "string" && parsed.cwd) notifyCwd(parsed.cwd);
              if (
                parsed.type === "abort" ||
                parsed.type === "prompt" ||
                parsed.type === "steer" ||
                parsed.type === "follow_up"
              ) {
                notifyCommand(parsed);
              }
            }
          }
        } catch (e) {}
        return nativeFetch(input, init);
      };
    }
  }

  async function fetchActiveCwd(sessionId, cachedCwd) {
    if (cachedCwd) return cachedCwd;
    try {
      const { ok, data } = await apiJson("/api/sessions");
      if (ok && Array.isArray(data.sessions)) {
        const active = data.sessions.find((s) => s?.id === sessionId) || data.sessions[0];
        if (active?.cwd) return active.cwd;
      }
    } catch (e) {}
    try {
      const { ok, data } = await apiJson("/api/default-cwd", { method: "POST" });
      if (ok && data?.cwd) return data.cwd;
    } catch (e) {}
    return null;
  }

  async function requestNewSession({ cwd, firstPrompt }) {
    const trimmed = String(firstPrompt || "").trim();
    if (cwd && trimmed) {
      try {
        const { ok, data } = await apiJson("/api/agent/new", {
          method: "POST",
          body: { cwd, type: "prompt", message: trimmed },
        });
        if (ok && data?.sessionId) return { sessionId: data.sessionId, navigate: true };
      } catch (e) {}
    }
    return { sessionId: null, navigate: Boolean(cwd && !trimmed) };
  }

  async function requestAbortSession(sessionId) {
    if (!sessionId) return;
    try {
      await apiJson(`/api/agent/${encodeURIComponent(sessionId)}`, {
        method: "POST",
        body: { type: "abort" },
      });
    } catch (e) {}
  }

  async function requestSendPrompt(sessionId, text, streamingBehavior) {
    const body = streamingBehavior
      ? { type: "prompt", message: text, streamingBehavior }
      : { type: "prompt", message: text };
    const { ok } = await apiJson(`/api/agent/${encodeURIComponent(sessionId)}`, {
      method: "POST",
      body,
    });
    return ok;
  }

  function clickNewSessionControl() {
    for (const el of document.querySelectorAll("button, a")) {
      if (el.closest("#wk-host-drawer")) continue;
      const txt = (
        el.textContent ||
        el.getAttribute("aria-label") ||
        el.getAttribute("title") ||
        ""
      ).trim();
      if (/new\s*(chat|session)|新建|новая/i.test(txt)) {
        el.click();
        return true;
      }
    }
    return false;
  }
