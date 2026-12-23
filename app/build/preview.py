#!/usr/bin/env python3
"""Builds pages that show the flyout in every state, without the program behind it, from the JSON of `scenes`
or `recorded`. Usage: preview.py <scenes.json> <folder>. Each sheet-<language>-<theme>.html shows all states side by side."""
import json
import sys
import tomllib
from pathlib import Path

TOP = Path(__file__).resolve().parent.parent
UI = TOP / "ui"
VERSION = tomllib.loads((TOP / "Cargo.toml").read_text())["workspace"]["package"]["version"]
scenes, folder = json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2])
folder.mkdir(parents=True, exist_ok=True)

# name of the state: scene, what is clicked, changes of the view
STATES = {
    "running": ("running", [], {}),
    "free": ("running", ["#open-free"], {}),
    "free-failed": ("running", ["#open-free", "[value=stop]", "[name=minutes][value='']", "#free-now"], {}),
    "no-button": ("running", [], {"picture": {"can_pause": False}}),
    "paused": ("paused", [], {}),
    "finishing": ("finishing", [], {}),
    "idle": ("idle", [], {}),
    "free-idle": ("idle", ["#open-free"], {}),
    "fresh": ("fresh", [], {}),
    "silent": ("silent", [], {}),
    "crowded": ("crowded", [], {}),
    "welcome": ("welcome", [], {"settings_exist": False, "demo": False}),
    "welcome-broken": ("welcome", [], {"settings_exist": True, "demo": False, "problems": ["settings.json"]}),
    "settings": ("crowded", ["#open-settings"], {"problems": ["sources[2].folder", "projects[1].color"]}),
}

# Recorded answers: every scene as it is, and behind it nothing made up.
if "running" not in scenes:
    STATES = {name: (name, [], {"demo": False}) for name in scenes}

PROGRAM = """{
const view = %s, clicks = %s;
window.__TAURI__ = { core: { async invoke(command, input) {
  if (command === "view") return view;
  if (command === "fit") return parent.postMessage({ name: %s, height: input.height }, "*");
  throw new Error(command);
} } };
addEventListener("load", () => setTimeout(async () => {
  for (const selector of clicks) { document.querySelector(selector).click(); await null; }
  document.activeElement.blur();
}, 300));
}"""

SHEET = """<!doctype html><meta charset="utf-8"><style>
body { margin: 0; padding: 24px; background: %s; color: %s; font: 14px "Noto Sans", sans-serif; columns: 4 368px; column-gap: 24px; }
figure { margin: 0 0 24px; break-inside: avoid; } figcaption { padding: 6px 2px; }
iframe { display: block; width: 368px; height: 420px; border: 1px solid #8886; border-radius: 8px; box-sizing: content-box; }
</style><script>
addEventListener("message", ({ data }) => { document.getElementById(data.name).style.height = Math.min(640, data.height) + "px"; });
</script>%s"""


def merged(base, changes):
    return {**base, **{key: merged(base[key], value) if isinstance(value, dict) else value for key, value in changes.items()}}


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
            view = merged({"picture": scenes[scene], "language": language, "version": VERSION, "demo": True, "autostart": True,
                           "settings_file": "C:\\Users\\me\\AppData\\Roaming\\local.test-queue.tray\\settings.json",
                           "settings_exist": True, "problems": []}, changes)
            data = [json.dumps(item).replace("<", "\\u003c") for item in (view, clicks, name)]
            one = page.replace("style.css", f"{theme}.css").replace(
                '<script src="texts.js"', f"<script>{PROGRAM % tuple(data)}</script>\n<script src=\"texts.js\"")
            file = f"{name}-{language}-{theme}.html"
            (folder / file).write_text(one)
            figures += f'<figure><iframe id="{name}" src="{file}"></iframe><figcaption>{name}</figcaption></figure>'
        ground = ("#cfdded", "#222") if theme == "light" else ("#1b2b42", "#ddd")
        (folder / f"sheet-{language}-{theme}.html").write_text(SHEET % (*ground, figures))
