/* vllm-ui frontend — vanilla JS, no build step.
 * Polls /api/state (2s while launching, 10s idle) and /api/metrics + /api/gpu
 * (5s when a model is healthy). Tokens/s are client-side deltas of vLLM's
 * cumulative counters between polls. */

"use strict";

const $ = (id) => document.getElementById(id);

let stateTimer = null;
let metricsTimer = null;
let lastMetrics = null;      // previous counter sample for tokens/s deltas
let modelsCache = [];
let runningKey = null;
let launching = false;
let logSource = null;        // EventSource when following logs
let apiBase = location.origin + "/v1";   // overridden by UI_DOMAIN via /api/state
let browsingAvailable = false;           // obscura image present (from /api/state)
let pythonAvailable = false;             // vllm-pysandbox image present
let ctxWindow = null;                    // effective --max-model-len of the chat model's node
let nodes = [];                          // /api/nodes; [] = local only (old backend)
const NODE_KEY = "vllm-ui.node";
let selNode = localStorage.getItem(NODE_KEY) || "local";
let chatPick = localStorage.getItem("vllm-ui.chatmodel") || "";   // "node/key"
const modelInfo = {};                    // key -> model entry, merged across nodes (vision lookup)

// Append ?node= for workers only, so local requests stay identical to the old backend's.
function withNode(path, node = selNode) {
  if (!node || node === "local") return path;
  return path + (path.includes("?") ? "&" : "?") + "node=" + encodeURIComponent(node);
}

// ─── tiny fetch helpers ────────────────────────────────────────────────────

async function api(path, opts = {}) {
  const r = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (r.status === 401) { showLogin(); throw new Error("unauthorized"); }
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
}

function fmt(n, digits = 1) {
  if (n === null || n === undefined) return "—";
  if (typeof n !== "number") return String(n);
  if (Number.isInteger(n)) return n.toLocaleString();
  return n.toFixed(digits);
}

function fmtCtx(n) {
  if (!n) return "—";
  return n >= 1024 ? `${Math.round(n / 1024)}K` : String(n);
}

// ─── auth ──────────────────────────────────────────────────────────────────

function showLogin() {
  stopTimers();
  $("main").hidden = true;
  $("login").hidden = false;
}

async function showMain() {
  $("login").hidden = true;
  $("main").hidden = false;
  $("api-url").textContent = apiBase;
  loadChats(); renderConvList(); renderMessages(); bindSettings();
  renderCurl();
  await Promise.all([loadModels(), loadBind(), loadConnect()]);
  pollState();
}

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("login-error").hidden = true;
  try {
    await api("/auth/login", {
      method: "POST",
      body: JSON.stringify({ password: $("password").value }),
    });
    $("password").value = "";
    showMain();
  } catch {
    $("login-error").hidden = false;
  }
});

$("logout-btn").addEventListener("click", async () => {
  await fetch("/auth/logout", { method: "POST" });
  showLogin();
});

// ─── nodes ─────────────────────────────────────────────────────────────────

async function loadNodes() {
  try { nodes = await api("/api/nodes"); }
  catch (e) { if (e.message === "unauthorized") throw e; nodes = []; }   // 404 = old backend
  if (!Array.isArray(nodes)) nodes = [];
  if (nodes.length < 2 || !nodes.some((n) => n.name === selNode)) selNode = "local";
  renderNodes();
  renderChatPicker();
}

const gib = (v) => (v === null || v === undefined ? "?" : `${Math.round(v)} GB`);

function renderNodes() {
  const multi = nodes.length > 1;
  document.querySelectorAll(".node-bar").forEach((bar) => {
    bar.hidden = !multi;
    bar.textContent = "";
    for (const n of multi ? nodes : []) {
      const hw = n.hw || {};
      const b = document.createElement("button");
      b.className = "node-pill" + (n.name === selNode ? " selected" : "");
      b.setAttribute("aria-pressed", String(n.name === selNode));
      const head = document.createElement("span");
      head.className = "pill " + (n.online ? "pill-ok" : "pill-bad");
      head.textContent = `${n.name} · ${n.online ? "online" : "offline"}`;
      const meta = document.createElement("span");
      meta.className = "node-meta";
      meta.textContent = [hw.gpu_name || "GPU unknown", `VRAM ${gib(hw.vram_total_gib)}`,
        `RAM ${gib(hw.ram_total_gib)}`, `disk free ${gib(hw.disk_free_gib)}`].join(" · ");
      b.append(head, meta);
      if (n.conflict) {
        const c = document.createElement("span");
        c.className = "badge badge-warn";
        c.textContent = "conflict";
        c.title = typeof n.conflict === "string" ? n.conflict : "";
        b.appendChild(c);
      }
      b.addEventListener("click", () => selectNode(n.name));
      bar.appendChild(b);
    }
  });
  $("bind-block").hidden = selNode !== "local";   // bind is the master's own
}

function selectNode(name) {
  if (name === selNode) return;
  selNode = name;
  localStorage.setItem(NODE_KEY, name);
  stopTimers();
  metricsTimer = null; lastMetrics = null;
  runningKey = null; launching = false; modelsCache = [];
  $("log-panel").textContent = "";
  $("follow-btn").textContent = "Follow";
  renderNodes(); renderModels();
  loadModels().catch(() => {});
  pollState();
  if (!$("tab-monitor").hidden) pollHistory();
}

// The chat can talk to any served key on any node; the backend routes by model.
function servedList() {
  if (!nodes.length) return runningKey ? [{ node: "local", key: runningKey }] : [];
  return nodes.filter((n) => n.online && n.status && n.status.running_key)
    .map((n) => ({ node: n.name, key: n.status.running_key }));
}

function chatTarget() {
  const l = servedList();
  return l.find((t) => `${t.node}/${t.key}` === chatPick) || l[0] || null;
}
const chatKey = () => (chatTarget() || {}).key || null;

function renderChatPicker() {
  const sel = $("chat-model-select");
  const l = servedList();
  sel.hidden = l.length < 2;
  sel.textContent = "";
  const cur = chatTarget();
  for (const t of l) {
    const o = document.createElement("option");
    o.value = `${t.node}/${t.key}`;
    o.textContent = `${t.key} · ${t.node}`;
    o.selected = cur === t;
    sel.appendChild(o);
  }
  renderChatHeader();
}

$("chat-model-select").addEventListener("change", (e) => {
  chatPick = e.target.value;
  localStorage.setItem("vllm-ui.chatmodel", chatPick);
  ctxWindow = null; renderCtx(); renderChatHeader();
  refreshChatCtx();
});

async function refreshChatCtx(st, node) {
  const t = chatTarget();
  if (!t) { ctxWindow = null; renderCtx(); return; }
  try {
    if (!st || t.node !== node) st = await api(withNode("/api/state", t.node));
    const f = st.container && st.container.effective_flags;
    ctxWindow = f ? parseInt(f["--max-model-len"]) || null : null;
  } catch { ctxWindow = null; }
  renderCtx();
}

// ─── state polling ─────────────────────────────────────────────────────────

function stopTimers() {
  clearTimeout(stateTimer);
  clearTimeout(metricsTimer);
  if (logSource) { logSource.close(); logSource = null; }
}

async function pollState() {
  clearTimeout(stateTimer);
  let st;
  const node = selNode;
  await loadNodes();
  try { st = await api(withNode("/api/state")); }
  catch {
    if (node !== selNode) return;
    if (node !== "local") {
      const pill = $("status-pill");
      pill.textContent = `${node} · unreachable`;
      pill.className = "pill pill-bad";
    }
    stateTimer = setTimeout(pollState, 5000); return;
  }
  if (node !== selNode) return;   // switched while waiting

  if (st.api_base && st.api_base !== apiBase) {
    apiBase = st.api_base;
    $("api-url").textContent = apiBase;
    renderCurl();
  }
  browsingAvailable = !!st.browsing_available;
  pythonAvailable = !!st.python_available;
  renderBrowseToggle();
  renderPyToggle();
  runningKey = st.running_key;
  launching = st.launching;
  renderChatHeader();
  renderStatus(st);
  renderLaunch(st.launch);
  renderModels();       // running badge may have moved
  renderRuntime(st);
  refreshChatCtx(st, node);

  if (st.healthy) scheduleMetrics();
  else updateVramStrip(null, null);
  stateTimer = setTimeout(pollState, launching ? 2000 : 10000);
}

function renderStatus(st) {
  const pill = $("status-pill");
  if (st.healthy && runningKey) {
    pill.textContent = `${runningKey} · healthy`;
    pill.className = "pill pill-ok";
  } else if (launching) {
    pill.textContent = `${(st.launch && st.launch.key) || runningKey || "model"} · starting`;
    pill.className = "pill pill-busy";
  } else if (runningKey) {
    const health = (st.container && (st.container.health || st.container.status)) || "?";
    pill.textContent = `${runningKey} · ${health}`;
    pill.className = health === "unhealthy" ? "pill pill-bad" : "pill pill-busy";
  } else {
    pill.textContent = "no model";
    pill.className = "pill pill-off";
  }
  $("stop-btn").hidden = !runningKey && !launching;
}

function renderLaunch(launch) {
  const banner = $("launch-banner");
  if (!launch || launch.phase === "ready") {
    banner.hidden = true;
    return;
  }
  banner.hidden = false;
  banner.classList.toggle("failed", launch.phase === "failed");
  const pill = $("launch-phase");
  pill.textContent = launch.phase;
  pill.className = "pill " + (launch.phase === "failed" ? "pill-bad" : "pill-busy");
  $("launch-title").textContent = launch.key;
  $("launch-elapsed").textContent = launch.error
    ? launch.error : `${launch.elapsed}s elapsed`;
  const log = $("launch-log");
  log.textContent = (launch.log_tail || []).join("\n");
  log.scrollTop = log.scrollHeight;
}

$("stop-btn").addEventListener("click", async () => {
  if (!confirm("Stop the running model?")) return;
  $("stop-btn").disabled = true;
  try { await api(withNode("/api/stop"), { method: "POST" }); }
  finally { $("stop-btn").disabled = false; }
  pollState();
});

// ─── models ────────────────────────────────────────────────────────────────

async function loadModels() {
  const node = selNode;
  const ms = (await api(withNode("/api/models"))).models;
  if (node !== selNode) return;
  modelsCache = ms;
  for (const m of ms) modelInfo[m.key] = m;
  renderModels();
}

const OVERRIDE_FIELDS = [
  ["max_model_len", "Context length", "number"],
  ["gpu_memory_utilization", "GPU memory util", "number"],
  ["max_num_seqs", "Max concurrent seqs", "number"],
  ["max_num_batched_tokens", "Max batched tokens", "number"],
  ["kv_cache_dtype", "KV cache dtype", "select"],
];

