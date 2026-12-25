#!/usr/bin/env python3
"""Builds pages that show the flyout in every state, without the program behind it, from the JSON of `scenes`
or `recorded`. Usage: preview.py <scenes.json> <folder> [state ...]. Without names all states. Each sheet-<language>-<theme>.html shows all states side by side."""
import json
import sys
import tomllib
from pathlib import Path

TOP = Path(__file__).resolve().parent.parent
UI = TOP / "ui"
VERSION = tomllib.loads((TOP / "Cargo.toml").read_text())["workspace"]["package"]["version"]
scenes, folder = json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2])
folder.mkdir(parents=True, exist_ok=True)

# name of the state: scene, what is clicked or, with a ^, brought into sight, changes of the view
STATES = {
    "running": ("running", [], {}),
    "free": ("running", ["#open-free"], {}),
    "free-failed": ("running", ["#open-free", "[name=minutes][value='720']", "#free-now"], {}),
    "no-button": ("running", [], {"picture": {"can_pause": False}}),
    "paused": ("paused", [], {}),
    "finishing": ("finishing", [], {}),
    "idle": ("idle", [], {}),
    "free-idle": ("idle", ["#open-free"], {}),
    "fresh": ("fresh", [], {}),
    "silent": ("silent", [], {}),
    "crowded": ("crowded", [], {}),
    "all-waiting": ("running", ["#more", "^#waiting"], {}),
    "today": ("running", ["^#today"], {}),
    "today-crowded": ("crowded", ["^#today"], {}),
    "welcome": ("welcome", [], {"settings_exist": False, "demo": False}),
    "welcome-broken": ("welcome", [], {"settings_exist": True, "demo": False, "problems": ["settings.json"]}),
    "settings": ("running", ["#open-settings"], {"picture": {"history": {
        "folder": "C:\\Users\\me\\AppData\\Local\\local.test-queue.tray\\history", "works": True}}}),
    "settings-trouble": ("crowded", ["#open-settings"], {"problems": ["sources[2].folder", "projects[1].color"], "picture": {"history": {
        "folder": "C:\\Users\\me\\AppData\\Local\\local.test-queue.tray\\history", "works": False}}}),
}

if "running" in scenes:
    now, one = scenes["running"]["now"], scenes["running"]["running"][0]
    for name, expected in (("free-one", now - one["since"] + 290), ("free-soon", now - one["since"] + 40), ("free-unknown", None)):
        STATES[name] = ("running", ["#open-free"], {"picture": {"running": [{**one, "expected": expected}]}})
# Recorded answers: every scene as it is, and behind it nothing made up.
if "running" not in scenes:
    STATES = {name: (name, [], {"demo": False}) for name in scenes}
STATES = {name: STATES[name] for name in sys.argv[3:] or STATES}
COLUMNS = min(4, len(STATES))

PROGRAM = """{
const view = %s, clicks = %s;
window.__TAURI__ = { core: { async invoke(command, input) {
  if (command === "view") return view;
  if (command === "language") return Object.assign(view, { language: input.name === "auto" ? "ru" : input.name, language_choice: input.name });
  if (command === "fit") return parent.postMessage({ name: %s, height: input.height }, "*");
  throw new Error(command);
} } };
addEventListener("load", () => setTimeout(async () => {
  for (const selector of clicks) {
    if (selector.startsWith("^")) setTimeout(() => document.querySelector(selector.slice(1)).scrollIntoView(), 700);
    else document.querySelector(selector).click();
    await null;
  }
  document.activeElement.blur();
}, 300));
}"""

SHEET = """<!doctype html><html data-width="%d" data-height="0"><meta charset="utf-8"><style>
body { margin: 0; padding: 24px; background: %s; color: %s; font: 14px "Noto Sans", sans-serif; columns: %d 368px; column-gap: 24px; }
figure { margin: 0 0 24px; break-inside: avoid; } figcaption { padding: 6px 2px; }
iframe { display: block; width: 368px; height: 420px; border: 1px solid #8886; border-radius: 8px; box-sizing: content-box; }
</style><script>
addEventListener("message", ({ data }) => { document.getElementById(data.name).style.height = Math.min(640, data.height) + "px";
  document.documentElement.dataset.height = Math.ceil(document.body.getBoundingClientRect().height); });
</script>%s"""


def merged(base, changes):
    return {**base, **{key: merged(base[key] or {}, value) if isinstance(value, dict) else value for key, value in changes.items()}}


page, css, script = ((UI / name).read_text() for name in ("index.html", "style.css", "app.js"))
(folder / "texts.js").write_text((UI / "texts.js").read_text())
(folder / "app.js").write_text(script)
for theme in ("light", "dark"):
    query = "@media (prefers-color-scheme: dark)"
    assert query in css
    (folder / f"{theme}.css").write_text(css.replace(query, "@media all" if theme == "dark" else "@media not all")
                                         .replace("color-scheme: light dark", f"color-scheme: {theme}"))
for language in ("ru", "en"):
    for theme in ("light", "dark"):
        figures = ""
        for name, (scene, clicks, changes) in STATES.items():
            view = merged({"picture": scenes[scene], "language": language, "language_choice": "auto" if language == "ru" else language, "version": VERSION, "demo": True, "autostart": True,
                           "settings_file": "C:\\Users\\me\\AppData\\Roaming\\local.test-queue.tray\\settings.json",
                           "settings_exist": True, "problems": []}, changes)
            data = [json.dumps(item).replace("<", "\\u003c") for item in (view, clicks, name)]
            one = page.replace("style.css", f"{theme}.css").replace(
                '<script src="texts.js"', f"<script>{PROGRAM % tuple(data)}</script>\n<script src=\"texts.js\"")
            file = f"{name}-{language}-{theme}.html"
            (folder / file).write_text(one)
            figures += f'<figure><iframe id="{name}" src="{file}"></iframe><figcaption>{name}</figcaption></figure>'
        ground = ("#cfdded", "#222") if theme == "light" else ("#1b2b42", "#ddd")
        (folder / f"sheet-{language}-{theme}.html").write_text(SHEET % (394 * COLUMNS + 24, *ground, COLUMNS, figures))
