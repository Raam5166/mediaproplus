/**
 * MediaPro Plus — PWA client
 * Prepare on server → stream one-time file to device
 */
(function () {
  "use strict";

  const TABS = {
    downloader: { title: "Downloader", subtitle: "Stream media to your device — no server library" },
    transcript: { title: "Transcript Pro", subtitle: "Captions & optional Whisper (stream export)" },
    thumbnail: { title: "Thumbnails", subtitle: "Highest quality still → your device" },
    instagram: { title: "Instagram", subtitle: "Single media or profile ZIP stream" },
    about: { title: "Install & About", subtitle: "Add MediaPro Plus to your home screen" },
  };

  const ICONS = {
    youtube: "fab fa-youtube",
    instagram: "fab fa-instagram",
    facebook: "fab fa-facebook",
    tiktok: "fab fa-tiktok",
    twitter: "fab fa-x-twitter",
    unknown: "fas fa-question",
  };

  let deferredInstall = null;

  document.addEventListener("DOMContentLoaded", () => {
    setupPWA();
    setupTabs();
    setupMobileMenu();
    setupDownloader();
    setupTranscript();
    setupThumbnail();
    setupInstagram();
    checkHealth();
    openTabFromQuery();
  });

  // ---------- PWA ----------
  function setupPWA() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }

    window.addEventListener("beforeinstallprompt", (e) => {
      e.preventDefault();
      deferredInstall = e;
      document.getElementById("install-btn")?.classList.remove("hidden");
    });

    document.getElementById("install-btn")?.addEventListener("click", async () => {
      if (!deferredInstall) {
        alert("Use your browser menu: Install app / Add to Home Screen");
        return;
      }
      deferredInstall.prompt();
      await deferredInstall.userChoice;
      deferredInstall = null;
      document.getElementById("install-btn")?.classList.add("hidden");
    });
  }

  function openTabFromQuery() {
    const tab = new URLSearchParams(location.search).get("tab");
    if (tab && document.querySelector(`[data-tab="${tab}"]`)) {
      document.querySelector(`[data-tab="${tab}"]`).click();
    }
  }

  // ---------- Tabs / menu ----------
  function setupTabs() {
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.dataset.tab;
        document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById(`tab-${tab}`)?.classList.add("active");
        const meta = TABS[tab] || TABS.downloader;
        document.getElementById("page-title").textContent = meta.title;
        document.getElementById("page-subtitle").textContent = meta.subtitle;
        closeSidebar();
        if (tab === "about") fillAbout();
      });
    });
  }

  function setupMobileMenu() {
    const sidebar = document.getElementById("sidebar");
    const overlay = document.getElementById("overlay");
    document.getElementById("menu-toggle")?.addEventListener("click", () => {
      sidebar.classList.toggle("open");
      overlay.classList.toggle("show");
    });
    overlay?.addEventListener("click", closeSidebar);
  }

  function closeSidebar() {
    document.getElementById("sidebar")?.classList.remove("open");
    document.getElementById("overlay")?.classList.remove("show");
  }

  // ---------- Core: prepare + trigger ----------
  /**
   * Trigger browser download of one-time stream URL without eating RAM via blob.
   * Uses hidden iframe / location navigation for mobile-friendly download.
   */
  function streamToDevice(downloadUrl, filename) {
    // Prefer anchor with download attribute (same-origin)
    const a = document.createElement("a");
    a.href = downloadUrl;
    a.download = filename || "";
    a.rel = "noopener";
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    setTimeout(() => a.remove(), 2000);
  }

  function downloadCard(data, extraHtml = "") {
    if (!data.success) {
      return `<h3 style="color:var(--danger)"><i class="fas fa-times-circle"></i> Error</h3><p>${esc(data.error || "Failed")}</p>`;
    }
    return `
      <h3 style="color:var(--success)"><i class="fas fa-check-circle"></i> Ready on your device</h3>
      ${data.title ? `<p><strong>Title:</strong> ${esc(data.title)}</p>` : ""}
      ${data.platform ? `<p><strong>Platform:</strong> ${esc(data.platform)}</p>` : ""}
      ${data.filename ? `<p><strong>File:</strong> ${esc(data.filename)}</p>` : ""}
      ${data.filesize ? `<p><strong>Size:</strong> ${formatSize(data.filesize)}</p>` : ""}
      ${data.trimmed ? `<p><strong>Trim:</strong> applied</p>` : ""}
      <p><strong>Storage:</strong> streamed once · not kept on server</p>
      ${
        data.download_url
          ? `<p><a class="btn-primary" href="${data.download_url}" download="${esc(data.filename || "")}"><i class="fas fa-file-download"></i> Save to this device</a></p>
             <p style="font-size:0.8rem;margin-top:8px">Link expires in ~${Math.round((data.expires_in || 600) / 60)} min and is one-time use.</p>`
          : ""
      }
      ${extraHtml}
    `;
  }

  // ---------- Downloader ----------
  function setupDownloader() {
    const urlInput = document.getElementById("url-input");
    const progress = document.getElementById("progress");
    const result = document.getElementById("result");
    const downloadBtn = document.getElementById("download-btn");
    const infoBtn = document.getElementById("info-btn");

    document.getElementById("detect-btn")?.addEventListener("click", () => detect(urlInput.value.trim()));
    urlInput?.addEventListener("paste", () => setTimeout(() => detect(urlInput.value.trim()), 80));

    infoBtn?.addEventListener("click", async () => {
      const url = urlInput.value.trim();
      if (!url) return alert("Paste a link first");
      show(progress, "progress-text", "Fetching info…");
      hide(result);
      try {
        const data = await api("/api/info", { url });
        hide(progress);
        if (!data.success) return showResult(result, false, data.error);
        showPlatform(data.platform);
        document.getElementById("info-thumb").src = data.thumbnail || "";
        document.getElementById("info-title").textContent = data.title || "Unknown";
        document.getElementById("info-meta").textContent = [
          data.uploader,
          data.duration != null ? formatDuration(data.duration) : null,
          data.view_count ? `${Number(data.view_count).toLocaleString()} views` : null,
        ]
          .filter(Boolean)
          .join(" · ");
        document.getElementById("info-panel").classList.remove("hidden");
      } catch (e) {
        hide(progress);
        showResult(result, false, e.message);
      }
    });

    downloadBtn?.addEventListener("click", async () => {
      const url = urlInput.value.trim();
      if (!url) return alert("Paste a link first");
      const quality = document.getElementById("quality-select").value;
      const start = document.getElementById("start-time").value.trim() || null;
      const end = document.getElementById("end-time").value.trim() || null;
      const audioOnly = quality === "audio";

      show(
        progress,
        "progress-text",
        audioOnly
          ? "Extracting audio (temp)…"
          : start || end
            ? "Downloading & trimming (temp)…"
            : "Preparing media (temp only)…"
      );
      hide(result);
      setBusy([downloadBtn, infoBtn], true);

      try {
        const data = await api("/api/prepare", {
          url,
          quality: audioOnly ? "best" : quality,
          audio_only: audioOnly,
          start_time: start,
          end_time: end,
          type: audioOnly ? "audio" : "video",
        });
        hide(progress);
        setBusy([downloadBtn, infoBtn], false);
        result.className = `result ${data.success ? "success" : "error"}`;
        result.innerHTML = downloadCard(data);
        result.classList.remove("hidden");
        if (data.success && data.download_url) {
          // Auto-start download to device
          streamToDevice(data.download_url, data.filename);
        }
      } catch (e) {
        hide(progress);
        setBusy([downloadBtn, infoBtn], false);
        showResult(result, false, e.message);
      }
    });
  }

  async function detect(url) {
    if (!url) return;
    try {
      const data = await api("/api/detect", { url });
      showPlatform(data.platform);
    } catch (_) {}
  }

  function showPlatform(platform) {
    const badge = document.getElementById("platform-badge");
    if (!badge) return;
    const key = (platform || "unknown").toLowerCase();
    badge.className = `platform-badge ${key}`;
    badge.innerHTML = `<i class="${ICONS[key] || ICONS.unknown}"></i> ${key.toUpperCase()}`;
    badge.classList.remove("hidden");
  }

  // ---------- Transcript ----------
  function setupTranscript() {
    const btn = document.getElementById("transcript-btn");
    const uploadBtn = document.getElementById("transcript-upload-btn");
    const progress = document.getElementById("transcript-progress");
    const result = document.getElementById("transcript-result");
    const fileInput = document.getElementById("transcript-file");

    fileInput?.addEventListener("change", () => {
      const n = fileInput.files?.[0]?.name;
      const label = document.getElementById("file-drop-label");
      if (label) label.textContent = n || "Tap to choose file";
    });

    function renderTx(data) {
      if (!data.success) {
        result.innerHTML = `<h3 style="color:var(--danger)">Error</h3><p>${esc(data.error || "Failed")}</p>`;
        result.className = "result error";
        result.classList.remove("hidden");
        return;
      }
      const full = data.full_text || data.text || "";
      result.innerHTML = `
        <h3 style="color:var(--success)"><i class="fas fa-check-circle"></i> Transcript ready</h3>
        <p><strong>Source:</strong> ${esc(data.source || "—")}
        ${data.language ? ` · <strong>Lang:</strong> ${esc(String(data.language))}` : ""}</p>
        ${
          data.download_url
            ? `<p><a class="btn-primary" href="${data.download_url}" download="${esc(data.filename || "transcript.txt")}"><i class="fas fa-file-download"></i> Save ${esc((data.format || "txt").toUpperCase())} to device</a></p>`
            : ""
        }
        <pre>${esc(data.text || full)}</pre>
        <button type="button" class="btn-secondary" id="copy-tx" style="margin-top:10px"><i class="fas fa-copy"></i> Copy</button>
      `;
      result.className = "result success";
      result.classList.remove("hidden");
      document.getElementById("copy-tx")?.addEventListener("click", () => {
        navigator.clipboard.writeText(full);
      });
      if (data.download_url) streamToDevice(data.download_url, data.filename);
    }

    btn?.addEventListener("click", async () => {
      const url = document.getElementById("transcript-url").value.trim();
      if (!url) return alert("Paste a URL");
      show(progress, "transcript-progress-text", "Generating transcript…");
      hide(result);
      setBusy([btn, uploadBtn], true);
      try {
        const data = await api("/api/prepare", {
          url,
          type: "transcript",
          lang: document.getElementById("transcript-lang").value,
          format: document.getElementById("transcript-format").value,
          mode: document.getElementById("transcript-mode").value,
        });
        hide(progress);
        setBusy([btn, uploadBtn], false);
        renderTx(data);
      } catch (e) {
        hide(progress);
        setBusy([btn, uploadBtn], false);
        renderTx({ success: false, error: e.message });
      }
    });

    uploadBtn?.addEventListener("click", async () => {
      const file = fileInput?.files?.[0];
      if (!file) return alert("Choose a file");
      show(progress, "transcript-progress-text", `Transcribing ${file.name}…`);
      hide(result);
      setBusy([btn, uploadBtn], true);
      try {
        const form = new FormData();
        form.append("file", file);
        form.append("lang", document.getElementById("transcript-lang").value);
        form.append("format", document.getElementById("transcript-format").value);
        const res = await fetch("/api/transcript/upload", { method: "POST", body: form });
        const data = await res.json();
        hide(progress);
        setBusy([btn, uploadBtn], false);
        renderTx(data);
      } catch (e) {
        hide(progress);
        setBusy([btn, uploadBtn], false);
        renderTx({ success: false, error: e.message });
      }
    });
  }

  // ---------- Thumbnail ----------
  function setupThumbnail() {
    const btn = document.getElementById("thumb-btn");
    const progress = document.getElementById("thumb-progress");
    const result = document.getElementById("thumb-result");

    btn?.addEventListener("click", async () => {
      const url = document.getElementById("thumb-url").value.trim();
      if (!url) return alert("Paste a URL");
      progress.classList.remove("hidden");
      hide(result);
      setBusy([btn], true);
      try {
        const data = await api("/api/prepare", { url, type: "thumbnail" });
        progress.classList.add("hidden");
        setBusy([btn], false);
        result.className = `result ${data.success ? "success" : "error"}`;
        result.innerHTML = downloadCard(data);
        result.classList.remove("hidden");
        if (data.success && data.download_url) streamToDevice(data.download_url, data.filename);
      } catch (e) {
        progress.classList.add("hidden");
        setBusy([btn], false);
        showResult(result, false, e.message);
      }
    });
  }

  // ---------- Instagram ----------
  function setupInstagram() {
    const singleBtn = document.getElementById("ig-single-btn");
    const profileBtn = document.getElementById("ig-profile-btn");
    const progress = document.getElementById("ig-progress");
    const result = document.getElementById("ig-result");

    function done(data) {
      result.className = `result ${data.success ? "success" : "error"}`;
      result.innerHTML = downloadCard(
        data,
        data.file_count != null ? `<p><strong>Items:</strong> ${data.file_count}</p>` : ""
      );
      result.classList.remove("hidden");
      if (data.success && data.download_url) streamToDevice(data.download_url, data.filename);
    }

    singleBtn?.addEventListener("click", async () => {
      const url = document.getElementById("ig-single-url").value.trim();
      if (!url) return alert("Paste reel/post URL");
      show(progress, "ig-progress-text", "Preparing Instagram media…");
      hide(result);
      setBusy([singleBtn, profileBtn], true);
      try {
        const data = await api("/api/instagram/single", { url });
        progress.classList.add("hidden");
        setBusy([singleBtn, profileBtn], false);
        done(data);
      } catch (e) {
        progress.classList.add("hidden");
        setBusy([singleBtn, profileBtn], false);
        done({ success: false, error: e.message });
      }
    });

    profileBtn?.addEventListener("click", async () => {
      const url = document.getElementById("ig-profile-url").value.trim();
      if (!url) return alert("Paste profile URL");
      show(progress, "ig-progress-text", "Packing profile ZIP (may take a while)…");
      hide(result);
      setBusy([singleBtn, profileBtn], true);
      try {
        const data = await api("/api/instagram/profile", {
          url,
          max_items: Number(document.getElementById("ig-max").value || 12),
          include_posts: document.getElementById("ig-include-posts")?.checked !== false,
          include_reels: document.getElementById("ig-include-reels")?.checked !== false,
        });
        progress.classList.add("hidden");
        setBusy([singleBtn, profileBtn], false);
        done(data);
      } catch (e) {
        progress.classList.add("hidden");
        setBusy([singleBtn, profileBtn], false);
        done({ success: false, error: e.message });
      }
    });
  }

  // ---------- Health / about ----------
  function checkHealth() {
    fetch("/health")
      .then((r) => r.json())
      .then((d) => {
        const el = document.getElementById("status");
        if (!el) return;
        const bits = ["Stream mode"];
        if (d.ffmpeg) bits.push("FFmpeg OK");
        else bits.push("No FFmpeg");
        if (d.whisper) bits.push(`Whisper ${d.whisper_model || ""}`);
        el.innerHTML = `<span class="dot"></span><span class="status-text">${bits.join(" · ")}</span>`;
        window.__health = d;
      })
      .catch(() => {
        const el = document.getElementById("status");
        if (el) el.innerHTML = `<span class="dot"></span><span class="status-text">Offline shell</span>`;
      });
  }

  function fillAbout() {
    const d = window.__health || {};
    const box = document.getElementById("about-health");
    if (!box) return;
    box.innerHTML = `
      <h3>Server status</h3>
      <p><strong>Mode:</strong> ${esc(d.storage || "ephemeral-stream")}</p>
      <p><strong>FFmpeg:</strong> ${d.ffmpeg ? "yes" : "no"}</p>
      <p><strong>Whisper:</strong> ${d.whisper ? `yes (${esc(d.whisper_model || "")})` : "disabled"}</p>
      <p><strong>Token TTL:</strong> ${d.token_ttl_sec || 600}s</p>
    `;
  }

  // ---------- Utils ----------
  async function api(path, body) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    try {
      return await res.json();
    } catch (_) {
      throw new Error(`Server error (${res.status})`);
    }
  }

  function show(el, textId, text) {
    el?.classList.remove("hidden");
    if (textId && text != null) {
      const t = document.getElementById(textId);
      if (t) t.textContent = text;
    }
  }
  function hide(el) {
    el?.classList.add("hidden");
  }
  function showResult(el, ok, content) {
    if (!el) return;
    el.className = `result ${ok ? "success" : "error"}`;
    el.innerHTML = `<h3 style="color:${ok ? "var(--success)" : "var(--danger)"}">${ok ? "OK" : "Error"}</h3><p>${esc(content)}</p>`;
    el.classList.remove("hidden");
  }
  function setBusy(btns, busy) {
    btns.forEach((b) => {
      if (b) b.disabled = !!busy;
    });
  }
  function esc(t) {
    const d = document.createElement("div");
    d.textContent = t == null ? "" : String(t);
    return d.innerHTML;
  }
  function formatSize(n) {
    n = Number(n) || 0;
    const u = ["B", "KB", "MB", "GB"];
    let i = 0;
    while (n >= 1024 && i < u.length - 1) {
      n /= 1024;
      i++;
    }
    return `${n.toFixed(i ? 1 : 0)} ${u[i]}`;
  }
  function formatDuration(sec) {
    sec = Math.floor(Number(sec) || 0);
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }
})();
