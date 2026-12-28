// qwen-harness deck
// Obsidian-style force-directed execution graph + plain-language inspector.

"use strict";

/* ---------- DOM ---------- */
const $ = (id) => document.getElementById(id);
const sidebar = $("sidebar");
const sidebarToggle = $("sidebar-toggle");
const sidebarShow = $("sidebar-show");
const launchForm = $("launch-form");
const runsEl = $("runs");
const graphEl = $("graph");
const graphCount = $("graph-count");
const emptyState = $("empty-state");
const nowChip = $("now-chip");
const nowText = $("now-text");
const mSteps = $("m-steps");
const mSessions = $("m-sessions");
const mTools = $("m-tools");
const mTokens = $("m-tokens");
const inspector = $("inspector");
const inspectorEmpty = $("inspector-empty");
const inspDot = $("insp-dot");
const inspTitle = $("insp-title");
const inspSub = $("insp-sub");
const inspPlain = $("insp-plain");
const inspIn = $("insp-in");
const inspOut = $("insp-out");
const inspRaw = $("insp-raw");
const chartsEl = $("charts");
const chartsEmpty = $("charts-empty");
const filesEl = $("files");
const filesEmpty = $("files-empty");
const finalReport = $("final-report");
const gcIn = $("gc-in");
const gcOut = $("gc-out");
const gcFit = $("gc-fit");
const gcReset = $("gc-reset");
const gcZoom = $("gc-zoom");

/* ---------- Event meaning (plain language) ---------- */
const KIND_META = {
  "trigger":          { label: "Launch",           color: "var(--accent)",  plain: (e) => `You pressed Launch at ${new Date(e.ts).toLocaleTimeString()}. The task was sent to the backend.` },
  "trigger.accepted": { label: "Run accepted",     color: "var(--accent)",  plain: (e) => `The backend accepted the request and created run ${e.run_id}.` },
  "job.start":        { label: "Job starting",     color: "var(--accent)",  plain: (e) => `Job ${e.run_id} is starting with model "${e.model}" and ${(e.tasks||[]).length} task(s).` },
  "registry.loaded":  { label: "Tools & skills",   color: "var(--violet)",  plain: (e) => `Loaded ${(e.tools||[]).length} tool(s) and ${(e.skills||[]).length} skill(s).` },
  "llm.connect":      { label: "Model connected",  color: "var(--violet)",  plain: (e) => `Connecting to the model at ${e.base_url} (timeout ${e.timeout_seconds}s).` },
  "state.ready":      { label: "Task tracker",     color: "var(--muted)",   plain: () => "The task tracker (SQLite) is ready." },
  "memory.ready":     { label: "Memory online",    color: "var(--muted)",   plain: () => "The lessons memory is ready for recall." },
  "tasks.queued":     { label: "Tasks queued",     color: "var(--accent)",  plain: (e) => `${e.count} task(s) queued for the agent.` },
  "graph.step":       { label: (e) => `Phase: ${e.node}`, color: "var(--muted)", plain: (e) => `Workflow phase: ${e.node}.` },
  "task.closed":      { label: (e) => e.passed ? "Task passed" : "Task closed", color: (e) => e.passed ? "var(--radiant)" : "var(--ember)", plain: (e) => `Task #${e.task_id} ended (${e.passed ? "passed" : "not passed"}) after ${e.steps} step(s).` },
  "job.end":          { label: "Job done",         color: "var(--radiant)", plain: () => "The whole job finished." },
  "session.start":    { label: "New session",      color: "var(--accent)",  plain: (e) => `A new work session started.${e.tools ? " Tools available: " + (e.tools || []).join(", ") + "." : ""}` },
  "llm.call.start":   { label: "Thinking…",        color: "var(--violet)",  plain: (e) => `The AI is thinking about step ${e.step ?? "?"}.` },
  "llm.call.end":     { label: "Replied",          color: "var(--violet)",  plain: (e) => { const tc = (e.tool_calls || []).length; return tc ? `The AI replied and decided to use ${tc} tool${tc===1?"":"s"}.` : `The AI replied with its answer.`; } },
  "tool.call.start":  { label: (e) => `Running: ${e.tool || "tool"}`, color: "var(--pink)",    plain: (e) => `The AI is using the "${e.tool}" tool.` },
  "tool.call.end":    { label: (e) => `${e.tool || "tool"} result`,   color: "var(--pink)",    plain: (e) => e.ok === false ? `The "${e.tool}" tool failed.` : `The "${e.tool}" tool finished and returned ${e.output_chars ?? 0} characters.` },
  "verdict.pass":     { label: "Task complete",    color: "var(--radiant)", plain: () => "The task was verified as complete." },
  "verdict.fail":     { label: "Will retry",       color: "var(--ember)",   plain: () => "The result didn't pass verification — the AI will try again." },
  "reflection.saved": { label: "Lesson saved",     color: "var(--radiant)", plain: (e) => `The AI wrote down a lesson for next time${e.scope ? " (scope: " + e.scope + ")" : ""}.` },
  "shrink.compact":   { label: "Memory compacted", color: "var(--mixed)",   plain: () => "Memory was summarised to free context space." },
  "shrink.mask":      { label: "Memory masked",    color: "var(--mixed)",   plain: () => "Old tool results were hidden to save space." },
  "shrink.reset":     { label: "Memory reset",     color: "var(--mixed)",   plain: () => "Memory was reset and the agent restarted mid-task." },
  "checkpoint.save":  { label: "Checkpoint",       color: "var(--muted)",   plain: () => "Progress saved. The run can resume from here." },
  "session.end":      { label: "Session done",     color: "var(--accent)",  plain: () => "This session ended." },
  "job.finished":     { label: "All done",         color: "var(--radiant)", plain: (e) => e.error ? `The run ended with an error: ${e.error}` : "The whole job finished." },
  "error":            { label: "Error",            color: "var(--ember)",   plain: (e) => `Error: ${e.message || "something failed"}.` },
};
function kindMeta(kind, event){
  const base = KIND_META[kind] || { label: kind, color: "var(--muted)", plain: () => "An event happened." };
  return {
    label: typeof base.label === "function" ? base.label(event) : base.label,
    color: typeof base.color === "function" ? base.color(event) : base.color,
    plain: base.plain(event),
  };
}

