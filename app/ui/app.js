/* The pages, and what can be asked of the program; its side is src-tauri/src/commands.rs. */
import { roll } from "./digits.js";
import { hint, known, named, sharedStart, tile } from "./jobs.js";
import { $, $$, about, clock, counted, icon, keep, length, make, now, put, putTime, t, view } from "./page.js";
import * as plan from "./plan.js";

const { invoke } = window.__TAURI__.core;
const POLL = 2000;
const FIRST = 3;      // so many waiting jobs are shown until all are asked for
const PROJECTS = 5;   // so many projects of a day
const HALF_AN_HOUR = 30 * 60;

let shown = "";       // what the pages were drawn from
let all = false;      // whether all waiting jobs are shown
let rows = new Map(); // the lines of the running jobs, by all that stands in them; only their times change
let height = 0;       // what the window was asked to be
let asked = 0;        // so many requests that change something
let asking = false;   // whether one of them is on its way

for (const place of $$(".paused")) place.append($("#paused").content.cloneNode(true));

/* The first page: lists */

const jobText = (job, start) => {
  const [first, second] = named(job, start);
  const { name } = known(job.project);
  return [first, [first === name ? "" : name, job.reason || second].filter(Boolean).join(", ")];
};

function runningRow(job, start) {
  const line = make("li");
  const [text, time] = [make("div", "text"), make("div", "time")];
  const [first, second] = jobText(job, start);
  const [ran, rest] = [make("b"), make("span")];
  text.append(make("b", "", first), make("span", "", second));
  text.title = hint(job);
  time.append(ran, rest);
  line.append(tile(job.project), text, time);
  const length = job.expected ?? job.limit;
  const bar = job.since !== null && job.expected !== null ? make("fluent-progress-bar") : null;
  if (bar) {
    bar.setAttribute("max", 100);
    bar.setAttribute("shape", "rounded");
    line.append(bar);
  }
  const tick = () => {
    const age = job.since === null ? 0 : now() - job.since;
    const minutes = Math.ceil(length / 60);
    roll(ran, job.since === null ? "" : counted(age));
    if (length !== null) {
      const known = job.since === null ? t.usual(minutes) : t.left(about(length - age));
      const isStopped = view.picture.pause?.stop;
      put(rest, isStopped ? "" : age > length ? t.over(minutes) : job.expected === null ? t.limit(minutes) : known);
    }
    if (bar) {
      const share = Math.min(100, age / length * 100);
      // As an attribute: a property gets there a moment later, and the bar would first be drawn without it.
      bar.setAttribute("value", share);
      bar.style.setProperty("--share", share);
    }
  };
  tick();
  return { line, tick };
}

/* A line stays as long as nothing but the time changes in it. Made anew, its digits and its bar would jump. */
function runningLines(jobs, start) {
  const before = rows;
  rows = new Map(jobs.map(job => {
    const key = JSON.stringify([job, start, known(job.project), view.language]);
    return [key, before.get(key) ?? runningRow(job, start)];
  }));
  return [...rows.values()].map(row => row.line);
}

function shortLine(job, start, when) {
  const line = make("li");
  const text = make("p");
  const [first, second] = named(job, start);
  text.append(make("b", "", first), ` ${job.reason || second}`);
  line.append(tile(job.project), text, make("span", "when", when));
  line.title = hint(job);
  return line;
}

function waitingLine(job, start) {
  const { pause } = view.picture;
  const waits = job.since === null ? "" : length(now() - job.since);
  const when = pause ? "" : job.starts_in === null ? t.place(job.turn) : t.startsIn(about(job.starts_in));
  // In a pause nothing starts, and nobody waits too long.
  const why = pause || !job.why ? "" : t.why[job.why];
  const isLate = job.late && !pause;
  const words = [waits && (isLate ? t.waitsLong : t.waits)(waits), why].filter(Boolean).join(": ");
  const line = shortLine(job, start, when);
  if (isLate || why) line.append(make("span", isLate ? "why bad" : "why", words)); else line.title = hint(job, words);
  return line;
}

