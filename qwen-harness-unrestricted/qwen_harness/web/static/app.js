import { $, el, link, markdown } from "./dom.js";
import { GraphView } from "./graph.js";
import { t, getLang, setLang, onLang, initLang, applyStatic } from "./i18n.js";

const css = getComputedStyle(document.documentElement);
const color = (name) => css.getPropertyValue(`--${name}`).trim();
const TYPES = {
  trigger: { color: "ink" }, setup: { color: "dim" }, task: { color: "cyan" }, think: { color: "violet" },
  tool: { color: "pink" }, check: { color: "emerald" }, trim: { color: "amber" }, finish: { color: "cyan" },
};
const GLYPH = { trigger: "◆", setup: "▦", task: "▣", think: "◇", tool: "▸", check: "✓", trim: "⊟", finish: "◉" };
const LEGEND_TYPES = ["task", "think", "tool", "check", "trim"];
const NUMBERS = ["context_window", "max_output_tokens", "temperature", "max_attempts", "compact_at_percent", "max_thinking_tokens", "max_minutes", "max_turns", "max_tool_calls_per_turn", "finding_sweeps"];
const SWITCHES = ["whole_model_on_gpu", "thinking"];
const RESUMABLE = ["failed", "blocked", "stopped", "interrupted"];
const statusText = (status) => t(`status.${status}`);
const ACTIVE = new Set(["queued", "running"]);
const KNOWN_RESULT = new Set(["answer", "files", "sources", "confidence", "open_questions", "risks"]);

const SEV_ORDER = { critical: 0, high: 1, medium: 2, low: 3, info: 4 };
const app = {
  catalog: null, run: null, nodes: new Map(), selected: null, live: null, source: null,
  files: [], filesKey: "", loading: false, report: null, reportChanged: null,
  samples: { mem: [], turns: [], tools: [] },
};

const graph = new GraphView($("graph"), {
  colors: {
    ...Object.fromEntries(Object.entries(TYPES).map(([type, { color: name }]) => [type, color(name)])),
    line: color("line-strong"), path: color("cyan"), ground: color("void"), ink: color("ink"), soft: color("soft"), problem: color("ember"),
  },
  onSelect: (id) => select(id, false),
  onHover: showTip,
  onCamera: (zoom, following) => {
    $("zoom-level").value = `${Math.round(zoom * 100)}%`;
    $("zoom-fit").setAttribute("aria-pressed", following);
  },
  label: (type) => t(`node.${type}`),
  preview: (record) => summary(record),
});

async function api(path, body, method = "POST") {
  const options = body === undefined ? {} : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error(t("err.notAnswering"));
  }
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error);
  return answer;
}

const clock = (seconds) => {
  const whole = Math.max(0, Math.floor(seconds));
  const tail = String(whole % 60).padStart(2, "0");
  const minutes = Math.floor(whole / 60);
  return minutes < 60 ? `${minutes}:${tail}` : `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}:${tail}`;
};
const when = (seconds) => new Date(seconds * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const fileUrl = (file) => `/api/runs/${app.run.id}/file?path=${encodeURIComponent(file.path)}&v=${file.changed}`;
const size = (bytes) => (bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1048576).toFixed(1)} MB`);

/* ---------- Views ---------- */

function show(view) {
  for (const name of ["compose", "run"]) $(`view-${name}`).hidden = name !== view;
  document.body.classList.toggle("in-run", view === "run");
  document.body.classList.remove("menu-open");
}

async function route() {
  const [page, id] = location.hash.slice(1).split("/");
  closeRun();
  if (page === "run" && id) await openRun(id);
  else {
    show("compose");
    $("steps").querySelector("textarea")?.focus();
  }
  await refreshHistory();
}

const go = (hash) => (location.hash === `#${hash}` ? route() : (location.hash = hash));

/* ---------- Left side ---------- */

async function refreshHistory() {
  const { runs } = await api("/api/runs");
  $("history").replaceChildren(
    ...runs.map((run) =>
      el("li", {}, el("button", { onclick: () => go(`run/${run.id}`), "aria-current": String(run.id === app.run?.id) },
        el("strong", {}, run.spec.steps[0]),
        el("span", { "data-status": run.status }, statusText(run.status)), el("span", {}, ` ${when(run.created)}`)))),
  );
  if (!runs.length) $("history").append(el("li", { class: "hint" }, t("nav.jobsEmpty")));
}

const modelSettings = $("job-form").elements;
const modelQuery = () => new URLSearchParams({
  model: modelSettings.model.value, base_url: modelSettings.base_url.value.trim(),
}).toString();

let infoRequest = 0;
let reportedContext = null;