/* ---------- Model ---------- */
const state = {
  runId: null,
  evtSource: null,
  nodes: [],
  edges: [],
  nodeIndex: new Map(),
  lastInSession: null,
  lastLlmInStep: null,
  selectedId: null,
  metrics: { steps: 0, sessions: 0, tools: 0, tokens: 0 },
  transform: { x: 0, y: 0, k: 1 },
};

/* ---------- Force sim ---------- */
const SIM = { repel: 2200, spring: 0.03, rest: 70, gravity: 0.008, damping: 0.78 };
let viewW = 800, viewH = 500;
function fitViewport(){
  const r = graphEl.getBoundingClientRect();
  viewW = Math.max(400, r.width);
  viewH = Math.max(300, r.height);
  graphEl.setAttribute("viewBox", `0 0 ${viewW} ${viewH}`);
}
fitViewport();
window.addEventListener("resize", () => { fitViewport(); render(); });

function tick(){
  const nodes = state.nodes;
  const edges = state.edges;
  const n = nodes.length;
  for (let i = 0; i < n; i++){ nodes[i].ax = 0; nodes[i].ay = 0; }
  // Repulsion
  for (let i = 0; i < n; i++){
    for (let j = i + 1; j < n; j++){
      let dx = nodes[j].x - nodes[i].x;
      let dy = nodes[j].y - nodes[i].y;
      let d2 = dx*dx + dy*dy;
      if (d2 < 0.01) { dx = Math.random()-0.5; dy = Math.random()-0.5; d2 = 0.01; }
      const d = Math.sqrt(d2);
      const f = SIM.repel / d2;
      const fx = (f * dx) / d;
      const fy = (f * dy) / d;
      nodes[i].ax -= fx; nodes[i].ay -= fy;
      nodes[j].ax += fx; nodes[j].ay += fy;
    }
  }
  // Spring attraction along edges
  for (const e of edges){
    const a = state.nodeIndex.get(e.source);
    const b = state.nodeIndex.get(e.target);
    if (a === undefined || b === undefined) continue;
    const na = nodes[a], nb = nodes[b];
    const dx = nb.x - na.x, dy = nb.y - na.y;
    const d = Math.sqrt(dx*dx + dy*dy) + 0.001;
    const f = SIM.spring * (d - SIM.rest);
    const fx = f * dx / d, fy = f * dy / d;
    na.ax += fx; na.ay += fy;
    nb.ax -= fx; nb.ay -= fy;
  }
  // Gravity toward centre
  const cx = viewW / 2, cy = viewH / 2;
  for (const node of nodes){
    node.ax += (cx - node.x) * SIM.gravity;
    node.ay += (cy - node.y) * SIM.gravity;
  }
  // Integrate
  for (const node of nodes){
    if (node.pinned) continue;
    node.vx = (node.vx + node.ax) * SIM.damping;
    node.vy = (node.vy + node.ay) * SIM.damping;
    node.x += node.vx;
    node.y += node.vy;
  }
}

