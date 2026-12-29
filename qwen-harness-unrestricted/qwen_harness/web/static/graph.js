/* A clear, layered DAG of a run, drawn top to bottom.
   Replaces the old force-directed map: deterministic layout (row = longest path from a root),
   orthogonal connectors, and a card per node that shows its result inside. Pure DOM + SVG, no canvas. */

const GLYPH = { trigger: "◆", setup: "▦", task: "▣", think: "◇", tool: "▸", check: "✓", trim: "⊟", finish: "◉" };
const NS = "http://www.w3.org/2000/svg";
const NW = 196, NH = 78, COLW = 220, ROWV = 112, PADX = 48, PADY = 34;
const MIN_ZOOM = 0.25, MAX_ZOOM = 2;
// node status (running | ok | problem | stopped) -> a colour-free state class
const STATE = { running: "run", ok: "done", problem: "bad", stopped: "stopped" };

export class GraphView {
  constructor(container, { colors, onSelect, onHover, onCamera, label, preview }) {
    Object.assign(this, { container, colors, onSelect, onHover, onCamera });
    this.label = label ?? ((type) => type);
    this.preview = preview ?? ((record) => (record.output || record.input || "").split("\n").map((line) => line.trim()).find(Boolean) ?? "");
    this.calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    container.classList.add("dag");
    this.inner = document.createElement("div");
    this.inner.className = "dag-inner";
    this.svg = document.createElementNS(NS, "svg");
    this.svg.setAttribute("class", "dag-edges");
    this.inner.append(this.svg);
    container.append(this.inner);
    this.buttons = new Map();
    this.clear();
    this.#listen();
    // Keep the map fitted and centred when its container changes size (panel resize, window resize).
    if (typeof ResizeObserver !== "undefined") {
      let last = 0;
      this.resizer = new ResizeObserver(() => {
        const now = this.container.clientWidth + this.container.clientHeight;
        if (now === last) return;
        last = now;
        if (this.following) this.fit();
        else this.onCamera(this.zoom, this.following);
      });
      this.resizer.observe(container);
    }
  }

  clear() {
    this.records = new Map();
    this.order = [];
    this.selected = null;
    this.zoom = 1;
    this.following = true;
    this.buttons.clear();
    this.inner.querySelectorAll(".gnode").forEach((node) => node.remove());
    this.svg.replaceChildren();
    this.#schedule();
  }

  upsert(record) {
    if (!this.records.has(record.id)) this.order.push(record.id);
    this.records.set(record.id, record);
    this.#schedule();
  }

  settle() {
    this.following = true;
    this.#render();
    this.fit();
  }

  select(id, center) {
    this.selected = id ?? null;
    this.#paint();
    if (center && id) this.#reveal(id);
  }

  zoomBy(factor, pivot) {
    this.following = false;
    this.#setZoom(this.zoom * factor, pivot);
  }

