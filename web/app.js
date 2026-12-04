/* hf-console SPA — zero-build vanilla JS. All colors come from CSS vars injected
   from theme.json; no hardcoded colors. Talks to /api/* only. */

"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const view = $("#view");

/* ---------- helpers ---------- */

function h(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

/* cache mode: OFF (default) = server-cached pages, live sections async;
   ON ("always live") = every navigation forces fresh data (previous behavior) */
let LIVE = localStorage.getItem("hfc_live") === "1";
let FORCE_ONCE = false; // set by the ↻ button: refetch everything in this tab once

function setCacheChip(state, age) {
  const chip = $("#cache-chip");
  if (!chip) return;
  if (!state) { chip.textContent = "—"; chip.className = "cache-chip"; return; }
  const label = state === "HIT" ? `cached ${age}s`
    : state === "STALE" ? `cached ${age}s ↻`
    : state === "FORCE" ? "forced refresh"
    : "live";
  chip.textContent = label;
  chip.className = `cache-chip ${state.toLowerCase()}`;
}

const CACHEABLE_RE = /^\/api\/(library|metrics)/;

function fmtBytes(n) {
  if (n == null) return "—";
  n = Number(n);
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let i = 0;
  while (Math.abs(n) >= 1000 && i < units.length - 1) { n /= 1000; i++; }
  return `${i === 0 ? n.toFixed(0) : n.toFixed(1)} ${units[i]}`;
}

function fmtNum(n) { return Number(n || 0).toLocaleString(); }

function fmtWhen(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return d.toLocaleString();
}

async function api(path, opts = {}) {
  const headers = opts.body ? { "Content-Type": "application/json" } : {};
  const key = localStorage.getItem("hfc_api_key");
  if (key) headers["Authorization"] = `Bearer ${key}`;
  let url = path;
  if (!opts.method || opts.method === "GET") {
    if (FORCE_ONCE && CACHEABLE_RE.test(path)) {
      url += (url.includes("?") ? "&" : "?") + "refresh=1";
    } else if (LIVE && CACHEABLE_RE.test(path)) {
      url += (url.includes("?") ? "&" : "?") + "refresh=1";
    }
  }
  const res = await fetch(url, {
    headers,
    method: opts.method || "GET",
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const xc = res.headers.get("x-cache");
  if (xc) setCacheChip(xc === "MISS" && FORCE_ONCE ? "FORCE" : xc, res.headers.get("x-cache-age"));
  let data = {};
  try { data = await res.json(); } catch { /* empty body */ }
  if (res.status === 401 && !opts.silent && !opts._retried) {
    await askForApiKey();
    return api(path, { ...opts, _retried: true });
  }
  if (!res.ok) {
    const detail = data.detail || res.statusText;
    const err = new Error(detail);
    err.status = res.status;
    err.data = data; // 409 preflight payloads ride along for the caller
    if (opts.silent) throw err;
    toast(`✗ ${detail}`, "error");
    throw err;
  }
  return data;
}

/* one-time API key prompt (server enforces bearer auth when configured) */
function askForApiKey() {
  return new Promise((resolve) => {
    modal(`
      <h3>API key required</h3>
      <div class="muted" style="margin-bottom:10px">
        This console requires an API key. It lives in
        <code>config.toml</code> on the server host.
      </div>
      <div class="row"><label>API key</label>
        <input id="key-input" autocomplete="off" placeholder="paste API key"></div>
      <div class="actions">
        <button class="btn primary" id="key-save">Save</button>
      </div>`);
    const input = $("#key-input");
    input.focus();
    const save = () => {
      localStorage.setItem("hfc_api_key", input.value.trim());
      closeModal();
      resolve();
    };
    $("#key-save").addEventListener("click", save);
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") save(); });
  });
}

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("#toast-stack").appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function badge(text, cls = "") {
  return `<span class="badge ${cls}">${h(text)}</span>`;
}

function bar(pct, cls = "") {
  return `<div class="bar ${cls}"><div style="width:${Math.min(pct, 100)}%"></div></div>`;
}

/* ---------- modal ---------- */

function modal(html) {
  const root = $("#modal-root");
  root.innerHTML = `<div class="modal-backdrop"><div class="modal">${html}</div></div>`;
  const backdrop = $(".modal-backdrop", root);
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) closeModal(); });
  return root;
}
function closeModal() { $("#modal-root").innerHTML = ""; }

/* ---------- router ---------- */

let refreshTimer = null;
function setRefresh(fn, ms) {
  clearInterval(refreshTimer);
  if (fn) refreshTimer = setInterval(fn, ms);
}