/* ---------- Graph building ---------- */
function addEvent(obj){
  const id = `n${state.nodes.length}`;
  const kind = obj.kind || "event";
  const meta = kindMeta(kind, obj);
  const parentId = _pickParent(kind, obj);
  const parent = parentId ? state.nodes[state.nodeIndex.get(parentId)] : null;
  const seed = _seedPosition(parent);
  const node = {
    id,
    kind,
    label: meta.label,
    color: meta.color,
    plain: meta.plain,
    event: obj,
    x: seed.x, y: seed.y, vx: 0, vy: 0, ax: 0, ay: 0,
    radius: _radius(kind),
    pinned: false,
    createdAt: Date.now(),
  };
  state.nodes.push(node);
  state.nodeIndex.set(id, state.nodes.length - 1);
  if (parentId) state.edges.push({ source: parentId, target: id });
  if (kind.startsWith("session")) state.lastInSession = id;
  else if (kind.startsWith("llm.")) { state.lastLlmInStep = id; state.lastInSession = id; }
  else state.lastInSession = id;
  render();
  updateMetrics(obj, kind);
  updateNowBanner(kind, obj);
  if (kind === "job.finished") updateFinalReport(obj);
  if (kind === "tool.call.end" && obj.tool === "make_chart") refreshArtifacts();
}

function _pickParent(kind, obj){
  if (kind === "session.start") return null;
  if (kind.startsWith("tool.call") && state.lastLlmInStep) return state.lastLlmInStep;
  return state.lastInSession;
}
function _seedPosition(parent){
  if (!parent) return { x: viewW/2 + (Math.random()-0.5)*40, y: viewH/2 + (Math.random()-0.5)*40 };
  const angle = Math.random() * Math.PI * 2;
  const r = 30 + Math.random()*20;
  return { x: parent.x + Math.cos(angle)*r, y: parent.y + Math.sin(angle)*r };
}
function _radius(kind){
  if (kind === "trigger" || kind === "trigger.accepted") return 14;
  if (kind === "job.start" || kind === "job.end" || kind === "job.finished") return 14;
  if (kind === "task.closed" || kind === "tasks.queued") return 12;
  if (kind.startsWith("session")) return 13;
  if (kind.startsWith("llm.")) return 11;
  if (kind.startsWith("tool.")) return 10;
  if (kind.startsWith("reflection")) return 10;
  if (kind.startsWith("verdict")) return 10;
  if (kind === "registry.loaded" || kind === "llm.connect") return 9;
  return 7;
}

