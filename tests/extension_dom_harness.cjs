"use strict";

function textNode(value) {
  return { nodeType: 3, nodeValue: value };
}

function createFakeElClass({ docCaptureListeners = null, stubQuerySelector = false } = {}) {
  class FakeEl {
    constructor(tag, attrs = {}, childNodes = []) {
      this.nodeType = 1;
      this.tagName = String(tag || "div").toUpperCase();
      this.attrs = { ...attrs };
      this.id = attrs.id || "";
      this.parentElement = null;
      this.style = {};
      this.value = attrs.value || "";
      this.disabled = Boolean(attrs.disabled);
      this.checked = Boolean(attrs.checked);
      this.innerHTML = "";
      this.listeners = new Map();
      this.clicked = 0;
      this.isConnected = true;
      this._selStart = 0;
      this._selEnd = 0;
      this.classList = {
        _set: new Set((attrs.class || "").split(/\s+/).filter(Boolean)),
        add(...xs) {
          xs.forEach((x) => this._set.add(x));
        },
        remove(...xs) {
          xs.forEach((x) => this._set.delete(x));
        },
        toggle(x, force) {
          const has = this._set.has(x);
          const next = force === undefined ? !has : Boolean(force);
          if (next) this._set.add(x);
          else this._set.delete(x);
          return next;
        },
        contains(x) {
          return this._set.has(x);
        },
      };
      this.children = [];
      this.childNodes = [];
      for (const ch of childNodes) {
        this.childNodes.push(ch);
        if (ch && ch.nodeType === 1) {
          ch.parentElement = this;
          this.children.push(ch);
        }
      }
      this.textContent =
        attrs.textContent ||
        childNodes.map((c) => (c.nodeType === 3 ? c.nodeValue : c.textContent || "")).join("");
    }
    get className() {
      return [...this.classList._set].join(" ");
    }
    set className(v) {
      this.classList._set = new Set(String(v || "").split(/\s+/).filter(Boolean));
    }
    setSelectionRange(start, end) {
      this._selStart = start;
      this._selEnd = end;
    }
    appendChild(child) {
      if (child.parentElement) {
        const prevIdx = child.parentElement.children.indexOf(child);
        if (prevIdx !== -1) child.parentElement.children.splice(prevIdx, 1);
      }
      child.parentElement = this;
      child.isConnected = true;
      this.children.push(child);
      this.childNodes.push(child);
      return child;
    }
    insertBefore(child, refNode) {
      if (child.parentElement) {
        const prevIdx = child.parentElement.children.indexOf(child);
        if (prevIdx !== -1) child.parentElement.children.splice(prevIdx, 1);
      }
      child.parentElement = this;
      child.isConnected = true;
      if (!refNode) {
        this.children.push(child);
        return child;
      }
      const idx = this.children.indexOf(refNode);
      if (idx === -1) this.children.push(child);
      else this.children.splice(idx, 0, child);
      return child;
    }
    get nextSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.children.indexOf(this);
      return idx >= 0 && idx + 1 < this.parentElement.children.length
        ? this.parentElement.children[idx + 1]
        : null;
    }
    get nextElementSibling() {
      return this.nextSibling;
    }
    get previousElementSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.children.indexOf(this);
      return idx > 0 ? this.parentElement.children[idx - 1] : null;
    }
    getAttribute(k) {
      return k in this.attrs ? this.attrs[k] : null;
    }
    setAttribute(k, v) {
      this.attrs[k] = String(v);
      if (k === "id") this.id = String(v);
    }
    removeAttribute(k) {
      delete this.attrs[k];
      if (k === "id") this.id = "";
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }
    removeEventListener(type, fn) {
      const list = this.listeners.get(type);
      if (!list) return;
      const idx = list.indexOf(fn);
      if (idx !== -1) list.splice(idx, 1);
    }
    dispatchEvent(evt) {
      const e = {
        ...evt,
        target: evt.target || this,
        defaultPrevented: false,
        _stopped: false,
        preventDefault() {
          this.defaultPrevented = true;
        },
        stopPropagation() {
          this._stopped = true;
        },
        stopImmediatePropagation() {
          this._stopped = true;
        },
      };
      if (
        docCaptureListeners &&
        (evt.type === "click" || evt.type === "keydown" || evt.type === "submit")
      ) {
        for (const fn of docCaptureListeners.get(evt.type) || []) {
          fn(e);
          if (e._stopped) return !e.defaultPrevented;
        }
      }
      for (const fn of this.listeners.get(evt.type) || []) {
        fn(e);
        if (e._stopped) break;
      }
      return !e.defaultPrevented;
    }
    focus() {
      this._focused = true;
    }
    click() {
      if (this.disabled) return;
      this.clicked += 1;
      this.dispatchEvent({ type: "click" });
    }
    getBoundingClientRect() {
      return { left: 0, top: 0, width: 300, height: 40 };
    }
    closest(sel) {
      let cur = this;
      while (cur) {
        if (sel.startsWith("#") && cur.id === sel.slice(1)) return cur;
        if (sel.startsWith(".") && cur.classList.contains(sel.slice(1))) return cur;
        const attrMatch = sel.match(/^\[([^=\]]+)="([^"]*)"\]$/);
        if (attrMatch && cur.attrs[attrMatch[1]] === attrMatch[2]) return cur;
        if (sel.toUpperCase() === cur.tagName) return cur;
        cur = cur.parentElement;
      }
      return null;
    }
    matches(sel) {
      if (sel === 'button[aria-keyshortcuts*="Alt+Enter"]') {
        return (
          this.tagName === "BUTTON" &&
          (this.getAttribute("aria-keyshortcuts") || "").includes("Alt+Enter")
        );
      }
      return false;
    }
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentElement;
      }
      return false;
    }
    querySelectorAll(sel) {
      const out = [];
      const visit = (node) => {
        for (const ch of node.children || []) {
          if (sel === "button") {
            if (ch.tagName === "BUTTON") out.push(ch);
          } else if (sel === "button:not([disabled])") {
            if (ch.tagName === "BUTTON" && !ch.disabled) out.push(ch);
          } else if (sel === ".chat-composer-run-label") {
            if (ch.classList.contains("chat-composer-run-label")) out.push(ch);
          } else if (sel === ".markdown-body") {
            if (ch.classList.contains("markdown-body")) out.push(ch);
          } else if (sel === ".markdown-user-message") {
            if (ch.classList.contains("markdown-user-message")) out.push(ch);
          } else if (sel === ".markdown-custom-message") {
            if (ch.classList.contains("markdown-custom-message")) out.push(ch);
          } else if (sel === "textarea.chat-input-textarea") {
            if (ch.tagName === "TEXTAREA" && ch.classList.contains("chat-input-textarea")) {
              out.push(ch);
            }
          } else if (sel === "textarea") {
            if (ch.tagName === "TEXTAREA") out.push(ch);
          } else if (sel === ".chat-composer-row") {
            if (ch.classList.contains("chat-composer-row")) out.push(ch);
          } else if (sel === 'button[data-top-panel-button="tools"]') {
            if (ch.tagName === "BUTTON" && ch.getAttribute("data-top-panel-button") === "tools") {
              out.push(ch);
            }
          } else if (sel === 'button[data-mobile-toolbar-action="tools"]') {
            if (
              ch.tagName === "BUTTON" &&
              ch.getAttribute("data-mobile-toolbar-action") === "tools"
            ) {
              out.push(ch);
            }
          } else if (sel.startsWith("#")) {
            if (ch.id === sel.slice(1)) out.push(ch);
          }
          visit(ch);
        }
      };
      visit(this);
      return out;
    }
    querySelector(sel) {
      if (stubQuerySelector) {
        if (!this._stubs) this._stubs = new Map();
        if (!this._stubs.has(sel)) this._stubs.set(sel, new FakeEl("div"));
        return this._stubs.get(sel);
      }
      return this.querySelectorAll(sel)[0] || null;
    }
  }
  return FakeEl;
}

module.exports = { createFakeElClass, textNode };
