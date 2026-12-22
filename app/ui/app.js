"use strict";
/* Shows what the program says and asks it for a few things; see src-tauri/src/commands.rs.
   Texts of jobs come from outside: they are only ever set as text, never as markup. */
const invoke = window.__TAURI__.core.invoke;
const $ = selector => document.querySelector(selector);
const $$ = selector => document.querySelectorAll(selector);
const SVG = "http://www.w3.org/2000/svg";
const POLL = 2000;

let view = null;      // the last answer of the program
let received = 0;     // when it came, on the clock of the page
let t = null;         // the words in the language of the view
let shown = "";       // what the page was drawn from
let height = 0;       // what the window was asked to be

/* Small helpers */

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function shape(tag, attributes) {
  const element = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  return element;
}

/* Only a real change is written: a screen reader would read the line again. */
function put(selector, text) {
  const element = $(selector);
  if (element.textContent !== text) element.textContent = text;
}

function now() {
  return view.picture.now + Math.floor((performance.now() - received) / 1000);
}

function clock(seconds) {
  return new Date(seconds * 1000).toLocaleTimeString(document.documentElement.lang, { hour: "numeric", minute: "2-digit" });
}

function age(since) {
  const seconds = Math.max(0, now() - since);
  const two = n => String(n).padStart(2, "0");
  const [h, m, s] = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
  return h ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`;
}

function chosen(name) {
  return $(`[name=${name}]:checked`).value;
}

/* Projects: a tile in the project's colour with its mark, or with the first letter of its name */

function known(key) {
  const { projects } = view.picture;
  return Object.hasOwn(projects, key) ? projects[key] : { name: key, color: "", mark: null };
}

function colour(key) {
  const { color } = known(key);
  return color === "ink" ? "var(--ink)" : color || "var(--other)";
}

function tile(key) {
  const { name, color, mark } = known(key);
  const svg = shape("svg", { viewBox: "0 0 24 24", class: "tile", role: "img", "aria-label": name });
  const title = shape("title", {});
  title.textContent = name;
  const ground = shape("rect", { width: 24, height: 24, rx: 6 });
  ground.style.fill = colour(key);
  const drawing = mark ? marked(mark) : letter(name);
  drawing.style.fill = color === "ink" ? "var(--inkmark)" : "#fff";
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

/* The lists */

function row(job, when) {
  const line = make("li");
  const what = make("div", "what");
  for (const [tag, text] of [["b", job.title || "—"], ["span", job.detail]]) {
    if (!text) continue;
    const element = make(tag, "", text);
    element.title = text;
    what.append(element);
  }
  line.append(tile(job.project), what, when);
  return line;
}

function runningTime(job) {
  const when = make("div", "when");
  if (job.since !== null) {
    const time = make("div", "", age(job.since));
    time.dataset.since = job.since;
    when.append(time);
  }
  const length = job.expected ?? job.limit;
  if (length !== null) {
    const over = job.since !== null && now() - job.since > length;
    const words = over ? t.over : job.expected !== null ? t.usual : t.limit;
    when.append(make("span", "", words(Math.ceil(length / 60))));
  }
  return when;
}

function waitingTime(job, number) {
  const waited = () => job.since === null ? "" : t.waits(Math.max(0, Math.floor((now() - job.since) / 60)));
  const when = make("div", "when");
  when.append(make("span", "", view.picture.pause ? waited() : t.place(number + 1)));
  return when;
}

function lastTime(job) {
  const when = make("div", "when");
  const bad = job.result === "failed" || job.result === "lost";
  when.append(make("span", "", clock(job.at)), make("span", bad ? "bad" : "", t.result[job.result]));
  return when;
}

function list(selector, heading, jobs, time) {
  const section = $(selector);
  section.hidden = jobs.length === 0;
  const title = section.querySelector("h2");
  title.textContent = heading;
  title.hidden = heading === "";
  section.querySelector("ul").replaceChildren(...jobs.map((job, number) => row(job, time(job, number))));
}

/* The three views */

function headline(silent) {
  const { pause, running, sources } = view.picture;
  if (pause) return pause.until === null ? t.yours : t.yoursUntil(clock(pause.until));
  if (running.length) return t.runs(running.length);
  if (!sources.length) return isBroken() ? t.broken : t.welcome;
  // Nothing is known when the only ones that could tell do not answer.
  return silent.length && !sources.some(one => one.answer === "on") ? t.silent : t.none;
}

function isBroken() {
  return view.problems.includes("settings.json");
}

function showMemory(memory) {
  $("#memory").hidden = memory === null;
  if (!memory) return;
  const gb = mb => Math.round(mb / 1024);
  const tests = memory.tests.reduce((sum, share) => sum + share.mb, 0);
  const part = (className, mb, background = "") => {
    const element = make("div", className);
    element.style.flexGrow = mb;
    element.style.background = background;
    return element;
  };
  // In the order of the list below.
  const place = share => view.picture.running.findIndex(job => job.project === share.project);
  const shares = [...memory.tests].sort((a, b) => place(a) - place(b));
  $(".strip").replaceChildren(part("own", memory.own_mb), ...shares.map(share => part("", share.mb, colour(share.project))),
    part("free", memory.free_mb));
  const words = [t.own(gb(memory.total_mb) - gb(tests) - gb(memory.free_mb))];
  if (tests) words.push(t.tests(gb(tests)));
  words.push(t.freeMemory(gb(memory.free_mb)));
  $("#memory p").replaceChildren(...words.map(text => make("span", "", text)));
}

function showQueue() {
  const { sources, running, waiting, last, pause, memory, can_pause } = view.picture;
  const quiet = !running.length && !waiting.length;
  const names = answer => sources.filter(one => one.answer === answer).map(one => one.name).join(", ");
  const silent = sources.filter(one => one.answer === "failed" || one.answer === "not_readable");
  put("#queue-title", headline(silent));
  showMemory(memory);

  const notes = [];
  if (names("failed")) notes.push(t.noAnswer(names("failed")));
  if (names("not_readable")) notes.push(t.notReadable(names("not_readable")));
  const folder = sources.find(one => one.kind === "status" && one.answer === "on");
  if (quiet && !last.length && !notes.length && folder) notes.push(t.firstJob(folder.place));
  put("#note", notes.join(". "));

  const welcome = !sources.length;
  $("#welcome").hidden = !welcome;
  const text = view.settings_exist ? (isBroken() ? t.brokenText : t.welcomeEdit) : t.welcomeText;
  put("#welcome .note", text);
  put("#welcome h2", t.file);
  put("#welcome .path", view.settings_file);
  $("#set-up").hidden = !welcome || view.settings_exist;

  list("#running", pause ? (pause.stop ? t.stopping : t.finishing) : "", running, runningTime);
  list("#waiting", (pause ? t.later : t.wait)(waiting.length), waiting, waitingTime);
  const lost = last.filter(job => job.result === "lost");
  list("#last", quiet ? t.last : t.lost, (quiet ? last : lost).slice(0, 3), lastTime);
  $("#open-free").hidden = !can_pause || pause !== null;
  $("#give-back").hidden = !can_pause || pause === null;
}

function showFree() {
  const { running } = view.picture;
  $("#free-ways").hidden = running.length === 0;
  put("#free-ways legend", t.runs(running.length));
  const foreseen = running.every(job => job.expected !== null && job.since !== null);
  const left = Math.max(0, ...running.map(job => job.expected - (now() - job.since)));
  put("#free-ways label:nth-of-type(1) small", foreseen ? t.lastEnds(Math.ceil(left / 60)) : t.endsUnknown);
  put("#free-now", t.freeFor[chosen("minutes")]);
}

function showSettings() {
  const { sources } = view.picture;
  $("#autostart").checked = view.autostart;
  const lines = sources.map(one => {
    const line = make("div");
    const answer = one.unread ? `${t.answer[one.answer]}, ${t.unread(one.unread)}` : t.answer[one.answer];
    line.append(make("dt", "", one.name), make("dd", "", answer), make("dd", "path", one.place));
    return line;
  });
  if (!lines.length) {
    lines.push(make("div"));
    lines[0].append(make("dt", "", t.noSources));
  }
  $("#sources").replaceChildren(...lines);
  put("#file-path", view.settings_file);
  put("#file-problems", view.problems.length ? t.problems(view.problems.join(", ")) : "");
  put("#version", t.version(view.version));
}

function showWords() {
  t = TEXTS[view.language];
  document.documentElement.lang = view.language;
  const label = (button, text) => {
    button.setAttribute("aria-label", text);
    button.title = text;
  };
  for (const button of $$(".back")) label(button, t.back);
  label($("#open-settings"), t.settings);
  put("#set-up", t.setUp);
  put("#open-free", t.free);
  put("#give-back", t.giveBack);
  put(".demo", view.demo ? t.demo : "");
  put("#free-title", t.free);
  put("#free-lead", t.lead);
  put("#free-time", t.howLong);
  for (const input of $$("[name=minutes]")) input.nextElementSibling.textContent = t.times[input.value];
  put("#free-ways label:nth-of-type(1) b", t.letEnd);
  put("#free-ways label:nth-of-type(2) b", t.stop);
  put("#free-ways label:nth-of-type(2) small", t.stopNote);
  put("#settings-title", t.settings);
  put("#autostart-text", t.autostart);
  put("#sources-title", t.sources);
  put("#file-title", t.file);
}

/* Drawn again only when something changed, or a minute has passed. The clocks of the running jobs go every second. */
function draw() {
  const { now: _, ...picture } = view.picture;
  const state = JSON.stringify([{ ...view, picture }, Math.floor(now() / 60)]);
  if (state !== shown) {
    shown = state;
    if (t !== TEXTS[view.language]) showWords();
    showQueue();
    showFree();
    showSettings();
  }
  for (const time of $$("[data-since]")) time.textContent = age(Number(time.dataset.since));
  fit();
}

/* The program makes the window as high as the open view would like to be. */
function fit() {
  const scroll = $(".view:not([hidden]) .scroll");
  const wanted = Math.ceil(document.documentElement.clientHeight - scroll.clientHeight + scroll.firstElementChild.offsetHeight);
  // Reachable with the keyboard only when there is something to scroll.
  scroll.tabIndex = scroll.scrollHeight > scroll.clientHeight + 1 ? 0 : -1;
  if (wanted === height) return;
  height = wanted;
  invoke("fit", { height }).catch(() => { height = 0; });
}

function go(name, focus) {
  for (const one of $$(".view")) one.hidden = one.id !== name;
  for (const line of $$("[role=alert]")) line.textContent = "";
  fit();
  $(focus).focus();
}

/* What the user does */

async function ask(control, command, input, problem) {
  const line = control.closest(".view").querySelector("[role=alert]");
  line.textContent = "";
  control.disabled = true;
  try {
    receive(await invoke(command, input));
    return true;
  } catch {
    line.textContent = problem();
    fit();
    return false;
  } finally {
    control.disabled = false;
  }
}

$("#open-settings").addEventListener("click", () => go("settings", "#autostart"));
$("#open-free").addEventListener("click", () => {
  showFree();
  go("free", "[name=minutes]:checked");
});
$("#free .back").addEventListener("click", () => go("queue", "#open-free"));
$("#settings .back").addEventListener("click", () => go("queue", "#open-settings"));
$("#free").addEventListener("change", showFree);
$("#set-up").addEventListener("click", async event => {
  if (await ask(event.currentTarget, "set_up", {}, () => t.setUpFailed)) $("#queue-title").focus();
});
$("#free-now").addEventListener("click", async event => {
  const minutes = chosen("minutes") === "" ? null : Number(chosen("minutes"));
  const stop = view.picture.running.length > 0 && chosen("stop") === "stop";
  if (await ask(event.currentTarget, "pause", { minutes, stop }, () => t.pauseFailed)) go("queue", "#queue-title");
});
$("#give-back").addEventListener("click", async event => {
  if (await ask(event.currentTarget, "resume", {}, () => t.resumeFailed)) $("#queue-title").focus();
});
$("#autostart").addEventListener("change", async event => {
  const input = event.currentTarget;
  await ask(input, "autostart", { on: input.checked }, () => t.autostartFailed);
  input.checked = view.autostart;
  input.focus();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape") invoke("close");
});
document.addEventListener("contextmenu", event => event.preventDefault());

/* The program answers every request with the whole view. */
function receive(answer) {
  view = answer;
  received = performance.now();
  draw();
}

async function poll() {
  try {
    receive(await invoke("view"));
  } catch { /* the next one may work */ }
  setTimeout(poll, view ? POLL : 200); // the very first look may still be going on
}

poll().then(() => $("#queue-title").focus());
setInterval(() => view && draw(), 1000);