function updateMetrics(obj, kind){
  if (kind === "session.start") state.metrics.sessions += 1;
  if (kind === "llm.call.end"){
    state.metrics.steps = Math.max(state.metrics.steps, (obj.step ?? 0) + 1);
    state.metrics.tokens = (obj.prompt_tokens || 0) + (obj.completion_tokens || 0);
  }
  if (kind === "tool.call.end") state.metrics.tools += 1;
  mSessions.textContent = state.metrics.sessions;
  mSteps.textContent = state.metrics.steps;
  mTools.textContent = state.metrics.tools;
  mTokens.textContent = state.metrics.tokens.toLocaleString();
  graphCount.textContent = `${state.nodes.length} event${state.nodes.length===1?"":"s"}`;
}

function updateNowBanner(kind, obj){
  const map = {
    "session.start":   ["running",  "A new session started."],
    "llm.call.start":  ["thinking", "The AI is thinking…"],
    "llm.call.end":    ["running",  (obj.tool_calls||[]).length ? "The AI chose to use a tool." : "The AI replied."],
    "tool.call.start": ["tool",     `The AI is running the "${obj.tool}" tool.`],
    "tool.call.end":   ["running",  `"${obj.tool}" finished.`],
    "verdict.pass":    ["done",     "Task verified as complete."],
    "verdict.fail":    ["running",  "Verification failed — retrying."],
    "job.finished":    [obj.error ? "error" : "done", obj.error ? `Error: ${obj.error}` : "All done."],
  };
  if (map[kind]){
    nowChip.dataset.state = map[kind][0];
    nowChip.textContent = map[kind][0];
    nowText.textContent = map[kind][1];
  }
}

function updateFinalReport(obj){
  if (obj.error){ finalReport.textContent = "ERROR: " + obj.error; return; }
  if (obj.report){ finalReport.textContent = typeof obj.report === "string" ? obj.report : JSON.stringify(obj.report, null, 2); }
}

/* ---------- Rendering ---------- */
const NS = "http://www.w3.org/2000/svg";
let rootG = null;
let simRunning = false;
function ensureSvg(){
  if (rootG) return;
  const defs = document.createElementNS(NS, "defs");
  defs.innerHTML = `
    <filter id="glow" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="2" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>`;
  graphEl.appendChild(defs);
  rootG = document.createElementNS(NS, "g");
  rootG.setAttribute("class", "root");
  graphEl.appendChild(rootG);
  graphEl.innerHTML = graphEl.innerHTML; // force reparse so childNodes are live
  rootG = graphEl.querySelector("g.root");
  attachPanZoom();
  startLoop();
}

function startLoop(){
  if (simRunning) return;
  simRunning = true;
  const loop = () => { if (state.nodes.length) tick(); render(); requestAnimationFrame(loop); };
  requestAnimationFrame(loop);
}

function render(){
  ensureSvg();
  rootG.setAttribute("transform", `translate(${state.transform.x},${state.transform.y}) scale(${state.transform.k})`);
  // We rebuild the DOM only when counts change; otherwise update attributes.
  const existing = rootG.querySelectorAll(".edge, .node-group");
  if (existing.length !== state.nodes.length + state.edges.length){ _rebuildSvg(); }
  _updateSvg();
  emptyState.classList.toggle("hidden", state.nodes.length > 0);
}

