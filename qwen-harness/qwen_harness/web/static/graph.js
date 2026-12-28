/* Force-directed map of a run, in the manner of Obsidian's graph view. */

const SIZE = { trigger: 11, task: 11, finish: 12, check: 8, trim: 8, think: 7, tool: 7, setup: 5 };
const LANDMARKS = new Set(["trigger", "task", "finish"]);
const MIN_ZOOM = 0.02;
const MAX_ZOOM = 4;
const REACH = 130;

export class GraphView {
  constructor(canvas, { colors, onSelect, onHover, onCamera }) {
    Object.assign(this, { canvas, colors, onSelect, onHover, onCamera });
    this.context = canvas.getContext("2d");
    this.calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.clear();
    new ResizeObserver(() => this.#resize()).observe(canvas);
    this.#listen();
  }

  clear() {
    this.nodes = [];
    this.index = new Map();
    this.camera = { x: 0, y: 0, zoom: 1 };
    this.following = true;
    this.heat = 0;
    this.selected = null;
    this.hovered = null;
    this.path = new Set();
    this.#wake();
  }

  upsert(record) {
    const known = this.index.get(record.id);
    if (known) known.record = record;
    else {
      const parents = record.parents.map((id) => this.index.get(id)).filter(Boolean);
      const from = parents.at(-1);
      // A winding river that widens as the job grows: it fills the canvas and still reads from start to finish.
      const depth = from ? from.depth + 1 : 0;
      const phase = from ? from.phase + (2 * Math.PI) / (18 + depth * 0.22) : 0;
      const heading = 1.95 * Math.cos(phase);
      const sibling = from ? this.nodes.filter((other) => other.parents.at(-1) === from).length : 0;
      const side = sibling ? (sibling % 2 ? 1 : -1) * Math.ceil(sibling / 2) * 30 : 0;
      const node = {
        record, parents, depth, phase, vx: 0, vy: 0, held: false,
        x: from ? from.x + Math.cos(heading) * 52 - Math.sin(heading) * side : 0,
        y: from ? from.y + Math.sin(heading) * 52 + Math.cos(heading) * side : 0,
        born: performance.now(),
      };
      this.nodes.push(node);
      this.index.set(record.id, node);
      this.heat = Math.max(this.heat, 0.6);
    }
    this.#wake();
  }

  settle() {
    for (let i = 0; i < 260 && this.heat > 0.02; i++) this.#step();
    this.camera = this.#fitted();
    this.#wake();
  }

  select(id, center) {
    this.selected = this.index.get(id) ?? null;
    this.path = new Set();
    const queue = this.selected ? [this.selected] : [];
    for (let node = queue.pop(); node; node = queue.pop()) {
      if (this.path.has(node)) continue;
      this.path.add(node);
      queue.push(...node.parents);
    }
    if (center && this.selected && (!this.following || this.camera.zoom < 0.45)) {
      this.following = false;
      this.camera.zoom = Math.max(this.camera.zoom, 0.8);
      this.camera.x = this.selected.x;
      this.camera.y = this.selected.y;
    }
    this.#wake();
  }

  zoomBy(factor, at) {
    this.following = false;
    const zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, this.camera.zoom * factor));
    if (at) {
      const before = this.#toWorld(at);
      this.camera.zoom = zoom;
      const after = this.#toWorld(at);
      this.camera.x += before.x - after.x;
      this.camera.y += before.y - after.y;
    } else this.camera.zoom = zoom;
    this.#wake();
  }

  fit() {
    this.following = true;
    this.#wake();
  }

  screenPosition(id) {
    const node = this.index.get(id);
    return node && this.#toScreen(node);
  }

  #resize() {
    const { clientWidth, clientHeight } = this.canvas;
    this.width = clientWidth;
    this.height = clientHeight;
    this.canvas.width = clientWidth * devicePixelRatio;
    this.canvas.height = clientHeight * devicePixelRatio;
    this.#wake();
  }

  #toScreen({ x, y }) {
    const { camera } = this;
    return { x: (x - camera.x) * camera.zoom + this.width / 2, y: (y - camera.y) * camera.zoom + this.height / 2 };
  }

  #toWorld({ x, y }) {
    const { camera } = this;
    return { x: (x - this.width / 2) / camera.zoom + camera.x, y: (y - this.height / 2) / camera.zoom + camera.y };
  }

  #fitted() {
    if (!this.nodes.length || !this.width) return { x: 0, y: 0, zoom: 1 };
    const xs = this.nodes.map((node) => node.x);
    const ys = this.nodes.map((node) => node.y);
    const [left, right, top, bottom] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const zoom = Math.min((this.width - 170) / (right - left + 1), (this.height - 150) / (bottom - top + 1), 1.5);
    return { x: (left + right) / 2, y: (top + bottom) / 2, zoom: Math.max(MIN_ZOOM, zoom) };
  }

  #step() {
    const { nodes, heat } = this;
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        if (Math.abs(dx) > REACH || Math.abs(dy) > REACH) continue;
        if (!dx && !dy) [dx, dy] = [0.1 * (j - i), 0.1];
        const push = (420 * heat) / Math.max(dx * dx + dy * dy, 60);
        const distance = Math.hypot(dx, dy);
        dx = (dx / distance) * push;
        dy = (dy / distance) * push;
        a.vx -= dx; a.vy -= dy;
        b.vx += dx; b.vy += dy;
      }
      for (const parent of a.parents) {
        const dx = a.x - parent.x;
        const dy = a.y - parent.y;
        const distance = Math.hypot(dx, dy) || 1;
        const pull = ((distance - 58) / distance) * 0.09 * heat;
        a.vx -= dx * pull; a.vy -= dy * pull;
        parent.vx += dx * pull; parent.vy += dy * pull;
      }
    }
    for (const node of nodes) {
      node.vx *= 0.72;
      node.vy *= 0.72;
      if (!node.held) {
        node.x += node.vx;
        node.y += node.vy;
      }
    }
    this.heat *= 0.988;
  }

  #wake() {
    if (this.frame) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = null;
      this.#tick();
    });
  }

  #tick() {
    if (!this.width) return;
    const moving = this.heat > 0.02;
    if (moving) this.#step();
    let gliding = false;
    if (this.following && this.nodes.length) {
      const goal = this.#fitted();
      const ease = this.calm ? 1 : 0.12;
      for (const key of ["x", "y", "zoom"]) {
        const gap = goal[key] - this.camera[key];
        this.camera[key] += gap * ease;
        if (Math.abs(gap) > (key === "zoom" ? 0.002 : 0.3)) gliding = true;
      }
    }
    this.#draw();
    this.onCamera(this.camera.zoom, this.following);
    const alive = !this.calm && this.nodes.some((node) => node.record.status === "running" || performance.now() - node.born < 500);
    if (moving || gliding || alive) this.#wake();
  }

  #draw() {
    const { context: ctx, camera } = this;
    const now = performance.now();
    ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
    ctx.clearRect(0, 0, this.width, this.height);
    const tracing = this.path.size > 0;
    const scale = Math.max(0.45, Math.min(1.7, Math.sqrt(camera.zoom)));
    for (const node of this.nodes) {
      const to = this.#toScreen(node);
      for (const parent of node.parents) {
        const from = this.#toScreen(parent);
        const lit = this.path.has(node) && this.path.has(parent);
        ctx.strokeStyle = ctx.fillStyle = lit ? this.colors.path : this.colors.line;
        ctx.globalAlpha = tracing && !lit ? 0.4 : 1;
        ctx.lineWidth = lit ? 2 : 1.2;
        ctx.beginPath();
        ctx.moveTo(from.x, from.y);
        ctx.lineTo(to.x, to.y);
        ctx.stroke();
        const length = Math.hypot(to.x - from.x, to.y - from.y);
        if (length > 34) {
          const angle = Math.atan2(to.y - from.y, to.x - from.x);
          ctx.save();
          ctx.translate((from.x + to.x) / 2, (from.y + to.y) / 2);
          ctx.rotate(angle);
          ctx.beginPath();
          ctx.moveTo(4, 0);
          ctx.lineTo(-3, 3.5);
          ctx.lineTo(-3, -3.5);
          ctx.fill();
          ctx.restore();
        }
      }
    }
    const taken = this.nodes.map((node) => {
      const { x, y } = this.#toScreen(node);
      const radius = SIZE[node.record.type] * scale;
      return [x - radius, y - radius, x + radius, y + radius];
    });
    const newest = this.nodes.at(-1);
    const ranked = [...this.nodes].sort((a, b) => this.#rank(b, newest) - this.#rank(a, newest));
    for (const node of this.nodes) {
      const { x, y } = this.#toScreen(node);
      const { type, status } = node.record;
      const grow = this.calm ? 1 : Math.min(1, (now - node.born) / 300);
      const radius = SIZE[type] * scale * grow;
      ctx.globalAlpha = tracing && !this.path.has(node) ? 0.45 : 1;
      const color = this.colors[type];
      if (status === "running") {
        const beat = this.calm ? 0.5 : (Math.sin(now / 320) + 1) / 2;
        ctx.fillStyle = color;
        ctx.save();
        ctx.globalAlpha = 0.16 + beat * 0.16;
        ctx.beginPath();
        ctx.arc(x, y, radius + 6 + beat * 5, 0, 7);
        ctx.fill();
        ctx.restore();
      }
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, 7);
      ctx.fillStyle = status === "problem" ? this.colors.ground : color;
      ctx.fill();
      if (status === "problem") {
        ctx.strokeStyle = this.colors.problem;
        ctx.lineWidth = 2.5;
        ctx.stroke();
      }
      if (node === this.selected || node === this.hovered) {
        ctx.beginPath();
        ctx.arc(x, y, radius + 4, 0, 7);
        ctx.strokeStyle = this.colors.ink;
        ctx.lineWidth = 1.5;
        ctx.stroke();
      }
    }
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.font = '500 12px "Instrument Sans", sans-serif';
    for (const node of ranked) {
      const rank = this.#rank(node, newest);
      if (rank === 0 && camera.zoom < 0.75) break;
      const { x, y } = this.#toScreen(node);
      const title = node.record.title;
      const text = title.length > 30 ? `${title.slice(0, 29)}…` : title;
      const half = ctx.measureText(text).width / 2;
      const top = y + SIZE[node.record.type] * scale + 5;
      const box = [x - half - 3, top, x + half + 3, top + 14];
      if (rank < 3 && taken.some((other) => box[0] < other[2] && box[2] > other[0] && box[1] < other[3] && box[3] > other[1])) continue;
      taken.push(box);
      ctx.globalAlpha = tracing && !this.path.has(node) ? 0.5 : 1;
      ctx.lineWidth = 4;
      ctx.strokeStyle = this.colors.ground;
      ctx.strokeText(text, x, top);
      ctx.fillStyle = rank ? this.colors.ink : this.colors.soft;
      ctx.fillText(text, x, top);
    }
    ctx.globalAlpha = 1;
  }

  #rank(node, newest) {
    if (node === this.selected || node === this.hovered) return 4;
    if (node === newest) return 3;
    if (LANDMARKS.has(node.record.type)) return 2;
    return node.record.status === "problem" ? 1 : 0;
  }

  #hit(point) {
    let best = null;
    let nearest = 16;
    for (const node of this.nodes) {
      const { x, y } = this.#toScreen(node);
      const distance = Math.hypot(x - point.x, y - point.y);
      if (distance < nearest) [best, nearest] = [node, distance];
    }
    return best;
  }

  #hover(node, point) {
    if (node !== this.hovered) {
      this.hovered = node;
      this.canvas.classList.toggle("pointing", Boolean(node));
      this.#wake();
    }
    this.onHover(node?.record ?? null, point);
  }

  #listen() {
    const { canvas } = this;
    const pointers = new Map();
    let held = null;
    let travelled = 0;
    const at = (event) => ({ x: event.offsetX, y: event.offsetY });
    canvas.addEventListener("pointerdown", (event) => {
      canvas.setPointerCapture(event.pointerId);
      pointers.set(event.pointerId, at(event));
      travelled = 0;
      held = pointers.size === 1 ? this.#hit(at(event)) : null;
      this.#hover(null);
    });
    canvas.addEventListener("pointermove", (event) => {
      const point = at(event);
      const last = pointers.get(event.pointerId);
      if (!last) {
        this.#hover(this.#hit(point), point);
        return;
      }
      const others = [...pointers].filter(([id]) => id !== event.pointerId).map(([, other]) => other);
      travelled += Math.hypot(point.x - last.x, point.y - last.y);
      pointers.set(event.pointerId, point);
      if (others.length) {
        const spread = (p) => Math.hypot(p.x - others[0].x, p.y - others[0].y) || 1;
        this.zoomBy(spread(point) / spread(last), { x: (point.x + others[0].x) / 2, y: (point.y + others[0].y) / 2 });
      } else if (travelled > 4) {
        this.following = false;
        if (held) {
          Object.assign(held, this.#toWorld(point), { held: true, vx: 0, vy: 0 });
          this.heat = Math.max(this.heat, 0.25);
        } else {
          canvas.classList.add("grabbing");
          this.camera.x -= (point.x - last.x) / this.camera.zoom;
          this.camera.y -= (point.y - last.y) / this.camera.zoom;
        }
        this.#wake();
      }
    });
    const release = (event) => {
      if (!pointers.delete(event.pointerId)) return;
      canvas.classList.remove("grabbing");
      if (held) held.held = false;
      if (event.type === "pointerup" && travelled <= 4) this.onSelect(held?.record.id ?? null);
      held = null;
    };
    canvas.addEventListener("pointerup", release);
    canvas.addEventListener("pointercancel", release);
    canvas.addEventListener("pointerleave", () => this.#hover(null));
    canvas.addEventListener("wheel", (event) => {
      event.preventDefault();
      const lines = event.deltaMode === 1 ? 30 : 1;
      this.zoomBy(Math.exp(-Math.max(-120, Math.min(120, event.deltaY * lines)) * 0.0022), at(event));
    }, { passive: false });
    canvas.addEventListener("keydown", (event) => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
      if (step && this.nodes.length) {
        const current = this.selected ? this.nodes.indexOf(this.selected) : step > 0 ? -1 : this.nodes.length;
        this.onSelect(this.nodes[Math.max(0, Math.min(this.nodes.length - 1, current + step))].record.id);
      } else if (event.key === "+" || event.key === "=") this.zoomBy(1.3);
      else if (event.key === "-") this.zoomBy(1 / 1.3);
      else if (event.key === "0") this.fit();
      else if (event.key === "Escape") this.onSelect(null);
      else return;
      event.preventDefault();
    });
  }
}