const RESULTS = { passed: ["good", "good"], failed: ["bad", "bad"], lost: ["unknown", "bad"], stopped: ["none", ""], no_result: ["none", ""], unknown: ["unknown", ""] };
function endedLine(job, start) {
  const line = shortLine({ reason: "", ...job }, start, clock(job.at));
  const result = make("span", "result");
  result.title = t.result[job.result];
  result.setAttribute("role", "img");
  result.setAttribute("aria-label", t.result[job.result]);
  result.append(icon(...RESULTS[job.result]));
  line.querySelector(".when").append(result);
  return line;
}

function list(selector, heading, count, lines) {
  const section = $(selector);
  section.hidden = !lines.length;
  section.querySelector("h2").replaceChildren(heading, ...(count ? [make("em", "", String(count))] : []));
  fill(section.querySelector("ul"), lines);
}

/* Lines that are there already are not touched, or whatever moves in them would begin again. */
function fill(group, lines) {
  for (const line of [...group.children]) if (!lines.includes(line)) line.remove();
  lines.forEach((line, n) => {
    if (group.children[n] !== line) group.insertBefore(line, group.children[n] ?? null);
  });
}

/* The first page: what it is about */

const isBroken = () => view.problems.includes("settings.json");
const withAnswer = answer => view.picture.sources.filter(one => one.answer === answer);

function situation() {
  const { pause, running, waiting, sources } = view.picture;
  if (pause && running.length) return pause.stop ? "stopping" : "ending";
  if (pause) return "yours";
  if (running.length) return "running";
  if (!sources.length) return isBroken() ? "broken" : "welcome";
  // Nothing is known when the only ones that could tell do not answer.
  if (withAnswer("failed").length && !withAnswer("on").length) return "silent";
  return waiting.length ? "still" : "free";
}

/* The memory and the processors as they are now, which changes at every look. */
function load() {
  const { memory, busy } = view.picture;
  if (!memory) return ["", ""];
  const gb = mb => Math.round(mb / 1024);
  const [total, free, tests] = [gb(memory.total_mb), gb(memory.free_mb), gb(memory.tests.reduce((sum, share) => sum + share.mb, 0))];
  return [t.load(busy, total - free, total), t.shares(total - free - tests, tests, free)];
}

function showHead() {
  const { pause, pause_ends, running, sources, last, waiting } = view.picture;
  const state = situation();
  const [used, shares] = load();
  const { seconds, sure } = plan.lastEnd();
  const count = running.length;
  const words = {
    running: () => [t.runs(count), used],
    still: () => [t.still, used],
    free: () => [t.free, t.quiet],
    silent: () => [t.silent, ""],
    welcome: () => [t.welcome, view.settings_exist ? t.welcomeEdit : t.welcomeText],
    broken: () => [t.broken, t.brokenText],
    ending: () => [t.ending, sure ? t.endingText(count, plan.soon(seconds)) : t.endingUnknown(count)],
    stopping: () => [t.stopping, t.stoppingText],
    yours: () => [pause_ends === "game" ? t.yoursGame : t.yours, ""],
  };
  const [title, lead] = words[state]();
  const isYours = state === "yours";
  const hasEnd = isYours && !plan.isOpen(view.picture);
  if (hasEnd) putTime("#queue-title", t.yoursUntil, clock(pause.until)); else put("#queue-title", title);
  put("#queue-lead", lead);
  $("#queue-lead").title = shares;
  $("#head").classList.toggle("yours", isYours);
  roll("#rest", isYours ? counted(hasEnd ? pause.until - now() : now() - pause.since) : "", hasEnd);
  $("#rest").title = isYours && pause_ends === "person" ? t.atMost(clock(pause.until)) : "";

  const isQuiet = !count && !waiting.length;
  const silent = withAnswer("failed").map(one => one.name).join(", ");
  const folder = sources.find(one => one.kind === "status" && one.answer === "on");
  const isNew = isQuiet && !last.length && folder;
  const note = silent ? t.noAnswer(silent) : isNew ? t.firstJob(folder.place) : "";
  put("#note span", note);
  $("#note").hidden = !note;
  $("#note").classList.toggle("warning", Boolean(silent));
}

