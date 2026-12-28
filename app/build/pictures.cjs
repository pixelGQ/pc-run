/* Pictures of the page in every state, without the program behind it, under the same strict rules as in the program:
     cargo run -q -p queue-core --example scenes >scenes.json
     electron build/pictures.cjs scenes.json <folder> [state ...]
   LANGUAGES and THEMES say which ("ru en", "dark light"). With the output of `recorded` every scene is a state.
   Beside the pictures lie sheets with eight of them. Fails when the page writes an error, breaks its content policy or runs out
   of the window. */
const { app, BrowserWindow, protocol } = require("electron");
const fs = require("fs");
const path = require("path");

const TOP = path.dirname(__dirname);
const HISTORY = { folder: "C:\\Users\\me\\AppData\\Local\\local.test-queue.tray\\history", works: true };
const [WIDTH, HIGHEST] = [368, 640];

/* name: [scene, steps, changes of the view]. Steps: press, pull, release, key, see, wait, rhythm, say; see `STEPS`. */
const STATES = {
  "running": ["running"],
  "menu": ["running", ["press fluent-menu-button"]],
  "menu-key": ["running", ["press fluent-menu-button", "key Escape", "wait 200", "say `the menu is closed: ${!document.querySelector(':popover-open')}, the window was closed: ${calls.includes('close')}`"]],
  "all-waiting": ["running", ["press #more"]],
  "no-pause": ["running", [], { picture: { can_pause: false } }],
  "unknown-length": ["running", [], { picture: { running: jobs => jobs.map((job, n) => ({ ...job, expected: null, limit: n ? 1500 : null })) } }],
  "large": ["running", [], { picture: { running: jobs => jobs.map((job, n) => n ? job : { ...job, title: "", kind: "check", detail: "pr-204" }) } }],
  "finishing": ["finishing"],
  "finishing-unknown": ["finishing", [], { picture: { running: jobs => jobs.map(job => ({ ...job, expected: null, limit: 1500 })) } }],
  "stopping": ["finishing", ["press [data-do=stop]", "say calls.at(-1)"]],
  "plan-stopping": ["finishing", ["press [data-page=plan]", "press #plan [data-do=stop]"]],
  "paused": ["paused"],
  "seconds": ["paused", ["rhythm #rest"]],
  "seconds-running": ["running", ["rhythm #running .time > b"]],
  "paused-longer": ["paused", ["press .over [data-do=extend]", "say calls.at(-1)"]],
  "open": ["open"],
  "playing": ["playing"],
  "paused-no-pause": ["paused", [], { picture: { can_pause: false } }],
  "pause-by-menu": ["idle", ["press fluent-menu-button", "press fluent-menu-item:last-child", "say calls.at(-1)"]],
  "pause-failed": ["idle", ["press [slot=primary-action]"], { fails: true }],
  "trouble": ["idle", [], { trouble: "pause" }],
  "idle": ["idle"],
  "idle-menu": ["idle", ["press fluent-menu-button"], { picture: { last: [] } }],
  "still": ["running", [], { picture: { running: () => [] } }],
  "fresh": ["fresh"],
  "silent": ["silent"],
  "crowded": ["crowded"],
  "crowded-end": ["crowded", ["see #last"]],
  "welcome": ["welcome", [], { settings_exist: false, demo: false }],
  "welcome-failed": ["welcome", ["press #set-up fluent-button"], { settings_exist: false, demo: false, fails: true }],
  "welcome-broken": ["welcome", [], { demo: false, problems: ["settings.json"] }],
  "plan": ["running", ["press [data-page=plan]"]],
  "plan-idle": ["idle", ["press [data-page=plan]"]],
  "plan-4h": ["running", ["press [data-page=plan]", "press #spans label:last-of-type", "wait 700"]],
  "plan-pulled": ["running", ["press [data-page=plan]", "hold #edge", "pull -60", "say `${at('#edge')}, the hand at ${hand.toFixed(1)}`", "release", "wait 500", "say `pause until ${word('#offer-until')}, asked for: ${calls.at(-1) ?? 'nothing'}`"]],
  "plan-pulled-far": ["running", ["press [data-page=plan]", "hold #edge", "pull 60", "wait 900", "say `held for 0.9 s: ${word('#offer-until')}`", "wait 700", "say `held on: ${word('#offer-until')}`", "release", "wait 600"]],
  "plan-keys": ["idle", ["press [data-page=plan]", "focus #edge", "key ArrowUp", "key ArrowUp", "wait 500", "say `two steps: ${word('#offer-until')}`"]],
  "plan-began": ["running", ["press [data-page=plan]", "say word('#offer-until')", "press #offer-until fluent-button", "say `${calls.at(-1)}, ends ${new Date(view.picture.pause.until * 1000).toISOString().slice(11, 19)}`", "wait 600"]],
  "plan-paused": ["paused", ["press [data-page=plan]"]],
  "plan-ended-by-key": ["paused", ["press [data-page=plan]", "focus #edge", "key ArrowRight", "press #plan [data-do=resume]", "wait 900", "say `${calls.at(-1)}, pause: ${view.picture.pause}`"]],
  "plan-paused-pulled": ["paused", ["press [data-page=plan]", "say word('#plan-lead')", "hold #edge", "pull -40", "say `in the hand: ${word('#plan-lead')}, asked for: ${calls.at(-1) ?? 'nothing'}`", "release", "wait 600", "say `let go: ${word('#plan-lead')}, ${calls.at(-1)}`"]],
  "plan-open": ["open", ["press [data-page=plan]"]],
  "plan-playing": ["playing", ["press [data-page=plan]"]],
  "plan-finishing": ["finishing", ["press [data-page=plan]"]],
  "plan-unknown": ["running", ["press [data-page=plan]"], { picture: { running: jobs => jobs.map(job => ({ ...job, expected: null })) } }],
  "plan-no-pause": ["running", ["press [data-page=plan]"], { picture: { can_pause: false } }],
  "plan-fresh": ["fresh", ["press [data-page=plan]"]],
  "plan-crowded": ["crowded", ["press [data-page=plan]"]],
  "today": ["running", ["press [data-page=today]"]],
  "today-fresh": ["fresh", ["press [data-page=today]"]],
  "today-crowded": ["crowded", ["press [data-page=today]"]],
  "settings": ["running", ["press [data-page=settings]"], { picture: { history: () => HISTORY } }],
  "settings-end": ["running", ["press [data-page=settings]", "see #version"], { picture: { history: () => HISTORY } }],
  "settings-language": ["running", ["press [data-page=settings]", "press #language"], { picture: { history: () => HISTORY } }],
  "settings-english": ["running", ["press [data-page=settings]", "press #language", "press #language [value=en]", "say `${calls.at(-1)}, shown: ${word('#settings-title')}, chosen: ${document.querySelector('#language').value}`"]],
  "settings-game": ["running", ["press [data-page=settings]", "press #pause-while-playing", "say `${calls.at(-1)}, on: ${document.querySelector('#pause-while-playing').checked}`"]],
  "settings-failed": ["running", ["press [data-page=settings]", "press #autostart", "say `${calls.at(-1)}, on: ${document.querySelector('#autostart').checked}`"], { fails: true }],
  "settings-no-pause": ["running", ["press [data-page=settings]"], { picture: { can_pause: false } }],
  "settings-trouble": ["crowded", ["press [data-page=settings]", "see #version"], { problems: ["sources[2].folder", "projects[1].color"], picture: { history: () => ({ ...HISTORY, works: false }) } }],
  "back": ["running", ["press [data-page=today]", "press #today header fluent-button", "say `shown: ${document.querySelector('.view:not([hidden])').id}`"]],
};

