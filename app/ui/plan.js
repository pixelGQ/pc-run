/* The timetable: who holds the PC, who comes next, and where your own time fits in. All times are seconds. */
import { colour, hint, known, tile } from "./jobs.js";
import { $, $$, about, clock, now, put, putTime, shape, t, view } from "./page.js";

const [WIDTH, LEFT, TOP, LANE, BAR] = [328, 32, 24, 30, 14]; // pixels, as in the page and its style
const LANES = 5;
const MINUTE = 60;
const BEFORE = 14 * MINUTE;       // so much of the past is shown
const AHEAD = 40 * MINUTE;        // at least so much of what comes
const OPEN = 90 * MINUTE;         // shown of a pause without an end
const UNKNOWN = 3 * MINUTE;       // drawn for a waiting job whose length nobody knows
const SHORTEST = 10 * MINUTE;     // the shortest and the longest time to which the edge can be pulled
export const LONGEST = 12 * 60 * MINUTE;
const RIM = 14;                   // pixels at the right end where a pull goes on by itself

let wanted = 30 * MINUTE; // so much time of your own, before there is a pause
let wish = null;   // the end that the hand gives to a pause, until the program has written it
let pulled = null; // { from, to, x }: the part of the day that stands still under the hand, and where the hand is
let seen = null;   // the part of the day that is drawn now, on its way to `aim()`
let write = async () => {};
let marked = "";   // the lanes that are drawn

const [ticks, rows, field, line] = $("#chart > svg").children;
const edge = $("#edge");

/* `pause(until)` asks the program for a pause with this end. */
export function start(pause) {
  write = pause;
}

const isKnown = seconds => seconds !== null;
const ownsTime = () => view.picture.can_pause || view.picture.pause !== null;
export const isOpen = ({ pause, pause_ends }) => pause.until === null || pause_ends !== "time";

function left({ since, expected }) {
  return since === null || expected === null ? null : Math.max(0, since + expected - now());
}

/* When the last running test ends. `sure` is false when nobody can say it of all of them. */
export function lastEnd() {
  const times = view.picture.running.map(left);
  return { seconds: Math.max(0, ...times.filter(isKnown)), sure: times.every(isKnown) };
}

/* A length in words, or null when it is over any moment. */
export const soon = seconds => seconds > 0 ? about(seconds) : null;

/* Your own time: from the end of the last running test, or since the PC was free, to the end of the pause. */
function mine() {
  const { pause, running, recent } = view.picture;
  const isFree = pause && !running.length;
  const from = isFree ? Math.max(pause.since, ...recent.map(job => job.at)) : now() + lastEnd().seconds;
  const latest = now() + LONGEST;
  return { from, to: pause ? wish ?? pause.until ?? latest : Math.min(latest, from + wanted) };
}

/* The end that the page shows for a pause that has not begun. */
export const end = () => mine().to;

/* What the chart should show: its two ends, and the two ends of your time. */
function aim() {
  const { picture } = view;
  const from = now() - BEFORE;
  if (!ownsTime()) return { from, to: now() + Math.max(AHEAD, lastEnd().seconds + 10 * MINUTE), a: now(), b: now() };
  const { from: a, to } = mine();
  const b = picture.pause && isOpen(picture) ? now() + OPEN : to;
  if (pulled) return { from: pulled.from, to: pulled.to, a, b };
  return { from, to: Math.max(now() + AHEAD, b + Math.max(12 * MINUTE, (b - from) * 0.16)), a, b };
}

const along = ({ from, to }) => time => LEFT + (WIDTH - LEFT) * (time - from) / (to - from);
const round = number => Math.round(number * 10) / 10;

/* The projects that run, wait or have just ended, then those that were busy today; in an order that does not change with it. */
function lanes() {
  const { running, waiting, recent, today } = view.picture;
  const busy = [...running, ...waiting, ...recent, ...(today?.projects ?? [])].map(one => one.project);
  return [...new Set(busy)].slice(0, LANES).sort((a, b) => known(a).name.localeCompare(known(b).name));
}

/* When each waiting job may begin: as far as the program knows it, else one after the other. With a pause all of it lies behind. */
function starts(after) {
  const { waiting } = view.picture;
  const times = waiting.map(job => job.starts_in);
  const first = ownsTime() ? Math.min(...times.filter(isKnown)) : 0;
  let next = ownsTime() ? after : now() + lastEnd().seconds;
  return waiting.map(({ starts_in, expected }) => {
    const begin = starts_in === null ? next : after + starts_in - first;
    next = Math.max(next, begin + (expected ?? UNKNOWN));
    return begin;
  });
}

/* Brings the shapes in a group in line with a list. Those that stay are kept, or the pointer's hint would go every second. */
function bring(group, list) {
  const before = new Map([...group.children].map(child => [child.dataset.key, child]));
  let place = group.firstElementChild;
  for (const { key, tag, text = "", fill, ...attributes } of list) {
    const element = before.get(key) ?? shape(tag);
    before.delete(key);
    element.dataset.key = key;
    for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
    if (fill) element.style.fill = element.style.stroke = fill;
    if (tag === "rect" && text && !element.firstChild) element.append(shape("title"));
    if (text) put(tag === "rect" ? element.firstChild : element, text);
    if (element === place) place = place.nextElementSibling; else group.insertBefore(element, place);
  }
  for (const gone of before.values()) gone.remove();
}