function renderModels() {
  const grid = $("model-grid");
  const openDrawers = new Set(
    [...grid.querySelectorAll(".drawer:not([hidden])")].map((d) => d.dataset.key));
  grid.textContent = "";
  for (const m of modelsCache) {
    const card = document.createElement("div");
    card.className = "card model-card" + (m.key === runningKey ? " running" : "");

    const head = document.createElement("div");
    head.className = "model-head";
    const key = document.createElement("span");
    key.className = "model-key";
    key.textContent = m.key;
    head.appendChild(key);
    if (m.key === runningKey) {
      const pill = document.createElement("span");
      pill.className = "pill pill-ok";
      pill.textContent = "running";
      head.appendChild(pill);
    }
    card.appendChild(head);

    const name = document.createElement("div");
    name.className = "model-name";
    name.textContent = m.name;
    card.appendChild(name);

    const badges = document.createElement("div");
    badges.className = "badges";
    const hasOverrides = Object.values(m.overrides || {}).some((v) => v !== null && v !== "");
    for (const b of [
      `ctx ${fmtCtx(m.defaults.max_model_len || m.context_window)}`,
      m.reasoning ? "reasoning" : null,
      m.vision ? "vision" : null,
      hasOverrides ? "overridden" : null,
    ]) {
      if (!b) continue;
      const el = document.createElement("span");
      el.className = "badge";
      el.textContent = b;
      badges.appendChild(el);
    }
    if (m.code_differs) {
      const el = document.createElement("span");
      el.className = "badge badge-warn";
      el.textContent = "code differs";
      badges.appendChild(el);
    }
    card.appendChild(badges);
    for (const [txt, cls] of [[m.fit_hint, "muted"],
        [m.image_missing && "engine image not built on this node: run make build-basalt there", "error"]]) {
      if (!txt) continue;
      const n = document.createElement("div");
      n.className = cls + " small-note";
      n.textContent = txt;
      card.appendChild(n);
    }

    const actions = document.createElement("div");
    actions.className = "model-actions";
    const startBtn = document.createElement("button");
    startBtn.className = "btn small-btn";
    startBtn.textContent = m.key === runningKey ? "Restart" : "Start";
    startBtn.disabled = launching || !!m.image_missing;
    startBtn.addEventListener("click", () => startModel(m, collectOverrides(card, m)));
    const detailsBtn = document.createElement("button");
    detailsBtn.className = "btn ghost small-btn";
    detailsBtn.textContent = "Details";
    actions.append(startBtn, detailsBtn);
    card.appendChild(actions);

    const drawer = buildDrawer(m);
    drawer.hidden = !openDrawers.has(m.key);
    card.appendChild(drawer);
    detailsBtn.addEventListener("click", () => { drawer.hidden = !drawer.hidden; });

    grid.appendChild(card);
  }
}

function buildDrawer(m) {
  const drawer = document.createElement("div");
  drawer.className = "drawer";
  drawer.dataset.key = m.key;

  const note = document.createElement("p");
  note.className = "warn-note";
  note.textContent =
    "Defaults are empirically verified on a 32 GB 5090 — overrides may OOM. " +
    "After boot, check `GPU KV cache size` in the logs.";
  drawer.appendChild(note);

  for (const [field, label, kind] of OVERRIDE_FIELDS) {
    const row = document.createElement("div");
    row.className = "field";
    const lab = document.createElement("label");
    lab.textContent = label;
    let input;
    if (kind === "select") {
      input = document.createElement("select");
      for (const opt of ["", "auto", "fp8"]) {
        const o = document.createElement("option");
        o.value = opt;
        o.textContent = opt === "" ? `default (${m.defaults[field] ?? "auto"})` : opt;
        input.appendChild(o);
      }
      input.value = m.overrides[field] ?? "";
    } else {
      input = document.createElement("input");
      input.type = "number";
      input.step = field === "gpu_memory_utilization" ? "0.01" : "1";
      input.placeholder = `default: ${m.defaults[field] ?? "vLLM default"}`;
      input.value = m.overrides[field] ?? "";
    }
    input.dataset.field = field;
    row.append(lab, input);
    drawer.appendChild(row);
  }

  const extraRow = document.createElement("div");
  extraRow.className = "field";
  const extraLab = document.createElement("label");
  extraLab.textContent = "Extra vLLM args";
  const extraInput = document.createElement("input");
  extraInput.type = "text";
  extraInput.placeholder = "--enforce-eager --seed 0";
  extraInput.value = m.overrides.extra_args || "";
  extraInput.dataset.field = "extra_args";
  extraRow.append(extraLab, extraInput);
  drawer.appendChild(extraRow);

  const defaults = document.createElement("div");
  defaults.className = "kv small";
  const dl = document.createElement("div");
  const dlab = document.createElement("span");
  dlab.textContent = "verified launch flags";
  const dval = document.createElement("span");
  dval.textContent = (m.default_args || []).join(" ") || "—";
  dval.style.textAlign = "right";
  dl.append(dlab, dval);
  defaults.appendChild(dl);
  drawer.appendChild(defaults);

  const row = document.createElement("div");
  row.className = "model-actions";
  const resetBtn = document.createElement("button");
  resetBtn.className = "btn ghost small-btn";
  resetBtn.textContent = "Reset to verified defaults";
  resetBtn.addEventListener("click", () => {
    drawer.querySelectorAll("input, select").forEach((i) => { i.value = ""; });
  });
  row.appendChild(resetBtn);
  drawer.appendChild(row);
  return drawer;
}

function collectOverrides(card, m) {
  const ov = {};
  card.querySelectorAll(".drawer input, .drawer select").forEach((i) => {
    if (i.value !== "") ov[i.dataset.field] = i.value;
  });
  return ov;
}

async function startModel(m, overrides) {
  const switching = runningKey && runningKey !== m.key;
  if (switching &&
      !confirm(`Stop ${runningKey} and start ${m.key}? Reload takes 30–120s.`)) return;
  try {
    await api(withNode(`/api/models/${m.key}/start`), {
      method: "POST",
      body: JSON.stringify({ overrides }),
    });
  } catch (e) {
    alert(`Launch failed: ${e.message}`);
    return;
  }
  lastMetrics = null;
  launching = true;
  renderModels();
  pollState();
}

// ─── runtime dashboard ─────────────────────────────────────────────────────

function renderRuntime(st) {
  const has = !!st.running_key || launching;
  $("runtime-empty").hidden = has;
  $("runtime").hidden = !has;
  if (st.container) {
    const flags = st.container.effective_flags || {};
    const body = $("flags-body");
    body.textContent = "";
    for (const [k, v] of Object.entries(flags)) {
      const row = document.createElement("div");
      const kk = document.createElement("span");
      kk.textContent = k;
      const vv = document.createElement("span");
      vv.textContent = v === true ? "✓" : (Array.isArray(v) ? v.join(" ") : String(v));
      row.append(kk, vv);
      body.appendChild(row);
    }
  }
  if (!logSource) refreshLogsOnce();
}

function scheduleMetrics() {
  if (metricsTimer) return;
  const node = selNode;
  const tick = async () => {
    metricsTimer = null;
    try {
      const [m, g] = await Promise.all([api(withNode("/api/metrics")), api(withNode("/api/gpu"))]);
      if (node !== selNode) return;
      renderMetrics(m);
      renderGpu(g);
    } catch {}
    if (runningKey) metricsTimer = setTimeout(tick, 5000);
  };
  tick();
}

function tile(label, value) {
  const t = document.createElement("div");
  t.className = "tile";
  const v = document.createElement("div");
  v.className = "v";
  v.textContent = value;
  const l = document.createElement("div");
  l.className = "l";
  l.textContent = label;
  t.append(v, l);
  return t;
}

function renderMetrics(m) {
  const tiles = $("tiles");
  tiles.textContent = "";
  if (!m.available) { tiles.appendChild(tile("metrics", "unavailable")); return; }

  // tokens/s from counter deltas between polls
  let genRate = null, promptRate = null;
  if (lastMetrics && m.ts > lastMetrics.ts) {
    const dt = m.ts - lastMetrics.ts;
    if (m.generation_tokens_total != null && lastMetrics.generation_tokens_total != null)
      genRate = (m.generation_tokens_total - lastMetrics.generation_tokens_total) / dt;
    if (m.prompt_tokens_total != null && lastMetrics.prompt_tokens_total != null)
      promptRate = (m.prompt_tokens_total - lastMetrics.prompt_tokens_total) / dt;
  }
  lastMetrics = m;

  tiles.appendChild(tile("gen tokens/s", genRate === null ? "—" : fmt(genRate)));
  tiles.appendChild(tile("prompt tokens/s", promptRate === null ? "—" : fmt(promptRate, 0)));
  tiles.appendChild(tile("KV cache", m.kv_cache_usage === null || m.kv_cache_usage === undefined
    ? "—" : `${fmt(m.kv_cache_usage * 100)}%`));
  tiles.appendChild(tile("running / waiting",
    `${fmt(m.requests_running, 0)} / ${fmt(m.requests_waiting, 0)}`));
  if (m.ttft) tiles.appendChild(tile("TTFT mean", `${fmt(m.ttft.mean * 1000, 0)} ms`));
  if (m.tpot) tiles.appendChild(tile("ms/token", fmt(m.tpot.mean * 1000)));
  if (m.e2e_latency) tiles.appendChild(tile("e2e p99",
    m.e2e_latency.p99 == null ? "—" : `${fmt(m.e2e_latency.p99)} s`));
  tiles.appendChild(tile("requests done", fmt(m.requests_success_total, 0)));
  if (m.spec_accept_rate !== undefined)
    tiles.appendChild(tile("spec accept", `${fmt(m.spec_accept_rate * 100, 0)}%`));
  if (m.preemptions_total)
    tiles.appendChild(tile("preemptions", fmt(m.preemptions_total, 0)));
}

function updateVramStrip(usedMib, totalMib) {
  const fill = $("vram-fill");
  const readout = $("vram-readout");
  if (usedMib == null || !totalMib) {
    fill.style.width = "0%";
    readout.textContent = "VRAM —";
    return;
  }
  const pct = Math.min(100, (usedMib / totalMib) * 100);
  fill.style.width = pct.toFixed(1) + "%";
  // ~96% is NORMAL for a max-context config (vLLM preallocates the KV pool);
  // red only past 98% — the allocator's true danger zone.
  fill.classList.toggle("hot", pct > 98);
  readout.textContent =
    `VRAM ${(usedMib / 1024).toFixed(1)}/${(totalMib / 1024).toFixed(0)} GiB`;
}

function renderGpu(g) {
  const body = $("gpu-body");
  body.textContent = "";
  updateVramStrip(g.available ? g.memory_used_mib : null,
                  g.available ? g.memory_total_mib : null);
  if (!g.available) {
    body.textContent = "No running container — GPU stats appear when a model is up.";
    return;
  }
  const rows = [
    ["VRAM", `${(g.memory_used_mib / 1024).toFixed(1)} / ${(g.memory_total_mib / 1024).toFixed(1)} GiB`],
    ["GPU util", `${g.utilization_pct}%`],
    ["Temperature", `${g.temperature_c} °C`],
    ["Power", `${g.power_w} / ${g.power_limit_w} W`],
  ];
  for (const [k, v] of rows) {
    const row = document.createElement("div");
    const kk = document.createElement("span");
    kk.textContent = k;
    const vv = document.createElement("span");
    vv.textContent = v;
    row.append(kk, vv);
    body.appendChild(row);
  }
}

// ─── logs ──────────────────────────────────────────────────────────────────

async function refreshLogsOnce() {
  try {
    const r = await api(withNode("/api/logs?tail=100"));
    const panel = $("log-panel");
    panel.textContent = r.logs;
    panel.scrollTop = panel.scrollHeight;
  } catch {}
}

