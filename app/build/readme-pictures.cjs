/* The pictures of the README: two windows side by side on a quiet ground, from the pictures that pictures.cjs made.
     electron build/readme-pictures.cjs <folder with the pictures> <folder for the result> */
const { app, BrowserWindow } = require("electron");
const fs = require("fs");
const path = require("path");

const [from, to] = process.argv.slice(-2).map(folder => path.resolve(folder));
const PAIRS = { "window": ["running", "paused"], "timetable": ["plan", "playing"] };
const GROUNDS = { light: ["#dfe5ee", "rgba(20, 30, 50, .28)", "rgba(0, 0, 0, .10)"], dark: ["#14161a", "rgba(0, 0, 0, .7)", "rgba(255, 255, 255, .10)"] };
const [WIDTH, GAP, EDGE] = [368, 36, 36];

const page = (names, language, theme) => {
  const [ground, shadow, line] = GROUNDS[theme];
  const pictures = names.map(name => fs.readFileSync(path.join(from, `${name}-${language}-${theme}.png`)).toString("base64"));
  return `<!doctype html><style>
    body { margin: 0; padding: ${EDGE}px; display: flex; gap: ${GAP}px; align-items: center; background: ${ground}; width: ${WIDTH * names.length + GAP * (names.length - 1)}px; }
    img { width: ${WIDTH}px; border-radius: 8px; outline: 1px solid ${line}; box-shadow: 0 12px 32px ${shadow}; }
  </style>${pictures.map(data => `<img src="data:image/png;base64,${data}">`).join("")}`;
};

app.commandLine.appendSwitch("force-device-scale-factor", "2");
// Otherwise it ends with the first window, on Linux and Windows.
app.on("window-all-closed", () => {});
app.whenReady().then(async () => {
  fs.mkdirSync(to, { recursive: true });
  for (const [title, names] of Object.entries(PAIRS)) for (const language of ["en", "ru"]) for (const theme of ["light", "dark"]) {
    const window = new BrowserWindow({ width: WIDTH * 2 + GAP + EDGE * 2, height: 400, useContentSize: true, frame: false, show: true });
    const file = path.join(app.getPath("temp"), `${title}.html`);
    fs.writeFileSync(file, page(names, language, theme));
    await window.loadFile(file);
    const height = await window.webContents.executeJavaScript("Promise.all([...document.images].map(image => image.decode())).then(() => Math.ceil(document.body.getBoundingClientRect().height))");
    window.setContentSize(WIDTH * 2 + GAP + EDGE * 2, height);
    await new Promise(done => setTimeout(done, 400));
    const picture = await window.webContents.capturePage();
    fs.writeFileSync(path.join(to, `${title}-${language}-${theme}.png`), picture.toPNG());
    console.log(`${title}-${language}-${theme}`, picture.getSize());
    window.destroy();
  }
  app.exit(0);
}).catch(error => { console.log(String(error)); app.exit(1); });
