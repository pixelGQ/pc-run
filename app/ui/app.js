"use strict";
/* Shows what the program says and asks it for a few things; see src-tauri/src/commands.rs.
   Texts of jobs come from outside: they are only ever set as text, never as markup. */
const invoke = window.__TAURI__.core.invoke;
const $ = selector => document.querySelector(selector);
const $$ = selector => document.querySelectorAll(selector);
const SVG = "http://www.w3.org/2000/svg";
const POLL = 2000;
const FIRST = 3;      // so many waiting jobs are shown until all are asked for
const PROJECTS = 5;   // so many projects of a day

let view = null;      // the last answer of the program
let received = 0;     // when it came, on the clock of the page
let t = null;         // the words in the language of the view
let shown = "";       // what the page was drawn from
let shownMemory = ""; // the same for the memory, which changes at every look
let all = false;      // whether all waiting jobs are shown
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

/* What most of the shown folders begin with, up to a "-" or "_", says nothing about one of them. */
function sharedStart(jobs) {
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

/* The two lines of a job. A raw command is said in a word or two; when that tells little, its folder is the name. */
function named({ work, title, detail, reason, project }, start) {
  if (!work) return [title || known(project).name, detail];
  const folder = start !== detail && detail.startsWith(start) ? detail.slice(start.length) : detail;
  const does = `${t.work[work.kind]} ${work.name}`.trim();
  const vague = folder && (work.kind === "script" || work.kind === "command");
  const [first, second] = vague ? [folder, does[0].toLowerCase() + does.slice(1)] : [does, folder];
  return [first, reason || second];
}

function row(job, when, start, third) {
  const line = make("li");
  const what = make("div", "what");
  const [first, second] = named(job, start);
  // The pointer brings up the whole folder. A raw command is not here at all: it can hold a password.
  const whole = job.work && [job.reason, job.detail].filter(Boolean).join("\n");
  for (const [tag, text] of [["b", first], ["span", second], ["span", third]]) {
    if (!text) continue;
    const element = make(tag, text === third ? "why" : "", text);
    element.title = text !== third && whole || text;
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

function waitingTime(job) {
  const when = make("div", "when");
  // In a pause nothing starts, and nobody waits too long.
  const { pause } = view.picture;
  if (!pause) when.append(make("span", "", job.starts_in === null ? t.place(job.turn) : t.startsIn(length(roundUp(job.starts_in)))));
  if (job.since !== null) {
    const waits = length(now() - job.since);
    when.append(job.late && !pause ? make("span", "bad", t.waitsLong(waits)) : make("span", "", t.waits(waits)));
  }
  return when;
}

/* What it waits for. In a pause the heading says it for all. */
function reason({ why }) {
  return why && !view.picture.pause ? t.why[why] : "";
}

function roundUp(seconds) {
  return Math.ceil(seconds / 60) * 60;
}

function length(seconds) {
  const minutes = Math.floor(Math.max(0, seconds) / 60);
  return minutes < 1 ? t.lessThanMinute : minutes < 60 ? t.minutes(minutes) : t.hours(Math.floor(minutes / 60), minutes % 60);
}

function lastTime(job) {
  const when = make("div", "when");
  const bad = job.result === "failed" || job.result === "lost";
  when.append(make("span", "", clock(job.at)), make("span", bad ? "bad" : "", t.result[job.result]));
  return when;
}

function list(selector, heading, jobs, time, start, third = () => "") {
  const section = $(selector);
  section.hidden = jobs.length === 0;
  const title = section.querySelector("h2");
  title.textContent = heading;
  title.hidden = heading === "";
  section.querySelector("ul").replaceChildren(...jobs.map(job => row(job, time(job), start, third(job))));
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
  $("#memory .strip").replaceChildren(part("own", memory.own_mb), ...shares.map(share => part("", share.mb, colour(share.project))),
    part("free", memory.free_mb));
  const words = [t.own(gb(memory.total_mb) - gb(tests) - gb(memory.free_mb))];
  if (tests) words.push(t.tests(gb(tests)));
  words.push(t.freeMemory(gb(memory.free_mb)));
  $("#memory p").replaceChildren(...words.map(text => make("span", "", text)));
}

function showQueue() {
  const { sources, running, waiting, last, pause, can_pause } = view.picture;
  const quiet = !running.length && !waiting.length;
  const names = answer => sources.filter(one => one.answer === answer).map(one => one.name).join(", ");
  const silent = sources.filter(one => one.answer === "failed");
  put("#queue-title", headline(silent));

  const notes = [];
  if (names("failed")) notes.push(t.noAnswer(names("failed")));
  const folder = sources.find(one => one.kind === "status" && one.answer === "on");
  if (quiet && !last.length && !silent.length && folder) notes.push(t.firstJob(folder.place));
  else if (quiet && !pause && !silent.length && names("off")) notes.push(t.switchedOff(names("off")));
  put("#note", notes.join(". "));

  const welcome = !sources.length;
  $("#welcome").hidden = !welcome;
  const text = view.settings_exist ? (isBroken() ? t.brokenText : t.welcomeEdit) : t.welcomeText;
  put("#welcome .note", text);
  put("#welcome h2", t.file);
  put("#welcome .path", view.settings_file);
  $("#set-up").hidden = !welcome || view.settings_exist;

  const start = sharedStart([...running, ...waiting]);
  list("#running", pause ? t.finishing : "", running, runningTime, start);
  // One more than the first ones is shown rather than named.
  const few = !all && waiting.length > FIRST + 1;
  list("#waiting", (pause ? t.later : t.wait)(waiting.length), few ? waiting.slice(0, FIRST) : waiting, waitingTime, start, reason);
  $("#more").hidden = waiting.length <= FIRST + 1;
  $("#more").setAttribute("aria-expanded", String(all));
  put("#more", few ? t.more(waiting.length - FIRST, pause ? 0 : waiting.slice(FIRST).filter(job => job.late).length) : t.less);
  const lost = last.filter(job => job.result === "lost");
  list("#last", quiet ? t.last : t.lost, (quiet ? last : lost).slice(0, 3), lastTime, start);
  showToday();
  $("#open-free").hidden = !can_pause || pause !== null;
  $("#give-back").hidden = !can_pause || pause === null;
}

/* The day so far: who used the PC, how long they waited, and what ended without a result */
function showToday() {
  const { today } = view.picture;
  $("#today").hidden = !today || !today.projects.some(one => one.runs);
  if ($("#today").hidden) return;
  put("#today h2", today.since === null ? t.today : t.todaySince(clock(today.since)));
  const parts = today.projects.filter(one => one.percent > 0).map(one => {
    const part = make("div");
    part.style.flexGrow = one.percent;
    part.style.background = colour(one.project);
    return part;
  });
  $("#today .strip").hidden = !parts.length;
  $("#today .strip").replaceChildren(...parts);
  $("#today ul").replaceChildren(...today.projects.slice(0, PROJECTS).map(one => {
    const when = make("div", "when");
    when.append(make("div", "", t.percent(one.percent)), make("span", "", t.ran(one.runs)));
    const [usual, longest] = [one.usual_wait, one.longest_wait].map(wait => wait === null ? null : length(wait));
    const waits = longest === null ? "" : usual === null ? t.waitedOnly(longest) : usual === longest ? t.waitedSame(usual) : t.waited(usual, longest);
    const line = row({ project: one.project, title: known(one.project).name, detail: "", reason: "" }, when, "", waits);
    line.querySelector(".tile").setAttribute("aria-hidden", "true"); // the name stands beside it
    return line;
  }));
  const count = today.lost.reduce((sum, [, count]) => sum + count, 0);
  const list = today.lost.map(([cause, count]) => `${t.cause[cause]}: ${count}`).join(", ");
  const causes = list.charAt(0).toUpperCase() + list.slice(1);
  const notes = [];
  if (parts.length) notes.push(t.reserved);
  if (count) notes.push(t.noResult(count, causes));
  if (today.unknown) notes.push(t.noWord(today.unknown));
  put("#today .note", notes.join("\n"));
}

function showFree() {
  const { running } = view.picture;
  const foreseen = running.every(job => job.expected !== null && job.since !== null);
  const left = Math.max(0, ...running.map(job => job.expected - (now() - job.since)));
  const count = running.length;
  $("#free-running").hidden = count === 0;
  put("#free-running", `${t.runs(count)}, ${foreseen ? t.lastEnds(count, Math.ceil(left / 60)) : t.endUnknown(count)}.`);
  put("#free-now", t.freeFor[chosen("minutes")]);
}

function showSettings() {
  const { sources } = view.picture;
  $("#autostart").checked = view.autostart;
  $(`[name=language][value=${view.language_choice}]`).checked = true;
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
  const { history } = view.picture;
  put("#history-title", history ? t.history : "");
  $("#history-title").hidden = !history;
  put("#history-path", history ? history.folder : "");
  put("#history-note", history ? t.historyNote : "");
  put("#history-problem", history && !history.works ? t.historyFailed : "");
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
  put("#settings-title", t.settings);
  put("#autostart-text", t.autostart);
  put("#language-title", t.language);
  put("#language-auto", t.sameAsWindows);
  put("#sources-title", t.sources);
  put("#file-title", t.file);
}

/* Drawn again only when something changed, or a minute has passed. The clocks of the running jobs go every second. */
function draw() {
  const { now: _, memory, ...picture } = view.picture;
  // Times that change at every look count in the minutes that are shown, or the lists would never stand still.
  const minutes = seconds => seconds === null ? null : Math.floor(seconds / 60);
  picture.waiting = picture.waiting.map(job => ({ ...job, starts_in: job.starts_in === null ? null : roundUp(job.starts_in) }));
  picture.today &&= { ...picture.today, projects: picture.today.projects.map(one =>
    ({ ...one, usual_wait: minutes(one.usual_wait), longest_wait: minutes(one.longest_wait) })) };
  const state = JSON.stringify([{ ...view, picture }, Math.floor(now() / 60)]);
  const changed = state !== shown;
  if (changed) {
    shown = state;
    if (t !== TEXTS[view.language]) showWords();
    showQueue();
    showFree();
    showSettings();
  }
  const amounts = JSON.stringify(memory);
  if (changed || amounts !== shownMemory) {
    shownMemory = amounts;
    showMemory(memory);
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
  } catch (error) {
    line.textContent = problem(error);
    fit();
    return false;
  } finally {
    control.disabled = false;
  }
}

$("#open-settings").addEventListener("click", () => go("settings", "#autostart"));
$("#more").addEventListener("click", () => {
  all = !all;
  showQueue();
  fit();
});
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
  if (await ask(event.currentTarget, "pause", { minutes: Number(chosen("minutes")) }, () => t.pauseFailed)) go("queue", "#queue-title");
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
$("#languages").addEventListener("change", async event => {
  await ask(event.currentTarget, "language", { name: chosen("language") }, error => error === "read_only" ? t.languageReadOnly : t.languageFailed);
  const now = $(`[name=language][value=${view.language_choice}]`);
  now.checked = true;
  now.focus();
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