function showQueue() {
  const { pause, can_pause, sources, running, waiting, last } = view.picture;
  const isQuiet = !running.length && !waiting.length;
  $("#offer").hidden = !can_pause || pause !== null;
  for (const button of $$("#offer .big")) button.setAttribute("appearance", running.length ? "primary" : "secondary");
  for (const [name, isOn] of [["over", !running.length], ["ending", running.length > 0]]) {
    for (const act of $$(`.${name}`)) act.hidden = !can_pause || !pause || !isOn;
  }
  for (const button of $$("[data-do=extend]")) button.hidden = !pause || plan.isOpen(view.picture);
  for (const button of $$("[data-do=stop]")) button.hidden = !pause || pause.stop;
  for (const button of $$(".ending [data-do=resume]")) button.classList.toggle("grow", Boolean(pause?.stop));
  $("#welcome").hidden = sources.length > 0;
  put("#welcome .path", view.settings_file);
  $("#set-up").hidden = sources.length > 0 || view.settings_exist;
  for (const name of ["plan", "today"]) $(`footer [data-page=${name}]`).hidden = !sources.length || name === "today" && !view.picture.today;

  const start = sharedStart([...running, ...waiting]);
  list("#running", pause ? t.finishing : t.now, 0, runningLines(running, start));
  // One more than the first ones is shown rather than named.
  const isLong = waiting.length > FIRST + 1;
  const some = isLong && !all ? waiting.slice(0, FIRST) : waiting;
  list("#waiting", pause ? t.later : t.line, waiting.length, some.map(job => waitingLine(job, start)));
  $("#more").hidden = !isLong;
  $("#more").setAttribute("aria-expanded", String(all));
  put("#more span", all ? t.less : t.more(waiting.length - FIRST, pause ? 0 : waiting.slice(FIRST).filter(job => job.late).length));
  $("#more use").setAttribute("href", all ? "#i-up" : "#i-down");
  const ended = isQuiet ? last : last.filter(job => job.result === "lost");
  list("#last", isQuiet ? t.last : t.lost, 0, ended.map(job => endedLine(job, start)));
}

/* The day so far: who used the PC, how long they waited, and what ended without a result */
function showToday() {
  const { today } = view.picture;
  const projects = today ? today.projects.filter(one => one.runs || one.percent) : [];
  const runs = t.ran(projects.reduce((sum, one) => sum + one.runs, 0));
  put("#today-lead", !projects.length ? t.noRuns : today.since === null ? runs : t.since(clock(today.since), runs));
  $("#today ul").replaceChildren(...projects.slice(0, PROJECTS).map(({ project, percent, runs, usual_wait, longest_wait }) => {
    const [usual, longest] = [usual_wait, longest_wait].map(wait => wait === null ? "" : length(wait));
    const waited = !longest ? "" : !usual ? t.waitedOnly(longest) : usual === longest ? t.waitedSame(usual) : t.waited(usual, longest);
    const line = make("li");
    const text = make("div", "text");
    text.append(make("b", "", known(project).name), make("span", "", [t.ran(runs), waited].filter(Boolean).join(", ")));
    const bar = make("fluent-progress-bar");
    bar.setAttribute("shape", "rounded");
    bar.setAttribute("max", 100);
    bar.setAttribute("value", percent);
    const mark = tile(project);
    mark.setAttribute("aria-hidden", "true"); // the name stands beside it
    line.append(mark, text, make("div", "time", t.percent(percent)), bar);
    return line;
  }));
  const lost = today ? today.lost : [];
  const count = lost.reduce((sum, [, count]) => sum + count, 0);
  const causes = lost.map(([cause, count]) => `${t.cause[cause]}: ${count}`).join(", ");
  const notes = [];
  if (projects.some(one => one.percent)) notes.push(t.reserved);
  if (count) notes.push(t.noResult(count, causes.charAt(0).toUpperCase() + causes.slice(1)));
  if (today?.unknown) notes.push(t.noWord(today.unknown));
  put("#today-note", notes.join("\n"));
}