  fit() {
    const { clientWidth: cw, clientHeight: ch } = this.container;
    if (!this.w || !cw) { this.onCamera(this.zoom, this.following); return; }
    this.following = true;
    this.zoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.min((cw - 2 * PADX) / this.w, (ch - 2 * PADY) / this.h, 1)));
    this.#apply();
    this.container.scrollLeft = Math.max(0, (this.w * this.zoom - cw) / 2);
    this.container.scrollTop = 0;
    this.onCamera(this.zoom, true);
  }

  /* re-render after a language change (labels/previews) */
  render() { this.#render(); }

  /* ---------- internals ---------- */

  #schedule() {
    if (this.frame) return;
    this.frame = requestAnimationFrame(() => { this.frame = null; this.#render(); });
  }

  #layout() {
    const records = this.order.map((id) => this.records.get(id));
    const by = this.records;
    const depth = new Map();
    const rowOf = (id) => {
      if (depth.has(id)) return depth.get(id);
      const parents = (by.get(id)?.parents ?? []).filter((p) => by.has(p));
      const value = parents.length ? 1 + Math.max(...parents.map(rowOf)) : 0;
      depth.set(id, value);
      return value;
    };
    const rows = new Map();
    for (const record of records) {
      const r = rowOf(record.id);
      (rows.get(r) ?? rows.set(r, []).get(r)).push(record);
    }
    const pos = new Map();
    for (const r of [...rows.keys()].sort((a, b) => a - b)) {
      const list = rows.get(r);
      const want = list.map((rec) => {
        const parents = rec.parents.filter((p) => pos.has(p));
        return parents.length ? parents.reduce((s, p) => s + pos.get(p).px, 0) / parents.length : 0;
      });
      const order = list.map((_, i) => i).sort((a, b) => want[a] - want[b]);
      const mean = want.reduce((s, v) => s + v, 0) / (want.length || 1);
      const start = mean - ((list.length - 1) * COLW) / 2;
      order.forEach((idx, slot) => pos.set(list[idx].id, { px: start + slot * COLW, row: r }));
    }
    const minPx = Math.min(0, ...[...pos.values()].map((p) => p.px));
    const coords = new Map();
    for (const [id, p] of pos) coords.set(id, { x: PADX + (p.px - minPx), y: PADY + p.row * ROWV });
    const maxX = Math.max(PADX, ...[...coords.values()].map((c) => c.x));
    const maxRow = Math.max(0, ...[...pos.values()].map((p) => p.row));
    this.coords = coords;
    this.w = maxX + NW + PADX;
    this.h = PADY * 2 + maxRow * ROWV + NH;
    return records;
  }

  #render() {
    if (!this.records.size) {
      this.svg.replaceChildren();
      this.buttons.forEach((b) => b.remove());
      this.buttons.clear();
      this.w = this.h = 0;
      this.onCamera(this.zoom, this.following);
      return;
    }
    const records = this.#layout();
    this.inner.style.width = `${this.w}px`;
    this.inner.style.height = `${this.h}px`;
    this.svg.setAttribute("width", this.w);
    this.svg.setAttribute("height", this.h);
    this.svg.setAttribute("viewBox", `0 0 ${this.w} ${this.h}`);

    // edges
    const paths = [];
    for (const record of records) {
      const child = this.coords.get(record.id);
      for (const pid of record.parents) {
        const parent = this.coords.get(pid);
        if (!parent) continue;
        const x1 = parent.x + NW / 2, y1 = parent.y + NH, x2 = child.x + NW / 2, y2 = child.y, my = y1 + (y2 - y1) / 2;
        const path = document.createElementNS(NS, "path");
        path.setAttribute("d", `M${x1} ${y1} V${my} H${x2} V${y2}`);
        path.setAttribute("class", `dag-edge s-${STATE[record.status] ?? "done"}`);
        path.dataset.to = record.id;
        path.dataset.from = pid;
        paths.push(path);
      }
    }
    this.svg.replaceChildren(...paths);

    // nodes
    const seen = new Set();
    for (const record of records) {
      seen.add(record.id);
      const c = this.coords.get(record.id);
      let button = this.buttons.get(record.id);
      if (!button) {
        button = document.createElement("button");
        button.className = "gnode";
        button.dataset.id = record.id;
        button.innerHTML = `<span class="kcol"></span><span class="ghead"><span class="gg"></span><span class="gkind"></span><span class="gflag"></span></span><span class="gtitle"></span><span class="gout" dir="ltr"></span>`;
        button.addEventListener("click", () => this.onSelect(record.id));
        button.addEventListener("pointerenter", (event) => this.onHover(record, this.#point(event)));
        button.addEventListener("pointerleave", () => this.onHover(null));
        this.inner.append(button);
        this.buttons.set(record.id, button);
      }
      const state = STATE[record.status] ?? "done";
      button.className = `gnode t-${record.type} s-${state}${record.id === this.selected ? " sel" : ""}`;
      button.style.transform = `translate(${c.x}px, ${c.y}px)`;
      button.querySelector(".gg").textContent = GLYPH[record.type] ?? "•";
      button.querySelector(".gkind").textContent = this.label(record.type);
      button.querySelector(".gtitle").textContent = record.title;
      const out = this.preview(record);
      button.querySelector(".gout").textContent = out || "";
    }
    for (const [id, button] of this.buttons) if (!seen.has(id)) { button.remove(); this.buttons.delete(id); }

    this.#paint();
    if (this.following) this.fit(); else this.#apply();
    this.onCamera(this.zoom, this.following);
  }

  // highlight the selected node and the lineage of edges leading to it
  #paint() {
    const lineage = new Set();
    if (this.selected) {
      const stack = [this.selected];
      while (stack.length) {
        const id = stack.pop();
        if (lineage.has(id)) continue;
        lineage.add(id);
        for (const p of this.records.get(id)?.parents ?? []) stack.push(p);
      }
    }
    const tracing = lineage.size > 0;
    this.inner.classList.toggle("tracing", tracing);
    for (const [id, button] of this.buttons) {
      button.classList.toggle("sel", id === this.selected);
      button.classList.toggle("lit", lineage.has(id));
    }
    for (const path of this.svg.children) {
      const lit = lineage.has(path.dataset.to) && lineage.has(path.dataset.from);
      path.classList.toggle("lit", lit);
    }
  }

  #apply() { this.inner.style.transform = `scale(${this.zoom})`; }

  #setZoom(next, pivot) {
    const z = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, next));
    const { scrollLeft, scrollTop } = this.container;
    const px = pivot ? pivot.x : this.container.clientWidth / 2;
    const py = pivot ? pivot.y : this.container.clientHeight / 2;
    const wx = (scrollLeft + px) / this.zoom, wy = (scrollTop + py) / this.zoom;
    this.zoom = z;
    this.#apply();
    this.container.scrollLeft = wx * z - px;
    this.container.scrollTop = wy * z - py;
    this.onCamera(this.zoom, this.following);
  }

  #reveal(id) {
    const c = this.coords?.get(id);
    if (!c) return;
    const cx = (c.x + NW / 2) * this.zoom, cy = (c.y + NH / 2) * this.zoom;
    this.container.scrollTo({
      left: cx - this.container.clientWidth / 2,
      top: cy - this.container.clientHeight / 2,
      behavior: this.calm ? "auto" : "smooth",
    });
  }

  #point(event) {
    const box = this.container.getBoundingClientRect();
    return { x: event.clientX - box.left, y: event.clientY - box.top };
  }

  #listen() {
    const el = this.container;
    el.addEventListener("wheel", (event) => {
      if (!(event.ctrlKey || event.metaKey)) return;
      event.preventDefault();
      this.zoomBy(Math.exp(-event.deltaY * 0.0015), this.#point(event));
    }, { passive: false });
    // drag the background to pan
    let dragging = null;
    el.addEventListener("pointerdown", (event) => {
      if (event.target.closest(".gnode")) return;
      dragging = { x: event.clientX, y: event.clientY, left: el.scrollLeft, top: el.scrollTop };
      el.setPointerCapture(event.pointerId);
      el.classList.add("grabbing");
    });
    el.addEventListener("pointermove", (event) => {
      if (!dragging) return;
      el.scrollLeft = dragging.left - (event.clientX - dragging.x);
      el.scrollTop = dragging.top - (event.clientY - dragging.y);
    });
    const end = () => { dragging = null; el.classList.remove("grabbing"); };
    el.addEventListener("pointerup", end);
    el.addEventListener("pointercancel", end);
    el.addEventListener("keydown", (event) => {
      const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
      if (step && this.order.length) {
        const index = this.selected ? this.order.indexOf(this.selected) : (step > 0 ? -1 : this.order.length);
        this.onSelect(this.order[Math.max(0, Math.min(this.order.length - 1, index + step))]);
      } else if (event.key === "+" || event.key === "=") this.zoomBy(1.25);
      else if (event.key === "-") this.zoomBy(1 / 1.25);
      else if (event.key === "0") this.fit();
      else if (event.key === "Escape") this.onSelect(null);
      else return;
      event.preventDefault();
    });
  }
}
