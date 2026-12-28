/* A time whose digits roll. Only those that change move: up while the time grows, down while it runs out. How they move stands in
   style.css. */
import { $, make } from "./page.js";

/* Writes a time into its place. */
export function roll(place, time, isCountdown = false) {
  const element = typeof place === "string" ? $(place) : place;
  const [spoken, digits] = element.children;
  if ((spoken?.textContent ?? "") === time) return;
  if (!spoken || !time) {
    element.replaceChildren(...(time ? fresh(time) : []));
    return;
  }
  spoken.textContent = time;
  digits.classList.toggle("down", isCountdown);
  // From the right, where the seconds stand: 10:00 comes after 9:59.
  const [signs, cells] = [[...time].reverse(), [...digits.children].reverse()];
  let turned = 0;
  signs.forEach((sign, n) => {
    if (n >= cells.length) digits.prepend(cell(sign));
    else if (cells[n].lastChild.textContent !== sign) turn(cells[n], sign, turned++);
  });
  for (const left of cells.slice(signs.length)) left.remove();
}

/* The time in one piece for a screen reader, and each of its signs in a cell of its own for the eye. */
function fresh(time) {
  const digits = make("span", "digits");
  digits.setAttribute("aria-hidden", "true");
  digits.append(...[...time].map(sign => cell(sign)));
  digits.addEventListener("animationend", ({ target }) => target.className === "gone" && target.remove());
  return [make("span", "spoken", time), digits];
}

function cell(sign) {
  const element = make("span");
  element.append(make("span", "", sign));
  return element;
}

/* `order` counts the cells that turn at the same time, so that each one follows its neighbour. */
function turn(element, sign, order) {
  const before = element.lastChild;
  before.className = "gone";
  element.style.setProperty("--order", order);
  element.replaceChildren(before, make("span", "next", sign));
}