function updateLimits() {
  const context = modelSettings.context_window.valueAsNumber;
  const output = modelSettings.max_output_tokens.valueAsNumber;
  const limit = Math.floor(context / 4);
  const notice = $("model-limit");
  let problem = "";
  if (!modelSettings.context_window.validity.valid) problem = "Enter a context window from 8,192 to 1,048,576 tokens.";
  else if (!modelSettings.max_output_tokens.validity.valid || output > limit) {
    problem = `Enter 256 to ${limit.toLocaleString()} output tokens. The harness reserves three quarters of the window for context.`;
  }
  const warning = reportedContext && context > reportedContext
    ? "This exceeds the model’s reported context. Ollama may limit it." : "";
  notice.classList.toggle("bad", Boolean(problem || warning));
  notice.textContent = problem || warning || `Applies to each reply in the next job. Output limit up to ${limit.toLocaleString()} tokens.`;
  return problem;
}

async function refreshModel() {
  const request = ++infoRequest;
  reportedContext = null;
  updateLimits();
  if ($("model-info").hidden) return;
  const report = $("model-report");
  const form = $("job-form").elements;
  if (form.provider.value === "openai") {
    report.textContent = "…";
    try {
      const res = await api("/api/provider-check", {
        provider: "openai", base_url: form.base_url.value.trim(),
        model: form.model.value.trim(), api_key: form.api_key.value,
      });
      if (request !== infoRequest) return;
      const health = res.health ?? {};
      if (health.installed?.length) $("model-list").replaceChildren(...health.installed.map((name) => el("option", { value: name })));
      reportedContext = res.info?.model_context ?? null;
      updateLimits();
      report.replaceChildren(
        el("strong", {}, form.model.value.trim() || "—"),
        ...(health.problems ?? []).map((text) => el("p", { class: "bad" }, text)),
        ...(health.facts ?? []).map((text) => el("p", {}, text)),
      );
    } catch (error) {
      if (request === infoRequest) report.replaceChildren(el("p", { class: "bad" }, error.message));
    }
    return;
  }
  report.textContent = "Reading model info from Ollama…";
  const query = modelQuery();
  const current = () => request === infoRequest && query === modelQuery();
  try {
    const info = await api(`/api/model-info?${query}`);
    if (!current()) return;
    reportedContext = info.model_context;
    updateLimits();
    const rows = [
      ["Family", info.family], ["Parameters", info.size], ["Quantization", info.quantization],
      ["Capabilities", info.capabilities?.join(", ")],
      ["Model context (tokens)", info.model_context?.toLocaleString()],
      ["Loaded context (tokens)", info.loaded ? info.active_context?.toLocaleString() : "Not loaded"],
    ];
    report.replaceChildren(
      el("strong", {}, info.model),
      el("dl", {}, ...rows.flatMap(([title, value]) => [el("dt", {}, title), el("dd", {}, value ?? "Not reported")])),
      el("p", { class: "hint" }, "Loaded context is a snapshot from Ollama. Start sends the settings above without rewriting the model."),
      info.parameters ? el("details", {}, el("summary", {}, "Ollama model defaults"), el("pre", {}, info.parameters)) : null,
    );
  } catch (error) {
    if (current()) report.replaceChildren(el("p", { class: "bad" }, error.message));
  }
}

function providerChanged() {
  const openai = $("job-form").elements.provider.value === "openai";
  document.querySelector(".key-field").hidden = !openai;
  modelChanged();
}

function modelChanged() {
  refreshModel();
  refreshHealth();
}

async function refreshHealth() {
  const box = $("health");
  const form = $("job-form").elements;
  if (form.provider.value !== "ollama") {
    const where = form.base_url.value.trim();
    box.replaceChildren(el("p", {}, t("provider.openai")), el("p", { class: "hint" }, where));
    return;
  }
  try {
    const query = modelQuery();
    const health = await api(`/api/health?${query}`);
    if (query !== modelQuery() || form.provider.value !== "ollama") return;
    if (health.reachable) {
      const names = [...new Set([form.model.value, ...health.installed])].filter(Boolean);
      $("model-list").replaceChildren(...names.map((name) => el("option", { value: name })));
    }
    const problems = [...health.problems, ...app.catalog.problems];
    box.replaceChildren(
      ...problems.map((text) => el("p", { class: "bad" }, text)),
      ...(health.facts.length ? health.facts : health.reachable ? [t("health.ready")] : []).map((text) => el("p", {}, text)),
    );
  } catch (error) {
    box.replaceChildren(el("p", { class: "bad" }, error.message));
  }
}

/* ---------- New job ---------- */

function currentAgent() {
  return app.catalog.agents.find((agent) => agent.name === $("job-form").elements.agent.value) ?? app.catalog.agents[0];
}