function _rebuildSvg(){
  // Draw edges first (so nodes are on top).
  while (rootG.firstChild) rootG.removeChild(rootG.firstChild);
  for (const e of state.edges){
    const line = document.createElementNS(NS, "line");
    line.setAttribute("class", "edge");
    line.dataset.source = e.source;
    line.dataset.target = e.target;
    rootG.appendChild(line);
  }
  for (const n of state.nodes){
    const g = document.createElementNS(NS, "g");
    g.setAttribute("class", "node-group");
    g.dataset.id = n.id;
    const circle = document.createElementNS(NS, "circle");
    circle.setAttribute("class", "node");
    circle.setAttribute("r", n.radius);
    circle.setAttribute("fill", n.color);
    circle.setAttribute("stroke", n.color);
    circle.setAttribute("fill-opacity", "0.2");
    circle.setAttribute("filter", "url(#glow)");
    g.appendChild(circle);
    const label = document.createElementNS(NS, "text");
    label.setAttribute("class", "node-label");
    label.setAttribute("dy", n.radius + 12);
    label.textContent = n.label;
    g.appendChild(label);
    g.addEventListener("click", (ev) => { ev.stopPropagation(); selectNode(n.id); });
    g.addEventListener("mousedown", (ev) => startNodeDrag(ev, n));
    rootG.appendChild(g);
  }
}

function _updateSvg(){
  const edges = rootG.querySelectorAll(".edge");
  for (const line of edges){
    const a = state.nodes[state.nodeIndex.get(line.dataset.source)];
    const b = state.nodes[state.nodeIndex.get(line.dataset.target)];
    if (!a || !b) continue;
    line.setAttribute("x1", a.x);
    line.setAttribute("y1", a.y);
    line.setAttribute("x2", b.x);
    line.setAttribute("y2", b.y);
  }
  const groups = rootG.querySelectorAll(".node-group");
  for (const g of groups){
    const n = state.nodes[state.nodeIndex.get(g.dataset.id)];
    if (!n) continue;
    g.setAttribute("transform", `translate(${n.x},${n.y})`);
    const circle = g.querySelector(".node");
    circle.classList.toggle("selected", state.selectedId === n.id);
    // Last node pulses to show "current".
    const isLast = (n.id === state.nodes[state.nodes.length-1]?.id);
    circle.classList.toggle("active-pulse", isLast);
  }
}

/* ---------- Interaction ---------- */
function updateZoomLabel(){ gcZoom.textContent = `${Math.round(state.transform.k * 100)}%`; }
function zoomAroundCentre(factor){
  const cx = viewW / 2, cy = viewH / 2;
  const newK = Math.max(0.15, Math.min(4, state.transform.k * factor));
  state.transform.x = cx - (cx - state.transform.x) * (newK / state.transform.k);
  state.transform.y = cy - (cy - state.transform.y) * (newK / state.transform.k);
  state.transform.k = newK;
  updateZoomLabel();
}
function fitToView(){
  if (!state.nodes.length){ state.transform = { x: 0, y: 0, k: 1 }; updateZoomLabel(); return; }
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const n of state.nodes){
    minX = Math.min(minX, n.x - n.radius - 30);
    minY = Math.min(minY, n.y - n.radius - 30);
    maxX = Math.max(maxX, n.x + n.radius + 30);
    maxY = Math.max(maxY, n.y + n.radius + 30);
  }
  const w = maxX - minX, h = maxY - minY;
  const k = Math.max(0.15, Math.min(2.5, Math.min(viewW / w, viewH / h)));
  state.transform.k = k;
  state.transform.x = (viewW - w * k) / 2 - minX * k;
  state.transform.y = (viewH - h * k) / 2 - minY * k;
  updateZoomLabel();
}
function resetView(){ state.transform = { x: 0, y: 0, k: 1 }; updateZoomLabel(); }
gcIn.addEventListener("click", () => zoomAroundCentre(1.25));
gcOut.addEventListener("click", () => zoomAroundCentre(1/1.25));
gcFit.addEventListener("click", fitToView);
gcReset.addEventListener("click", resetView);