const routes = [
  { re: /^#?\/?$/, fn: dashboard },
  { re: /^#\/dashboard/, fn: dashboard },
  { re: /^#\/model\/([^/]+)\/([^/]+)$/, fn: (p, m) => modelPage(decodeURIComponent(p), decodeURIComponent(m)) },
  { re: /^#\/library\/([^/]+)\/([^/]+)$/, fn: (p, m) => modelPage(decodeURIComponent(p), decodeURIComponent(m)) },
  { re: /^#\/library\/([^/]+)$/, fn: (p) => libraryPage(decodeURIComponent(p)) },
  { re: /^#\/library$/, fn: () => libraryPage(null) },
  { re: /^#\/discover/, fn: discoverPage },
  { re: /^#\/jobs/, fn: jobsPage },
  { re: /^#\/system/, fn: systemPage },
];

async function route() {
  clearInterval(refreshTimer);
  const hash = location.hash || "#/dashboard";
  for (const r of routes) {
    const m = hash.match(r.re);
    if (m) {
      setActiveNav(hash);
      try { await r.fn(...m.slice(1)); } catch (e) { console.error(e); }
      FORCE_ONCE = false; // the ↻ refresh applies to the render it triggered
      return;
    }
  }
  view.innerHTML = `<div class="empty">not found: ${h(hash)}</div>`;
}

function setActiveNav(hash) {
  let key = (hash.split("/")[1] || "dashboard").split("?")[0] || "dashboard";
  if (key === "model") key = "library"; // model pages belong to the library nav
  document.querySelectorAll("#nav a").forEach((a) => {
    a.classList.toggle("active", a.dataset.view === key);
  });
}

window.addEventListener("hashchange", route);

/* ---------- topbar status ---------- */

async function initTopbar() {
  try {
    const [health, who] = await Promise.all([
      api("/api/health", { silent: true }),
      api("/api/hub/whoami", { silent: true }),
    ]);
    $("#health-dot").classList.add("ok");
    $("#health-dot").title = `v${health.version} · ${health.library_root}`;
    $("#account-chip").textContent = who.authenticated ? who.name : "anonymous";
  } catch {
    $("#health-dot").title = "server unreachable";
  }
}
/* ---------- dashboard ---------- */

async function dashboard() {
  view.innerHTML = `<div class="empty">loading…</div>`;
  const [metrics, system] = await Promise.all([
    api("/api/metrics/summary"),
    api("/api/system"),
  ]);
  const t = metrics.library.totals;
  const disk = metrics.disk;

  const gpuPanelInner = (gpus) => gpus.filter((g) => !g.error).map((g) => {
    const memPct = g.mem_total_mb ? (g.mem_used_mb / g.mem_total_mb) * 100 : 0;
    const procs = (g.procs || []).map((p) => `
      <div class="proc"><span>pid ${p.pid}</span>
      <span class="cmd" title="${h(p.cmd)}">${h(p.cmd)}</span>
      <span>${fmtBytes(p.mem_mb * 1e6)}</span></div>`).join("");
    return `
      <div class="gpu-card">
        <div class="name">GPU ${g.index} · ${h(g.name)}</div>
        <div class="stat-row"><span>memory</span><span>${fmtBytes(g.mem_used_mb * 1e6)} / ${fmtBytes(g.mem_total_mb * 1e6)}</span></div>
        ${bar(memPct)}
        <div class="stat-row" style="margin-top:8px">
          <span>util ${g.util_pct.toFixed(0)}%</span>
          <span>${g.temp_c.toFixed(0)}°C</span>
          <span>${g.power_w.toFixed(0)} W</span>
        </div>
        ${procs ? `<div class="gpu-procs">${procs}</div>` : `<div class="gpu-procs muted">no compute processes</div>`}
      </div>`;
  }).join("") || '<div class="muted">no GPUs detected</div>';

  const provRows = metrics.library.providers_top.map((p) => `
    <tr>
      <td><a href="#/library/${encodeURIComponent(p.name)}">${h(p.name)}</a></td>
      <td class="num">${p.model_count}</td>
      <td class="num">${fmtBytes(p.bytes)}</td>
      <td style="width:40%">${bar((p.bytes / (t.bytes || 1)) * 100)}</td>
    </tr>`).join("");

  const usageRows = metrics.usage.top.map((u) => `
    <tr>
      <td><a href="#/model/${encodeURIComponent(u.provider)}/${encodeURIComponent(u.model)}">${h(u.provider)}/${h(u.model)}</a></td>
      <td class="num">${u.uses}</td>
      <td class="num muted">${fmtWhen(u.last_used)}</td>
    </tr>`).join("") || `<tr><td colspan="3" class="muted">no usage recorded yet — run <code>hf-console use PROVIDER/MODEL</code></td></tr>`;

  const dlRows = metrics.downloads.series_30d.slice(-14).reverse().map((d) => `
    <tr><td>${h(d.day)}</td><td class="num">${d.count}</td><td class="num">${fmtBytes(d.bytes)}</td></tr>`).join("")
    || `<tr><td colspan="3" class="muted">no downloads yet</td></tr>`;

  view.innerHTML = `
    <div class="page-title"><h1>Dashboard</h1>
      <span class="sub">${h(metrics.library.root)}</span></div>

    <div class="grid-cards">
      <div class="card"><div class="label">Models</div><div class="value">${t.models}</div>
        <div class="hint">${t.providers} providers</div></div>
      <div class="card"><div class="label">Library size</div><div class="value">${fmtBytes(t.bytes)}</div>
        <div class="hint">${fmtNum(t.files)} files</div></div>
      <div class="card"><div class="label">Disk free</div>
        <div class="value" style="color:${disk.used_pct > 95 ? "var(--c-danger)" : disk.used_pct > 85 ? "var(--c-warning)" : "var(--c-success)"}">${fmtBytes(disk.free_bytes)}</div>
        <div class="hint">${disk.used_pct}% used of ${fmtBytes(disk.total_bytes)}</div>
        ${bar(disk.used_pct, disk.used_pct > 95 ? "red" : disk.used_pct > 85 ? "amber" : "green")}</div>
      <div class="card"><div class="label">GPUs</div><div class="value">${system.gpus.filter((g) => !g.error).length}</div>
        <div class="hint">${system.gpus.filter((g) => !g.error).map((g) => `${g.mem_used_mb / 1024 | 0}GB used`).join(" · ") || "—"}</div></div>
    </div>

    <div class="panel" id="running-panel"><h2>Running models <span class="muted" style="text-transform:none;letter-spacing:0;font-weight:400">· docker-discovered · live</span></h2>
      <div id="running-body"><span class="muted">loading…</span></div></div>

    <div class="panel" id="gpu-panel"><h2>GPUs & consumers <span class="muted" style="text-transform:none;letter-spacing:0;font-weight:400">· live, auto-refreshing</span></h2>
      <div class="gpu-grid">${gpuPanelInner(system.gpus)}</div></div>

    <div class="two-col">
      <div class="panel"><h2>Top providers by size</h2>
        <table class="tbl"><thead><tr><th>provider</th><th class="num">models</th><th class="num">size</th><th></th></tr></thead>
        <tbody>${provRows}</tbody></table></div>
      <div>
        <div class="panel"><h2>Most used models</h2>
          <table class="tbl"><thead><tr><th>model</th><th class="num">uses</th><th class="num">last used</th></tr></thead>
          <tbody>${usageRows}</tbody></table></div>
        <div class="panel"><h2>Recent downloads</h2>
          <table class="tbl"><thead><tr><th>day</th><th class="num">jobs</th><th class="num">bytes</th></tr></thead>
          <tbody>${dlRows}</tbody></table></div>
      </div>
    </div>`;

  // GPU panel + running-models panel are dynamic sections — refreshed
  // independently of the page cache (docker is the source of truth)
  const tickLive = async () => {
    try {
      const [sys, running] = await Promise.all([
        api("/api/system", { silent: true }),
        api("/api/serves/running", { silent: true }),
      ]);
      const el = $("#gpu-panel .gpu-grid");
      if (el) el.innerHTML = gpuPanelInner(sys.gpus);
      const rb = $("#running-body");
      if (rb) rb.innerHTML = runningServesHtml(running.running, false);
      wireRunningStops(tickLive);
    } catch { /* transient */ }
  };
  setRefresh(tickLive, 5000);
  tickLive();
}

/* ---------- library ---------- */

let libraryCache = null;

async function libraryPage(provider) {
  view.innerHTML = `<div class="empty">loading…</div>`;
  if (!libraryCache) libraryCache = await api("/api/library");

  const provs = libraryCache.providers;
  const sidebar = `
    <aside class="sidebar">
      <input id="prov-filter" placeholder="filter providers…" value="${h(provider || "")}">
      <div id="prov-list">
        ${provs.map((p) => `
          <div class="prov ${p.name === provider ? "active" : ""}" data-name="${h(p.name)}">
            <span>${h(p.name)}</span><span class="sz">${fmtBytes(p.bytes)}</span>
          </div>`).join("")}
      </div>
    </aside>`;

  view.innerHTML = `
    <div class="page-title"><h1>Library</h1>
      <span class="sub">${libraryCache.totals.models} models · ${fmtBytes(libraryCache.totals.bytes)}</span></div>
    <div id="library-running"></div>
    <div class="library-layout">${sidebar}
      <div>
        <input class="search-input" id="model-filter" placeholder="filter models…">
        <div class="model-grid" id="model-grid"></div>
      </div>
    </div>`;

  const grid = $("#model-grid");
  const render = () => {
    const q = ($("#model-filter").value || "").toLowerCase();
    const models = libraryCache.models.filter((m) =>
      (!provider || m.provider === provider) &&
      (!q || m.name.toLowerCase().includes(q) || m.provider.toLowerCase().includes(q)));
    grid.innerHTML = models.map((m) => `
      <div class="model-card" data-repo="${h(m.repo_id)}">
        <div class="name">${h(m.name)}</div>
        <div class="provider">${h(m.provider)} · ${fmtBytes(m.bytes)} · ${m.file_count} files</div>
        <div>${m.quants.map((q) => badge(q, "quant")).join("")}</div>
        <div class="meta-row" style="margin-top:8px">
          <span>${h(m.meta.license || "license unknown")}</span>
          <span>${h(m.meta.model_type || "")}</span>
        </div>
      </div>`).join("") || `<div class="empty">no models match</div>`;
    grid.querySelectorAll(".model-card").forEach((el) => {
      el.addEventListener("click", () => {
        location.hash = `#/model/${el.dataset.repo}`;
      });
    });
  };
  $("#model-filter").addEventListener("input", render);
  $("#prov-filter").addEventListener("input", (e) => {
    const q = e.target.value.toLowerCase();
    document.querySelectorAll("#prov-list .prov").forEach((el) => {
      el.style.display = el.dataset.name.toLowerCase().includes(q) ? "" : "none";
    });
  });
  document.querySelectorAll("#prov-list .prov").forEach((el) => {
    el.addEventListener("click", () => {
      location.hash = `#/library/${encodeURIComponent(el.dataset.name)}`;
    });
  });
  render();

  // running-models strip (docker-discovered; hidden when nothing serves)
  try {
    const running = (await api("/api/serves/running", { silent: true })).running;
    const strip = $("#library-running");
    if (strip && running?.length) {
      strip.innerHTML = `<div class="panel running-strip-panel">${runningServesHtml(running, true)}</div>`;
      wireRunningStops(async () => {
        try {
          const fresh = (await api("/api/serves/running", { silent: true })).running;
          if (strip) strip.innerHTML = fresh?.length
            ? `<div class="panel running-strip-panel">${runningServesHtml(fresh, true)}</div>` : "";
        } catch { /* transient */ }
      });
    }
  } catch { /* discovery unavailable — strip stays empty */ }
}

/* ---------- model page ---------- */

async function modelPage(provider, name) {
  view.innerHTML = `<div class="empty">loading…</div>`;
  let m;
  try {
    m = await api(`/api/library/models/${encodeURIComponent(provider)}/${encodeURIComponent(name)}`);
  } catch {
    view.innerHTML = `<div class="empty">model not found</div>`;
    return;
  }
  const meta = m.meta || {};

  const quantRows = Object.entries(m.quant_details).map(([qname, q]) => `
    <tr>
      <td>${badge(qname, "quant")}${q.launcher?.launcher ? " " + badge("▶ runnable", "ok") : ""}</td>
      <td class="num">${fmtBytes(q.bytes)}</td>
      <td class="num">${q.file_count}</td>
      <td class="mono-cell">${q.weight_files.slice(0, 2).map(h).join(", ")}${q.weight_files.length > 2 ? " …" : ""}</td>
      <td class="mono-cell muted">${h(q.path)}</td>
      <td class="num"><button class="btn danger small" data-del-quant="${h(qname)}">delete</button></td>
    </tr>`).join("");

  view.innerHTML = `
    <div class="page-title">
      <h1>${h(m.name)}</h1>
      <span class="sub">${h(m.provider)} · <a href="https://huggingface.co/${h(m.repo_id)}" target="_blank" rel="noopener">hub ↗</a></span>
    </div>
    <div style="margin-bottom:12px">
      ${badge(meta.architectures?.[0] || "unknown arch")}
      ${meta.license ? badge(meta.license, "license") : ""}
      ${meta.pipeline_tag ? badge(meta.pipeline_tag) : ""}
      ${meta.model_type ? badge(meta.model_type) : ""}
      <span class="muted" style="font-size:12px;margin-left:6px">
        ${fmtBytes(m.bytes)} · ${m.file_count} files · used ${m.usage.uses}×
      </span>
    </div>
    <div style="margin-bottom:16px">
      <button class="btn primary" id="btn-run" disabled title="checking launcher…">▶ Run…</button>
      <span id="run-badge-slot"></span>
      <button class="btn primary" id="btn-use">Record use</button>
      <button class="btn" id="btn-download">Download variant…</button>
      <button class="btn danger" id="btn-delete">Delete model…</button>
      <span class="muted mono-cell" style="margin-left:10px">${h(m.path)}</span>
    </div>
    <div id="serve-panel"></div>
    <div class="tabs">
      <button data-tab="overview" class="active">Overview</button>
      <button data-tab="readme">README</button>
    </div>
    <div id="tab-overview">
      <div class="panel"><h2>Quantization variants</h2>
        <table class="tbl">
          <thead><tr><th>quant</th><th class="num">size</th><th class="num">files</th><th>weights</th><th>path</th><th></th></tr></thead>
          <tbody>${quantRows}</tbody>
        </table>
      </div>
    </div>
    <div id="tab-readme" style="display:none">
      <div class="panel"><div class="md-body" id="md-body"><span class="muted">loading…</span></div></div>
    </div>`;

  // tabs
  view.querySelectorAll(".tabs button").forEach((b) => {
    b.addEventListener("click", () => {
      view.querySelectorAll(".tabs button").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      $("#tab-overview").style.display = b.dataset.tab === "overview" ? "" : "none";
      $("#tab-readme").style.display = b.dataset.tab === "readme" ? "" : "none";
      if (b.dataset.tab === "readme" && !$("#md-body").dataset.loaded) loadReadme(m.repo_id);
    });
  });

  // actions
  $("#btn-use").addEventListener("click", () => useModal(m));
  $("#btn-download").addEventListener("click", () => downloadModal(m.repo_id, m.quants.filter((q) => q !== "root")));
  $("#btn-delete").addEventListener("click", () => deleteModal(m.provider, m.name, null));
  view.querySelectorAll("[data-del-quant]").forEach((b) => {
    b.addEventListener("click", () => deleteModal(m.provider, m.name, b.dataset.delQuant));
  });

  // ---- serve launcher (run.sh + pensive.metadata) ----
  let serveInfo = null;
  const runBtn = $("#btn-run");
  try {
    serveInfo = await api(`/api/library/models/${encodeURIComponent(provider)}/${encodeURIComponent(name)}/serve`, { silent: true });
  } catch { /* no launcher published for this model */ }
  updateRunControls();
  renderServePanel();

  function updateRunControls() {
    const slot = $("#run-badge-slot");
    if (!serveInfo || !serveInfo.available) {
      runBtn.disabled = true;
      runBtn.title = "no run.sh + pensive.metadata in this model dir — only models published via pensive-ai-research have a launcher";
      if (slot) slot.innerHTML = "";
      return;
    }
    const pf = serveInfo.preflight;
    const tier = pf.plan.tier;
    const tierCls = { proven: "ok", offload: "warn", blocked: "danger" }[tier] || "";
    runBtn.disabled = false;
    runBtn.title = `run.sh launcher (${pf.plan.runtime}) · tier ${tier}`;
    if (slot) slot.innerHTML =
      `${badge(`run: ${tier}`, tierCls)} ` +
      `<span class="muted" style="font-size:12px">${h(pf.plan.runtime || "")} · :${pf.plan.port}</span>`;
  }

  function renderServePanel() {
    const el = $("#serve-panel");
    if (!el) return;
    if (!serveInfo || !serveInfo.available) { el.innerHTML = ""; return; }
    el.innerHTML = `<div class="panel"><h2>Serve <span class="muted" style="text-transform:none;letter-spacing:0;font-weight:400">· run.sh launcher · live</span></h2>
      ${serveRowsTable(serveInfo.serves, provider, name)}</div>`;
    wireServeActions(() => refreshServeInfo());
  }

  async function refreshServeInfo() {
    try {
      serveInfo = await api(`/api/library/models/${encodeURIComponent(provider)}/${encodeURIComponent(name)}/serve`, { silent: true });
      updateRunControls();
      renderServePanel();
    } catch { /* launcher vanished */ }
  }

  runBtn.addEventListener("click", () => runModal(provider, name, serveInfo));
  // serve rows poll while this page is open (docker is the source of truth)
  setRefresh(refreshServeInfo, 5000);
}

async function loadReadme(repoId) {
  const el = $("#md-body");
  try {
    const d = await api(`/api/library/models/${encodeURIComponent(repoId)}/readme`);
    el.dataset.loaded = "1";
    el.innerHTML = d.html || "<span class='muted'>empty README</span>";
  } catch (e) {
    el.innerHTML = `<span class="muted">README unavailable: ${h(e.message)}</span>`;
  }
}

function useModal(m) {
  modal(`
    <h3>Record usage — ${h(m.repo_id)}</h3>
    <div class="row"><label>kind</label>
      <select id="u-kind">
        <option value="load">load (inference run)</option>
        <option value="reference">reference</option>
        <option value="benchmark">benchmark</option>
        <option value="export">export</option>
      </select></div>
    <div class="row"><label>quant (optional)</label>
      <select id="u-quant"><option value="">—</option>
        ${m.quants.map((q) => `<option>${h(q)}</option>`).join("")}</select></div>
    <div class="row"><label>engine (optional)</label>
      <input id="u-engine" placeholder="vllm, llama.cpp, …"></div>
    <div class="row"><label>note (optional)</label>
      <input id="u-note" placeholder="what was it used for?"></div>
    <div class="actions">
      <button class="btn" onclick="closeModal()">Cancel</button>
      <button class="btn primary" id="u-save">Record</button>
    </div>`);
  $("#u-save").addEventListener("click", async () => {
    await api(`/api/library/models/${encodeURIComponent(m.provider)}/${encodeURIComponent(m.name)}/usage`, {
      method: "POST",
      body: {
        kind: $("#u-kind").value,
        quant: $("#u-quant").value || null,
        engine: $("#u-engine").value || null,
        note: $("#u-note").value || null,
      },
    });
    closeModal();
    toast("✓ usage recorded", "success");
    modelPage(m.provider, m.name);
  });
}

async function downloadModal(repoId, knownQuants) {
  modal(`<h3>Download ${h(repoId)}</h3><div class="muted">loading hub info…</div>`);
  let info;
  try {
    info = await api(`/api/hub/models/${encodeURIComponent(repoId)}`);
  } catch (e) {
    modal(`<h3>Download ${h(repoId)}</h3><div class="warn-line">${h(e.message)}</div>
      <div class="actions"><button class="btn" onclick="closeModal()">Close</button></div>`);
    return;
  }
  // surface an already-running download for this repo (any quant)
  let activeNote = "";
  try {
    const jobs = (await api("/api/jobs", { silent: true })).jobs || [];
    const active = jobs.filter((j) =>
      j.repo_id === repoId && (j.status === "queued" || j.status === "downloading"));
    if (active.length) {
      activeNote = `<div class="row" style="font-size:12.5px;color:var(--c-warning)">
        ⏳ already downloading: ${active.map((j) => `${h(j.id)}${j.quant ? " (" + h(j.quant) + ")" : ""}`).join(", ")}
        — <a href="#/jobs">view jobs</a></div>`;
    }
  } catch { /* jobs list unavailable — proceed */ }
  const quants = [...new Set(info.files.map((f) => f.quant).filter(Boolean))].sort();
  const filesByQuant = (q) => info.files.filter((f) => !q || (f.quant === q) || f.name.toLowerCase().includes(q.toLowerCase()));
  let current = null;

  const render = () => {
    const files = filesByQuant(current);
    const total = files.reduce((s, f) => s + (f.size || 0), 0);
    modal(`
      <h3>Download ${h(repoId)}</h3>
      <div class="row"><label>quantization variant</label>
        <select id="d-quant">
          <option value="">full repository (${fmtBytes(info.total_size)})</option>
          ${quants.map((q) => `<option value="${h(q)}" ${q === current ? "selected" : ""}>${h(q)}</option>`).join("")}
        </select></div>
      <div class="row muted" style="font-size:12.5px">
        ${files.length} files · ${fmtBytes(total)} · target <code>/trunk/ai/huggingface/models/${h(repoId)}${current ? "/" + h(current) : ""}</code>
      </div>
      ${activeNote}
      <div class="warn-line">Disk is pre-checked server-side. Free space is limited — pick a quant when possible.</div>
      <div class="actions">
        <button class="btn" onclick="closeModal()">Cancel</button>
        <button class="btn primary" id="d-go">Download</button>
      </div>`);
    $("#d-quant").addEventListener("change", (e) => { current = e.target.value || null; render(); });
    $("#d-go").addEventListener("click", async (e) => {
      const go = e.target;
      go.disabled = true;
      go.textContent = "queueing…";
      try {
        const job = await api("/api/hub/download", { method: "POST", body: { repo_id: repoId, quant: current } });
        closeModal();
        toast(
          job.deduplicated
            ? `already in progress: job ${job.id} (${job.status})`
            : `✓ download queued: ${repoId}${current ? " (" + current + ")" : ""}`,
          job.deduplicated ? "" : "success",
        );
        location.hash = "#/jobs";
      } catch {
        go.disabled = false;
        go.textContent = "Download";
      }
    });
  };
  render();
}

function deleteModal(provider, name, quant) {
  const leaf = quant || name;
  const what = quant ? `${provider}/${name}/${quant}` : `${provider}/${name}`;
  modal(`
    <h3>Delete ${h(what)}</h3>
    <div class="warn-line">This permanently removes the files from the library and frees disk. This cannot be undone.</div>
    <div class="row"><label>Type <strong>${h(leaf)}</strong> to confirm</label>
      <input id="del-confirm" autocomplete="off" placeholder="${h(leaf)}"></div>
    <div class="actions">
      <button class="btn" onclick="closeModal()">Cancel</button>
      <button class="btn danger" id="del-go" disabled>Delete</button>
    </div>`);
  const input = $("#del-confirm");
  const go = $("#del-go");
  input.addEventListener("input", () => { go.disabled = input.value.trim() !== leaf; });
  go.addEventListener("click", async () => {
    const path = quant
      ? `/api/library/models/${encodeURIComponent(provider)}/${encodeURIComponent(name)}/quants/${encodeURIComponent(quant)}?confirm=${encodeURIComponent(leaf)}`
      : `/api/library/models/${encodeURIComponent(provider)}/${encodeURIComponent(name)}?confirm=${encodeURIComponent(leaf)}`;
    const d = await api(path, { method: "DELETE" });
    closeModal();
    toast(`✓ deleted — freed ${d.freed_gb} GB`, "success");
    if (quant) modelPage(provider, name);
    else { libraryCache = null; location.hash = "#/library"; }
  });
}

/* ---------- serve launcher (run.sh + pensive.metadata) ---------- */

function serveStateBadge(state) {
  const cls = { up: "ok", launching: "", failed: "danger", stopped: "" }[state] || "";
  return badge(state, cls);
}

function serveRowsTable(serves, showModel) {
  if (!serves || !serves.length)
    return `<div class="muted">no serves — ▶ Run is available on models with a run.sh + pensive.metadata launcher</div>`;
  return `<table class="tbl">
    <thead><tr><th>state</th>${showModel ? "<th>model</th>" : ""}<th>where</th><th>endpoint</th><th>started</th><th></th></tr></thead>
    <tbody>
      ${serves.map((s) => `
        <tr>
          <td>${serveStateBadge(s.state)}</td>
          ${showModel ? `<td><a href="#/model/${h(s.repo_id)}">${h(s.repo_id)}</a>${s.quant ? " " + badge(s.quant, "quant") : ""}</td>` : ""}
          <td class="mono-cell">GPU ${h(s.gpu_ids || "—")} · :${h(s.port || "—")} · ${h(s.container || "—")}</td>
          <td class="mono-cell">${s.state === "up" && s.port
            ? `<a href="http://${location.hostname}:${s.port}/v1" target="_blank" rel="noopener">:${s.port}/v1 ↗</a>`
            : `<span class="muted">:${s.port || "—"}/v1</span>`}</td>
          <td class="muted">${fmtWhen(s.created_at)}</td>
          <td class="num">
            <button class="btn small" data-serve-logs="${h(s.id)}">logs</button>
            ${(s.state === "launching" || s.state === "up")
              ? `<button class="btn small danger" data-serve-stop="${h(s.id)}">stop</button>` : ""}
          </td>
        </tr>`).join("")}
    </tbody></table>`;
}

function wireServeActions(refresh) {
  document.querySelectorAll("[data-serve-stop]").forEach((b) =>
    b.addEventListener("click", async () => {
      b.disabled = true; b.textContent = "stopping…";
      try {
        const r = await api(`/api/serves/${b.dataset.serveStop}/stop`, { method: "POST" });
        toast(r.ok ? "✓ serve stopped (container removed)" : "✗ stop failed — check logs", r.ok ? "success" : "error");
      } catch { /* toast shown */ }
      refresh && refresh();
    }));
  document.querySelectorAll("[data-serve-logs]").forEach((b) =>
    b.addEventListener("click", () => serveLogsModal(b.dataset.serveLogs)));
}

async function serveLogsModal(serveId) {
  modal(`<h3>Serve logs <span class="muted mono-cell">${h(serveId)}</span></h3>
    <pre class="logs-pre" id="serve-logs">loading…</pre>
    <div class="actions">
      <button class="btn" onclick="closeModal()">Close</button>
      <button class="btn" id="logs-refresh">↻ refresh</button>
    </div>`);
  const load = async () => {
    try {
      const d = await api(`/api/serves/${serveId}/logs?tail=200`, { silent: true });
      $("#serve-logs").textContent = d.logs || "(empty)";
    } catch (e) { $("#serve-logs").textContent = `unavailable: ${e.message}`; }
  };
  $("#logs-refresh").addEventListener("click", load);
  await load();
}

function runModal(provider, name, info) {
  const pf = info.preflight, plan = pf.plan, meta = info.metadata || {};
  const endpoint = plan.port ? `http://${location.hostname}:${plan.port}/v1` : null;
  const gpuRows = (plan.gpus_detail || []).map((g) => `
    <tr>
      <td class="num">${g.index}</td>
      <td class="num">${g.used_gb} / ${g.total_gb} GB</td>
      <td class="num">${g.free_gb} GB</td>
      <td>${plan.gpus.includes(g.index) ? badge("▶ chosen", "ok")
        : g.idle ? badge("idle", "ok")
        : g.fits ? badge("partial", "warn") : badge("insufficient", "danger")}</td>
      <td class="muted" style="font-size:11.5px">${h(g.held_by || "—")}</td>
    </tr>`).join("");
  const decisionLine = pf.decision === "ready"
    ? `<div class="kv-row"><span class="k">decision</span><span>${badge("ready", "ok")}</span></div>`
    : `<div class="warn-line" ${pf.decision === "deny" ? 'style="color:var(--c-danger)"' : ""}>${pf.reasons.map(h).join("<br>")}</div>`;
  const where = `GPU ${plan.gpus.join(", ") || "—"} · port ${plan.port || "—"} · container ${h(plan.container || "—")} · ${h(plan.runtime || "?")}`
    + (endpoint ? `<br>endpoint: <a href="${endpoint}" target="_blank" rel="noopener">${h(endpoint)}</a> · image ${h(plan.image || "?")}` : "");
  modal(`
    <h3>Run ${h(info.repo_id)}${info.quant && info.quant !== "root" ? " · " + h(info.quant) : ""}</h3>
    <div class="serve-where">${where}</div>
    ${decisionLine}
    ${pf.warnings.length ? `<div class="muted" style="font-size:12.5px;margin:6px 0">⚠ ${pf.warnings.map(h).join("<br>⚠ ")}</div>` : ""}
    <table class="tbl">
      <thead><tr><th class="num">gpu</th><th class="num">used / total</th><th class="num">free</th><th>status</th><th>held by</th></tr></thead>
      <tbody>${gpuRows}</tbody>
    </table>
    <div class="kv-row"><span class="k">host RAM</span><span>${plan.ram_required_gb ? `needs ≥ ${plan.ram_required_gb} GB · ` : ""}${plan.ram_available_gb} GB available</span></div>
    <div class="kv-row"><span class="k">port</span><span>${plan.port || "—"} ${plan.port_free ? "free" : "IN USE"}</span></div>
    <div class="kv-row"><span class="k">container</span><span>${h(plan.container || "—")}${plan.container_state ? ` (${h(plan.container_state)})` : " (not present)"}</span></div>
    ${meta.notes ? `<div class="muted" style="font-size:12px;margin-top:8px">notes: ${h(meta.notes)}</div>` : ""}
    ${plan.container_state === "running" ? `
      <div class="actions" style="margin-top:8px">
        <button class="btn danger" id="run-stop-running">■ Stop the running serve (${h(plan.container)})</button>
      </div>` : ""}
    <div class="actions">
      <button class="btn" onclick="closeModal()">Cancel</button>
      <button class="btn primary" id="run-go" ${pf.decision === "deny" ? "disabled" : ""}>
        ${pf.decision === "confirm" ? "Launch anyway" : `Launch on GPU ${plan.gpus.join(", ") || "—"}`}
      </button>
    </div>`);
  const stopRunning = $("#run-stop-running");
  if (stopRunning) {
    stopRunning.addEventListener("click", async () => {
      stopRunning.disabled = true;
      stopRunning.textContent = "stopping…";
      try {
        const r = await api(`/api/library/models/${encodeURIComponent(provider)}/${encodeURIComponent(name)}/serve/stop`, {
          method: "POST",
          body: { quant: info.quant === "root" ? null : info.quant },
        });
        toast(r.ok ? `✓ stopped ${r.container}` : `✗ stop failed: ${r.output || ""}`, r.ok ? "success" : "error");
        const fresh = await api(`/api/library/models/${encodeURIComponent(provider)}/${encodeURIComponent(name)}/serve`);
        runModal(provider, name, fresh); // re-decide with the GPU/port freed
      } catch { /* toast shown */ }
    });
  }
  const go = $("#run-go");
  go.addEventListener("click", async () => {
    go.disabled = true;
    go.textContent = "launching…";
    const force = pf.decision === "confirm";
    try {
      const r = await api(`/api/library/models/${encodeURIComponent(provider)}/${encodeURIComponent(name)}/serve`, {
        method: "POST",
        body: { quant: info.quant === "root" ? null : info.quant, force },
      });
      closeModal();
      const s = r.submitted_to || {};
      if (r.ok) {
        toast(`✓ submitted to GPU ${s.gpus?.join(", ")} · port ${s.port} · ${s.container}`, "success");
      } else {
        toast(`✗ launcher failed — check serve logs`, "error");
      }
      route();
    } catch (e) {
      // 409: state changed since the modal opened — re-decide with fresh data
      if (e.status === 409 && e.data && e.data.preflight) {
        runModal(provider, name, { ...info, preflight: e.data.preflight });
      } else {
        go.disabled = pf.decision === "deny";
        go.textContent = pf.decision === "confirm" ? "Launch anyway" : `Launch on GPU ${plan.gpus.join(", ") || "—"}`;
      }
    }
  });
}

/* ---------- running serves (docker-discovered across the library) ---------- */

function runningServesHtml(list, compact) {
  if (!list || !list.length) {
    return compact ? "" :
      `<div class="muted">nothing serving right now — ▶ Run a model with a launcher</div>`;
  }
  const stopBtn = (s) => `<button class="btn small danger" data-run-provider="${h(s.repo_id.split("/")[0])}" data-run-model="${h(s.repo_id.split("/").slice(1).join("/"))}" data-run-quant="${h(s.quant || "")}">stop</button>`;
  if (compact) {
    return `<div class="running-strip">${list.map((s) => `
      <span class="running-chip">
        ${s.state === "running" ? '<span class="dot-up"></span>' : ""}
        <a href="#/model/${encodeURIComponent(s.repo_id.split("/")[0])}/${encodeURIComponent(s.repo_id.split("/").slice(1).join("/"))}">${h(s.repo_id)}${s.quant ? " · " + h(s.quant) : ""}</a>
        <span class="muted">${s.runtime || "?"}</span>
        ${s.gpu_ids?.length ? `<span class="muted">GPU ${s.gpu_ids.join(",")}</span>` : ""}
        ${s.port ? `<span class="muted">:${s.port}${s.http_up ? " up" : ""}</span>` : ""}
        ${s.managed ? "" : badge("external", "")}
        ${stopBtn(s)}
      </span>`).join("")}</div>`;
  }
  return `<table class="tbl">
    <thead><tr><th>model</th><th>where</th><th>endpoint</th><th>state</th><th></th></tr></thead>
    <tbody>
      ${list.map((s) => `
        <tr>
          <td><a href="#/model/${encodeURIComponent(s.repo_id.split("/")[0])}/${encodeURIComponent(s.repo_id.split("/").slice(1).join("/"))}">${h(s.repo_id)}</a>
            ${s.quant ? " " + badge(s.quant, "quant") : ""} ${s.tier ? badge(s.tier, { proven: "ok", offload: "warn", blocked: "danger" }[s.tier] || "") : ""}</td>
          <td class="mono-cell">${s.gpu_ids?.length ? `GPU ${s.gpu_ids.join(",")} · ` : ""}:${s.port || "—"} · ${h(s.container || "—")}</td>
          <td class="mono-cell">${s.http_up && s.port
            ? `<a href="http://${location.hostname}:${s.port}/v1" target="_blank" rel="noopener">:${s.port}/v1 ↗</a>`
            : `<span class="muted">:${s.port || "—"}/v1</span>`}</td>
          <td>${s.http_up ? badge("up", "ok") : badge("loading", "")}${s.managed ? "" : " " + badge("external", "")}</td>
          <td class="num">${stopBtn(s)}</td>
        </tr>`).join("")}
    </tbody></table>`;
}

function wireRunningStops(refresh) {
  document.querySelectorAll("[data-run-provider]").forEach((b) =>
    b.addEventListener("click", async () => {
      b.disabled = true;
      b.textContent = "stopping…";
      try {
        const r = await api(
          `/api/library/models/${encodeURIComponent(b.dataset.runProvider)}/${encodeURIComponent(b.dataset.runModel)}/serve/stop`,
          { method: "POST", body: { quant: b.dataset.runQuant || null } },
        );
        toast(r.ok ? `✓ stopped ${r.container}` : `✗ stop failed: ${r.output || "see logs"}`, r.ok ? "success" : "error");
      } catch { /* toast shown */ }
      refresh && refresh();
    }));
}

/* ---------- discover ---------- */

async function discoverPage() {
  view.innerHTML = `
    <div class="page-title"><h1>Discover</h1>
      <span class="sub">search the Hub, pull into the local library</span></div>
    <input class="search-input" id="hub-q" placeholder="search huggingface models…">
    <div id="hub-results"><div class="panel"><h2>Trending</h2><div id="trending-body"><span class="muted">loading…</span></div></div></div>`;

  const renderResults = (results, title) => `
    <div class="panel"><h2>${title}</h2>
      <table class="tbl">
        <thead><tr><th>model</th><th class="num">downloads</th><th class="num">likes</th><th>pipeline</th><th>tags</th><th></th></tr></thead>
        <tbody>
          ${results.map((r) => `
            <tr>
              <td><a href="https://huggingface.co/${h(r.id)}" target="_blank" rel="noopener">${h(r.id)}</a></td>
              <td class="num">${fmtNum(r.downloads)}</td>
              <td class="num">${fmtNum(r.likes)}</td>
              <td>${h(r.pipeline_tag || "—")}</td>
              <td class="muted" style="font-size:11.5px">${(r.tags || []).slice(0, 3).map((t) => h(t)).join(", ")}</td>
              <td class="num"><button class="btn small primary" data-dl="${h(r.id)}">download</button></td>
            </tr>`).join("")}
        </tbody>
      </table>
    </div>`;

  const wire = () => {
    document.querySelectorAll("[data-dl]").forEach((b) => {
      b.addEventListener("click", () => downloadModal(b.dataset.dl, []));
    });
  };

  try {
    const trending = await api("/api/hub/trending?limit=12");
    $("#trending-body").outerHTML = renderResults(trending.results, "Trending");
    wire();
  } catch { $("#trending-body").textContent = "unavailable"; }

  let debounce = null;
  $("#hub-q").addEventListener("input", (e) => {
    clearTimeout(debounce);
    debounce = setTimeout(async () => {
      const q = e.target.value.trim();
      if (!q) return;
      try {
        const d = await api(`/api/hub/search?q=${encodeURIComponent(q)}&limit=20`);
        const old = $("#hub-results");
        old.innerHTML = renderResults(d.results, `Results for “${h(q)}”`);
        wire();
      } catch { /* toast shown */ }
    }, 350);
  });
}

/* ---------- jobs ---------- */

async function jobsPage() {
  view.innerHTML = `<div class="page-title"><h1>Jobs</h1><span class="sub">serves + downloads</span></div>
    <div id="serves-body"><div class="empty">loading…</div></div>
    <div id="jobs-body"><div class="empty">loading…</div></div>`;
  const tick = async () => {
    let jobs = [], serves = [];
    try { jobs = (await api("/api/jobs", { silent: true })).jobs; } catch { /* keep prior */ }
    try { serves = (await api("/api/serves", { silent: true })).serves; } catch { /* keep prior */ }
    $("#serves-body").innerHTML =
      `<div class="panel"><h2>Serves <span class="muted" style="text-transform:none;letter-spacing:0;font-weight:400">· run.sh launchers · live</span></h2>
       ${serveRowsTable(serves, true)}</div>`;
    wireServeActions(tick);
    const active = jobs.some((j) => j.status === "queued" || j.status === "downloading");
    $("#jobs-body").innerHTML = jobs.length === 0
      ? `<div class="empty">no jobs yet — download something from Discover</div>`
      : `<table class="tbl">
          <thead><tr><th>id</th><th>repo</th><th>quant</th><th>status</th><th style="width:24%">progress</th><th class="num">speed</th><th>started</th><th></th></tr></thead>
          <tbody>
            ${jobs.map((j) => {
              const cls = { done: "green", failed: "red", cancelled: "amber" }[j.status] || "";
              const st = { done: "ok", failed: "danger", cancelled: "warn" }[j.status] || "";
              return `
              <tr>
                <td class="mono-cell">${h(j.id)}</td>
                <td><a href="https://huggingface.co/${h(j.repo_id)}" target="_blank" rel="noopener">${h(j.repo_id)}</a></td>
                <td>${j.quant ? badge(j.quant, "quant") : '<span class="muted">full</span>'}</td>
                <td>${badge(j.status, st)}${j.error ? `<div class="muted" style="font-size:11.5px;max-width:260px">${h(j.error)}</div>` : ""}</td>
                <td>${bar(j.pct, cls)}<div class="muted" style="font-size:11.5px;margin-top:2px">${j.pct.toFixed(1)}% · ${fmtBytes(j.done_bytes)} / ${fmtBytes(j.total_bytes)} · files ${j.files_done}/${j.files_total}</div></td>
                <td class="num">${j.speed_bps ? fmtBytes(j.speed_bps) + "/s" : "—"}</td>
                <td class="muted">${fmtWhen(j.started_at)}</td>
                <td class="num">
                  ${j.status === "queued" || j.status === "downloading"
                    ? `<button class="btn small danger" data-cancel="${h(j.id)}">cancel</button>`
                    : `<button class="btn small" data-retry="${h(j.id)}">retry</button>`}
                </td>
              </tr>`;
            }).join("")}
          </tbody>
        </table>`;
    document.querySelectorAll("[data-cancel]").forEach((b) =>
      b.addEventListener("click", async () => {
        await api(`/api/jobs/${b.dataset.cancel}/cancel`, { method: "POST" });
        toast("cancel requested", "success");
        tick();
      }));
    document.querySelectorAll("[data-retry]").forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          await api(`/api/jobs/${b.dataset.retry}/retry`, { method: "POST" });
          toast("requeued", "success");
          tick();
        } catch { /* shown */ }
      }));
    setRefresh(tick, active ? 2000 : 15000);
  };
  await tick();
}

/* ---------- system ---------- */

async function systemPage() {
  view.innerHTML = `<div class="page-title"><h1>System</h1><span class="sub">host snapshot</span></div><div id="sys-body"><div class="empty">loading…</div></div>`;
  const tick = async () => {
    let d;
    try { d = await api("/api/system", { silent: true }); } catch { return; }
    const gpuCards = d.gpus.filter((g) => !g.error).map((g) => {
      const memPct = g.mem_total_mb ? (g.mem_used_mb / g.mem_total_mb) * 100 : 0;
      const procs = (g.procs || []).map((p) => `
        <div class="proc"><span>pid ${p.pid}</span>
        <span class="cmd" title="${h(p.cmd)}">${h(p.cmd)}</span>
        <span>${fmtBytes(p.mem_mb * 1e6)}</span></div>`).join("");
      return `
        <div class="gpu-card">
          <div class="name">GPU ${g.index} · ${h(g.name)}</div>
          ${bar(memPct)}
          <div class="stat-row" style="margin-top:6px"><span>mem ${fmtBytes(g.mem_used_mb * 1e6)} / ${fmtBytes(g.mem_total_mb * 1e6)}</span>
            <span>util ${g.util_pct.toFixed(0)}%</span><span>${g.temp_c.toFixed(0)}°C</span><span>${g.power_w.toFixed(0)}W</span></div>
          ${procs ? `<div class="gpu-procs">${procs}</div>` : `<div class="gpu-procs muted">no compute processes</div>`}
        </div>`;
    }).join("") || '<div class="muted">nvidia-smi unavailable</div>';

    const mounts = d.disks.mounts.filter((m) => m.interesting).map((m) => `
      <tr>
        <td class="mono-cell">${h(m.mount)}</td>
        <td class="mono-cell muted">${h(m.filesystem)}</td>
        <td class="num">${fmtBytes(m.size_bytes)}</td>
        <td class="num">${fmtBytes(m.used_bytes)}</td>
        <td class="num">${fmtBytes(m.avail_bytes)}</td>
        <td style="width:30%">${bar(m.use_pct, m.use_pct > 95 ? "red" : m.use_pct > 85 ? "amber" : "green")}
          <div class="muted" style="font-size:11.5px;margin-top:2px">${m.use_pct}%</div></td>
      </tr>`).join("");

    const lib = d.library_disk;
    const cr = d.cpu_ram;

    $("#sys-body").innerHTML = `
      <div class="grid-cards">
        <div class="card"><div class="label">CPU</div><div class="value" style="font-size:15px">${h(cr.model || "unknown")}</div>
          <div class="hint">${cr.cores} cores · load ${(cr.load || []).map((x) => x.toFixed(2)).join(" / ") || "—"}</div></div>
        <div class="card"><div class="label">RAM</div><div class="value">${fmtBytes(cr.mem_total_bytes)}</div>
          <div class="hint">${cr.mem_used_pct ?? "?"}% used</div>
          ${bar(cr.mem_used_pct || 0)}</div>
        <div class="card"><div class="label">Library disk</div><div class="value">${fmtBytes(lib.free_bytes)} free</div>
          <div class="hint">models occupy ${fmtBytes(lib.used_by_models_bytes)} (logical)</div></div>
      </div>
      <div class="panel"><h2>GPUs & consumers</h2><div class="gpu-grid">${gpuCards}</div></div>
      <div class="panel"><h2>Disks</h2>
        <table class="tbl">
          <thead><tr><th>mount</th><th>fs</th><th class="num">size</th><th class="num">used</th><th class="num">avail</th><th>use</th></tr></thead>
          <tbody>${mounts}</tbody>
        </table>
      </div>`;
    setRefresh(tick, 5000);
  };
  await tick();
}

/* ---------- boot ---------- */

function initControls() {
  const toggle = $("#live-toggle");
  toggle.checked = LIVE;
  toggle.addEventListener("change", () => {
    LIVE = toggle.checked;
    localStorage.setItem("hfc_live", LIVE ? "1" : "0");
    toast(LIVE ? "always live: every navigation refetches" : "cached mode: live sections only", "");
    route();
  });
  $("#btn-refresh").addEventListener("click", () => {
    FORCE_ONCE = true;
    route();
  });
}

initTopbar();
initControls();
route();
