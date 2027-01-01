  // Pi Web message DOM -> speakable text extraction & copy-button detection
  const COPY_MESSAGE_LABELS = new Set([
    "copy message",
    "копировать сообщение",
    "copier le message",
    "复制消息",
    "複製訊息",
    "메시지 복사",
    "نسخ الرسالة",
  ]);

  function isCopyMessageButton(el) {
    if (!el || el.tagName !== "BUTTON") return false;
    if (el.getAttribute("data-wk-replay") === "1") return false;
    if (el.closest("#wk-host-drawer") || el.closest("#wk-composer-voice")) {
      return false;
    }
    const title = String(el.getAttribute("title") || "").trim().toLowerCase();
    const aria = String(el.getAttribute("aria-label") || "").trim().toLowerCase();
    return (
      COPY_MESSAGE_LABELS.has(title) ||
      COPY_MESSAGE_LABELS.has(aria) ||
      /copy\s+message/i.test(title) ||
      /copy\s+message/i.test(aria)
    );
  }

  const SPEAK_SKIP_TAGS = new Set(["SCRIPT", "STYLE", "SVG", "DETAILS", "BUTTON"]);
  const SPEAK_PARA_TAGS = new Set([
    "P",
    "DIV",
    "SECTION",
    "ARTICLE",
    "H1",
    "H2",
    "H3",
    "H4",
    "H5",
    "H6",
    "BLOCKQUOTE",
    "UL",
    "OL",
  ]);
  const SPEAK_LINE_TAGS = new Set(["LI", "TR", "DT", "DD"]);
  const SPEAK_CELL_TAGS = new Set(["TD", "TH"]);

  function collectSpeakableText(node, out) {
    if (!node) return;
    if (node.nodeType === 3) {
      if (node.nodeValue) out.push(node.nodeValue);
      return;
    }
    const tag = String(node.tagName || "").toUpperCase();
    if (!tag) return;
    if (SPEAK_SKIP_TAGS.has(tag) || node.id === "wk-host-drawer") return;
    if (tag === "PRE") {
      out.push("\n\n (code omitted) \n\n");
      return;
    }
    if (tag === "BR") {
      out.push("\n");
      return;
    }
    if (tag === "HR") {
      out.push("\n\n");
      return;
    }
    const children = node.childNodes;
    if (!children || !children.length) {
      const fallback = String(node.innerText || node.textContent || "");
      if (fallback) out.push(fallback);
      return;
    }
    const isPara = SPEAK_PARA_TAGS.has(tag);
    const isLine = SPEAK_LINE_TAGS.has(tag);
    if (isPara) out.push("\n\n");
    else if (isLine) out.push("\n");
    for (let i = 0; i < children.length; i++) {
      collectSpeakableText(children[i], out);
    }
    if (isPara) out.push("\n\n");
    else if (isLine) out.push("\n");
    else if (SPEAK_CELL_TAGS.has(tag)) out.push(" ");
  }

  function extractSpeakableElementText(el) {
    if (!el) return "";
    if (el.childNodes && el.childNodes.length) {
      const parts = [];
      collectSpeakableText(el, parts);
      return parts
        .join("")
        .split(/\r?\n/)
        .map((line) => line.replace(/[ \t]+/g, " ").trim())
        .join("\n")
        .replace(/\n{3,}/g, "\n\n")
        .trim();
    }
    return String(el.innerText || el.textContent || "").trim();
  }

  function extractMessageText(copyBtn) {
    if (!copyBtn) return "";
    const actionBar = copyBtn.parentElement;
    const assistantRoot = copyBtn.closest('[data-message-role="assistant"]');
    const root = assistantRoot || actionBar?.parentElement || null;
    if (!root) return "";

    const selectors = assistantRoot
      ? [".markdown-body"]
      : [".markdown-user-message", ".markdown-custom-message", ".markdown-body"];

    for (const sel of selectors) {
      const nodes = [...root.querySelectorAll(sel)].filter(
        (el) =>
          !el.closest("#wk-host-drawer") &&
          !el.closest("details") &&
          (!actionBar || !actionBar.contains(el))
      );
      if (nodes.length) {
        const joined = nodes
          .map((el) => extractSpeakableElementText(el))
          .filter(Boolean)
          .join("\n\n");
        if (joined) return joined;
      }
    }

    const parts = [];
    for (const ch of root.children || []) {
      if (ch === actionBar || ch.tagName === "BUTTON") continue;
      const t = extractSpeakableElementText(ch);
      if (t) parts.push(t);
    }
    return parts.join("\n\n");
  }