function attachPanZoom(){
  let dragging = false;
  let last = null;
  graphEl.addEventListener("mousedown", (ev) => {
    if (ev.target.closest(".node-group")) return;
    dragging = true; last = { x: ev.clientX, y: ev.clientY };
    graphEl.classList.add("dragging");
  });
  window.addEventListener("mousemove", (ev) => {
    if (!dragging) return;
    const dx = ev.clientX - last.x, dy = ev.clientY - last.y;
    last = { x: ev.clientX, y: ev.clientY };
    state.transform.x += dx; state.transform.y += dy;
  });
  window.addEventListener("mouseup", () => { dragging = false; graphEl.classList.remove("dragging"); });
  graphEl.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const k = Math.pow(1.0012, -ev.deltaY);
    const rect = graphEl.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const my = ev.clientY - rect.top;
    const newK = Math.max(0.2, Math.min(3, state.transform.k * k));
    state.transform.x = mx - (mx - state.transform.x) * (newK / state.transform.k);
    state.transform.y = my - (my - state.transform.y) * (newK / state.transform.k);
    state.transform.k = newK;
    updateZoomLabel();
  }, { passive: false });
  graphEl.addEventListener("click", (ev) => { if (!ev.target.closest(".node-group")) selectNode(null); });
}

function startNodeDrag(ev, node){
  ev.stopPropagation();
  ev.preventDefault();
  node.pinned = true;
  const rect = graphEl.getBoundingClientRect();
  const toSvg = (cx, cy) => {
    const sx = (cx - rect.left - state.transform.x) / state.transform.k;
    const sy = (cy - rect.top - state.transform.y) / state.transform.k;
    return { x: sx, y: sy };
  };
  function onMove(e){ const p = toSvg(e.clientX, e.clientY); node.x = p.x; node.y = p.y; node.vx = node.vy = 0; }
  function onUp(){ window.removeEventListener("mousemove", onMove); window.removeEventListener("mouseup", onUp); }
  window.addEventListener("mousemove", onMove);
  window.addEventListener("mouseup", onUp);
}

/* ---------- Inspector ---------- */
function selectNode(id){
  state.selectedId = id;
  if (!id){ inspector.hidden = true; inspectorEmpty.hidden = false; return; }
  const node = state.nodes[state.nodeIndex.get(id)];
  if (!node) return;
  inspectorEmpty.hidden = true;
  inspector.hidden = false;
  inspDot.style.background = node.color;
  inspDot.style.color = node.color;
  inspTitle.textContent = node.label;
  inspSub.textContent = `${node.event.kind}${node.event.step!==undefined?" · step "+node.event.step:""}${node.event.ts?" · "+node.event.ts.replace("T"," ").split(".")[0]:""}`;
  inspPlain.textContent = node.plain;
  inspIn.textContent = _formatInputs(node.event);
  inspOut.textContent = _formatOutputs(node.event);
  inspRaw.textContent = JSON.stringify(node.event, null, 2);
  activateTab("inspect");
}

function _formatInputs(e){
  const kind = e.kind;
  if (kind === "session.start") return `Brief given to the AI:\n\n${e.brief || "(no brief recorded)"}`;
  if (kind === "llm.call.start") return "(no inputs captured on start)";
  if (kind === "llm.call.end") return `step: ${e.step ?? "?"}\nprompt tokens: ${e.prompt_tokens ?? "?"}`;
  if (kind === "tool.call.start" || kind === "tool.call.end") return `tool: ${e.tool}\narguments:\n${e.arguments || "(none)"}`;
  if (kind === "reflection.saved") return `scope: ${e.scope || "global"}`;
  if (kind === "verdict.pass" || kind === "verdict.fail") return e.task_id ? `task: ${e.task_id}` : "—";
  return "—";
}
function _formatOutputs(e){
  const kind = e.kind;
  if (kind === "llm.call.end"){
    const parts = [];
    if (e.content_preview) parts.push("Text reply:\n" + e.content_preview);
    if ((e.tool_calls||[]).length){
      parts.push("Decided to call:");
      for (const tc of e.tool_calls) parts.push(`  → ${tc.name}(${_short(tc.arguments)})`);
    }
    parts.push(`\ncompletion tokens: ${e.completion_tokens ?? "?"}  ·  latency: ${(e.latency_seconds||0).toFixed(2)}s`);
    return parts.join("\n");
  }
  if (kind === "tool.call.end") return `ok: ${e.ok}\n${e.output_chars ?? 0} chars\n\n${e.output_preview || "(no output)"}`;
  if (kind === "reflection.saved") return e.lesson || "(no lesson text captured)";
  if (kind === "job.finished") return e.report ? (typeof e.report === "string" ? e.report : JSON.stringify(e.report, null, 2)) : (e.error || "—");
  if (kind === "verdict.pass" || kind === "verdict.fail") return e.text || e.reason || "—";
  return "—";
}
function _short(x){ if (x == null) return ""; const s = typeof x === "string" ? x : JSON.stringify(x); return s.length > 300 ? s.slice(0, 300) + "…" : s; }

