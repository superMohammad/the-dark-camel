export const $ = (id) => document.getElementById(id);

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((child) => child !== null));
  return node;
}

/* Model output is untrusted: text is only ever inserted as text nodes, and links only as http(s). */
function inline(text) {
  const parts = [];
  const pattern = /`([^`]+)`|\*\*(.+?)\*\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>)\]]*[^\s<>)\].,;:!?])/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    parts.push(text.slice(last, match.index));
    if (match[1]) parts.push(el("code", {}, match[1]));
    else if (match[2]) parts.push(el("strong", {}, ...inline(match[2])));
    else parts.push(link(match[4] ?? match[5], match[3] ?? match[5]));
    last = match.index + match[0].length;
  }
  return [...parts, text.slice(last)];
}

export const link = (url, label) => el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, label);

// Dates and numbers stay on one line; wide tables scroll inside their own box.
const cellShape = (cell) => (cell.length <= 16 ? { class: "short" } : {});

export function markdown(source) {
  const root = el("div", { class: "rich" });
  const lines = source.split("\n");
  let i = 0;
  const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());
  const gather = (pattern) => {
    const found = [];
    for (; i < lines.length && pattern.test(lines[i]); i++) found.push(lines[i].replace(pattern, ""));
    return found;
  };
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim() || /^\s*(-{3,}|\*{3,})\s*$/.test(line)) i++;
    else if (/^\s*```/.test(line)) {
      const code = [];
      for (i++; i < lines.length && !/^\s*```/.test(lines[i]); i++) code.push(lines[i]);
      i++;
      root.append(el("pre", {}, code.join("\n")));
    } else if (/^#{1,6}\s/.test(line)) {
      root.append(el("h4", {}, ...inline(line.replace(/^#+\s*/, ""))));
      i++;
    } else if (/^\s*[-*•]\s/.test(line)) {
      root.append(el("ul", {}, ...gather(/^\s*[-*•]\s+/).map((item) => el("li", {}, ...inline(item)))));
    } else if (/^\s*\d+[.)]\s/.test(line)) {
      const start = parseInt(line, 10);
      root.append(el("ol", { start }, ...gather(/^\s*\d+[.)]\s+/).map((item) => el("li", {}, ...inline(item)))));
    } else if (line.includes("|") && /^\s*\|?[\s:|-]+-[\s:|-]*$/.test(lines[i + 1] ?? "")) {
      const table = el("table", {}, el("tr", {}, ...cells(line).map((cell) => el("th", cellShape(cell), ...inline(cell)))));
      for (i += 2; i < lines.length && lines[i].includes("|"); i++) {
        table.append(el("tr", {}, ...cells(lines[i]).map((cell) => el("td", cellShape(cell), ...inline(cell)))));
      }
      root.append(table);
    } else {
      const text = [line];
      for (i++; i < lines.length && lines[i].trim() && !/^(\s*([-*•]|\d+[.)])\s|#{1,6}\s|\s*```)/.test(lines[i]); i++) text.push(lines[i]);
      root.append(el("p", {}, ...inline(text.join(" "))));
    }
  }
  return root;
}
