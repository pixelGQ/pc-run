/* What all parts of the page share: the last answer of the program, its words, the time, and making elements.
   Texts of jobs come from outside: they are only ever set as text, never as markup. */
import { TEXTS } from "./texts.js";

const SVG = "http://www.w3.org/2000/svg";
export const $ = selector => document.querySelector(selector);
export const $$ = selector => document.querySelectorAll(selector);

export let view = null; // the last answer of the program
export let t = null;    // the words in its language
let received = 0;       // when it came, on the clock of the page

export function keep(answer) {
  view = answer;
  t = TEXTS[view.language];
  received = performance.now();
}

/* Elements */

export function make(tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

export function shape(tag, attributes = {}) {
  const element = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  return element;
}

export function icon(name, className = "") {
  const svg = shape("svg", { class: `i ${className}`, "aria-hidden": "true" });
  svg.append(shape("use", { href: `#i-${name}` }));
  return svg;
}

/* Only a real change is written: a screen reader would read the line again. */
export function put(place, text) {
  const element = typeof place === "string" ? $(place) : place;
  if (element.textContent !== text) element.textContent = text;
}

/* The same for a line that ends with a time. */
export function putTime(place, words, time) {
  const element = $(place);
  if (element.textContent === `${words} ${time}`) return;
  element.replaceChildren(`${words} `, make("b", "", time));
}

/* Time, in seconds */

export function now() {
  return view.picture.now + Math.floor((performance.now() - received) / 1000);
}

export function clock(seconds) {
  return new Date(seconds * 1000).toLocaleTimeString(view.language, { hour: "numeric", minute: "2-digit" });
}

/* 3:07 or 1:03:07 */
export function counted(seconds) {
  const whole = Math.max(0, Math.floor(seconds));
  const two = n => String(n).padStart(2, "0");
  const [h, m, s] = [Math.floor(whole / 3600), Math.floor(whole / 60) % 60, whole % 60];
  return h ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`;
}

export function length(seconds) {
  const minutes = Math.floor(Math.max(0, seconds) / 60);
  return minutes < 1 ? t.lessThanMinute : minutes < 60 ? t.minutes(minutes) : t.hours(Math.floor(minutes / 60), minutes % 60);
}

/* A guess, never less than a minute. */
export function about(seconds) {
  return `~${length(Math.max(60, Math.round(seconds / 60) * 60))}`;
}