/** The form always shows what this agent will really use: the defaults with the agent's own settings on top. */
function agentChanged() {
  const form = $("job-form").elements;
  const agent = currentAgent();
  const values = { ...app.catalog.defaults, ...agent.settings };
  for (const name of NUMBERS) form[name].value = values[name] ?? "";
  for (const name of SWITCHES) form[name].checked = values[name];
  form.provider.value = values.provider ?? "ollama";
  form.base_url.value = values.base_url;
  form.model.value = values.model;
  $("model-list").replaceChildren(el("option", { value: values.model }));
  form.timeout_hours.value = values.request_timeout_seconds / 3600;
  providerChanged();
  $("tool-list").replaceChildren(...app.catalog.tools.filter((tool) => agent.tools.includes(tool.name)).map((tool) =>
    el("label", { class: "check" }, el("input", { type: "checkbox", name: "tool", value: tool.name, checked: true }), tool.title)));
  $("agent-file").textContent = agent.file;
  $("agent-limits").textContent = [
    agent.commands ? `Commands it can run: ${agent.commands.join(", ")}.` : "It can run every command installed here, inside the sandbox.",
    agent.internet ? "" : "Commands have no internet. The web tools still work.",
    agent.checks.length ? `Results are checked by: ${agent.checks.join(", ")}.` : "",
  ].filter(Boolean).join(" ");
  const task = $("steps").querySelector("textarea");
  if (task) task.placeholder = agent.example ? `For example: ${agent.example}` : "";
}

function addStep() {
  const steps = $("steps");
  const first = steps.children.length === 0;
  const area = el("textarea", {
    name: "step", "aria-label": first ? "What to do" : "Follow-up step", maxLength: 100000,
    placeholder: first ? "" : t("set.stepPlaceholder"),
    onkeydown: (event) => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) $("job-form").requestSubmit(); },
  });
  const step = el("div", { class: "step" },
    first ? null : el("div", { class: "step-head" }, el("span", {}, t("set.thenStep")),
      el("button", { type: "button", class: "quiet", onclick: () => step.remove() }, t("set.remove"))),
    area);
  steps.append(step);
  area.focus();
}

function buildForm() {
  const { agents } = app.catalog;
  $("agents").replaceChildren(...agents.map((agent, index) =>
    el("label", {}, el("input", { type: "radio", name: "agent", value: agent.name, checked: index === 0, onchange: agentChanged }),
      el("strong", {}, agent.title), el("span", {}, agent.description))));
  $("steps").replaceChildren();
  addStep();
  agentChanged();
}

function readForm() {
  const form = $("job-form").elements;
  const limit = (name) => (form[name].value === "" ? null : Number(form[name].value));
  const required = (name) => (form[name].value === "" ? app.catalog.defaults[name] : Number(form[name].value));
  return {
    agent: currentAgent().name,
    goal: form.goal.value.trim(),
    steps: [...$("steps").querySelectorAll("textarea")].map((area) => area.value.trim()).filter(Boolean),
    disabled_tools: [...document.querySelectorAll("input[name=tool]:not(:checked)")].map((box) => box.value),
    provider: form.provider.value,
    model: form.model.value.trim(),
    base_url: form.base_url.value.trim(),
    finding_sweeps: required("finding_sweeps"),
    ...(form.provider.value === "openai" && form.api_key.value ? { api_key: form.api_key.value } : {}),
    context_window: required("context_window"),
    max_output_tokens: required("max_output_tokens"),
    temperature: required("temperature"),
    max_attempts: required("max_attempts"),
    whole_model_on_gpu: form.whole_model_on_gpu.checked,
    thinking: form.thinking.checked,
    request_timeout_seconds: Math.round(Number(form.timeout_hours.value || 6) * 3600),
    max_thinking_tokens: limit("max_thinking_tokens"),
    max_minutes: limit("max_minutes"),
    max_turns: limit("max_turns"),
    max_tool_calls_per_turn: limit("max_tool_calls_per_turn"),
    compact_at_percent: required("compact_at_percent"),
  };
}

async function start(event) {
  event.preventDefault();
  if ($("start").disabled) return;
  $("start").disabled = true;
  $("form-error").hidden = true;
  try {
    const problem = updateLimits();
    if (problem) throw new Error(problem);
    const run = await api("/api/runs", readForm());
    $("steps").replaceChildren();
    addStep();
    agentChanged();
    go(`run/${run.id}`);
  } catch (error) {
    $("form-error").textContent = error.message;
    $("form-error").hidden = false;
  } finally {
    $("start").disabled = false;
  }
}

/* ---------- A run ---------- */

function closeRun() {
  app.source?.close();
  clearTimeout(app.retry);
  Object.assign(app, { source: null, run: null, selected: null, live: null, files: [], filesKey: "", report: null, reportChanged: null, resultKey: null });
  app.samples = { mem: [], turns: [], tools: [] };
  app.nodes.clear();
  $("tip").hidden = true;
}

async function openRun(id) {
  show("run");
  try {
    app.run = await api(`/api/runs/${id}`);
  } catch (error) {
    show("compose");
    $("form-error").textContent = error.message;
    $("form-error").hidden = false;
    return;
  }
  graph.clear();
  app.loading = true;
  renderInspector();
  renderRun();
  connect(id);
}