function draw() {
  const { running, waiting, recent, pause } = view.picture;
  const isEndless = pause !== null && isOpen(view.picture);
  const x = along(seen);
  const projects = lanes();
  const bottom = TOP + Math.max(2, projects.length) * LANE;
  const here = x(now());
  const top = lane => TOP + lane * LANE + (LANE - BAR) / 2;

  const every = [5, 10, 15, 30, 60, 120].find(minutes => (seen.to - seen.from) / (minutes * MINUTE) <= 5.2) || 240;
  const marks = [];
  for (let time = Math.ceil(seen.from / (every * MINUTE)) * every * MINUTE; time < seen.to; time += every * MINUTE) {
    const [at, text] = [x(time), clock(time)];
    if (at < LEFT + 8) continue;
    marks.push({ key: `line ${time}`, tag: "line", class: "tick", x1: round(at), x2: round(at), y1: TOP, y2: bottom });
    const wide = 4 + 3.2 * text.length; // half of what an hour takes
    if (Math.abs(at - here) > 2 * wide && at > LEFT + wide && at < WIDTH - wide) marks.push({ key: `hour ${time}`, tag: "text", x: round(at), y: 12, text });
  }
  bring(ticks, marks);

  const names = JSON.stringify(projects.map(known));
  if (marked !== names) {
    marked = names;
    rows.replaceChildren(...projects.flatMap((project, lane) => {
      const mark = tile(project);
      for (const [name, value] of Object.entries({ x: 0, y: TOP + lane * LANE + 5, width: 20, height: 20 })) mark.setAttribute(name, value);
      return [mark, shape("rect", { class: "track", x: LEFT, y: top(lane), width: WIDTH - LEFT, height: BAR, rx: 4 })];
    }));
  }

  const block = (job, begin, end, className) => {
    const lane = projects.indexOf(job.project);
    const from = Math.max(LEFT - 6, x(begin));
    const width = Math.max(3, x(end) - from - 1);
    if (lane < 0 || x(end) <= LEFT + 1 || from > WIDTH) return [];
    return [{ key: `${className} ${job.id}`, tag: "rect", class: className, fill: colour(job.project), text: hint(job),
      x: round(from), y: top(lane), width: round(width), height: BAR, rx: round(Math.min(4, width / 2)) }];
  };
  const shapes = [];
  const [a, b] = [x(seen.a), isEndless ? WIDTH + 8 : x(seen.b)];
  if (ownsTime()) {
    shapes.push({ key: "mine", tag: "rect", class: pause ? "mine on" : "mine", x: round(a), y: TOP, width: round(Math.max(0, b - a)), height: bottom - TOP, rx: 6 });
  }
  for (const job of recent) shapes.push(...block(job, job.started, job.at, "ended"));
  for (const job of running.filter(job => job.since !== null)) {
    if (job.expected !== null) shapes.push(...block(job, job.since, job.since + job.expected, "left"));
    shapes.push(...block(job, job.since, now(), "ran"));
  }
  const begins = starts(ownsTime() ? seen.b : now());
  // Behind a pause without an end nobody knows when they begin.
  if (!isEndless) waiting.forEach((job, n) => shapes.push(...block(job, begins[n], begins[n] + (job.expected ?? UNKNOWN), "next")));
  const [begin, end] = [Math.max(a, LEFT), Math.min(b, WIDTH)];
  if (ownsTime() && end - begin > 72) {
    const [middle, centre] = [round((begin + end) / 2), TOP + (bottom - TOP) / 2];
    shapes.push({ key: "tag", tag: "rect", class: "tag", x: middle - 24, y: centre - 11, width: 48, height: 22, rx: 4 },
      { key: "you", tag: "text", class: "you", x: middle, y: centre + 4, text: t.you });
  }
  bring(field, shapes);
  bring(line, [{ key: "now", tag: "line", class: "now", x1: round(here), x2: round(here), y1: TOP - 6, y2: bottom },
    { key: "time", tag: "text", class: "now", x: round(Math.max(here, LEFT + 14)), y: 12, text: clock(now()) }]);

  for (const [svg, box] of [[field.ownerSVGElement, `0 0 ${WIDTH} ${bottom}`], [field, `${LEFT} 0 ${WIDTH - LEFT} ${bottom}`]]) {
    svg.setAttribute("viewBox", box);
    svg.setAttribute("height", bottom);
  }
  edge.hidden = !ownsTime() || isEndless;
  edge.style.left = `${round(x(seen.b))}px`;
  edge.style.height = `${bottom - TOP}px`;
}

