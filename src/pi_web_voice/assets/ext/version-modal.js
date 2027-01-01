  // Closeable popup modal showing component versions, Docker builds, git commits & CI pipeline links
  const VERSION_MODAL_HTML = `
      <div class="wk-modal-head">
        <div>
          <div class="wk-drawer-title" id="wk-version-title">Component Versions &amp; Builds</div>
          <div class="wk-drawer-sub" id="wk-version-sub">Docker builds, git commits &amp; CI pipelines</div>
        </div>
        <div class="wk-modal-actions">
          <button type="button" class="wk-btn" id="wk-version-refresh">Refresh</button>
          <button type="button" class="wk-btn" id="wk-version-close" aria-label="Close version info">Close</button>
        </div>
      </div>
      <div class="wk-modal-body" id="wk-version-body">
        <div class="wk-card">Loading version information…</div>
      </div>
    `;

  function safeHttpHref(raw) {
    if (typeof raw !== "string") return "";
    const trimmed = raw.trim();
    if (!trimmed) return "";
    try {
      const parsed = new URL(trimmed, window.location.origin);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
      if (parsed.username || parsed.password) return "";
      return parsed.href;
    } catch (e) {
      return /^https?:\/\/[^\s@]+$/i.test(trimmed) ? trimmed : "";
    }
  }

  function formatShortSha(sha) {
    if (!sha || typeof sha !== "string") return "";
    const s = sha.trim();
    return s.length > 10 ? s.slice(0, 7) : s;
  }

  function renderVersionComponentCard(comp) {
    const label = escapeHtml(comp?.label || comp?.id || "Component");
    const status = String(comp?.status || "ok").toLowerCase();
    const dotClass =
      status === "error" || status === "unreachable"
        ? "wk-dot-err"
        : status === "ok" || status === "ready"
          ? "wk-dot-ok"
          : "wk-dot-muted";
    const versionBadge = comp?.version
      ? `<span class="wk-ver-badge">${escapeHtml(comp.version)}</span>`
      : "";
    const sourceBadge = comp?.build_source
      ? `<span class="wk-ver-source">${escapeHtml(comp.build_source)}</span>`
      : "";

    const rows = [];
    if (comp?.docker_image || comp?.docker_tag || comp?.docker_target) {
      const imageText = [
        comp.docker_image
          ? comp.docker_tag && !String(comp.docker_image).includes(":")
            ? `${comp.docker_image}:${comp.docker_tag}`
            : comp.docker_image
          : comp.docker_tag || "",
        comp.docker_target ? `(${comp.docker_target})` : "",
      ]
        .filter(Boolean)
        .join(" ");
      if (imageText) {
        rows.push(`<dt>Docker</dt><dd><code>${escapeHtml(imageText)}</code></dd>`);
      }
    }
    if (comp?.docker_digest) {
      const shortDigest = String(comp.docker_digest).replace(/^sha256:/, "").slice(0, 12);
      rows.push(
        `<dt>Digest</dt><dd><code title="${escapeHtml(comp.docker_digest)}">sha256:${escapeHtml(shortDigest)}</code></dd>`
      );
    }
    if (comp?.built_at) {
      rows.push(`<dt>Built</dt><dd>${escapeHtml(comp.built_at)}</dd>`);
    }
    if (comp?.git_commit) {
      const shortSha = formatShortSha(comp.git_commit);
      const commitHref = safeHttpHref(comp.commit_url);
      const shaHtml = commitHref
        ? `<a href="${escapeHtml(commitHref)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(comp.git_commit)}"><code>${escapeHtml(shortSha)}</code></a>`
        : `<code title="${escapeHtml(comp.git_commit)}">${escapeHtml(shortSha)}</code>`;
      const refHtml = comp.git_ref ? ` <span class="wk-ver-ref">${escapeHtml(comp.git_ref)}</span>` : "";
      rows.push(`<dt>Commit</dt><dd>${shaHtml}${refHtml}</dd>`);
    } else if (comp?.git_ref) {
      rows.push(`<dt>Ref</dt><dd><code>${escapeHtml(comp.git_ref)}</code></dd>`);
    }
    if (comp?.detail) {
      rows.push(`<dt>Info</dt><dd>${escapeHtml(comp.detail)}</dd>`);
    }

    const links = [];
    const pipelineHref = safeHttpHref(comp?.pipeline_url);
    if (pipelineHref) {
      links.push(
        `<a class="wk-ver-link" href="${escapeHtml(pipelineHref)}" target="_blank" rel="noopener noreferrer">Pipeline</a>`
      );
    }
    const runHref = safeHttpHref(comp?.build_run_url);
    if (runHref) {
      const runLabel = comp.build_run_id ? `Build #${escapeHtml(comp.build_run_id)}` : "Build run";
      links.push(
        `<a class="wk-ver-link" href="${escapeHtml(runHref)}" target="_blank" rel="noopener noreferrer">${runLabel}</a>`
      );
    }
    const repoHref = safeHttpHref(comp?.repo_url);
    if (repoHref) {
      links.push(
        `<a class="wk-ver-link" href="${escapeHtml(repoHref)}" target="_blank" rel="noopener noreferrer">Repo</a>`
      );
    }

    return (
      `<div class="wk-card wk-ver-card" data-component="${escapeHtml(comp?.id || "")}">` +
      `<div class="wk-ver-card-head">` +
      `<span class="wk-ver-name"><span class="wk-ver-dot ${dotClass}" aria-hidden="true"></span>${label}</span>` +
      `<span class="wk-ver-badges">${versionBadge}${sourceBadge}</span>` +
      `</div>` +
      (rows.length ? `<dl class="wk-ver-grid">${rows.join("")}</dl>` : "") +
      (links.length ? `<div class="wk-ver-links">${links.join("")}</div>` : "") +
      `</div>`
    );
  }

  function createVersionModal({ onOpenChange } = {}) {
    const backdrop = document.createElement("div");
    backdrop.id = "wk-version-backdrop";
    document.body.appendChild(backdrop);

    const modal = document.createElement("div");
    modal.id = "wk-version-modal";
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    modal.setAttribute("aria-labelledby", "wk-version-title");
    modal.innerHTML = VERSION_MODAL_HTML;
    document.body.appendChild(modal);

    const bodyEl = modal.querySelector("#wk-version-body");
    const subEl = modal.querySelector("#wk-version-sub");
    const closeBtn = modal.querySelector("#wk-version-close");
    const refreshBtn = modal.querySelector("#wk-version-refresh");

    function ensureMounted() {
      if (!document.body) return false;
      let changed = false;
      if (!backdrop.isConnected || backdrop.parentElement !== document.body) {
        document.body.appendChild(backdrop);
        changed = true;
      }
      if (!modal.isConnected || modal.parentElement !== document.body) {
        document.body.appendChild(modal);
        changed = true;
      }
      return changed;
    }

    function renderPayload(data) {
      const components = Array.isArray(data?.components) ? data.components : [];
      if (subEl) {
        subEl.textContent = data?.generated_at
          ? `Updated ${data.generated_at}`
          : "Docker builds, git commits & CI pipelines";
      }
      if (!bodyEl) return;
      if (!components.length) {
        bodyEl.innerHTML = '<div class="wk-card">No component version data available.</div>';
        return;
      }
      bodyEl.innerHTML = components.map(renderVersionComponentCard).join("");
    }

    async function load() {
      if (bodyEl) bodyEl.innerHTML = '<div class="wk-card">Loading version information…</div>';
      try {
        const { ok, status, data } = await apiJson("/wk/api/version", { cache: "no-store" });
        if (!ok) {
          if (bodyEl) {
            bodyEl.innerHTML = `<div class="wk-card wk-warn-card">Could not load version info (HTTP ${escapeHtml(status)}).</div>`;
          }
          return null;
        }
        renderPayload(data);
        return data;
      } catch (err) {
        if (bodyEl) {
          bodyEl.innerHTML = `<div class="wk-card wk-warn-card">Could not load version info: ${escapeHtml(err?.message || err)}</div>`;
        }
        return null;
      }
    }

    function isOpen() {
      return modal.classList.contains("open");
    }

    function setOpen(open) {
      if (open) ensureMounted();
      modal.classList.toggle("open", open);
      backdrop.classList.toggle("open", open);
      if (typeof onOpenChange === "function") onOpenChange(open);
      if (open) {
        void load();
        if (typeof closeBtn?.focus === "function") closeBtn.focus();
      }
    }

    closeBtn?.addEventListener("click", () => setOpen(false));
    refreshBtn?.addEventListener("click", () => void withBusy(refreshBtn, load));
    backdrop.addEventListener("click", () => setOpen(false));

    return {
      modal,
      backdrop,
      ensureMounted,
      isOpen,
      setOpen,
      load,
      renderPayload,
    };
  }