function connect(id) {
  const source = new EventSource(`/api/runs/${id}/events`);
  app.source = source;
  source.addEventListener("node", (event) => {
    const node = JSON.parse(event.data);
    app.nodes.set(node.id, node);
    graph.upsert(node);
    if (node.id === app.selected) renderInspector();
    schedule();
  });
  source.addEventListener("live", (event) => {
    app.live = JSON.parse(event.data);
    if (app.live.node === app.selected) renderInspector();
    schedule();
  });
  source.addEventListener("run", (event) => {
    app.run = JSON.parse(event.data);
    if (app.loading) {
      app.loading = false;
      graph.settle();
    }
    schedule();
    refreshHistory().catch(() => {});
  });
  source.addEventListener("end", () => source.close());
  source.onerror = () => {
    $("run-now").textContent = t("err.lostConnection");
    if (source.readyState === EventSource.CLOSED && app.source === source) app.retry = setTimeout(() => connect(id), 3000);
  };
}

function schedule() {
  if (app.scheduled) return;
  app.scheduled = requestAnimationFrame(() => {
    app.scheduled = null;
    if (app.run) renderRun();
  });
}

const runningNode = () => [...app.nodes.values()].findLast((node) => node.status === "running");

function nowText() {
  const { run } = app;
  const node = runningNode();
  if (run.status === "queued") return node?.title ?? t("now.waitStart");
  if (run.status !== "running") return `${statusText(run.status)}${run.message ? `. ${run.message.split("\n")[0]}` : ""}`;
  if (!node) return t("now.working");
  if (node.type === "think") {
    const live = app.live?.node === node.id ? app.live : null;
    if (!live) return t("now.reading");
    return live.content ? t("now.writing") : t("now.thinkNext");
  }
  return `${node.title}${summary(node) ? `: ${summary(node)}` : ""}`;
}