/* The chart moves to what it should show, so that the eye can follow a change; only the hand is followed at once. */
const calm = matchMedia("(prefers-reduced-motion: reduce)");
let frame = 0;
let before = 0; // the time of the last frame
function follow() {
  frame ||= requestAnimationFrame(at => {
    frame = 0;
    if ($("#plan").hidden) return;
    const goal = aim();
    const share = seen && !pulled && !calm.matches ? 1 - Math.exp(-Math.min(50, at - before) / 60) : 1;
    before = at;
    const pixel = (goal.to - goal.from) / (WIDTH - LEFT);
    const next = Object.fromEntries(Object.entries(goal).map(([key, value]) => [key, seen ? seen[key] + (value - seen[key]) * share : value]));
    const isThere = Object.keys(goal).every(key => Math.abs(goal[key] - next[key]) < 0.4 * pixel);
    seen = isThere ? goal : next;
    draw();
    if (!isThere) follow();
  });
}

/* Brings the page up to date; the first time without a movement. */
export function show(isNew = false) {
  if (isNew) seen = null;
  const { pause, can_pause, running } = view.picture;
  const { seconds, sure } = lastEnd();
  let lead = can_pause ? t.atOnce : t.quiet;
  const isFree = pause && !running.length;
  if (isFree) lead = view.picture.pause_ends === "game" ? t.yoursGame : t.yoursOpen;
  else if (pause?.stop) lead = t.stoppingText;
  else if (running.length && (pause || !can_pause)) lead = sure ? t.lastEnds(soon(seconds)) : t.endUnknown;
  else if (running.length) lead = sure ? t.wouldFree(soon(seconds)) : t.wouldFreeUnknown;
  if (isFree && !isOpen(view.picture)) putTime("#plan-lead", t.yoursUntil, clock(end())); else put("#plan-lead", lead);
  $("#chart > svg").setAttribute("aria-label", t.chart);
  $("#spans").hidden = $("#offer-until").hidden = !can_pause || pause !== null;
  for (const input of $$("[name=span]")) {
    input.checked = Number(input.value) * MINUTE === wanted;
    put(input.nextElementSibling, t.spans[input.value]);
  }
  if (ownsTime()) {
    put("#offer-until span", t.pauseUntil(clock(end())));
    const values = { label: t.edge, valuemin: SHORTEST / MINUTE, valuemax: LONGEST / MINUTE, valuenow: Math.round((end() - now()) / MINUTE), valuetext: t.edgeAt(clock(end())) };
    for (const [name, value] of Object.entries(values)) edge.setAttribute(`aria-${name}`, value);
  }
  follow();
}

function choose(time) {
  const { pause } = view.picture;
  const from = pause ? now() : mine().from;
  const to = Math.min(now() + LONGEST, Math.max(from + SHORTEST, time));
  if (pause) wish = to; else wanted = to - from;
  show();
}

/* A pause gets its new end when the hand lets go, not at every pixel. */
let later = 0;
async function done() {
  clearTimeout(later);
  if (wish === null) return;
  if (view.picture.pause) await write(wish); // else it has been ended meanwhile, and must not begin again
  wish = null;
  show();
}

/* The right edge of your time can be pulled. The chart keeps its scale meanwhile, so the edge stays under the pointer; at the end of
   the chart the time goes on growing, the faster the further away the pointer is. */
const place = () => pulled.x - $("#chart").getBoundingClientRect().left;
function pull() {
  const time = pulled.from + (Math.min(place(), WIDTH - RIM) - LEFT) / (WIDTH - LEFT) * (pulled.to - pulled.from);
  const step = (pulled.to - pulled.from > 150 * MINUTE ? 5 : 1) * MINUTE;
  const from = view.picture.pause ? now() : mine().from;
  choose(from + Math.round((time - from) / step) * step);
}
function grow() {
  if (!pulled) return;
  const beyond = place() - WIDTH + RIM;
  if (beyond > 0 && pulled.to < now() + LONGEST + 60 * MINUTE) {
    pulled.to += Math.min(60, beyond) * (pulled.to - pulled.from) / 9000;
    pull();
  }
  setTimeout(grow, 16);
}
edge.addEventListener("pointerdown", event => {
  if (event.button || !seen) return;
  edge.setPointerCapture(event.pointerId);
  pulled = { from: seen.from, to: seen.to, x: event.clientX };
  event.preventDefault();
  grow();
});
edge.addEventListener("pointermove", event => {
  if (!pulled) return;
  pulled.x = event.clientX;
  pull();
});
edge.addEventListener("lostpointercapture", () => {
  pulled = null;
  follow();
  done();
});
edge.addEventListener("keydown", event => {
  const by = { ArrowRight: 5, ArrowUp: 5, ArrowLeft: -5, ArrowDown: -5, PageUp: 30, PageDown: -30 }[event.key];
  if (!by) return;
  event.preventDefault();
  choose(end() + by * MINUTE);
  clearTimeout(later);
  later = setTimeout(done, 600);
});
$("#spans").addEventListener("change", event => {
  wanted = Number(event.target.value) * MINUTE;
  show();
});