$("follow-btn").addEventListener("click", () => {
  const btn = $("follow-btn");
  if (logSource) {
    logSource.close();
    logSource = null;
    btn.textContent = "Follow";
    return;
  }
  const panel = $("log-panel");
  panel.textContent = "";
  logSource = new EventSource(withNode("/api/logs/stream"));
  logSource.onmessage = (e) => {
    panel.textContent += JSON.parse(e.data) + "\n";
    if (panel.textContent.length > 200000)
      panel.textContent = panel.textContent.slice(-100000);
    panel.scrollTop = panel.scrollHeight;
  };
  logSource.onerror = () => { logSource.close(); logSource = null; btn.textContent = "Follow"; };
  btn.textContent = "Stop following";
});

// ─── API access panel ──────────────────────────────────────────────────────

function renderCurl() {
  $("curl-example").textContent =
    `curl ${apiBase}/chat/completions \\\n` +
    `  -H "Authorization: Bearer <token>" \\\n` +
    `  -H "Content-Type: application/json" \\\n` +
    `  -d '{"model":"default","messages":[{"role":"user","content":"hi"}]}'`;
}

// ─── serving bind ──────────────────────────────────────────────────────────

async function loadBind() {
  let b;
  try { b = await api("/api/bind"); } catch { return; }
  const sel = $("bind-host");
  sel.textContent = "";
  const envd = b.env_defaults || {};
  const envLabel = envd.HOST_IP ? `HOST_IP ${envd.HOST_IP}`
    : envd.BIND_CIDR ? `BIND_CIDR ${envd.BIND_CIDR}` : "0.0.0.0";
  const opts = [
    ["", `Default from .env (${envLabel})`],
    ["127.0.0.1", "127.0.0.1 — loopback only"],
    ...(b.interfaces || []).map((i) => [i.ip, `${i.ip} — ${i.ifname}`]),
    ["0.0.0.0", "0.0.0.0 — all interfaces"],
  ];
  for (const [value, label] of opts) {
    const o = document.createElement("option");
    o.value = value; o.textContent = label;
    sel.appendChild(o);
  }
  sel.value = (b.current && b.current.host) || "";
  $("bind-port").value = (b.current && b.current.port) || "";
  $("bind-port").placeholder = `port (default ${envd.HOST_PORT || 8080})`;
}

$("bind-apply").addEventListener("click", async () => {
  const status = $("bind-status");
  status.textContent = "";
  try {
    await api("/api/bind", {
      method: "POST",
      body: JSON.stringify({
        host: $("bind-host").value || null,
        port: $("bind-port").value ? +$("bind-port").value : null,
      }),
    });
    status.textContent = "Saved — applies on the next model start.";
  } catch (e) {
    status.textContent = `Not saved: ${e.message}`;
  }
});

$("url-copy").addEventListener("click", async () => {
  await copyText(apiBase);
  $("url-copy").textContent = "Copied!";
  setTimeout(() => { $("url-copy").textContent = "Copy URL"; }, 1200);
});

$("open-tokens").addEventListener("click", () => showTab("tokens"));


// ─── connect section ───────────────────────────────────────────────────────

const NODE_NAME_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;

async function flashCopy(btn, text) {
  await copyText(text);
  const old = btn.textContent;
  btn.textContent = "Copied!";
  setTimeout(() => { btn.textContent = old; }, 1200);
}

function connToken() {
  const t = $("conn-token").value;
  return t ? `?token=${encodeURIComponent(t)}` : "";
}

async function loadConnect() {
  let r;
  try { r = await api("/api/tokens"); } catch { return; }
  const sel = $("conn-token");
  const keep = sel.value;
  sel.textContent = "";
  sel.append(el("option", { value: "", text: "No token (placeholder)" }));
  for (const t of (r.tokens || []).filter((x) => x.enabled)) {
    sel.append(el("option", { value: t.id, text: t.name }));
  }
  if ([...sel.options].some((o) => o.value === keep)) sel.value = keep;
  await Promise.all([loadConnectPrompt(), loadConnectNode()]);
}

async function loadConnectPrompt() {
  try { $("conn-prompt").value = (await api("/api/connect/agent-prompt" + connToken())).prompt; } catch {}
  try {
    const r = await api("/api/connect/pi-extension" + connToken());
    $("conn-piext-cmd").textContent = r.command || `Unavailable: ${r.reason}`;
    $("conn-piext-copy").disabled = !r.command;
  } catch {}
  if (!$("conn-pi-preview").hidden) await loadConnectPreview();
}

async function loadConnectPreview() {
  const r = await fetch("/api/connect/pi-models" + connToken());
  $("conn-pi-preview").textContent = r.ok ? await r.text() : "unavailable";
}

async function loadConnectNode() {
  const name = $("conn-node-name").value.trim();
  const bad = name && (name === "local" || !NODE_NAME_RE.test(name));
  $("conn-node-err").textContent = bad ? "lowercase letters, digits, '-'; not 'local'" : "";
  $("conn-node-copy").disabled = true;
  if (bad) { $("conn-node-cmd").textContent = ""; return; }
  let r;
  try { r = await api("/api/connect/node-install?name=" + encodeURIComponent(name)); } catch { return; }
  $("conn-node-cmd").textContent = r.enabled ? r.command : `Unavailable: ${r.reason}`;
  $("conn-node-copy").disabled = !r.enabled;
}

$("conn-token").addEventListener("change", loadConnectPrompt);
$("conn-node-name").addEventListener("input", loadConnectNode);
$("conn-pi-dl").addEventListener("click", () => { location.href = "/api/connect/pi-models" + connToken(); });
$("conn-pi-toggle").addEventListener("click", async () => {
  const pre = $("conn-pi-preview");
  pre.hidden = !pre.hidden;
  if (!pre.hidden) await loadConnectPreview();
});
$("conn-prompt-copy").addEventListener("click", () => flashCopy($("conn-prompt-copy"), $("conn-prompt").value));
$("conn-piext-copy").addEventListener("click", () => flashCopy($("conn-piext-copy"), $("conn-piext-cmd").textContent));
$("conn-node-copy").addEventListener("click", () => flashCopy($("conn-node-copy"), $("conn-node-cmd").textContent));
// ─── tabs ──────────────────────────────────────────────────────────────────

function showTab(name) {
  for (const t of ["manage", "monitor", "tokens", "chat"]) {
    $(`tab-${t}`).hidden = t !== name;
    $(`tab-btn-${t}`).classList.toggle("active", t === name);
  }
  if (name === "chat") { renderChatHeader(); $("chat-input").focus(); }
  if (name === "monitor") pollHistory();
  else stopHistory();
  if (name === "tokens") pollTokens();
  else stopTokens();
}
$("tab-btn-manage").addEventListener("click", () => showTab("manage"));
$("tab-btn-monitor").addEventListener("click", () => showTab("monitor"));
$("tab-btn-tokens").addEventListener("click", () => showTab("tokens"));
$("tab-btn-chat").addEventListener("click", () => showTab("chat"));

// ─── monitor: history charts ───────────────────────────────────────────────
// Hand-rolled SVG line charts (no chart library — the UI must work on an
// isolated VPN). Dataviz discipline: one series per chart (the title names
// it, no legend), thin 2px line, recessive grid, values in ink not series
// color, crosshair + tooltip on hover, gaps render as breaks.

let historyTimer = null;

const CHART_DEFS = [
  { key: "gpu_util", title: "GPU utilization", unit: "%", max: 100 },
  { key: "vram_used_gib", title: "VRAM used", unit: "GiB", maxKey: "vram_total_gib" },
  { key: "temp_c", title: "Temperature", unit: "°C" },
  { key: "power_w", title: "Power draw", unit: "W" },
  { key: "kv_pct", title: "KV cache usage", unit: "%", max: 100 },
  { key: "gen_rate", title: "Generation speed", unit: "tok/s" },
  { key: "prompt_rate", title: "Prefill speed", unit: "tok/s" },
  { key: "requests_running", title: "Requests running", unit: "" },
];

function deriveRates(samples) {
  // tokens/s from cumulative counter deltas; a counter drop = model restart.
  let prev = null;
  for (const s of samples) {
    s.gen_rate = null; s.prompt_rate = null;
    if (prev && s.ts > prev.ts) {
      const dt = s.ts - prev.ts;
      if (s.gen_tokens_total != null && prev.gen_tokens_total != null &&
          s.gen_tokens_total >= prev.gen_tokens_total)
        s.gen_rate = (s.gen_tokens_total - prev.gen_tokens_total) / dt;
      if (s.prompt_tokens_total != null && prev.prompt_tokens_total != null &&
          s.prompt_tokens_total >= prev.prompt_tokens_total)
        s.prompt_rate = (s.prompt_tokens_total - prev.prompt_tokens_total) / dt;
    }
    prev = s;
  }
}

const fmtClock = (ts) =>
  new Date(ts * 1000).toTimeString().slice(0, 5);

function chartTooltip() {
  let tip = document.getElementById("chart-tip");
  if (!tip) {
    tip = document.createElement("div");
    tip.id = "chart-tip";
    tip.hidden = true;
    document.body.appendChild(tip);
  }
  return tip;
}