/* Fluent's list of choices is ready only some moments after the page, and breaks off when it is given a value before that. */
function showLanguage() {
  const list = $("#language");
  if (list.control && list.listbox?.options?.length) list.value = view.language_choice; else requestAnimationFrame(showLanguage);
}

function showSettings() {
  const { sources, history } = view.picture;
  $("#own-pause").hidden = !view.picture.can_pause;
  $("#pause-while-playing").checked = view.pause_while_playing;
  $("#autostart").checked = view.autostart;
  showLanguage();
  $("#sources").replaceChildren(...sources.map(one => {
    const card = make("div", "card");
    const text = make("div");
    const answer = one.unread ? `${t.answer[one.answer]}, ${t.unread(one.unread)}` : t.answer[one.answer];
    text.append(make("b", "", one.name), make("p", one.answer === "failed" ? "small bad" : "small soft", answer), make("p", "path", one.place));
    card.append(icon(one.answer === "on" ? "on" : "off"), text);
    return card;
  }));
  if (!sources.length) $("#sources").append(make("p", "soft", t.noSources));
  put("#file", view.settings_file);
  put("#problems", view.problems.length ? t.problems(view.problems.join(", ")) : "");
  $("#history").hidden = !history;
  put("#history .path", history ? history.folder : "");
  put("#history .error", history && !history.works ? t.historyFailed : "");
  put("#version", t.version(view.version));
}

function showWords() {
  document.documentElement.lang = view.language;
  for (const element of $$("[data-word]")) put(element, t[element.dataset.word]);
  for (const button of $$("[data-label]")) {
    button.setAttribute("aria-label", t[button.dataset.label]);
    button.title = t[button.dataset.label];
  }
  $("#offer fluent-menu-button").setAttribute("aria-label", t.howLong);
  for (const item of $$("#offer fluent-menu-item")) put(item, t.lengths[item.dataset.minutes ?? "open"]);
  $("#language").setAttribute("aria-label", t.language);
  put("#language [value=auto]", t.sameAsWindows);
  put(".demo", view.demo ? t.demo : "");
}

/* The lists are drawn again only when something changed, or a minute has passed. The clocks go every second. */
function draw() {
  const { now: _, memory, busy, recent, ...picture } = view.picture;
  // Times that change at every look count in the minutes that are shown, or the lists would never stand still.
  const minutes = seconds => seconds === null ? null : Math.round(seconds / 60);
  picture.waiting = picture.waiting.map(job => ({ ...job, starts_in: minutes(job.starts_in) }));
  picture.today &&= { ...picture.today, projects: picture.today.projects.map(one =>
    ({ ...one, usual_wait: minutes(one.usual_wait), longest_wait: minutes(one.longest_wait) })) };
  const state = JSON.stringify([{ ...view, picture }, Math.floor(now() / 60)]);
  if (state !== shown) {
    shown = state;
    showWords();
    showQueue();
    showToday();
    showSettings();
  }
  showHead();
  for (const { tick } of rows.values()) tick();
  if (!$("#plan").hidden) plan.show();
}

/* The program makes the window as high as the open page would like to be, and shows it when it hears this for the first time. Until
   then nothing in the page runs that belongs to drawing, such as the observer below, so whoever changes a page also calls this. */
function fit() {
  const scroll = $(".view:not([hidden]) .scroll");
  const wanted = Math.ceil(document.documentElement.clientHeight - scroll.clientHeight + scroll.firstElementChild.offsetHeight);
  // Reachable with the keyboard only when there is something to scroll.
  scroll.tabIndex = scroll.scrollHeight > scroll.clientHeight + 1 ? 0 : -1;
  if (!view || wanted === height) return;
  height = wanted;
  invoke("fit", { height }).catch(() => { height = 0; });
}

