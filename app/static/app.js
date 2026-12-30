(() => {
  "use strict";

  const state = {
    jobs: [],
    stats: { total: 0, active: 0, queued: 0, completed: 0, failed: 0 },
    filter: "all",
    search: "",
    mode: "video",
    probed: null,
    openLogs: new Set(),
    settings: null,
    files: [],
    evtSource: null,
  };

  const VIDEO_CONTAINERS = [
    { value: "mp4", label: "MP4" },
    { value: "mkv", label: "MKV" },
    { value: "webm", label: "WebM" },
  ];
  const AUDIO_CONTAINERS = [
    { value: "mp3", label: "MP3" },
    { value: "m4a", label: "M4A" },
    { value: "flac", label: "FLAC" },
    { value: "opus", label: "Opus" },
    { value: "wav", label: "WAV" },
  ];

  const $ = (id) => document.getElementById(id);

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    if (!url) return "";
    try {
      const u = new URL(url);
      if (u.protocol === "http:" || u.protocol === "https:") return u.href;
    } catch {
      return "";
    }
    return "";
  }

  function formatBytes(bytes) {
    if (bytes == null || isNaN(bytes) || bytes < 0) return "—";
    if (bytes === 0) return "0 B";
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let v = bytes;
    let i = 0;
    while (v >= 1024 && i < units.length - 1) {
      v /= 1024;
      i++;
    }
    return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
  }

  function formatDuration(sec) {
    if (sec == null || isNaN(sec)) return "";
    const s = Math.floor(sec);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const r = s % 60;
    if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
    return `${m}:${String(r).padStart(2, "0")}`;
  }

  function formatDate(ts) {
    if (!ts) return "";
    const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
    if (isNaN(d.getTime())) return "";
    return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }

  function toast(message, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    $("toastContainer").appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  async function api(path, opts = {}) {
    const headers = opts.body instanceof FormData ? opts.headers : { "Content-Type": "application/json", ...(opts.headers || {}) };
    const res = await fetch(path, { ...opts, headers });
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (!res.ok) {
      throw new Error((data && data.detail) || `Request failed (${res.status})`);
    }
    return data;
  }

  // Theme
  function initTheme() {
    const saved = localStorage.getItem("ytdlp_web_theme") || "dark";
    applyTheme(saved);
    $("themeToggle").addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      applyTheme(next);
      localStorage.setItem("ytdlp_web_theme", next);
    });
  }

  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    $("themeIconSun").classList.toggle("hidden", theme !== "dark");
    $("themeIconMoon").classList.toggle("hidden", theme === "dark");
  }

  // Tabs
  function initTabs() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        document.querySelectorAll(".tab-btn").forEach((b) => {
          b.classList.toggle("active", b === btn);
          b.setAttribute("aria-selected", String(b === btn));
        });
        document.querySelectorAll(".tab-panel").forEach((p) => {
          p.classList.toggle("active", p.id === `tab-${target}`);
        });
        if (target === "files") loadFiles();
        if (target === "settings") {
          loadSettings();
          loadHealth();
          loadCookiesStatus();
        }
      });
    });
  }

  // Mode selector
  function setMode(mode, preferredContainer = null) {
    state.mode = mode;
    document.querySelectorAll("#modeSegment .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === mode);
    });
    const isAudio = mode === "audio";
    const isCustom = mode === "custom";
    $("qualityGroup").classList.toggle("hidden", isAudio || isCustom);
    $("containerGroup").classList.toggle("hidden", isCustom);
    $("customFormatGroup").classList.toggle("hidden", !isCustom);

    if (!isCustom) {
      const list = isAudio ? AUDIO_CONTAINERS : VIDEO_CONTAINERS;
      const sel = $("containerSelect");
      const current = preferredContainer || sel.value;
      sel.innerHTML = list.map((c) => `<option value="${c.value}">${c.label}</option>`).join("");
      if (list.some((c) => c.value === current)) {
        sel.value = current;
      }
    }
  }

  // Composer
  function initComposer() {
    document.querySelectorAll("#modeSegment .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => setMode(btn.dataset.mode));
    });

    $("batchModeToggle").addEventListener("change", (e) => {
      const batch = e.target.checked;
      $("singleUrlRow").classList.toggle("hidden", batch);
      $("batchUrlRow").classList.toggle("hidden", !batch);
      if (batch) clearProbe();
    });

    $("urlInput").addEventListener("input", () => {
      if (state.probed && $("urlInput").value.trim() !== state.probed.url) {
        clearProbe();
      }
    });

    $("urlInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        probeCurrentUrl();
      }
    });

    $("probeBtn").addEventListener("click", probeCurrentUrl);
    $("enqueueBtn").addEventListener("click", enqueueJobs);
  }

  function clearProbe() {
    state.probed = null;
    $("probePreview").classList.add("hidden");
    $("probePreview").innerHTML = "";
  }

  async function probeCurrentUrl() {
    const url = $("urlInput").value.trim();
    if (!url) {
      toast("Paste a URL first.", "error");
      return;
    }
    const btn = $("probeBtn");
    btn.disabled = true;
    const orig = btn.innerHTML;
    btn.innerHTML = `<span class="spinner"></span><span>Inspecting…</span>`;
    try {
      const info = await api("/api/probe", {
        method: "POST",
        body: JSON.stringify({ url }),
      });
      state.probed = info;
      renderProbePreview(info);
      toast(info.is_playlist ? `Playlist detected (${info.entry_count} items)` : "Metadata loaded", "success");
    } catch (err) {
      clearProbe();
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.innerHTML = orig;
    }
  }

  function renderProbePreview(info) {
    const box = $("probePreview");
    const thumb = safeUrl(info.thumbnail);
    const metaParts = [];
    if (info.uploader) metaParts.push(esc(info.uploader));
    if (info.extractor) metaParts.push(esc(info.extractor));
    if (info.duration) metaParts.push(esc(formatDuration(info.duration)));
    if (info.is_playlist) metaParts.push(`${info.entry_count} items`);

    const heights = (info.heights || []).slice(0, 8);
    const heightPills = heights.length
      ? heights
          .map(
            (h) =>
              `<button type="button" class="format-pill" data-height="${h}">${h >= 2160 ? "4K" : h + "p"}</button>`
          )
          .join("")
      : "";

    let formatDropdown = "";
    if (!info.is_playlist && info.formats && info.formats.length) {
      const opts = info.formats
        .map((f) => {
          const parts = [
            f.format_id,
            f.kind,
            f.resolution,
            f.ext,
            f.fps ? `${Math.round(f.fps)}fps` : "",
            f.filesize ? formatBytes(f.filesize) : f.tbr ? `${f.tbr}k` : "",
            f.note,
          ].filter(Boolean);
          return `<option value="${esc(f.format_id)}">${esc(parts.join(" • "))}</option>`;
        })
        .join("");
      formatDropdown = `
        <div class="probe-select-wrap">
          <select id="probeFormatSelect" class="input select">
            <option value="">Choose a specific format ID (optional)…</option>
            ${opts}
          </select>
        </div>
      `;
    }

    if (info.is_playlist) {
      $("optNoPlaylist").checked = false;
    }

    box.innerHTML = `
      ${thumb ? `<img class="probe-thumb" src="${esc(thumb)}" alt="" loading="lazy" />` : ""}
      <div class="probe-meta">
        <div class="probe-title">${esc(info.title)}</div>
        <div class="probe-sub">${metaParts.map((m) => `<span>${m}</span>`).join("<span>•</span>")}</div>
        <div class="probe-formats">${heightPills}</div>
        ${formatDropdown}
      </div>
    `;
    box.classList.remove("hidden");

    box.querySelectorAll("[data-height]").forEach((pill) => {
      pill.addEventListener("click", () => {
        const h = pill.dataset.height;
        setMode("video");
        const qSel = $("qualitySelect");
        if ([...qSel.options].some((o) => o.value === h)) {
          qSel.value = h;
        } else {
          setMode("custom");
          $("customFormatInput").value = `bestvideo*[height<=${h}]+bestaudio/best[height<=${h}]`;
        }
        box.querySelectorAll("[data-height]").forEach((p) => p.classList.toggle("active", p === pill));
      });
    });

    const fSel = $("probeFormatSelect");
    if (fSel) {
      fSel.addEventListener("change", () => {
        if (!fSel.value) return;
        const picked = (info.formats || []).find((f) => f.format_id === fSel.value);
        setMode("custom");
        $("customFormatInput").value =
          picked && picked.kind === "video" ? `${picked.format_id}+bestaudio/${picked.format_id}` : fSel.value;
      });
    }
  }

  async function enqueueJobs() {
    const isBatch = $("batchModeToggle").checked;
    const urls = isBatch
      ? $("batchUrlsInput")
          .value.split(/\r?\n/)
          .map((l) => l.trim())
          .filter(Boolean)
      : [$("urlInput").value.trim()].filter(Boolean);

    if (!urls.length) {
      toast("Enter at least one URL.", "error");
      return;
    }

    const payload = {
      urls,
      mode: state.mode,
      quality: $("qualitySelect").value,
      container: $("containerSelect").value,
      custom_format: state.mode === "custom" ? $("customFormatInput").value.trim() : null,
      subfolder: $("subfolderInput").value.trim(),
      output_template: $("templateInput").value.trim() || null,
      playlist_items: $("playlistItemsInput").value.trim() || null,
      embed_metadata: $("optMetadata").checked,
      embed_thumbnail: $("optThumbnail").checked,
      subtitles: $("optSubtitles").checked,
      sponsorblock_remove: $("optSponsorblock").checked,
      no_playlist: $("optNoPlaylist").checked,
    };

    if (state.mode === "custom" && !payload.custom_format) {
      toast("Enter a format ID or selector for Custom mode.", "error");
      return;
    }

    if (!isBatch && state.probed && state.probed.url === urls[0]) {
      payload.title = state.probed.title;
      payload.uploader = state.probed.uploader;
      payload.duration = state.probed.duration;
      payload.thumbnail = state.probed.thumbnail;
      payload.extractor = state.probed.extractor;
    }

    const btn = $("enqueueBtn");
    btn.disabled = true;
    try {
      const res = await api("/api/jobs", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      toast(`Added ${res.count} download${res.count === 1 ? "" : "s"} to queue`, "success");
      if (isBatch) {
        $("batchUrlsInput").value = "";
      } else {
        $("urlInput").value = "";
        clearProbe();
      }
      await loadJobs();
    } catch (err) {
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  }

  // Queue & SSE
  function initQueueControls() {
    document.querySelectorAll("#queueFilters .pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        state.filter = pill.dataset.filter;
        document.querySelectorAll("#queueFilters .pill").forEach((p) => p.classList.toggle("active", p === pill));
        renderJobs();
      });
    });

    $("queueSearch").addEventListener("input", (e) => {
      state.search = e.target.value.trim().toLowerCase();
      renderJobs();
    });

    $("clearCompletedBtn").addEventListener("click", async () => {
      try {
        const res = await api("/api/jobs/clear-completed", { method: "POST" });
        toast(`Cleared ${res.removed} completed job${res.removed === 1 ? "" : "s"}`, "success");
        await loadJobs();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  function updateStats(stats) {
    if (!stats) return;
    state.stats = stats;
    $("statActive").textContent = stats.active ?? 0;
    $("statQueued").textContent = stats.queued ?? 0;
    $("statCompleted").textContent = stats.completed ?? 0;
    $("statFailed").textContent = stats.failed ?? 0;
    $("navQueueCount").textContent = (stats.active ?? 0) + (stats.queued ?? 0);
  }

  async function loadJobs() {
    try {
      const data = await api("/api/jobs");
      state.jobs = data.jobs || [];
      updateStats(data.stats);
      renderJobs();
    } catch {
      // ignore transient errors during reconnect
    }
  }

  function connectSSE() {
    if (state.evtSource) state.evtSource.close();
    const pill = $("liveIndicator");
    const txt = $("liveText");
    const es = new EventSource("/api/events");
    state.evtSource = es;

    es.onopen = () => {
      pill.classList.add("connected");
      pill.classList.remove("error");
      txt.textContent = "Live";
    };

    es.onerror = () => {
      pill.classList.remove("connected");
      pill.classList.add("error");
      txt.textContent = "Reconnecting";
    };

    es.addEventListener("state", (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        state.jobs = payload.jobs || [];
        updateStats(payload.stats);
        renderJobs();
      } catch {
        // ignore parse error
      }
    });

    es.addEventListener("job", (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        if (payload.stats) updateStats(payload.stats);
        if (payload.job) {
          const idx = state.jobs.findIndex((j) => j.id === payload.job.id);
          if (idx >= 0) state.jobs[idx] = payload.job;
          else state.jobs.unshift(payload.job);
          renderJobs();
        }
      } catch {
        // ignore parse error
      }
    });
  }

  function filteredJobs() {
    return state.jobs.filter((job) => {
      if (state.filter === "active" && job.status !== "downloading" && job.status !== "processing") return false;
      if (state.filter !== "all" && state.filter !== "active" && job.status !== state.filter) return false;
      if (state.search) {
        const hay = `${job.title || ""} ${job.url || ""} ${job.uploader || ""} ${job.file_path || ""}`.toLowerCase();
        if (!hay.includes(state.search)) return false;
      }
      return true;
    });
  }

  function renderJobs() {
    const container = $("jobsList");
    const list = filteredJobs();
    if (!list.length) {
      container.innerHTML = `
        <div class="empty-state">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11m0 0-4.5-4.5M12 15l4.5-4.5M5 19h14"/></svg>
          <strong>${state.jobs.length ? "No matching downloads" : "Queue is empty"}</strong>
          <span>${state.jobs.length ? "Try clearing your filter or search." : "Paste a URL above to inspect formats and start downloading."}</span>
        </div>`;
      return;
    }

    container.innerHTML = list.map(renderJobCard).join("");

    container.querySelectorAll("[data-action]").forEach((btn) => {
      btn.addEventListener("click", () => handleJobAction(btn.dataset.action, btn.dataset.id, btn.dataset.path));
    });
  }

  function renderJobCard(job) {
    const thumb = safeUrl(job.thumbnail);
    const title = job.title || job.url;
    const isActive = job.status === "downloading" || job.status === "processing";
    const pct = Math.max(0, Math.min(100, Number(job.progress || 0)));
    const logsOpen = state.openLogs.has(job.id);
    const qualityLabel = job.mode === "audio" ? job.container.toUpperCase() : job.mode === "custom" ? "CUSTOM" : `${job.quality === "best" ? "BEST" : job.quality + "p"} · ${job.container.toUpperCase()}`;

    const metaLeft = [];
    if (job.status === "downloading") {
      metaLeft.push(`${pct.toFixed(1)}%`);
      if (job.downloaded_bytes != null && job.total_bytes != null) {
        metaLeft.push(`${formatBytes(job.downloaded_bytes)} / ${formatBytes(job.total_bytes)}`);
      }
      if (job.speed) metaLeft.push(job.speed);
      if (job.eta) metaLeft.push(`ETA ${job.eta}`);
    } else if (job.status === "processing") {
      metaLeft.push("Post-processing with ffmpeg…");
    } else if (job.status === "completed") {
      if (job.file_size) metaLeft.push(formatBytes(job.file_size));
      if (job.file_path) metaLeft.push(esc(job.file_path));
    } else if (job.status === "queued") {
      metaLeft.push("Waiting in queue…");
    } else if (job.status === "cancelled") {
      metaLeft.push("Cancelled");
    }

    const actions = [];
    if (job.status === "completed" && job.file_path) {
      actions.push(`<button class="btn btn-primary btn-sm" data-action="preview" data-id="${job.id}" data-path="${esc(job.file_path)}">Play</button>`);
      actions.push(`<a class="btn btn-secondary btn-sm" href="/api/files/download?path=${encodeURIComponent(job.file_path)}" download>Save</a>`);
    }
    if (job.status === "queued") {
      actions.push(`<button class="btn btn-secondary btn-sm" data-action="prioritize" data-id="${job.id}">Move to top</button>`);
    }
    if (isActive || job.status === "queued") {
      actions.push(`<button class="btn btn-danger btn-sm" data-action="cancel" data-id="${job.id}">Cancel</button>`);
    }
    if (job.status === "failed" || job.status === "cancelled") {
      actions.push(`<button class="btn btn-secondary btn-sm" data-action="retry" data-id="${job.id}">Retry</button>`);
    }
    actions.push(`<button class="btn btn-ghost btn-sm" data-action="logs" data-id="${job.id}">${logsOpen ? "Hide logs" : "Logs"}</button>`);
    actions.push(`<button class="btn btn-ghost btn-sm" data-action="delete" data-id="${job.id}">Remove</button>`);

    const logsHtml = logsOpen
      ? `<div class="job-logs">${esc((job.log_tail || []).join("\n") || "No log output yet.")}</div>`
      : "";

    return `
      <article class="job-card status-${esc(job.status)}">
        <div class="job-main">
          <div class="job-thumb">
            ${
              thumb
                ? `<img src="${esc(thumb)}" alt="" loading="lazy" />`
                : `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m10 9 5 3-5 3z"/></svg>`
            }
          </div>
          <div class="job-body">
            <div class="job-top">
              <div style="min-width:0;flex:1">
                <div class="job-title" title="${esc(title)}">${esc(title)}</div>
                <div class="job-url" title="${esc(job.url)}">${esc(job.url)}</div>
              </div>
              <div class="job-badges">
                <span class="badge badge-neutral">${esc(qualityLabel)}</span>
                <span class="badge badge-${esc(job.status)}">${esc(job.status)}</span>
              </div>
            </div>
            ${
              job.status !== "queued" && job.status !== "cancelled"
                ? `<div class="progress-wrap">
                     <div class="progress-track">
                       <div class="progress-fill ${esc(job.status)}" style="width:${job.status === "completed" ? 100 : pct}%"></div>
                     </div>
                   </div>`
                : ""
            }
            <div class="job-meta-row">
              <span>${metaLeft.join(" · ")}</span>
              <span>${esc(formatDate(job.finished_at || job.started_at || job.created_at))}</span>
            </div>
            ${job.error ? `<div class="job-error">${esc(job.error)}</div>` : ""}
            <div class="job-actions">${actions.join("")}</div>
            ${logsHtml}
          </div>
        </div>
      </article>
    `;
  }

  async function handleJobAction(action, id, filePath) {
    try {
      if (action === "logs") {
        if (state.openLogs.has(id)) state.openLogs.delete(id);
        else state.openLogs.add(id);
        renderJobs();
        return;
      }
      if (action === "preview" && filePath) {
        openPreviewModal(filePath);
        return;
      }
      if (action === "cancel") {
        await api(`/api/jobs/${id}/cancel`, { method: "POST" });
        toast("Download cancelled", "info");
      } else if (action === "retry") {
        await api(`/api/jobs/${id}/retry`, { method: "POST" });
        toast("Re-queued download", "success");
      } else if (action === "prioritize") {
        await api(`/api/jobs/${id}/prioritize`, { method: "POST" });
        toast("Moved to top of queue", "success");
      } else if (action === "delete") {
        await api(`/api/jobs/${id}`, { method: "DELETE" });
        toast("Removed from queue", "info");
      }
      await loadJobs();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // Files / Library
  function initLibrary() {
    $("refreshFilesBtn").addEventListener("click", loadFiles);
    $("filesSearch").addEventListener("input", loadFiles);
  }

  async function loadFiles() {
    const q = $("filesSearch").value.trim();
    try {
      const data = await api(`/api/files${q ? `?q=${encodeURIComponent(q)}` : ""}`);
      state.files = data.files || [];
      $("librarySummary").textContent = `${data.count} file${data.count === 1 ? "" : "s"} · ${formatBytes(data.total_size)}`;
      renderFiles();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function renderFiles() {
    const box = $("filesList");
    if (!state.files.length) {
      box.innerHTML = `
        <div class="empty-state" style="border:0">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
          <strong>No files yet</strong>
          <span>Completed downloads in <code>/downloads</code> appear here.</span>
        </div>`;
      return;
    }

    box.innerHTML = state.files
      .map(
        (f) => `
        <div class="file-row">
          <div class="file-info">
            <div class="file-ext">${esc(f.ext || "file")}</div>
            <div style="min-width:0;flex:1">
              <div class="file-name" title="${esc(f.path)}">${esc(f.name)}</div>
              <div class="file-sub">${f.folder ? `${esc(f.folder)} · ` : ""}${formatBytes(f.size)} · ${esc(formatDate(f.modified))}</div>
            </div>
          </div>
          <div class="file-actions">
            ${
              f.mime.startsWith("video/") || f.mime.startsWith("audio/")
                ? `<button class="btn btn-primary btn-sm" data-file-play="${esc(f.path)}" data-file-mime="${esc(f.mime)}">Play</button>`
                : ""
            }
            <a class="btn btn-secondary btn-sm" href="/api/files/download?path=${encodeURIComponent(f.path)}" download>Save</a>
            <button class="btn btn-danger btn-sm" data-file-del="${esc(f.path)}">Delete</button>
          </div>
        </div>`
      )
      .join("");

    box.querySelectorAll("[data-file-play]").forEach((btn) => {
      btn.addEventListener("click", () => openPreviewModal(btn.dataset.filePlay, btn.dataset.fileMime));
    });
    box.querySelectorAll("[data-file-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const p = btn.dataset.fileDel;
        if (!confirm(`Permanently delete "${p}" from disk?`)) return;
        try {
          await api(`/api/files?path=${encodeURIComponent(p)}`, { method: "DELETE" });
          toast("File deleted", "info");
          await loadFiles();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  // Modal
  function initModal() {
    $("previewModal").querySelectorAll("[data-close-modal]").forEach((el) => {
      el.addEventListener("click", closePreviewModal);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closePreviewModal();
    });
  }

  function openPreviewModal(filePath, mime = "") {
    const ext = filePath.split(".").pop().toLowerCase();
    const isAudio = mime.startsWith("audio/") || ["mp3", "m4a", "flac", "opus", "wav", "ogg"].includes(ext);
    const src = `/api/files/download?path=${encodeURIComponent(filePath)}&inline=true`;
    $("previewTitle").textContent = filePath.split("/").pop();
    $("previewBody").innerHTML = isAudio
      ? `<audio controls autoplay src="${esc(src)}"></audio>`
      : `<video controls autoplay src="${esc(src)}"></video>`;
    $("previewModal").classList.remove("hidden");
  }

  function closePreviewModal() {
    $("previewBody").innerHTML = "";
    $("previewModal").classList.add("hidden");
  }

  // Settings
  function initSettings() {
    $("settingsForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        max_concurrent: Number($("setMaxConcurrent").value) || 2,
        rate_limit: $("setRateLimit").value.trim(),
        default_mode: $("setDefaultMode").value,
        default_quality: $("setDefaultQuality").value,
        default_container: $("setDefaultContainer").value,
        default_audio_format: $("setDefaultAudioFormat").value,
        default_output_template: $("setOutputTemplate").value.trim() || "%(title)s [%(id)s].%(ext)s",
        default_subfolder: $("setDefaultSubfolder").value.trim(),
        subtitle_langs: $("setSubLangs").value.trim() || "en.*,en",
        embed_metadata: $("setEmbedMetadata").checked,
        embed_thumbnail: $("setEmbedThumbnail").checked,
        subtitles: $("setSubtitles").checked,
        sponsorblock_remove: $("setSponsorblock").checked,
        restrict_filenames: $("setRestrictFilenames").checked,
        no_playlist: $("setNoPlaylist").checked,
      };
      try {
        const updated = await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
        applySettingsToComposer(updated);
        toast("Settings saved", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    document.querySelectorAll(".mini-chip[data-insert]").forEach((chip) => {
      chip.addEventListener("click", () => {
        const input = $("setOutputTemplate");
        input.value += chip.dataset.insert;
        input.focus();
      });
    });

    $("cookiesInput").addEventListener("change", async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append("file", file);
      try {
        await api("/api/cookies", { method: "POST", body: fd });
        toast("cookies.txt uploaded", "success");
        await loadCookiesStatus();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        e.target.value = "";
      }
    });

    $("deleteCookiesBtn").addEventListener("click", async () => {
      try {
        await api("/api/cookies", { method: "DELETE" });
        toast("cookies.txt removed", "info");
        await loadCookiesStatus();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  function applySettingsToComposer(s) {
    state.settings = s;
    const mode = s.default_mode === "audio" ? "audio" : "video";
    setMode(mode, mode === "audio" ? s.default_audio_format : s.default_container);
    $("qualitySelect").value = s.default_quality || "best";
    $("optMetadata").checked = Boolean(s.embed_metadata);
    $("optThumbnail").checked = Boolean(s.embed_thumbnail);
    $("optSubtitles").checked = Boolean(s.subtitles);
    $("optSponsorblock").checked = Boolean(s.sponsorblock_remove);
    $("optNoPlaylist").checked = Boolean(s.no_playlist);
  }

  async function loadSettings() {
    try {
      const s = await api("/api/settings");
      $("setMaxConcurrent").value = s.max_concurrent;
      $("setRateLimit").value = s.rate_limit || "";
      $("setDefaultMode").value = s.default_mode || "video";
      $("setDefaultQuality").value = s.default_quality || "best";
      $("setDefaultContainer").value = s.default_container || "mp4";
      $("setDefaultAudioFormat").value = s.default_audio_format || "mp3";
      $("setOutputTemplate").value = s.default_output_template || "%(title)s [%(id)s].%(ext)s";
      $("setDefaultSubfolder").value = s.default_subfolder || "";
      $("setSubLangs").value = s.subtitle_langs || "en.*,en";
      $("setEmbedMetadata").checked = Boolean(s.embed_metadata);
      $("setEmbedThumbnail").checked = Boolean(s.embed_thumbnail);
      $("setSubtitles").checked = Boolean(s.subtitles);
      $("setSponsorblock").checked = Boolean(s.sponsorblock_remove);
      $("setRestrictFilenames").checked = Boolean(s.restrict_filenames);
      $("setNoPlaylist").checked = Boolean(s.no_playlist);
      if (!state.settings) applySettingsToComposer(s);
    } catch {
      // ignore
    }
  }

  async function loadCookiesStatus() {
    try {
      const data = await api("/api/cookies/status");
      $("cookieStatus").textContent = data.configured
        ? `Configured (${formatBytes(data.size)})`
        : "Not configured";
      $("deleteCookiesBtn").classList.toggle("hidden", !data.configured);
    } catch {
      $("cookieStatus").textContent = "Unavailable";
    }
  }

  async function loadHealth() {
    try {
      const h = await api("/api/health");
      $("versionSubtitle").textContent = `yt-dlp ${h.ytdlp_version} · v${h.version}`;
      $("systemInfoList").innerHTML = `
        <div><dt>App version</dt><dd>${esc(h.version)}</dd></div>
        <div><dt>yt-dlp version</dt><dd>${esc(h.ytdlp_version)}</dd></div>
        <div><dt>Python</dt><dd>${esc(h.python_version)}</dd></div>
        <div><dt>ffmpeg</dt><dd>${h.ffmpeg_available ? "Available" : "Missing"}</dd></div>
        <div><dt>Node.js (JS runtime)</dt><dd>${h.node_available ? "Available" : "Missing"}</dd></div>
        <div><dt>Download dir</dt><dd>${esc(h.download_dir)}</dd></div>
        <div><dt>Cookies</dt><dd>${h.cookies_configured ? "Configured" : "None"}</dd></div>
      `;
    } catch {
      $("versionSubtitle").textContent = "Backend unreachable";
    }
  }

  // Boot
  initTheme();
  initTabs();
  initComposer();
  initQueueControls();
  initLibrary();
  initModal();
  initSettings();
  loadHealth();
  loadSettings();
  loadCookiesStatus();
  loadJobs();
  connectSSE();
})();