function drawChart(def, samples, interval) {
  const clock = def.fmtTs || fmtClock;
  const W = 600, H = 150, padL = 44, padR = 10, padT = 8, padB = 20;
  const card = document.createElement("div");
  card.className = "chart-card";

  const points = samples.map((s) => [s.ts, s[def.key]]);
  const vals = points.map((p) => p[1]).filter((v) => v != null);
  const latest = vals.length ? vals[vals.length - 1] : null;

  const head = document.createElement("div");
  head.className = "chart-head";
  const title = document.createElement("span");
  title.className = "chart-title";
  title.textContent = def.title;
  const cur = document.createElement("span");
  cur.className = "chart-cur";
  cur.textContent = latest === null ? "—" : `${fmt(latest)} ${def.unit}`;
  head.append(title, cur);
  card.appendChild(head);

  if (!vals.length) {
    const empty = document.createElement("div");
    empty.className = "muted chart-empty";
    empty.textContent = "no data yet";
    card.appendChild(empty);
    return card;
  }

  const t0 = points[0][0], t1 = points[points.length - 1][0];
  let yMax = def.max ?? Math.max(...vals) * 1.1;
  if (def.maxKey) {
    const totals = samples.map((s) => s[def.maxKey]).filter((v) => v != null);
    if (totals.length) yMax = totals[totals.length - 1];
  }
  if (yMax <= 0) yMax = 1;
  const x = (ts) => t1 === t0 ? padL : padL + (W - padL - padR) * (ts - t0) / (t1 - t0);
  const y = (v) => padT + (H - padT - padB) * (1 - Math.min(v, yMax) / yMax);

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("class", "chart-svg");
  const esc = (s) => String(s);
  let inner = "";
  // recessive grid: 3 horizontal lines + y labels in muted ink
  for (const frac of [0, 0.5, 1]) {
    const gy = padT + (H - padT - padB) * frac;
    const val = yMax * (1 - frac);
    inner += `<line x1="${padL}" y1="${gy}" x2="${W - padR}" y2="${gy}" class="grid"/>` +
             `<text x="${padL - 6}" y="${gy + 3.5}" class="tick" text-anchor="end">${fmt(val, val >= 100 ? 0 : 1)}</text>`;
  }
  inner += `<text x="${padL}" y="${H - 5}" class="tick">${clock(t0)}</text>` +
           `<text x="${W - padR}" y="${H - 5}" class="tick" text-anchor="end">${clock(t1)}</text>`;
  // series: break the line where samples are missing or far apart
  let seg = [];
  const segs = [];
  let prevTs = null;
  for (const [ts, v] of points) {
    const gap = prevTs !== null && ts - prevTs > interval * 3;
    if (v == null || gap) { if (seg.length) segs.push(seg); seg = []; }
    if (v != null) seg.push(`${x(ts).toFixed(1)},${y(v).toFixed(1)}`);
    prevTs = ts;
  }
  if (seg.length) segs.push(seg);
  for (const sg of segs) {
    if (sg.length === 1) {
      const [px, py] = sg[0].split(",");
      inner += `<circle cx="${px}" cy="${py}" r="2.5" class="series-dot"/>`;
    } else {
      inner += `<polyline points="${sg.join(" ")}" class="series"/>`;
    }
  }
  inner += `<line class="crosshair" x1="0" y1="${padT}" x2="0" y2="${H - padB}" visibility="hidden"/>` +
           `<circle class="hover-dot" r="3.5" visibility="hidden"/>`;
  svg.innerHTML = inner;
  card.appendChild(svg);

  // hover layer: nearest-sample crosshair + tooltip
  const tip = chartTooltip();
  const cross = svg.querySelector(".crosshair");
  const hdot = svg.querySelector(".hover-dot");
  svg.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect();
    const ts = t0 + (t1 - t0) * Math.min(Math.max(((e.clientX - r.left) / r.width * W - padL) / (W - padL - padR), 0), 1);
    let best = null;
    for (const [pts, v] of points)
      if (v != null && (best === null || Math.abs(pts - ts) < Math.abs(best[0] - ts))) best = [pts, v];
    if (!best) return;
    cross.setAttribute("x1", x(best[0])); cross.setAttribute("x2", x(best[0]));
    cross.removeAttribute("visibility");
    hdot.setAttribute("cx", x(best[0])); hdot.setAttribute("cy", y(best[1]));
    hdot.removeAttribute("visibility");
    tip.hidden = false;
    tip.textContent = `${fmt(best[1])} ${def.unit} · ${clock(best[0])}`;
    tip.style.left = `${e.clientX + 12}px`;
    tip.style.top = `${e.clientY - 28}px`;
  });
  svg.addEventListener("mouseleave", () => {
    cross.setAttribute("visibility", "hidden");
    hdot.setAttribute("visibility", "hidden");
    tip.hidden = true;
  });
  return card;
}

async function pollHistory() {
  clearTimeout(historyTimer);
  let h;
  const node = selNode;
  try { h = await api(withNode("/api/history")); }
  catch { historyTimer = setTimeout(pollHistory, 10000); return; }
  if (node !== selNode) return;
  const samples = h.samples || [];
  deriveRates(samples);
  $("charts-empty").hidden = samples.length > 0;
  const grid = $("charts");
  grid.textContent = "";
  if (samples.length) {
    for (const def of CHART_DEFS) grid.appendChild(drawChart(def, samples, h.interval));
  }
  if (!$("tab-monitor").hidden) historyTimer = setTimeout(pollHistory, 10000);
}

function stopHistory() {
  clearTimeout(historyTimer);
  historyTimer = null;
}

// ─── tokens tab ────────────────────────────────────────────────────────────
// Every API value reaches the DOM through textContent or setAttribute (el()
// below): names, notes, paths and IPs are attacker-influenced text.

let tokensTimer = null;
let tokenList = [];
let timezones = ["UTC"];
let usageRange = "24h";
let editingId = null;           // null = the form creates a token

const STATUS_PILL = {
  active: ["pill-ok", "active"],
  disabled: ["pill-off", "disabled"],
  expired: ["pill-bad", "expired"],
  outside_hours: ["pill-busy", "outside hours"],
  quota_exhausted: ["pill-bad", "quota exhausted"],
};
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const WEEKDAYS = [0, 1, 2, 3, 4];
const PRESETS = {
  always: null,
  weekends: [{ days: [5, 6], start: "00:00", end: "24:00" }],
  weekdays: [{ days: WEEKDAYS, start: "00:00", end: "24:00" }],
  evenings: [{ days: WEEKDAYS, start: "18:00", end: "21:00" }],
};

function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const c of children) if (c != null) n.append(c);
  return n;
}

function fmtCount(n) {
  if (n >= 1e9) return `${+(n / 1e9).toFixed(1)}B`;
  if (n >= 1e6) return `${+(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${+(n / 1e3).toFixed(1)}K`;
  return String(n);
}