/* What the person does */

const errorLine = () => $(".view:not([hidden]) [role=alert]");

function go(name) {
  const before = $(".view:not([hidden])").id;
  for (const page of $$(".view")) page.hidden = page.id !== name;
  put(errorLine(), "");
  if (name === "plan") plan.show(true);
  fit();
  $(name === "queue" ? `footer [data-page=${before}]` : `#${name} header fluent-button`)?.focus();
}

/* Its answer is the whole view. `problem` are the words for a failure, or a function that finds them. */
async function ask(command, input, problem) {
  if (asking) return false;
  [asking, asked] = [true, asked + 1];
  const line = errorLine();
  put(line, "");
  try {
    receive(await invoke(command, input));
    return true;
  } catch (error) {
    put(line, typeof problem === "function" ? problem(error) : problem);
    return false;
  } finally {
    asking = false;
  }
}

/* The button that was pressed is gone afterwards. */
async function change(command, input, problem) {
  if (await ask(command, input, problem)) $(".view:not([hidden]) h1").focus();
}

const pause = until => change("pause", { until }, view.picture.pause ? t.notChanged : t.failed.pause);
plan.start(until => ask("pause", { until }, t.notChanged));

const DOES = {
  "go": ({ page }) => go(page),
  "more": () => {
    all = !all;
    showQueue();
    fit();
  },
  "pause": ({ minutes }) => pause(minutes ? now() + Number(minutes) * 60 : null),
  "pause-until": () => pause(Math.round(plan.end())),
  "extend": () => ask("pause", { until: Math.min(view.picture.pause.until + HALF_AN_HOUR, now() + plan.LONGEST) }, t.notChanged),
  "stop": () => change("stop", {}, t.notChanged),
  "resume": () => change("resume", {}, t.failed.resume),
  "set-up": () => change("set_up", {}, t.setUpFailed),
};
document.addEventListener("click", event => {
  const pressed = event.target.closest("[data-do]");
  if (pressed && view) DOES[pressed.dataset.do](pressed.dataset);
});

const notSaved = error => error === "read_only" ? t.readOnly : t.notSaved;
$("#autostart").addEventListener("change", async event => {
  await ask("autostart", { on: event.target.checked }, t.autostartFailed);
  $("#autostart").checked = view.autostart;
});
$("#pause-while-playing").addEventListener("change", async event => {
  await ask("pause_while_playing", { on: event.target.checked }, notSaved);
  $("#pause-while-playing").checked = view.pause_while_playing;
});
$("#language").addEventListener("change", async event => {
  await ask("language", { name: event.target.value }, notSaved);
  showLanguage();
});

/* An open menu takes the key for itself. This comes first, while it is still open. */
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !$(":popover-open")) invoke("close");
}, { capture: true });
document.addEventListener("contextmenu", event => event.preventDefault());

/* What the program says */

function receive(answer) {
  keep(answer);
  draw();
  // Something was tried from the icon's menu, or by itself, and failed.
  if (view.trouble && !errorLine().textContent) put(errorLine(), t.failed[view.trouble]);
  fit();
}

async function poll() {
  const before = asked;
  const answer = await invoke("view").catch(() => null); // the next one may work
  setTimeout(poll, answer || view ? POLL : 200); // the very first look may still be going on
  if (answer && before === asked) receive(answer); // else it is older than what came meanwhile
}

/* As soon as a second has changed. The clock is read before the drawing: when this comes a moment too early, and the second changes
   meanwhile, the next one must follow at once and not a second later. */
function everySecond() {
  const past = Date.now() % 1000;
  if (view) draw();
  setTimeout(everySecond, 1000 - past);
}

poll().then(() => $("#queue-title").focus());
everySecond();
const sizes = new ResizeObserver(fit);
for (const inner of $$(".inner")) sizes.observe(inner);