const firstUrl = (text) => (String(text ?? "").match(/https?:\/\/[^\s"'<>]+/) ?? [""])[0];
const memoryNow = (nodes) => Math.round(nodes.findLast((node) => node.facts.memory_used !== undefined)?.facts.memory_used ?? 0);

function runPath() {
  const { run } = app;
  const target = app.report?.target || firstUrl(run.spec.goal || run.spec.steps.join(" "));
  return [target, run.spec.agent].filter(Boolean).join(" · ");
}

function renderRun() {
  const { run } = app;
  const nodes = [...app.nodes.values()];
  $("run-title").textContent = run.spec.steps[0];
  $("run-title").title = run.spec.steps.join("\n");
  $("run-path").textContent = runPath();
  $("fig-turns").textContent = nodes.filter((node) => node.type === "think").length;
  $("fig-tools").textContent = nodes.filter((node) => node.type === "tool").length;
  const active = ACTIVE.has(run.status);
  $("status-pill").className = `status-pill${active ? " live" : ""}${run.status === "failed" || run.status === "blocked" ? " bad" : ""}`;
  $("status-text").textContent = statusText(run.status);
  $("stop").hidden = !active;
  $("resume").hidden = !RESUMABLE.includes(run.status);
  $("fig-limit-box").hidden = !active;
  if (active && document.activeElement !== $("fig-limit")) $("fig-limit").value = run.spec.max_minutes ?? "";
  renderClock();
  renderNow();
  renderProgress();
  renderTiles();
  renderFindings();
  renderEvidence();
  renderReportSlot();
  const done = nodes.filter((node) => node.type === "tool" && node.status !== "running").length;
  const key = `${run.id} ${run.status} ${done}`;
  if (key !== app.filesKey) {
    app.filesKey = key;
    refreshFiles(run.id).catch(() => { app.filesKey = ""; });
  }
}

function renderClock() {
  const { run } = app;
  if (!run) return;
  $("fig-time").textContent = clock(run.started ? (run.ended ?? Date.now() / 1000) - run.started : 0);
  if (ACTIVE.has(run.status)) { sample(); renderNow(); }
}

function sample() {
  const nodes = [...app.nodes.values()];
  const push = (arr, value) => { arr.push(value); if (arr.length > 40) arr.shift(); };
  push(app.samples.mem, memoryNow(nodes));
  push(app.samples.turns, nodes.filter((node) => node.type === "think").length);
  push(app.samples.tools, nodes.filter((node) => node.type === "tool").length);
}

async function refreshFiles(id) {
  const { files } = await api(`/api/runs/${id}/files`);
  if (app.run?.id !== id) return;
  app.files = files;
  loadReport(id).catch(() => {});
  renderReportSlot();
  renderEvidence();
}

/* The structured report.json is the source for the Findings panel and the run path target. */
async function loadReport(id) {
  const file = app.files.find((item) => /(^|\/)report\.json$/.test(item.path));
  if (!file) {
    if (app.report) { app.report = null; app.reportChanged = null; renderFindings(); }
    return;
  }
  if (file.changed === app.reportChanged) return;
  const response = await fetch(fileUrl(file));
  if (!response.ok || app.run?.id !== id) return;
  app.report = parse(await response.text());
  app.reportChanged = file.changed;
  renderFindings();
  renderProgress();
  $("run-path").textContent = runPath();
}

const tail = (text) => (text.length >= 1500 ? `…${text}` : text);
const parse = (text) => { try { return JSON.parse(text); } catch { return null; } };

function summary(node) {
  if (node.type === "tool") {
    const input = parse(node.input) ?? {};
    const text = input.query ?? input.url ?? input.path ?? input.command ?? input.expression ?? input.name ?? input.code ?? "";
    return String(text).split("\n").map((line) => line.trim()).find((line) => line && !/^(import|from) /.test(line)) ?? "";
  }
  if (node.type === "trigger") return node.input;
  if (node.type === "finish" || node.type === "trim") return node.status === "running" ? "" : (parse(node.output)?.answer ?? node.output).split("\n")[0];
  if (node.type === "check") return node.output.split("\n")[0];
  if (node.type === "think") return node.output.replace(/^(Thinking|Says|Decides to use)\n/, "").split("\n")[0];
  return "";
}

/* ---------- NOW hero ---------- */

function renderNow() {
  const { run } = app;
  const active = ACTIVE.has(run.status);
  const node = runningNode();
  $("now-card").classList.toggle("ended", !active);
  const type = active && node ? node.type : "finish";
  $("now-glyph").textContent = GLYPH[type] ?? "•";
  $("now-step").textContent = active ? t("now.label") : statusText(run.status);
  $("now-title").textContent = active ? (node?.title ?? t("now.working")) : run.spec.steps[0];
  $("run-now").textContent = nowText();
  const live = active && node && node.status === "running" && app.live?.node === node.id ? app.live : null;
  const outText = live ? tail(live.content || live.thinking || "") : "";
  const out = $("now-out");
  out.hidden = !outText;
  if (outText) out.textContent = outText;
  const nodes = [...app.nodes.values()];
  const foot = [];
  if (active && node) foot.push([t("now.onAction"), clock((run.ended ?? Date.now() / 1000) - node.started)]);
  foot.push([t("run.turns"), String(nodes.filter((item) => item.type === "think").length)]);
  foot.push([t("tiles.tools"), String(nodes.filter((item) => item.type === "tool").length)]);
  $("now-foot").replaceChildren(...foot.map(([label, value]) => el("span", {}, label, el("b", {}, value))));
}

/* ---------- progress ---------- */

function renderProgress() {
  const tasks = [...app.nodes.values()].filter((node) => node.type === "task");
  $("progress-count").textContent = tasks.length ? t("prog.steps", { n: tasks.length }) : "";
  const seg = $("seg");
  if (!tasks.length) {
    seg.replaceChildren(el("p", { class: "hint" }, t("prog.waiting")));
  } else {
    seg.replaceChildren(...tasks.map((node) => {
      const state = node.status === "running" ? "run" : node.status === "problem" ? "bad" : "done";
      const note = node.status === "running" ? statusText("running") : node.status === "problem" ? t("node.state.problem") : statusText("done");
      return el("div", { class: "s" },
        el("span", { class: `sdot${state === "run" ? " run" : ""}` }),
        el("div", { class: `bar ${state}` }, el("i")),
        el("span", { class: "n", title: node.title }, node.title, el("small", {}, note)));
    }));
  }
  const wstg = [...new Set((app.report?.findings ?? []).map((finding) => finding.wstg).filter(Boolean))];
  const cov = $("cov");
  cov.hidden = !wstg.length;
  if (wstg.length) cov.replaceChildren(...wstg.map((code) => el("span", {}, code)));
}

/* ---------- metric tiles ---------- */

const SVG_NS = "http://www.w3.org/2000/svg";
function svgEl(name, attrs) {
  const node = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}
function sparkline(values) {
  const w = 52, h = 20;
  const svg = svgEl("svg", { class: "spark", width: w, height: h, viewBox: `0 0 ${w} ${h}` });
  if (values.length >= 2) {
    const max = Math.max(...values), min = Math.min(...values), span = max - min || 1;
    const points = values.map((value, index) => `${(index / (values.length - 1)) * w},${(h - 1.5 - ((value - min) / span) * (h - 3)).toFixed(1)}`).join(" ");
    svg.append(svgEl("polyline", { points, fill: "none", stroke: "rgba(237,237,237,.35)", "stroke-width": "1.5" }));
  }
  return svg;
}
function ring(percent) {
  const svg = svgEl("svg", { class: "ring", width: 34, height: 34, viewBox: "0 0 34 34" });
  const circ = 2 * Math.PI * 14;
  svg.append(svgEl("circle", { cx: 17, cy: 17, r: 14, fill: "none", stroke: "rgba(237,237,237,.1)", "stroke-width": "3" }));
  svg.append(svgEl("circle", {
    cx: 17, cy: 17, r: 14, fill: "none", stroke: "#ededed", "stroke-width": "3", "stroke-linecap": "round",
    "stroke-dasharray": circ, "stroke-dashoffset": circ * (1 - Math.max(0, Math.min(100, percent)) / 100), transform: "rotate(-90 17 17)",
  }));
  return svg;
}
function renderTiles() {
  const { run } = app;
  const nodes = [...app.nodes.values()];
  const elapsed = clock(run.started ? (run.ended ?? Date.now() / 1000) - run.started : 0);
  const mem = memoryNow(nodes);
  const turns = nodes.filter((node) => node.type === "think").length;
  const tools = nodes.filter((node) => node.type === "tool").length;
  const tile = (label, value, extra) => el("div", { class: "tile" }, el("dt", {}, label), el("dd", {}, value), extra);
  $("tiles").replaceChildren(
    tile(t("tiles.elapsed"), el("span", {}, elapsed), null),
    tile(t("tiles.mem"), el("span", {}, String(mem), el("small", {}, "%")), ring(mem)),
    tile(t("run.turns"), el("span", {}, String(turns)), sparkline(app.samples.turns)),
    tile(t("tiles.tools"), el("span", {}, String(tools)), sparkline(app.samples.tools)),
  );
}

/* ---------- findings + evidence ---------- */

function renderFindings() {
  const lang = getLang();
  const findings = [...(app.report?.findings ?? [])].sort((a, b) => (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9));
  $("findings-count").textContent = findings.length ? t("find.confirmed", { n: findings.length }) : "";
  const box = $("finds");
  if (!findings.length) {
    box.replaceChildren(el("p", { class: "empty" }, t("find.none")));
    return;
  }
  box.replaceChildren(...findings.map((finding) => {
    const title = (finding.title && (finding.title[lang] || finding.title.en)) || finding.id || "";
    const sub = finding.owasp || (finding.impact && (finding.impact[lang] || finding.impact.en)) || "";
    return el("div", { class: "find" },
      el("span", { class: `sev s-${finding.severity}` }, t(`sev.${finding.severity}`)),
      el("div", { class: "ft" }, el("b", { title }, title), sub ? el("small", {}, sub) : null),
      finding.wstg ? el("span", { class: "tag" }, finding.wstg) : null);
  }));
}

const ext = (path) => (path.split(".").pop() || "").toLowerCase().slice(0, 4);
function evidenceDesc(path) {
  if (/(^|\/)shots?\//.test(path)) return "screenshot";
  if (/(^|\/)pocs?\//.test(path)) return "proof-of-concept";
  if (/(^|\/)recon\//.test(path)) return "recon output";
  if (/report\.json$/.test(path)) return "structured report";
  return "";
}
function renderEvidence() {
  const files = (app.files ?? []).filter((file) => !file.path.endsWith("/")).sort((a, b) => a.path.localeCompare(b.path));
  const box = $("evidence");
  if (!files.length) {
    box.replaceChildren(el("p", { class: "empty" }, t("ev.none")));
    return;
  }
  box.replaceChildren(...files.map((file) => {
    const name = file.path.replace(/^\/work\//, "");
    const desc = evidenceDesc(file.path);
    return el("a", { class: "find filelink", href: fileUrl(file), target: "_blank", rel: "noopener" },
      el("span", { class: "sev" }, ext(file.path)),
      el("div", { class: "ft" }, el("b", { title: name }, name), desc ? el("small", {}, desc) : null),
      el("span", { class: "tag" }, size(file.size)));
  }));
}

function select(id, center) {
  app.selected = id;
  graph.select(id, center);
  renderInspector();
  if (id) $("inspector-card").scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function argumentBlocks(text) {
  const value = parse(text);
  if (value === null || typeof value !== "object" || Array.isArray(value)) return [el("pre", {}, text)];
  const names = { code: "Code it wrote", command: "Command", query: "Searched for", url: "Address", path: "File", content: "Text", answer: "Answer" };
  const entries = Object.entries(value);
  if (!entries.length) return [el("p", { class: "hint" }, "Nothing needed.")];
  return entries.flatMap(([name, item]) => [
    el("p", { class: "meta" }, names[name] ?? name.replaceAll("_", " ")),
    el("pre", {}, typeof item === "string" ? item : JSON.stringify(item, null, 2)),
  ]);
}

function renderInspector() {
  const pane = $("inspector");
  const node = app.nodes.get(app.selected);
  if (!node) {
    pane.replaceChildren(el("p", { class: "hint" }, t("detail.choose")));
    return;
  }
  const kept = pane.dataset.node === node.id ? [...pane.querySelectorAll("pre")].map((pre) => [pre.scrollTop, pre.scrollHeight - pre.scrollTop - pre.clientHeight < 30]) : [];
  const live = node.status === "running" && app.live?.node === node.id ? app.live : null;
  const { facts } = node;
  const meta = [
    { running: t("detail.running"), ok: "", problem: t("detail.problem"), stopped: t("detail.stopped") }[node.status],
    new Date(node.started * 1000).toLocaleTimeString(),
    node.ended && node.ended - node.started >= 1 ? t("detail.took", { time: clock(node.ended - node.started) }) : "",
    facts.words_written ? `read ${facts.words_read.toLocaleString()} and wrote ${facts.words_written.toLocaleString()} tokens at ${facts.speed} per second` : "",
  ].filter(Boolean).join(", ");
  const output = live ? [live.thinking && `${t("live.thinking")}\n${tail(live.thinking)}`, live.content && `${t("live.says")}\n${tail(live.content)}`].filter(Boolean).join("\n\n") : node.output;
  const result = node.type === "finish" || node.type === "check" ? null : output;
  const file = node.type === "tool" ? app.files.find((item) => item.chart && node.output.includes(item.path)) : null;
  const inputTitle = { trigger: t("in.trigger"), task: t("in.task"), think: t("in.think"), check: t("in.check") }[node.type] ?? t("in.default");
  const outputTitle = { trigger: t("out.trigger"), think: t("out.think"), check: t("out.check") }[node.type] ?? t("out.default");
  const input = node.input.trim() ? [el("h3", {}, inputTitle), ...(node.type === "tool" || node.type === "check" ? argumentBlocks(node.input) : [el("pre", {}, node.input)])] : [];
  const outcome = [
    el("h3", {}, outputTitle),
    file ? el("a", { class: "chart", href: fileUrl(file), target: "_blank" }, el("img", { src: fileUrl(file), alt: "Chart made in this step" })) : null,
    output.trim() ? el("pre", {}, result ?? output) : el("p", { class: "hint" }, node.status === "running" ? t("detail.waiting") : t("detail.nothing")),
  ];
  pane.replaceChildren(
    el("h2", {}, node.title), el("p", { class: "meta" }, meta), el("p", { class: "explain" }, t(`explain.${node.type}`)),
    ...(node.type === "think" ? [...outcome.filter(Boolean), ...input] : [...input, ...outcome.filter(Boolean)]),
  );
  pane.dataset.node = node.id;
  [...pane.querySelectorAll("pre")].forEach((pre, index) => {
    if (kept[index]) pre.scrollTop = kept[index][1] && live ? pre.scrollHeight : kept[index][0];
  });
}

function renderOneResult(result) {
  const extra = Object.entries(result).filter(([name]) => !KNOWN_RESULT.has(name));
  const shown = [...extra, ["confidence", result.confidence === undefined ? undefined : `${Math.round(result.confidence * 100)}%`]].filter(([, value]) => value !== undefined);
  const list = (title, items) => (items?.length ? [el("h3", {}, title), el("ul", { class: "list" }, ...items.map((item) => el("li", {}, item)))] : []);
  const sources = (result.sources ?? []).map((source) => (/^https?:\/\/\S+$/.test(source) ? link(source, source) : source));
  return [
    el("dl", { class: "numbers" }, ...shown.map(([name, value]) => el("div", {}, el("dt", {}, name.replaceAll("_", " ")), el("dd", {}, String(value))))),
    markdown(result.answer ?? JSON.stringify(result, null, 2)),
    ...list(t("result.risks"), result.risks), ...list(t("result.uncertain"), result.open_questions), ...list(t("result.sources"), sources),
  ];
}

async function downloadReport(lang, button, note) {
  const buttons = [...button.parentElement.querySelectorAll("button")];
  buttons.forEach((other) => (other.disabled = true));
  note.classList.remove("bad");
  note.textContent = t("report.building");
  try {
    const response = await fetch(`/api/runs/${app.run.id}/report?lang=${lang}`);
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.error || response.statusText);
    }
    const url = URL.createObjectURL(await response.blob());
    const link = el("a", { href: url, download: `pentest-report-${app.run.id}-${lang}.pdf` });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    note.textContent = "";
  } catch (error) {
    note.textContent = t("report.failed") + error.message;
    note.classList.add("bad");
  } finally {
    buttons.forEach((other) => (other.disabled = false));
  }
}

function reportBar(run) {
  const ready = run.results.length > 0 || app.files.some((file) => /(^|\/)report\.json$/.test(file.path));
  if (!ready) return null;
  const note = el("p", { class: "hint report-note", role: "status" });
  const make = (lang, labelKey, cls) =>
    el("button", { type: "button", class: cls, onclick: (event) => downloadReport(lang, event.currentTarget, note) }, t(labelKey));
  return el("div", { class: "report-bar" },
    el("div", { class: "report-head" },
      el("strong", {}, t("report.title")),
      el("span", { class: "hintdot", tabindex: "0", role: "note", title: t("report.hint"), "aria-label": t("report.hint") }, "i")),
    el("div", { class: "report-actions" }, make("en", "report.en", "primary"), make("ar", "report.ar", "quiet")),
    note);
}

function renderReportSlot() {
  const { run, files } = app;
  const key = JSON.stringify([run.id, run.status, run.message, run.results, files, getLang()]);
  if (key === app.resultKey) return;
  app.resultKey = key;
  // Genuine chart-tool images only; browser screenshots live in the Evidence panel and the PDF.
  const charts = files.filter((file) => file.chart && !/(^|\/)shots?\//.test(file.path));
  const steps = run.results.flatMap((result, index) => [
    ...(run.spec.steps.length > 1 ? [el("h2", { class: "step-title" }, t("result.step", { n: index + 1 })), el("p", { class: "step-task", title: run.spec.steps[index] }, run.spec.steps[index])] : []),
    ...renderOneResult(result),
  ]);
  const children = [
    reportBar(run),
    run.status !== "done" && run.message ? el("p", { class: "notice" }, run.message) : null,
    RESUMABLE.includes(run.status) ? el("label", { class: "answer" }, run.status === "blocked" ? t("result.yourAnswer") : t("result.optional"),
      el("textarea", { id: "answer", name: "answer", rows: 3 }), el("span", { class: "hint" }, t("result.continueHint"), el("code", {}, run.folder))) : null,
    !run.results.length && ACTIVE.has(run.status) ? el("p", { class: "hint" }, t("result.waiting")) : null,
    ...charts.map((file) => el("a", { class: "chart", href: fileUrl(file), target: "_blank" }, el("img", { src: fileUrl(file), alt: file.path.split("/").at(-1) }))),
    ...steps,
  ].filter(Boolean);
  $("report-slot").replaceChildren(...children);
  $("report-card").hidden = children.length === 0;
}

function showTip(node, point) {
  const tip = $("tip");
  tip.hidden = !node;
  if (!node) return;
  tip.replaceChildren(el("strong", {}, node.title), el("p", {}, summary(node).slice(0, 140)));
  const box = $("graph").getBoundingClientRect();
  tip.style.left = `${Math.min(point.x + 14, box.width - tip.offsetWidth - 8)}px`;
  tip.style.top = `${Math.min(point.y + 14, box.height - tip.offsetHeight - 8)}px`;
}

async function act(action) {
  const button = $(action);
  button.disabled = true;
  try {
    const { id } = app.run;
    await api(`/api/runs/${id}/${action}`, action === "resume" ? { answer: $("answer")?.value ?? "" } : {});
    if (action === "resume") {
      app.source?.close();
      connect(id);
    }
  } catch (error) {
    $("run-now").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function setLimit() {
  const input = $("fig-limit");
  const raw = input.value.trim();
  const minutes = raw === "" ? null : Number(raw);
  if (minutes !== null && (!Number.isInteger(minutes) || minutes < 1)) {
    $("run-now").textContent = "The time limit must be a whole number of minutes of at least 1, or empty for no limit.";
    input.value = app.run.spec.max_minutes ?? "";
    return;
  }
  try {
    const updated = await api(`/api/runs/${app.run.id}`, { max_minutes: minutes }, "PATCH");
    app.run.spec = updated.spec;
  } catch (error) {
    $("run-now").textContent = error.message;
    input.value = app.run.spec.max_minutes ?? "";
  }
}

/* ---------- Wiring ---------- */

function renderLegend() {
  $("legend").replaceChildren(...LEGEND_TYPES.map((type) =>
    el("li", {}, el("span", { class: "lgg" }, GLYPH[type]), el("span", { class: "lgk" }, t(`node.${type}`)))));
}
function markLang() {
  for (const code of ["en", "ar"]) $(`lang-${code}`).setAttribute("aria-pressed", String(getLang() === code));
}
$("lang-en").onclick = () => setLang("en");
$("lang-ar").onclick = () => setLang("ar");
onLang(() => {
  markLang();
  renderLegend();
  if (app.run) {
    app.resultKey = null;
    renderRun();
    renderInspector();
    graph.render();
  }
  refreshHistory().catch(() => {});
});
$("new-job").onclick = () => go("new");
$("add-step").onclick = addStep;
$("job-form").onsubmit = start;
modelSettings.provider.onchange = providerChanged;
modelSettings.base_url.onchange = modelChanged;
modelSettings.model.onchange = modelChanged;
modelSettings.context_window.oninput = updateLimits;
modelSettings.max_output_tokens.oninput = updateLimits;
$("test-provider").onclick = () => {
  $("model-info").hidden = !$("model-info").hidden;
  $("test-provider").setAttribute("aria-expanded", String(!$("model-info").hidden));
  refreshModel();
};
$("refresh-model").onclick = refreshModel;
$("menu").onclick = () => document.body.classList.toggle("menu-open");
$("view-run").addEventListener("pointerdown", (event) => { if (!event.target.closest("#menu")) document.body.classList.remove("menu-open"); });
$("stop").onclick = () => act("stop");
$("resume").onclick = () => act("resume");
$("fig-limit").onchange = setLimit;
$("fig-limit").onkeydown = (event) => { if (event.key === "Enter") $("fig-limit").blur(); };
$("zoom-in").onclick = () => graph.zoomBy(1.3);
$("zoom-out").onclick = () => graph.zoomBy(1 / 1.3);
$("zoom-fit").onclick = () => graph.fit();
addEventListener("hashchange", route);
setInterval(renderClock, 1000);
setInterval(refreshHealth, 20000);

initLang();
markLang();
renderLegend();

try {
  app.catalog = await api("/api/catalog");
  buildForm();
  renderInspector();
  await route();
} catch (error) {
  $("form-error").textContent = error.message;
  $("form-error").hidden = false;
}