/* ---------- Tabs ---------- */
function activateTab(name){
  for (const t of document.querySelectorAll(".tab")) t.classList.toggle("active", t.dataset.tab === name);
  for (const p of document.querySelectorAll(".tab-pane")) p.classList.toggle("active", p.dataset.pane === name);
}
document.querySelectorAll(".tab").forEach(t => t.addEventListener("click", () => activateTab(t.dataset.tab)));

/* ---------- Sidebar ---------- */
sidebarToggle.addEventListener("click", () => { sidebar.classList.add("hidden"); sidebarShow.hidden = false; });
sidebarShow.addEventListener("click", () => { sidebar.classList.remove("hidden"); sidebarShow.hidden = true; });

/* ---------- Networking ---------- */
async function startRun(payload){
  const resp = await fetch("/api/jobs", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  let json = {};
  try { json = await resp.json(); } catch {}
  if (!resp.ok) throw new Error(json.error || `HTTP ${resp.status}`);
  return json;
}

function resetGraphState(){
  if (state.evtSource) { state.evtSource.close(); state.evtSource = null; }
  state.runId = null;
  state.nodes = []; state.edges = []; state.nodeIndex = new Map();
  state.selectedId = null; state.lastInSession = null; state.lastLlmInStep = null;
  state.metrics = { steps: 0, sessions: 0, tokens: 0, tools: 0 };
  state.transform = { x: 0, y: 0, k: 1 };
  mSteps.textContent = "0"; mSessions.textContent = "0"; mTools.textContent = "0"; mTokens.textContent = "0";
  graphCount.textContent = "0 events";
  inspector.hidden = true; inspectorEmpty.hidden = false;
  finalReport.textContent = "The final answer will appear here when the run ends.";
  chartsEl.innerHTML = ""; filesEl.innerHTML = "";
  chartsEmpty.hidden = false; filesEmpty.hidden = false;
  updateZoomLabel();
}

function openStream(runId){
  const freshLoad = state.runId !== runId;
  if (freshLoad) { resetGraphState(); _rebuildSvg(); render(); }
  state.runId = runId;
  addEvent({ kind: "trigger.accepted", ts: new Date().toISOString(), run_id: runId });
  nowChip.dataset.state = "running"; nowChip.textContent = "running"; nowText.textContent = `Connected to run ${runId}.`;

  const src = new EventSource(`/api/jobs/${encodeURIComponent(runId)}/stream`);
  src.onmessage = (ev) => {
    let obj;
    try { obj = JSON.parse(ev.data); } catch { return; }
    addEvent(obj);
  };
  src.onerror = () => {
    src.close();
    nowChip.dataset.state = state.metrics.steps ? "done" : "error";
    if (!nowChip.dataset.state || nowChip.dataset.state === "error") nowText.textContent = "Lost connection to the run.";
  };
  state.evtSource = src;
  markActiveRun(runId);
  refreshArtifacts();
}

function markActiveRun(runId){
  for (const li of runsEl.querySelectorAll("li")) li.classList.toggle("active", li.dataset.runId === runId);
}

async function refreshRuns(){
  try {
    const resp = await fetch("/api/jobs");
    if (!resp.ok) return;
    const data = await resp.json();
    runsEl.innerHTML = "";
    for (const job of (data.jobs || []).slice().reverse()){
      const li = document.createElement("li");
      li.dataset.runId = job.run_id;
      li.dataset.state = job.state;
      if (job.run_id === state.runId) li.classList.add("active");
      li.innerHTML = `<span class="mono">${job.run_id.slice(9)}</span><span class="pill">${job.state}</span>`;
      li.addEventListener("click", () => openStream(job.run_id));
      runsEl.appendChild(li);
    }
  } catch {}
}

async function refreshArtifacts(){
  if (!state.runId) return;
  try {
    const resp = await fetch(`/api/jobs/${encodeURIComponent(state.runId)}/artifacts`);
    if (!resp.ok) return;
    const data = await resp.json();
    chartsEl.innerHTML = ""; filesEl.innerHTML = "";
    let chartCount = 0, fileCount = 0;
    for (const art of (data.artifacts || [])){
      const url = `/api/jobs/${encodeURIComponent(state.runId)}/file?path=${encodeURIComponent(art.path)}`;
      if (art.kind === "chart"){
        chartCount += 1;
        const card = document.createElement("div");
        card.className = "chart-card";
        card.innerHTML = `<img src="${url}" alt="${_esc(art.path)}" loading="lazy" /><div class="cap"><a href="${url}" target="_blank" rel="noopener">${_esc(art.path.split("/").pop())}</a><span>${art.size}B</span></div>`;
        chartsEl.appendChild(card);
      } else {
        fileCount += 1;
        const li = document.createElement("li");
        li.innerHTML = `<a href="${url}" target="_blank" rel="noopener">${_esc(art.path)}</a><span class="muted">${art.size}B</span>`;
        filesEl.appendChild(li);
      }
    }
    chartsEmpty.hidden = chartCount > 0;
    filesEmpty.hidden = fileCount > 0;
  } catch {}
}
function _esc(s){ return String(s).replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;" }[c])); }

/* ---------- Launch form ---------- */
launchForm.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const fd = new FormData(launchForm);
  const task = (fd.get("task") || "").toString().trim();
  if (!task){ alert("Write what you want the agent to do first."); return; }
  resetGraphState();
  _rebuildSvg(); render();
  addEvent({ kind: "trigger", ts: new Date().toISOString(), task });
  nowChip.dataset.state = "running"; nowChip.textContent = "running";
  nowText.textContent = "Sending the task to the backend…";
  const payload = {
    model: fd.get("model") || undefined,
    base_url: fd.get("base_url") || undefined,
    goal: (fd.get("goal") || "").toString().trim() || task,
    tasks: [task],
    recall_scope: fd.get("recall_scope") || undefined,
    skills_dir: fd.get("skills_dir") || undefined,
    plugins_dir: fd.get("plugins_dir") || undefined,
    use_skills: (fd.get("use_skills") || "").toString().split(",").map(s => s.trim()).filter(Boolean),
    context_window: Number(fd.get("context_window")) || undefined,
    max_output_tokens: Number(fd.get("max_output_tokens")) || undefined,
    temperature: Number(fd.get("temperature")) || 0,
    limits: {
      max_steps_per_session: Number(fd.get("max_steps_per_session")) || 0,
      max_tool_calls_per_turn: Number(fd.get("max_tool_calls_per_turn")) || 0,
      request_timeout_seconds: Number(fd.get("request_timeout_seconds")) || 21600,
    },
  };
  try {
    const job = await startRun(payload);
    await refreshRuns();
    openStream(job.run_id);
  } catch (err){
    alert("Could not start: " + err.message);
  }
});

/* ---------- Boot ---------- */
ensureSvg();
refreshRuns();
setInterval(refreshRuns, 5000);
setInterval(() => { if (state.runId) refreshArtifacts(); }, 8000);
