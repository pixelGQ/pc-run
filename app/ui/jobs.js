/* Jobs and the projects they belong to: names, colours, marks. */
import { shape, t, view } from "./page.js";

export function known(key) {
  const { projects } = view.picture;
  return Object.hasOwn(projects, key) ? projects[key] : { name: key, color: "", mark: null };
}

export function colour(key) {
  const { color } = known(key);
  return color === "ink" ? "var(--ink)" : color || "var(--other)";
}

/* A tile in the project's colour with its mark, or with the first letter of its name. */
export function tile(key) {
  const { name, color, mark } = known(key);
  const svg = shape("svg", { viewBox: "0 0 24 24", class: "tile", role: "img", "aria-label": name });
  const title = shape("title");
  title.textContent = name;
  const ground = shape("rect", { width: 24, height: 24, rx: 6 });
  ground.style.fill = colour(key);
  const drawing = mark ? marked(mark) : letter(name);
  drawing.style.fill = color === "ink" ? "var(--ink-mark)" : "#fff";
  svg.append(title, ground, drawing);
  return svg;
}

function letter(name) {
  const text = shape("text", { x: 12, y: 16.6 });
  text.textContent = (name.match(/[\p{L}\p{N}]/u) || ["?"])[0].toUpperCase();
  return text;
}

function marked(mark) {
  const [x, y, width, height] = mark.place;
  const svg = shape("svg", { x, y, width, height, viewBox: mark.view.join(" ") });
  for (const { path, rect } of mark.shapes) {
    if (path) {
      svg.append(shape("path", { d: path.data, "fill-rule": path.evenodd ? "evenodd" : "nonzero" }));
    } else {
      const [x, y, width, height, rx] = rect.at;
      const turn = rect.turn ? { transform: `rotate(${rect.turn.join(" ")})` } : {};
      svg.append(shape("rect", { x, y, width, height, rx, ...turn }));
    }
  }
  return svg;
}

/* What most of the shown folders begin with, up to a "-" or "_", says nothing about one of them. */
export function sharedStart(jobs) {
  const folders = [...new Set(jobs.filter(job => job.work).map(job => job.detail))];
  let longest = "";
  for (const folder of folders) {
    for (const { index } of folder.matchAll(/[-_](?=.)/g)) {
      const start = folder.slice(0, index + 1);
      const count = folders.filter(other => other.startsWith(start) && other.length > start.length).length;
      if (count > 1 && count * 2 > folders.length && start.length > longest.length) longest = start;
    }
  }
  return longest;
}

/* A job in two parts. A raw command is said in a word or two; when that tells little, its folder is the name. */
export function named({ work, title, detail, kind, project }, start = "") {
  if (!work) return [title || t.kind[kind] || known(project).name, detail];
  const folder = start !== detail && detail.startsWith(start) ? detail.slice(start.length) : detail;
  const does = `${t.work[work.kind]} ${work.name}`.trim();
  const vague = folder && (work.kind === "script" || work.kind === "command");
  return vague ? [folder, does[0].toLowerCase() + does.slice(1)] : [does, folder];
}

/* For the pointer: whatever a line may cut, and more. A raw command is not here at all: it can hold a password. */
export function hint(job, ...more) {
  const { name } = known(job.project);
  const [first, second] = named(job);
  return [first === name ? name : `${name}: ${first}`, second, job.reason, ...more].filter(Boolean).join("\n");
}