/* Runs in the page before everything else: what the program does there, and the program itself. */
function program(view, fails) {
  Object.freeze(Object.prototype); // `freezePrototype` in tauri.conf.json
  addEventListener("securitypolicyviolation", event => console.error(`content policy: ${event.violatedDirective} ${event.blockedURI}`));
  const { picture } = view;
  const [begin, start] = [picture.now, performance.now()];
  Date.now = () => begin * 1000 + performance.now() - start; // the page's clock is the one of the PC
  const calls = [];
  const does = {
    view() {},
    fit: ({ height }) => fitted(String(height)),
    close() {},
    pause({ until }) {
      picture.pause = { since: picture.pause?.since ?? picture.now, until: until ?? picture.now + 12 * 3600, stop: false };
      picture.pause_ends = until ? "time" : "person";
    },
    stop() { picture.pause.stop = true; },
    resume() { picture.pause = null; },
    autostart({ on }) { view.autostart = on; },
    pause_while_playing({ on }) { view.pause_while_playing = on; },
    language({ name }) { [view.language_choice, view.language] = [name, name === "auto" ? view.language : name]; },
  };
  window.__TAURI__ = { core: { async invoke(command, input = {}) {
    if (command !== "view" && command !== "fit") calls.push(`${command} ${JSON.stringify(input)}`);
    if (fails && command !== "view" && command !== "fit") throw null;
    does[command](input);
    picture.now = begin + Math.floor((performance.now() - start) / 1000);
    return structuredClone(view);
  } } };
  Object.assign(window, { view, calls,
    word: selector => document.querySelector(selector).textContent.trim(),
    at: selector => (box => `${selector} is at ${(box.x + box.width / 2).toFixed(1)}`)(document.querySelector(selector).getBoundingClientRect()) });
}