function fmtAgo(ts) {
  if (!ts) return "never";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

const fmtDate = (ts) => new Date(ts * 1000).toISOString().slice(0, 10);

function presetOf(windows) {
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  for (const [k, v] of Object.entries(PRESETS))
    if (k !== "always" && same(windows, v)) return k;
  return windows && windows.length ? "custom" : "always";
}

function restrictionSummary(t) {
  const parts = [];
  const p = presetOf(t.windows);
  if (p === "custom") parts.push(t.windows.map((w) =>
    `${w.days.map((d) => DAYS[d]).join(",")} ${w.start}–${w.end}`).join("; ") + ` ${t.tz}`);
  else if (p !== "always") parts.push({ weekends: "Weekends", weekdays: "Weekdays",
    evenings: "Weekday evenings 18–21" }[p] + ` ${t.tz}`);
  if (t.rate_per_min) parts.push(`${t.rate_per_min}/min`);
  if (t.max_concurrent) parts.push(`${t.max_concurrent} concurrent`);
  if (t.quota) parts.push(`${fmtCount(t.quota.tokens)} tokens/${t.quota.period}`);
  if (t.expires != null) parts.push(`expires ${fmtDate(t.expires)}`);
  return parts.length ? parts.join(" · ") : "no restrictions";
}

async function secretOf(id) {
  return (await api(`/api/tokens/${encodeURIComponent(id)}/secret`)).secret;
}

function showSecret(title, secret) {
  $("tok-created-title").textContent = title;
  $("tok-created-secret").textContent = secret;
  $("tok-created").hidden = false;
}

function tokenRow(t) {
  const [cls, label] = STATUS_PILL[t.status] || ["pill-off", t.status];
  const secretCode = el("code", { class: "tok-prefix", text: `${t.prefix}…` });
  let shown = false;
  const showBtn = el("button", { class: "btn ghost small-btn", text: "Show", onclick: async () => {
    shown = !shown;
    secretCode.textContent = shown ? await secretOf(t.id) : `${t.prefix}…`;
    secretCode.toggleAttribute("data-shown", shown);
    showBtn.textContent = shown ? "Hide" : "Show";
  } });
  const copyBtn = el("button", { class: "btn ghost small-btn", text: "Copy", onclick: async () => {
    await copyText(await secretOf(t.id));
    copyBtn.textContent = "Copied!";
    setTimeout(() => { copyBtn.textContent = "Copy"; }, 1200);
  } });
  const u = t.usage || {};
  const day = t.usage_24h || {};
  const use = el("td", {},
    el("div", { text: `${fmtCount(day.requests || 0)} req · ${fmtCount(day.tokens || 0)} tok` }));
  if (t.quota) {
    const pct = Math.min(100, Math.round(100 * t.quota_used / t.quota.tokens));
    const bar = el("div", { class: "quota-bar", role: "meter", "aria-valuemin": "0",
      "aria-valuemax": "100", "aria-valuenow": String(pct),
      "aria-label": `quota ${pct}% used`, title: `${fmtCount(t.quota_used)} of ${fmtCount(t.quota.tokens)} this ${t.quota.period}` },
      el("div", { class: "quota-fill" }));
    bar.firstChild.style.width = `${pct}%`;
    use.append(bar);
  }
  const denied = Object.entries(u.denied || {}).map(([k, v]) => `${k} ${v}`).join(", ");
  use.append(el("div", { class: "muted small-note", text:
    `total ${fmtCount(u.requests || 0)} req · ${fmtCount(u.prompt_tokens || 0)} prompt · ` +
    `${fmtCount(u.completion_tokens || 0)} completion · ${fmtCount(u.errors || 0)} errors` +
    (denied ? ` · denied: ${denied}` : "") }));
  const name = el("td", {}, el("div", { class: "tok-name", text: t.name }),
    el("div", { class: "row" }, secretCode, showBtn, copyBtn));
  if (t.note) name.append(el("div", { class: "muted small-note", text: t.note }));
  const status = el("td", {}, el("span", { class: `pill ${cls}`, text: label }));
  if (t.tz_error) status.append(el("div", { class: "error", text: `timezone ${t.tz} does not load` }));
  const act = (text, fn, danger) => el("button",
    { class: `btn ${danger ? "danger" : "ghost"} small-btn`, text, onclick: fn });
  return el("tr", {}, name, status,
    el("td", { class: "small-cell", text: restrictionSummary(t) }),
    use,
    el("td", { class: "small-cell", text: u.last_used ? `${fmtAgo(u.last_used)} · ${u.last_ip}` : "never" }),
    el("td", {},
      el("div", { class: "tok-actions" },
      act("Edit", () => openForm(t)),
      act(t.enabled ? "Disable" : "Enable", () => patchToken(t.id, { enabled: !t.enabled })),
      act("Rotate", async () => {
        if (!confirm(`Rotate "${t.name}"? The old secret stops working at once.`)) return;
        const r = await api(`/api/tokens/${encodeURIComponent(t.id)}/rotate`, { method: "POST" });
        showSecret(`New secret for "${t.name}"`, r.secret);
        loadTokens();
      }),
      act("Delete", async () => {
        if (!confirm(`Delete "${t.name}"? Its secret stops working at once and its usage is deleted.`)) return;
        await api(`/api/tokens/${encodeURIComponent(t.id)}`, { method: "DELETE" });
        loadTokens();
      }, true))));
}

async function patchToken(id, body) {
  try {
    await api(`/api/tokens/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(body) });
  } catch (e) { alert(`Not saved: ${e.message}`); }
  loadTokens();
}

async function loadTokens(fromPoll = false) {
  let r;
  try { r = await api("/api/tokens"); } catch { return; }
  tokenList = r.tokens || [];
  timezones = r.timezones || ["UTC"];
  const rows = $("tok-rows");
  if (!(fromPoll && rows.querySelector("[data-shown]"))) {
    rows.textContent = "";
    for (const t of tokenList) rows.append(tokenRow(t));
  }
  $("tok-empty").hidden = tokenList.length > 0;
  const sel = $("usage-token");
  const keep = sel.value;
  sel.textContent = "";
  sel.append(el("option", { value: "", text: "All tokens" }));
  for (const t of tokenList) sel.append(el("option", { value: t.id, text: t.name }));
  sel.value = tokenList.some((t) => t.id === keep) ? keep : "";
}

// ── usage charts + request log ──

async function loadUsage() {
  const tok = $("usage-token").value;
  const q = `range=${usageRange}` + (tok ? `&token=${encodeURIComponent(tok)}` : "");
  let r;
  try { r = await api(`/api/tokens/usage?${q}`); } catch { return; }
  const samples = (r.buckets || []).map(([h, req, p, c]) =>
    ({ ts: Number(h), requests: Number(req), tokens: Number(p) + Number(c) }));
  const when = usageRange === "24h" ? fmtClock
    : (ts) => new Date(ts * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
  const grid = $("usage-charts");
  grid.textContent = "";
  grid.append(drawChart({ key: "requests", title: "Requests per hour", unit: "", fmtTs: when }, samples, 3600),
              drawChart({ key: "tokens", title: "LLM tokens per hour", unit: "tok", fmtTs: when }, samples, 3600));
}

async function loadRequests() {
  const tok = $("usage-token").value;
  let r;
  try { r = await api("/api/tokens/requests?limit=200" + (tok ? `&token=${encodeURIComponent(tok)}` : "")); }
  catch { return; }
  const names = Object.fromEntries(tokenList.map((t) => [t.id, t.name]));
  const rows = $("req-rows");
  rows.textContent = "";
  for (const e of r.requests || []) {
    const toks = e.prompt + e.completion;
    rows.append(el("tr", {},
      el("td", { text: new Date(e.ts * 1000).toLocaleString() }),
      el("td", { text: e.token_id ? (names[e.token_id] || e.token_id) : "unknown token" }),
      el("td", { class: "req-path", text: `${e.method} ${e.path}` }),
      el("td", { text: String(e.status) }),
      el("td", { text: toks ? (e.estimated ? `~${fmtCount(toks)}` : fmtCount(toks)) : "—",
                 title: e.estimated ? "estimated: the engine reported no usage" : "" }),
      el("td", { text: `${e.ms} ms` }),
      el("td", { text: e.ip || "—" }),
      el("td", { text: e.reason || "" })));
  }
  $("req-empty").hidden = (r.requests || []).length > 0;
}

async function pollTokens() {
  clearTimeout(tokensTimer);
  await loadTokens(true);
  await Promise.all([loadUsage(), loadRequests()]);
  if (!$("tab-tokens").hidden) tokensTimer = setTimeout(pollTokens, 10000);
}

function stopTokens() {
  clearTimeout(tokensTimer);
  tokensTimer = null;
}

for (const b of document.querySelectorAll("#usage-range button")) {
  b.addEventListener("click", () => {
    usageRange = b.dataset.range;
    for (const o of document.querySelectorAll("#usage-range button"))
      o.setAttribute("aria-pressed", String(o === b));
    loadUsage();
  });
}
$("usage-token").addEventListener("change", () => { loadUsage(); loadRequests(); });

// ── create / edit form ──

function windowRow(w) {
  const row = el("div", { class: "win-row" });
  for (let d = 0; d < 7; d++) {
    const chip = el("button", { type: "button", class: "btn ghost small-btn day-chip",
      "aria-pressed": String(w.days.includes(d)), text: DAYS[d] });
    chip.addEventListener("click", () => {
      chip.setAttribute("aria-pressed", String(chip.getAttribute("aria-pressed") !== "true"));
      $("tf-preset").value = "custom";
    });
    row.append(chip);
  }
  const time = (v, label) => el("input", { class: "win-time", value: v, placeholder: "HH:MM",
    maxlength: "5", "aria-label": label, oninput: () => { $("tf-preset").value = "custom"; } });
  row.append(time(w.start, "from"), el("span", { class: "muted", text: "–" }), time(w.end, "to"),
    el("button", { type: "button", class: "btn ghost small-btn", text: "Remove",
      onclick: () => { row.remove(); $("tf-preset").value = "custom"; } }));
  return row;
}

function setWindows(windows) {
  const box = $("tf-windows");
  box.textContent = "";
  for (const w of windows || []) box.append(windowRow(w));
}

function readWindows() {
  const out = [];
  for (const row of $("tf-windows").children) {
    const days = [...row.querySelectorAll(".day-chip")]
      .map((c, i) => c.getAttribute("aria-pressed") === "true" ? i : -1).filter((i) => i >= 0);
    const [start, end] = [...row.querySelectorAll(".win-time")].map((i) => i.value.trim());
    out.push({ days, start, end });
  }
  return out.length ? out : null;
}

function toLocalInput(ts) {
  const d = new Date(ts * 1000);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function openForm(t) {
  editingId = t ? t.id : null;
  $("tf-title").textContent = t ? `Edit "${t.name}"` : "New token";
  $("tf-error").textContent = "";
  const sel = $("tf-tz");
  sel.textContent = "";
  for (const z of timezones) sel.append(el("option", { value: z, text: z }));
  const browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  sel.value = t ? t.tz : (timezones.includes(browserTz) ? browserTz : "UTC");
  $("tf-name").value = t ? t.name : "";
  $("tf-note").value = t ? t.note : "";
  $("tf-never").checked = !t || t.expires == null;
  $("tf-expires").value = t && t.expires != null ? toLocalInput(t.expires) : "";
  $("tf-expires").disabled = $("tf-never").checked;
  $("tf-preset").value = presetOf(t ? t.windows : null);
  setWindows(t ? t.windows : null);
  $("tf-rate").value = t && t.rate_per_min ? t.rate_per_min : "";
  $("tf-conc").value = t && t.max_concurrent ? t.max_concurrent : "";
  $("tf-quota").value = t && t.quota ? t.quota.tokens : "";
  $("tf-period").value = t && t.quota ? t.quota.period : "day";
  $("tok-form").hidden = false;
  $("tf-name").focus();
}

const intOrNull = (v) => (v.trim() === "" ? null : Number(v));

$("tf-never").addEventListener("change", () => { $("tf-expires").disabled = $("tf-never").checked; });
$("tf-preset").addEventListener("change", () => {
  const p = $("tf-preset").value;
  if (p !== "custom") setWindows(PRESETS[p]);
  else if (!$("tf-windows").children.length)
    setWindows([{ days: WEEKDAYS, start: "09:00", end: "17:00" }]);
});
$("tf-add-window").addEventListener("click", () => {
  $("tf-windows").append(windowRow({ days: [], start: "09:00", end: "17:00" }));
  $("tf-preset").value = "custom";
});
$("tf-cancel").addEventListener("click", () => { $("tok-form").hidden = true; });
$("tok-new").addEventListener("click", () => openForm(null));
$("tok-created-copy").addEventListener("click", async () => {
  await copyText($("tok-created-secret").textContent);
  $("tok-created-copy").textContent = "Copied!";
  setTimeout(() => { $("tok-created-copy").textContent = "Copy"; }, 1200);
});
$("tok-created-close").addEventListener("click", () => {
  $("tok-created").hidden = true;
  $("tok-created-secret").textContent = "";
});

$("tok-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const quota = intOrNull($("tf-quota").value);
  let expires = null;
  if (!$("tf-never").checked) {
    const ms = new Date($("tf-expires").value).getTime();
    if (Number.isNaN(ms)) { $("tf-error").textContent = "expires: pick a date and time, or never"; return; }
    expires = Math.floor(ms / 1000);
  }
  const body = {
    name: $("tf-name").value, note: $("tf-note").value, tz: $("tf-tz").value, expires,
    windows: readWindows(),
    rate_per_min: intOrNull($("tf-rate").value),
    max_concurrent: intOrNull($("tf-conc").value),
    quota: quota === null ? null : { period: $("tf-period").value, tokens: quota },
  };
  try {
    if (editingId) {
      await api(`/api/tokens/${encodeURIComponent(editingId)}`, { method: "PATCH", body: JSON.stringify(body) });
    } else {
      const t = await api("/api/tokens", { method: "POST", body: JSON.stringify(body) });
      showSecret(`Secret for "${t.name}"`, t.secret);
    }
  } catch (err) {
    $("tf-error").textContent = err.message;
    return;
  }
  $("tok-form").hidden = true;
  loadTokens();
});

// markdown renderer + copyText live in md.js (shared with the public
// share viewer page)

// ─── chat: conversation store (localStorage) ───────────────────────────────

const CHATS_KEY = "vllm-ui-chats";
const SETTINGS_KEY = "vllm-ui-chat-settings";
let chats = [];
let activeChatId = null;
let generating = false;
let genAbort = null;
let pendingFiles = [];   // [{name, kind:'text'|'image', content?, dataurl?, size}]

function loadChats() {
  try { chats = JSON.parse(localStorage.getItem(CHATS_KEY)) || []; }
  catch { chats = []; }
  if (chats.length) activeChatId = chats[0].id;
}

function saveChats() {
  try { localStorage.setItem(CHATS_KEY, JSON.stringify(chats)); }
  catch { /* quota (large images) — chat keeps working, history just won't persist */ }
}

function activeChat() { return chats.find((c) => c.id === activeChatId) || null; }

function newChat() {
  const c = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
              title: "New chat", created: Date.now(), messages: [] };
  chats.unshift(c);
  activeChatId = c.id;
  saveChats(); renderConvList(); renderMessages();
}

function deleteChat(id) {
  const dead = chats.find((c) => c.id === id);
  if (dead && dead.share)
    fetch(`/api/share/${dead.share.id}`, { method: "DELETE" }).catch(() => {});
  chats = chats.filter((c) => c.id !== id);
  if (activeChatId === id) activeChatId = chats.length ? chats[0].id : null;
  saveChats(); renderConvList(); renderMessages();
}

function chatMatches(c, q) {
  if (!q) return true;
  q = q.toLowerCase();
  return c.title.toLowerCase().includes(q) ||
         c.messages.some((m) => (m.text || "").toLowerCase().includes(q));
}

function renderConvList() {
  const list = $("conv-list");
  const q = $("chat-search").value.trim();
  list.textContent = "";
  for (const c of chats) {
    if (!chatMatches(c, q)) continue;
    const item = document.createElement("div");
    item.className = "conv-item" + (c.id === activeChatId ? " active" : "");
    const title = document.createElement("span");
    title.className = "title";
    title.textContent = c.title;
    title.title = "Double-click to rename";
    title.addEventListener("dblclick", (e) => { e.stopPropagation(); startRename(c, item, title); });

    const rename = iconBtn("✎", "Rename chat", (e) => {
      e.stopPropagation(); startRename(c, item, title);
    });
    const exp = iconBtn("⤓", "Export as Markdown", (e) => {
      e.stopPropagation(); exportChatMarkdown(c);
    });
    const del = iconBtn("✕", "Delete chat", (e) => {
      e.stopPropagation();
      if (confirm(`Delete chat "${c.title}"?`)) deleteChat(c.id);
    });
    del.classList.add("danger-icon");
    item.append(title, rename, exp, del);
    item.addEventListener("click", () => {
      activeChatId = c.id;
      renderConvList(); renderMessages();
    });
    list.appendChild(item);
  }
}

function iconBtn(glyph, tip, onClick) {
  const b = document.createElement("button");
  b.className = "del icon-btn";
  b.textContent = glyph;
  b.title = tip;
  b.addEventListener("click", onClick);
  return b;
}

function startRename(c, item, titleEl) {
  const input = document.createElement("input");
  input.className = "rename-input";
  input.value = c.title;
  input.maxLength = 80;
  item.replaceChild(input, titleEl);
  input.focus();
  input.select();
  const commit = () => {
    const v = input.value.trim();
    if (v) { c.title = v; c.renamed = true; saveChats(); }
    renderConvList();
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") commit();
    if (e.key === "Escape") renderConvList();
  });
  input.addEventListener("blur", commit);
  input.addEventListener("click", (e) => e.stopPropagation());
}

$("chat-search").addEventListener("input", renderConvList);

// ─── chat: markdown export ─────────────────────────────────────────────────

function chatToMarkdown(c) {
  const lines = [`# ${c.title}`, "",
    `> Exported from vllm-ui on ${new Date().toLocaleString()} · ` +
    `${c.messages.length} messages`, ""];
  if (c.compact_summary)
    lines.push(`## Compacted context (${c.compacted_n || "?"} earlier messages)`,
               "", c.compact_summary, "", "---", "");
  for (const m of c.messages) {
    const when = m.ts ? ` — ${new Date(m.ts).toLocaleString()}` : "";
    if (m.role === "user") {
      lines.push(`## You${when}`, "");
      for (const f of m.files || [])
        lines.push(`*Attached: ${f.name}*`, "");
      lines.push(m.text || "", "");
    } else {
      lines.push(`## ${m.model || "Assistant"}${when}`, "");
      for (const b of m.browsing || []) {
        if (b.event !== "tool_start") continue;
        if (b.tool === "web_search")
          lines.push(`*Searched the web: ${b.args.query ?? ""}*`);
        else if (b.tool === "run_python")
          lines.push("*Ran Python:*", "", "```python", b.args.code ?? "", "```");
        else
          lines.push(`*Fetched: ${b.args.url ?? ""}*`);
      }
      if ((m.browsing || []).length) lines.push("");
      if (m.reasoning)
        lines.push("<details><summary>Reasoning</summary>", "",
                   m.reasoning.trim(), "", "</details>", "");
      lines.push(m.text || "", "");
      if (m.stats && m.stats.tokens)
        lines.push(`*${m.stats.tokens} tokens · ${m.stats.tps} tok/s*`, "");
    }
    lines.push("---", "");
  }
  return lines.join("\n");
}

function exportChatMarkdown(c) {
  const blob = new Blob([chatToMarkdown(c)], { type: "text/markdown" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = c.title.replace(/[^\w\d àèéíòóúç.-]+/gi, "_").slice(0, 60) + ".md";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

// ─── chat: message rendering ───────────────────────────────────────────────

function renderChatHeader() {
  const el = $("chat-model-name");
  const key = chatKey();
  if (key) {
    const m = modelInfo[key];
    el.textContent = `Chatting with ${key}`;
    el.nextElementSibling.textContent = m && m.vision
      ? "This model accepts images — attach files or pictures below."
      : "Text-only model — attached text files are inlined into your message.";
  } else {
    el.textContent = "No model running";
    el.nextElementSibling.textContent =
      "Start one from the Manage tab, then come back here.";
  }
}

const fmtTime = (ts) => new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

// The chat re-renders message DOM during streaming (every ~80ms) and again
// on completion — naively that recreates every <details> fold CLOSED, so an
// open "Reasoning" fold vanished under the user's cursor. Every fold gets a
// stable data-fold key; renders capture which keys are open beforehand and
// restore them afterwards.
function captureFolds(root) {
  const open = new Set();
  root.querySelectorAll("details[data-fold]").forEach((d) => {
    if (d.open) open.add(d.dataset.fold);
  });
  return open;
}

function restoreFolds(root, open) {
  root.querySelectorAll("details[data-fold]").forEach((d) => {
    if (open.has(d.dataset.fold)) d.open = true;
  });
}

// Reasoning bodies scroll internally (max-height fold). Rebuilding the DOM
// reset that scroll to the top every ~80ms tick, so an open fold could not
// be watched while streaming. Capture per-fold scroll (and whether the
// reader was following the bottom) before a rebuild; restore after —
// sticking to the newest text while it grows.
function captureFoldScrolls(root) {
  const m = {};
  root.querySelectorAll("details[data-fold] .r-body").forEach((b) => {
    const key = b.closest("details").dataset.fold;
    m[key] = { top: b.scrollTop,
               stick: b.scrollHeight - b.scrollTop - b.clientHeight < 40 };
  });
  return m;
}

function restoreFoldScrolls(root, m) {
  root.querySelectorAll("details[data-fold] .r-body").forEach((b) => {
    const det = b.closest("details");
    if (!det.open) return;
    const s = m[det.dataset.fold];
    if (!s || s.stick) b.scrollTop = b.scrollHeight;   // follow the tail
    else b.scrollTop = s.top;                          // reader is reading
  });
}

// opening a fold mid-stream jumps straight to the newest text ('toggle'
// does not bubble — capture phase on the container)
document.addEventListener("toggle", (e) => {
  const det = e.target;
  if (det.tagName === "DETAILS" && det.open) {
    const body = det.querySelector(".r-body");
    if (body) body.scrollTop = body.scrollHeight;
  }
}, true);

function msgEl(role, streaming = false) {
  const wrap = document.createElement("div");
  wrap.className = `msg ${role}`;
  const who = document.createElement("div");
  who.className = "who";
  const bubble = document.createElement("div");
  bubble.className = "bubble" + (streaming ? " streaming" : "");
  wrap.append(who, bubble);
  return wrap;
}

function renderWho(wrap, m) {
  const who = wrap.querySelector(".who");
  who.textContent = "";
  const name = document.createElement("span");
  name.textContent = m.role === "user" ? "You" : (m.model || chatKey() || "model");
  who.appendChild(name);
  if (m.ts) {
    const t = document.createElement("span");
    t.className = "msg-meta";
    t.textContent = fmtTime(m.ts);
    who.appendChild(t);
  }
  if (m.role !== "user" && m.stats && m.stats.tokens) {
    const s = document.createElement("span");
    s.className = "msg-meta";
    s.textContent = `${m.stats.tokens} tok · ${m.stats.tps} tok/s`;
    who.appendChild(s);
  }
}

function msgActions(wrap, m, chat, idx) {
  const row = document.createElement("div");
  row.className = "msg-actions";
  const copy = document.createElement("button");
  copy.className = "btn ghost small-btn";
  copy.textContent = "Copy";
  copy.addEventListener("click", async () => {
    await copyText(m.text || "");
    copy.textContent = "Copied!";
    setTimeout(() => { copy.textContent = "Copy"; }, 1200);
  });
  row.appendChild(copy);
  if (m.role === "user" && !generating) {
    const edit = document.createElement("button");
    edit.className = "btn ghost small-btn";
    edit.textContent = "Edit";
    edit.addEventListener("click", () => startEditMessage(wrap, m, chat, idx));
    row.appendChild(edit);
  }
  // regenerate: only on the final assistant message
  if (m.role === "assistant" && idx === chat.messages.length - 1 && !generating) {
    const regen = document.createElement("button");
    regen.className = "btn ghost small-btn";
    regen.textContent = "Regenerate";
    regen.addEventListener("click", async () => {
      if (generating) return;
      chat.messages.pop();
      renderMessages();
      await generate(chat);
    });
    row.appendChild(regen);
  }
  return row;
}

function startEditMessage(wrap, m, chat, idx) {
  // AnythingLLM-style edit-and-resubmit: saving truncates everything below
  // this message and regenerates from here.
  const bubble = wrap.querySelector(".bubble");
  bubble.textContent = "";
  const ta = document.createElement("textarea");
  ta.className = "edit-textarea";
  ta.value = m.text;
  const actions = document.createElement("div");
  actions.className = "model-actions";
  const save = document.createElement("button");
  save.className = "btn small-btn";
  save.textContent = "Save & resubmit";
  save.addEventListener("click", async () => {
    const v = ta.value.trim();
    if (!v) return;
    if (idx < chat.messages.length - 1 &&
        !confirm("Saving resubmits from here — later messages in this chat are discarded.")) return;
    m.text = v;
    chat.messages.length = idx + 1;   // truncate below
    saveChats(); renderMessages();
    await generate(chat);
  });
  const cancel = document.createElement("button");
  cancel.className = "btn ghost small-btn";
  cancel.textContent = "Cancel";
  cancel.addEventListener("click", renderMessages);
  actions.append(save, cancel);
  bubble.append(ta, actions);
  ta.focus();
  ta.style.height = Math.min(ta.scrollHeight + 4, 300) + "px";
}

function renderMessageInto(wrap, m) {
  const openFolds = captureFolds(wrap);
  const foldScrolls = captureFoldScrolls(wrap);
  const bubble = wrap.querySelector(".bubble");
  if (m.role === "user") {
    bubble.textContent = m.text;
    if (m.files && m.files.length) {
      const files = document.createElement("div");
      files.className = "msg-attachments";
      for (const f of m.files) {
        const chip = document.createElement("span");
        chip.className = "attach-chip";
        if (f.kind === "image" && f.dataurl) {
          const img = document.createElement("img");
          img.src = f.dataurl; img.alt = f.name;
          chip.appendChild(img);
        }
        const nm = document.createElement("span");
        nm.textContent = f.name;
        chip.appendChild(nm);
        files.appendChild(chip);
      }
      wrap.insertBefore(files, bubble);
    }
  } else {
    bubble.textContent = "";
    if (m.browsing && m.browsing.length) {
      bubble.appendChild(renderBrowsing(wrap, m));
    }
    if (m.reasoning) {
      const det = document.createElement("details");
      det.className = "reasoning";
      det.dataset.fold = `r${m.ts || 0}`;
      const sum = document.createElement("summary");
      sum.textContent = "Reasoning";
      const body = document.createElement("div");
      body.className = "r-body";
      body.textContent = m.reasoning;
      det.append(sum, body);
      bubble.appendChild(det);
    }
    const content = document.createElement("div");
    content.innerHTML = renderMarkdown(m.text || "");
    bubble.appendChild(content);
    if (m.error) {
      const err = document.createElement("div");
      err.className = "error-bubble";
      err.textContent = m.error;
      bubble.appendChild(err);
    }
  }
  restoreFolds(wrap, openFolds);
  restoreFoldScrolls(wrap, foldScrolls);
}

function renderMessages() {
  const box = $("chat-messages");
  const openFolds = captureFolds(box);
  const foldScrolls = captureFoldScrolls(box);
  box.textContent = "";
  const chat = activeChat();
  $("chat-empty").hidden = !!(chat && (chat.messages.length || chat.compact_summary));
  if (!chat) { renderCtx(); return; }
  if (chat.compact_summary) {
    const marker = document.createElement("details");
    marker.className = "compact-marker";
    marker.dataset.fold = "compact";
    const sum = document.createElement("summary");
    sum.textContent = `— conversation compacted (${chat.compacted_n || "?"} earlier ` +
                      "messages summarized into context) —";
    const pre = document.createElement("pre");
    pre.textContent = chat.compact_summary;
    marker.append(sum, pre);
    box.appendChild(marker);
  }
  renderCtx();
  chat.messages.forEach((m, idx) => {
    const el = msgEl(m.role);
    renderMessageInto(el, m);
    renderWho(el, m);
    el.appendChild(msgActions(el, m, chat, idx));
    box.appendChild(el);
  });
  restoreFolds(box, openFolds);
  restoreFoldScrolls(box, foldScrolls);
  box.scrollTop = box.scrollHeight;
  renderSharePanel();
}

// ─── chat: attachments ─────────────────────────────────────────────────────

const TEXT_MAX = 512 * 1024;      // 512 KB per text file
const IMAGE_MAX = 8 * 1024 * 1024; // 8 MB per image

$("attach-btn").addEventListener("click", (e) => { e.preventDefault(); $("file-input").click(); });

function currentModelHasVision() {
  const m = modelInfo[chatKey()];
  return !!(m && m.vision);
}

async function extractDocument(file) {
  // Server-side conversion (poppler / docx-xml): binary documents become
  // text, or page images for scanned PDFs when the model can see.
  const fd = new FormData();
  fd.append("file", file);
  const r = await fetch(`/api/extract?vision=${currentModelHasVision() ? 1 : 0}`,
                        { method: "POST", body: fd });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
}

$("file-input").addEventListener("change", async () => {
  for (const file of $("file-input").files) {
    if (file.type.startsWith("image/")) {
      if (!currentModelHasVision()) {
        alert(`${file.name}: the running model (${chatKey() || "none"}) has no vision — ` +
              "start a vision model (e.g. qwen4-uncensored) to send images.");
        continue;
      }
      if (file.size > IMAGE_MAX) { alert(`${file.name}: image too large (max 8 MB)`); continue; }
      const dataurl = await new Promise((res) => {
        const r = new FileReader(); r.onload = () => res(r.result); r.readAsDataURL(file);
      });
      pendingFiles.push({ name: file.name, kind: "image", dataurl, size: file.size });
      renderAttachList();
      continue;
    }
    // peek: real text files inline directly, binaries go through /api/extract
    const head = await file.slice(0, 4096).text();
    if (!head.includes("\u0000") && !/^%PDF/.test(head)) {
      if (file.size > TEXT_MAX) { alert(`${file.name}: file too large (max 512 KB)`); continue; }
      const content = await file.text();
      pendingFiles.push({ name: file.name, kind: "text", content, size: file.size });
      renderAttachList();
      continue;
    }
    try {
      const doc = await extractDocument(file);
      if (doc.kind === "text") {
        pendingFiles.push({ name: `${doc.name} (${doc.note})`, kind: "text",
                            content: doc.content, size: doc.content.length });
      } else {
        doc.images.forEach((dataurl, i) => {
          pendingFiles.push({ name: `${doc.name} p${i + 1}`, kind: "image",
                              dataurl, size: dataurl.length });
        });
      }
    } catch (e) {
      alert(`${file.name}: ${e.message}`);
    }
    renderAttachList();
  }
  $("file-input").value = "";
  renderAttachList();
});

function renderAttachList() {
  const list = $("attach-list");
  list.textContent = "";
  pendingFiles.forEach((f, i) => {
    const chip = document.createElement("span");
    chip.className = "attach-chip";
    if (f.kind === "image") {
      const img = document.createElement("img");
      img.src = f.dataurl; img.alt = f.name;
      chip.appendChild(img);
    }
    const nm = document.createElement("span");
    nm.textContent = `${f.name} (${(f.size / 1024).toFixed(0)} KB)`;
    const x = document.createElement("button");
    x.className = "x"; x.textContent = "✕";
    x.addEventListener("click", () => { pendingFiles.splice(i, 1); renderAttachList(); });
    chip.append(nm, x);
    list.appendChild(chip);
  });
}

// ─── chat: sending / streaming ─────────────────────────────────────────────

function chatSettings() {
  let s = {};
  try { s = JSON.parse(localStorage.getItem(SETTINGS_KEY)) || {}; } catch {}
  return s;
}
function bindSettings() {
  const s = chatSettings();
  $("set-system").value = s.system || "";
  $("set-temperature").value = s.temperature ?? "";
  $("set-max-tokens").value = s.max_tokens ?? "";
  for (const id of ["set-system", "set-temperature", "set-max-tokens"]) {
    $(id).addEventListener("change", () => {
      // merge over existing settings — this must not wipe the Web/Py
      // toggle preferences stored under the same key
      localStorage.setItem(SETTINGS_KEY, JSON.stringify({
        ...chatSettings(),
        system: $("set-system").value || undefined,
        temperature: $("set-temperature").value ? +$("set-temperature").value : undefined,
        max_tokens: $("set-max-tokens").value ? +$("set-max-tokens").value : undefined,
      }));
    });
  }
}

function apiMessages(chat) {
  // Rebuild the OpenAI messages array from stored history. A compacted
  // chat's summary rides in the system message — replays cleanly on every
  // chat template, invisible in the transcript.
  const s = chatSettings();
  const out = [];
  const sysParts = [];
  if (s.system) sysParts.push(s.system);
  if (chat.compact_summary)
    sysParts.push("Summary of the earlier part of this conversation " +
                  "(compacted to free context — treat as established fact):\n" +
                  chat.compact_summary);
  if (sysParts.length) out.push({ role: "system", content: sysParts.join("\n\n") });
  for (const m of chat.messages) {
    if (m.error && !m.text) continue;            // skip failed empty replies
    if (m.role === "assistant") {
      out.push({ role: "assistant", content: m.text });
      continue;
    }
    let text = m.text;
    const images = [];
    for (const f of m.files || []) {
      if (f.kind === "text")
        text += `\n\n\`\`\`${f.name}\n${f.content}\n\`\`\``;
      else if (f.dataurl)
        images.push({ type: "image_url", image_url: { url: f.dataurl } });
    }
    out.push(images.length
      ? { role: "user", content: [{ type: "text", text }, ...images] }
      : { role: "user", content: text });
  }
  return out;
}

async function sendMessage() {
  const input = $("chat-input");
  const text = input.value.trim();
  if (generating || (!text && !pendingFiles.length)) return;
  if (!chatKey()) { alert("No model is running — start one from the Manage tab."); return; }
  if (!activeChat()) newChat();
  const chat = activeChat();

  const userMsg = { role: "user", text, files: pendingFiles, ts: Date.now() };
  chat.messages.push(userMsg);
  if (chat.title === "New chat" && !chat.renamed && text)
    chat.title = text.slice(0, 42) + (text.length > 42 ? "…" : "");
  pendingFiles = [];
  input.value = ""; input.style.height = "auto";
  renderAttachList(); renderConvList(); renderMessages();
  await generate(chat);
}

async function generate(chat) {
  const s = chatSettings();
  const assistantMsg = { role: "assistant", text: "", reasoning: "",
                         ts: Date.now(), model: chatKey() };
  chat.messages.push(assistantMsg);
  const el = msgEl("assistant", true);
  renderWho(el, assistantMsg);
  $("chat-messages").appendChild(el);
  $("chat-empty").hidden = true;
  let usageTokens = 0;      // accumulated across browsing rounds
  let lastPromptTokens = 0; // final round's prompt size = live context use
  let firstDeltaAt = 0;

  generating = true;
  genAbort = new AbortController();
  $("send-btn").hidden = true;
  $("stop-gen-btn").hidden = false;

  const box = $("chat-messages");
  const nearBottom = () => box.scrollHeight - box.scrollTop - box.clientHeight < 120;

  try {
    const resp = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: genAbort.signal,
      body: JSON.stringify({
        model: nodes.length > 1 ? chatKey() : "default",
        stream: true,
        browsing: browsingEnabled(),
        python: pyEnabled(),
        // history minus the empty assistant placeholder just appended
        messages: apiMessages({ ...chat, messages: chat.messages.slice(0, -1) }),
        max_tokens: s.max_tokens || 16384,
        stream_options: { include_usage: true },
        ...(s.temperature !== undefined ? { temperature: s.temperature } : {}),
      }),
    });
    if (!resp.ok) {
      let msg = `HTTP ${resp.status}`;
      try { msg = (await resp.json()).error.message; } catch {}
      throw new Error(msg);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    let lastDraw = 0;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop();
      let browsingChanged = false;
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (data === "[DONE]") continue;
        let obj;
        try { obj = JSON.parse(data); } catch { continue; }
        if (obj.browsing) {
          (assistantMsg.browsing ??= []).push(obj.browsing);
          browsingChanged = true;
          continue;
        }
        if (obj.error && obj.error.message) {
          assistantMsg.error = obj.error.message;
          continue;
        }
        if (obj.usage && obj.usage.completion_tokens)
          usageTokens += obj.usage.completion_tokens;
        if (obj.usage && obj.usage.prompt_tokens)
          lastPromptTokens = obj.usage.prompt_tokens;
        const delta = obj.choices && obj.choices[0] && obj.choices[0].delta;
        if (!delta) continue;
        if (!firstDeltaAt) firstDeltaAt = performance.now();
        if (delta.content) assistantMsg.text += delta.content;
        // field renamed across vLLM versions — accept both
        const r = delta.reasoning_content ?? delta.reasoning;
        if (r) assistantMsg.reasoning += r;
      }
      if (browsingChanged) {   // activity rows render immediately, unthrottled
        const stick = nearBottom();
        renderMessageInto(el, assistantMsg);
        if (stick) box.scrollTop = box.scrollHeight;
        lastDraw = performance.now();
      }
      const now = performance.now();
      if (now - lastDraw > 80) {   // throttle re-renders during fast streams
        lastDraw = now;
        const stick = nearBottom();
        renderMessageInto(el, assistantMsg);
        if (stick) box.scrollTop = box.scrollHeight;
      }
      if (chat.share && chat.share.live) pushShare(chat);  // self-throttled
    }
  } catch (e) {
    if (e.name !== "AbortError")
      assistantMsg.error = `Generation failed: ${e.message}`;
  } finally {
    generating = false;
    genAbort = null;
    $("send-btn").hidden = false;
    $("stop-gen-btn").hidden = true;
    if (usageTokens && firstDeltaAt) {
      const dur = (performance.now() - firstDeltaAt) / 1000;
      assistantMsg.stats = { tokens: usageTokens,
                             tps: +(usageTokens / Math.max(dur, 0.1)).toFixed(1) };
    }
    if (lastPromptTokens)   // next turn starts from prompt + this reply
      chat.ctx_used = lastPromptTokens + usageTokens;
    saveChats();
    renderMessages();   // full re-render attaches meta + action buttons
    renderCtx();
    pushShare(chat, true);
  }
}

// ─── web browsing toggle ───────────────────────────────────────────────────

function browsingEnabled() {
  return browsingAvailable && chatSettings().browsing !== false;
}

function renderBrowseToggle() {
  const btn = $("browse-toggle");
  btn.disabled = !browsingAvailable;
  btn.title = browsingAvailable
    ? "Let the model search and read the web (obscura)"
    : "Web browsing unavailable — obscura image not pulled (see run-ui.sh)";
  btn.setAttribute("aria-pressed", String(browsingEnabled()));
  btn.classList.toggle("toggled-on", browsingEnabled());
}

$("browse-toggle").addEventListener("click", () => {
  const s = chatSettings();
  s.browsing = !(s.browsing !== false);
  localStorage.setItem(SETTINGS_KEY, JSON.stringify(s));
  renderBrowseToggle();
});

function pyEnabled() {
  return pythonAvailable && chatSettings().python !== false;
}

function renderPyToggle() {
  const btn = $("py-toggle");
  btn.disabled = !pythonAvailable;
  btn.title = pythonAvailable
    ? "Let the model run Python in a sandbox (numpy, pandas, matplotlib…)"
    : "Python sandbox unavailable — image not built (see run-ui.sh)";
  btn.setAttribute("aria-pressed", String(pyEnabled()));
  btn.classList.toggle("toggled-on", pyEnabled());
}

$("py-toggle").addEventListener("click", () => {
  const s = chatSettings();
  s.python = !(s.python !== false);
  localStorage.setItem(SETTINGS_KEY, JSON.stringify(s));
  renderPyToggle();
});

// ─── context meter + compact ───────────────────────────────────────────────

function renderCtx() {
  const chat = activeChat();
  const used = chat && chat.ctx_used;
  const fill = $("ctx-fill");
  const label = $("ctx-label");
  $("compact-btn").disabled = generating || !chat || !chat.messages.length || !chatKey();
  if (!used || !ctxWindow) {
    fill.style.width = "0%";
    label.textContent = ctxWindow ? `ctx — / ${fmtCtx(ctxWindow)}` : "ctx —";
    return;
  }
  const pct = Math.min(100, (used / ctxWindow) * 100);
  fill.style.width = pct.toFixed(1) + "%";
  fill.classList.toggle("hot", pct > 85);
  label.textContent = `ctx ${used.toLocaleString()} / ${fmtCtx(ctxWindow)} · ${pct.toFixed(1)}%`;
}

// ─── share ─────────────────────────────────────────────────────────────────
// A share is a server-side copy of the chat under an unguessable URL. The
// viewer only gets what it renders: debug logs, stdout and text-file
// contents are stripped here before anything leaves the browser.

let lastSharePush = 0;

function shareSanitize(chat) {
  return chat.messages.map((m) => ({
    role: m.role, text: m.text || "", reasoning: m.reasoning || undefined,
    model: m.model, ts: m.ts, stats: m.stats,
    files: (m.files || []).map((f) => ({
      name: f.name, kind: f.kind,
      dataurl: f.kind === "image" ? f.dataurl : undefined,
    })),
    browsing: (m.browsing || []).map((b) =>
      b.event === "tool_start"
        ? { event: b.event, tool: b.tool, args: b.args }
        : b.event === "tool_result"
          ? { event: b.event, tool: b.tool, ok: b.ok, preview: b.preview,
              duration: b.duration, images: b.images }
          : { event: b.event, message: b.message }),
  }));
}

async function pushShare(chat, force = false) {
  if (!chat || !chat.share) return;
  const now = Date.now();
  if (!force && now - lastSharePush < 2500) return;
  lastSharePush = now;
  try {
    await fetch(`/api/share/${chat.share.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: chat.title, live: chat.share.live,
                             messages: shareSanitize(chat) }),
    });
  } catch { /* transient — next push retries */ }
}

function renderSharePanel() {
  const chat = activeChat();
  const panel = $("share-panel");
  if (panel.hidden) return;
  const share = chat && chat.share;
  $("share-url").textContent = share ? share.url : "no link yet — create one below";
  $("share-copy").disabled = !share;
  $("share-create").hidden = !!share;
  $("share-revoke").hidden = !share;
  $("share-live").checked = share ? !!share.live : false;
}

$("share-btn").addEventListener("click", () => {
  const panel = $("share-panel");
  panel.hidden = !panel.hidden;
  renderSharePanel();
});

$("share-create").addEventListener("click", async () => {
  const chat = activeChat();
  if (!chat) return;
  try {
    const r = await api("/api/share", {
      method: "POST",
      body: JSON.stringify({ title: chat.title, live: $("share-live").checked,
                             messages: shareSanitize(chat) }),
    });
    chat.share = { id: r.id, url: r.url, live: r.live };
    saveChats(); renderSharePanel();
  } catch (e) {
    alert(`Share failed: ${e.message}`);
  }
});

$("share-live").addEventListener("change", async () => {
  const chat = activeChat();
  if (!chat || !chat.share) return;
  chat.share.live = $("share-live").checked;
  saveChats();
  await pushShare(chat, true);
});

$("share-copy").addEventListener("click", async () => {
  const chat = activeChat();
  if (chat && chat.share) {
    await copyText(chat.share.url);
    $("share-copy").textContent = "Copied!";
    setTimeout(() => { $("share-copy").textContent = "Copy"; }, 1200);
  }
});

$("share-revoke").addEventListener("click", async () => {
  const chat = activeChat();
  if (!chat || !chat.share) return;
  if (!confirm("Stop sharing? The link stops working immediately.")) return;
  try { await fetch(`/api/share/${chat.share.id}`, { method: "DELETE" }); } catch {}
  delete chat.share;
  saveChats(); renderSharePanel();
});

const COMPACT_PROMPT =
  "Summarize this entire conversation compactly for use as continuation " +
  "context. Preserve every fact, decision, number, code snippet, open " +
  "question and constraint needed to seamlessly continue. Output ONLY the " +
  "summary, no preamble. /no_think";

$("compact-btn").addEventListener("click", async () => {
  const chat = activeChat();
  if (!chat || !chat.messages.length || generating) return;
  if (!confirm("Compact this conversation? Messages are replaced by a model-" +
               "written summary that stays in context (a copy remains viewable).")) return;
  const btn = $("compact-btn");
  btn.disabled = true;
  btn.textContent = "Compacting…";
  try {
    const r = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model: nodes.length > 1 ? chatKey() : "default", stream: false, max_tokens: 4000,
        browsing: false, python: false, temperature: 0.3,
        messages: [...apiMessages(chat), { role: "user", content: COMPACT_PROMPT }],
      }),
    });
    if (!r.ok) throw new Error((await r.json()).error?.message || r.statusText);
    const d = await r.json();
    const summary = (d.choices[0].message.content || "").trim();
    if (!summary) throw new Error("model returned an empty summary");
    chat.compact_summary = summary;   // replaces any previous summary too
    chat.compacted_n = (chat.compacted_n || 0) + chat.messages.length;
    chat.messages = [];
    chat.ctx_used = null;             // repopulated on the next exchange
    saveChats(); renderMessages(); renderCtx();
  } catch (e) {
    alert(`Compaction failed: ${e.message}`);
  } finally {
    btn.textContent = "Compact";
    renderCtx();
  }
});

function renderBrowsing(wrap, m) {
  // activity block above the assistant content: one row per tool call,
  // spinner while a start has no matching result, expandable debug logs.
  // Everything is set via textContent — fetched data never becomes HTML.
  const box = document.createElement("div");
  box.className = "browse-activity";
  const events = m.browsing || [];
  const starts = events.filter((e) => e.event === "tool_start");
  const results = events.filter((e) => e.event === "tool_result");
  starts.forEach((e, i) => {
    const row = document.createElement("div");
    row.className = "browse-row";
    const what = document.createElement("span");
    what.className = "browse-what";
    what.textContent = e.tool === "web_search"
      ? `Searched: ${e.args.query ?? ""}`
      : e.tool === "run_python"
        ? "Ran Python"
        : `Fetched: ${e.args.url ?? ""}`;
    row.appendChild(what);
    const res = results[i];
    const status = document.createElement("span");
    status.className = "browse-status";
    if (!res) {
      status.textContent = "…";
      status.classList.add("busy");
    } else {
      status.textContent = res.ok
        ? `${res.preview}${res.duration ? ` · ${res.duration}s` : ""}`
        : `failed: ${res.preview}`;
      if (!res.ok) status.classList.add("bad");
    }
    row.appendChild(status);
    box.appendChild(row);
    if (e.tool === "run_python") {
      // per-run fold: the code that ran + its stdout
      const det = document.createElement("details");
      det.className = "browse-debug";
      det.dataset.fold = `c${m.ts || 0}-${i}`;
      const sum = document.createElement("summary");
      sum.textContent = "Code & output";
      det.appendChild(sum);
      const codePre = document.createElement("pre");
      codePre.className = "log small";
      codePre.textContent = e.args.code ?? "";
      det.appendChild(codePre);
      if (res && res.stdout) {
        const outPre = document.createElement("pre");
        outPre.className = "log small";
        outPre.textContent = res.stdout;
        det.appendChild(outPre);
      }
      box.appendChild(det);
    }
    if (res && res.images && res.images.length) {
      const figs = document.createElement("div");
      figs.className = "browse-figures";
      for (const src of res.images) {
        if (!/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(src)) continue;
        const img = document.createElement("img");
        img.src = src;
        img.alt = "generated figure";
        figs.appendChild(img);
      }
      box.appendChild(figs);
    }
  });
  for (const e of events.filter((ev) => ev.event === "error")) {
    const row = document.createElement("div");
    row.className = "browse-row browse-error";
    row.textContent = e.message;
    box.appendChild(row);
  }
  const debugLines = results.flatMap((r) => r.debug || []);
  if (debugLines.length) {
    const det = document.createElement("details");
    det.className = "browse-debug";
    det.dataset.fold = `d${m.ts || 0}`;
    const sum = document.createElement("summary");
    sum.textContent = `Browsing debug log (${debugLines.length} lines)`;
    const pre = document.createElement("pre");
    pre.className = "log small";
    pre.textContent = debugLines.join("\n");
    det.append(sum, pre);
    box.appendChild(det);
  }
  return box;
}

$("send-btn").addEventListener("click", sendMessage);
$("stop-gen-btn").addEventListener("click", () => genAbort && genAbort.abort());
$("new-chat-btn").addEventListener("click", newChat);

// shell-style input history: Up recalls previous messages of this chat
// (only from the very start of the input, so multiline editing keeps its
// normal cursor behavior), Down walks back toward the unsent draft.
let histIdx = -1;
let histDraft = "";

function histList() {
  const chat = activeChat();
  return chat ? chat.messages.filter((m) => m.role === "user").map((m) => m.text) : [];
}

function histSet(input, value) {
  input.value = value;
  input.setSelectionRange(value.length, value.length);
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 200) + "px";
}

$("chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    histIdx = -1;
    sendMessage();
    return;
  }
  const input = e.target;
  const atStart = input.selectionStart === 0 && input.selectionEnd === 0;
  if (e.key === "ArrowUp" && (atStart || input.value === "")) {
    const hist = histList();
    if (!hist.length) return;
    e.preventDefault();
    if (histIdx === -1) histDraft = input.value;
    if (histIdx < hist.length - 1) histIdx++;
    histSet(input, hist[hist.length - 1 - histIdx]);
  } else if (e.key === "ArrowDown" && histIdx !== -1 && atStart) {
    const hist = histList();
    e.preventDefault();
    histIdx--;
    histSet(input, histIdx === -1 ? histDraft : hist[hist.length - 1 - histIdx]);
  }
});
$("chat-input").addEventListener("input", (e) => {
  histIdx = -1;
  e.target.style.height = "auto";
  e.target.style.height = Math.min(e.target.scrollHeight, 200) + "px";
});

// ─── boot ──────────────────────────────────────────────────────────────────

(async () => {
  try {
    await api("/api/state");   // session check
    showMain();
  } catch {
    showLogin();
  }
})();
