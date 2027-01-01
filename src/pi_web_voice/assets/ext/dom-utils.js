  const CONTINUOUS_MODE_KEY = "wk_continuous_mode_v1";

  function readContinuousPref() {
    try {
      return window.sessionStorage?.getItem(CONTINUOUS_MODE_KEY) === "1";
    } catch (e) {
      return false;
    }
  }

  function saveContinuousPref(enabled) {
    try {
      if (!window.sessionStorage) return;
      if (enabled) window.sessionStorage.setItem(CONTINUOUS_MODE_KEY, "1");
      else window.sessionStorage.removeItem(CONTINUOUS_MODE_KEY);
    } catch (e) {}
  }

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function apiJson(url, { method = "GET", body, cache } = {}) {
    const init = { method };
    if (cache) init.cache = cache;
    if (body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(body);
    }
    const res = await fetch(url, init);
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data };
  }

  async function withBusy(btn, fn) {
    if (btn && btn.disabled) return;
    if (btn) btn.disabled = true;
    try {
      await fn();
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function populateSelect(selectEl, choices, selectedValue) {
    if (!selectEl) return;
    selectEl.innerHTML = "";
    for (const item of choices || []) {
      const opt = document.createElement("option");
      opt.value = item.value;
      opt.textContent = item.label;
      if (item.value === selectedValue) opt.selected = true;
      selectEl.appendChild(opt);
    }
  }

  function removeElAttr(el, name) {
    if (typeof el.removeAttribute === "function") el.removeAttribute(name);
    else if (el.attrs) delete el.attrs[name];
  }