/* Whatever stands outside of the window or is wider than its line without a sign that it goes on. */
function leftovers() {
  const { clientWidth: width, clientHeight: height } = document.documentElement;
  const menus = [...document.querySelectorAll(":popover-open")].filter(menu => menu.getBoundingClientRect().bottom > height);
  return [...menus, ...[...document.querySelectorAll(".view:not([hidden]) :is(h1, h2, p, b, span, em, div, li, fluent-button, fluent-switch, fluent-dropdown)")].filter(element => {
    const box = element.getBoundingClientRect();
    const cut = element.scrollWidth > element.clientWidth + 1 && getComputedStyle(element).display !== "inline" && getComputedStyle(element).textOverflow !== "ellipsis" && element.id !== "edge";
    return box.width && (box.right > width + 1 || box.left < -1 || cut);
  })].map(element => `${element.tagName.toLowerCase()}${element.id && "#" + element.id} "${element.textContent.trim().slice(0, 40)}"`).join("; ");
}

/* Runs in the page: the milliseconds between two changes of a time, for eight seconds, in which the program answers four times. And the
   longest time without a frame: then the computer stood still, not the clock. */
function rhythm(selector) {
  const [gaps, until] = [[], performance.now() + 8000];
  let [shown, changed, frame, still] = [null, 0, performance.now(), 0];
  return new Promise(done => {
    (function look() {
      const [place, at] = [document.querySelector(selector), performance.now()];
      const { textContent: time } = place.querySelector(".spoken") ?? place;
      [frame, still] = [at, Math.max(still, at - frame)];
      if (time !== shown) {
        if (changed) gaps.push(Math.round(at - changed));
        [shown, changed] = [time, shown === null ? 0 : at];
      }
      if (at < until) requestAnimationFrame(look); else done({ gaps, still: Math.round(still) });
    })();
  });
}

const pause = ms => new Promise(done => setTimeout(done, ms));
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" };
const policy = JSON.parse(fs.readFileSync(path.join(TOP, "src-tauri/tauri.conf.json"), "utf8")).app.security.csp;
const HEADER = Object.entries(policy).map(([name, value]) => `${name} ${value}`).join("; ");

function serve({ url }) {
  const file = path.join(TOP, "ui", path.normalize(new URL(url).pathname));
  if (!fs.existsSync(file)) return new Response("", { status: 404 });
  return new Response(fs.readFileSync(file), { headers: { "content-type": TYPES[path.extname(file)], "content-security-policy": HEADER } });
}

const changed = (value, changes) => typeof changes === "function" ? changes(value)
  : changes && typeof changes === "object" && !Array.isArray(changes) ? { ...value, ...Object.fromEntries(Object.entries(changes).map(([key, change]) => [key, changed(value?.[key], change)])) } : changes;

let failed = 0;
async function take(name, scene, steps = [], { fails = false, ...changes } = {}, language, theme, folder) {
  const label = `${name}-${language}-${theme}`;
  const complain = text => { failed++; console.log(`${label}: WRONG: ${text}`); };
  const window = new BrowserWindow({ width: WIDTH, height: 420, useContentSize: true, frame: false, show: true, webPreferences: { backgroundThrottling: false } });
  const contents = window.webContents;
  await contents.loadURL("about:blank");
  contents.on("console-message", ({ level, message }) => { if (level === "error" || level === "warning") complain(message.slice(0, 300)); });
  contents.debugger.attach("1.3");
  const send = (method, values) => contents.debugger.sendCommand(method, values);
  const run = async expression => {
    const { result, exceptionDetails } = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (exceptionDetails) complain(`${expression.slice(0, 80)}: ${exceptionDetails.exception?.description ?? exceptionDetails.text}`);
    return result.value;
  };
  const resize = height => send("Emulation.setDeviceMetricsOverride", { width: WIDTH, height: Math.round(Math.min(HIGHEST, Math.max(120, height))), deviceScaleFactor: 2, mobile: false });
  contents.debugger.on("message", (_, method, { payload } = {}) => { if (method === "Runtime.bindingCalled") resize(Number(payload)); });
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Runtime.addBinding", { name: "fitted" });
  await send("Emulation.setTimezoneOverride", { timezoneId: "UTC" });
  await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: theme }] });
  const view = changed({ picture: scene, language, language_choice: "auto", version: "0.5.2", demo: false, settings_file: "C:\\Users\\me\\AppData\\Roaming\\local.test-queue.tray\\settings.json",
    settings_exist: true, problems: [], trouble: null, autostart: true, pause_while_playing: true }, changes);
  await send("Page.addScriptToEvaluateOnNewDocument", { source: `(${program})(${JSON.stringify(view)}, ${fails})` });
  await resize(420);
  await contents.loadURL("http://tauri.localhost/index.html");
  await pause(700);

  let hand = [0, 0];
  const mouse = (type, x = hand[0], buttons = 0) => send("Input.dispatchMouseEvent", { type, x, y: hand[1], button: buttons || type === "mouseReleased" ? "left" : "none", buttons, clickCount: type === "mouseMoved" ? 0 : 1 });
  const STEPS = {
    async hold(selector) {
      hand = await run(`(box => [box.x + box.width / 2, box.y + box.height / 2])(document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect())`);
      await mouse("mouseMoved");
      await mouse("mousePressed", hand[0], 1);
    },
    async pull(pixels) {
      for (let n = 1; n <= 8; n++) await mouse("mouseMoved", hand[0] + Number(pixels) * n / 8, 1);
      hand[0] += Number(pixels);
      await run(`window.hand = ${hand[0]}`);
      await pause(60);
    },
    release: () => mouse("mouseReleased"),
    async press(selector) { await STEPS.hold(selector); await STEPS.release(); await pause(350); },
    async key(key) {
      const windowsVirtualKeyCode = { ArrowUp: 38, ArrowDown: 40, Escape: 27, Enter: 13, Tab: 9 }[key];
      for (const type of ["rawKeyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key, code: key, windowsVirtualKeyCode });
      await pause(100);
    },
    focus: selector => run(`document.querySelector(${JSON.stringify(selector)}).focus()`),
    see: selector => run(`document.querySelector(${JSON.stringify(selector)}).scrollIntoView({ block: "end" })`),
    wait: ms => pause(Number(ms)),
    async rhythm(selector, again = 3) {
      const { gaps, still } = await run(`(${rhythm})(${JSON.stringify(selector)})`);
      console.log(`${label}: milliseconds from one second to the next: ${gaps.join(", ")}; without a frame: ${still}`);
      if (gaps.length >= 6 && Math.min(...gaps) >= 700 && Math.max(...gaps) <= 1300) return;
      if (still > 250 && again) await STEPS.rhythm(selector, again - 1); else complain("the seconds stumble");
    },
    async say(expression) { console.log(`${label}: ${await run(expression)}`); },
  };
  for (const step of steps) {
    const [verb] = step.split(" ", 1);
    await STEPS[verb](step.slice(verb.length + 1));
  }
  await mouse("mouseMoved", -10);
  await pause(350);
  await run("Promise.all(document.getAnimations().filter(one => ['next', 'gone'].includes(one.animationName)).map(one => one.finished)).then(() => 0)");
  const rest = await run(`(${leftovers})()`);
  if (rest) complain(`runs out of its place: ${rest}`);
  const { data } = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(path.join(folder, `${label}.png`), Buffer.from(data, "base64"));
  window.destroy();
}

async function sheet(name, pictures, folder) {
  const window = new BrowserWindow({ width: 1552, height: 1000, useContentSize: true, frame: false, show: true });
  await window.loadURL("about:blank");
  window.webContents.debugger.attach("1.3");
  await window.webContents.debugger.sendCommand("Emulation.setDeviceMetricsOverride", { width: 1552, height: 1000, deviceScaleFactor: 1, mobile: false });
  const figures = pictures.map(one => `<figure><img src="${one}.png" width="368"><figcaption>${one}</figcaption></figure>`).join("");
  const file = path.join(folder, `${name}.html`);
  fs.writeFileSync(file, `<!doctype html><style>body { margin: 16px; display: flex; flex-wrap: wrap; gap: 16px; align-items: start; background: #7c848e; font: 13px sans-serif; } figure { margin: 0; }</style>${figures}`);
  await window.loadFile(file);
  const { cssContentSize } = await window.webContents.debugger.sendCommand("Page.getLayoutMetrics");
  const { data } = await window.webContents.debugger.sendCommand("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { ...cssContentSize, x: 0, y: 0, scale: 1 } });
  fs.writeFileSync(path.join(folder, `${name}.png`), Buffer.from(data, "base64"));
  fs.unlinkSync(file);
  window.destroy();
}

app.whenReady().then(async () => {
  const [scenesFile, out, ...names] = process.argv.slice(process.argv.findIndex(one => path.resolve(one) === __filename) + 1);
  const [scenes, folder] = [JSON.parse(fs.readFileSync(scenesFile, "utf8")), path.resolve(out)];
  fs.mkdirSync(folder, { recursive: true });
  protocol.handle("http", serve);
  const states = scenes.running ? STATES : Object.fromEntries(Object.keys(scenes).map(name => [name, [name]]));
  const [work, sheets] = [[], []];
  for (const language of (process.env.LANGUAGES || "ru en").split(" ")) {
    for (const theme of (process.env.THEMES || "dark light").split(" ")) {
      const all = names.length ? names : Object.keys(states);
      for (let n = 0; n < all.length; n += 8) sheets.push([`sheet-${language}-${theme}-${n / 8 + 1}`, all.slice(n, n + 8).map(name => `${name}-${language}-${theme}`)]);
      for (const name of all) work.push([name, ...[...states[name], [], {}].slice(0, 3).map((part, n) => n ? part : scenes[part]), language, theme, folder]);
    }
  }
  const count = work.length;
  await Promise.all(Array.from({ length: 4 }, async () => { while (work.length) await take(...work.shift()); }));
  for (const [name, pictures] of sheets) await sheet(name, pictures, folder);
  console.log(`${count} pictures, ${failed} faults`);
  app.exit(failed ? 1 : 0);
});
process.on("unhandledRejection", error => { console.log(error.stack); app.exit(2); });
app.on("window-all-closed", () => {});
