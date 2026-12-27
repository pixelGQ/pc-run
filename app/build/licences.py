#!/usr/bin/python3 -IB
"""Writes the licences of all crates that end up in the program, for the release.

  build/licences.py THIRD-PARTY.txt        (needs cargo and the crates of Cargo.lock, no network)

Only what is linked into the Windows program counts: neither build scripts, macros nor tests. licences/ has the texts that some crates
leave out, from their repositories. It names every crate without a text or with a licence that nobody has looked at yet."""
from collections import defaultdict
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
TARGET = "x86_64-pc-windows-msvc"
FREE = {"MIT", "Apache-2.0", "Apache-2.0 WITH LLVM-exception", "BSD-2-Clause", "BSD-3-Clause", "ISC", "Zlib", "Unicode-3.0", "MPL-2.0",
        "CC0-1.0", "0BSD", "Unlicense", "BSL-1.0", "MIT-0"}


def linked(meta):
    """The crates that the program links, without those that only run while it is built."""
    nodes = {node["id"]: node for node in meta["resolve"]["nodes"]}
    packages = {package["id"]: package for package in meta["packages"]}
    root = next(package["id"] for package in meta["packages"] if package["name"] == "test-queue")
    found, open_ones = set(), [root]
    while open_ones:
        one = open_ones.pop()
        if one in found:
            continue
        found.add(one)
        for dependency in nodes[one]["deps"]:
            runs_only_while_building = any("proc-macro" in target["kind"] for target in packages[dependency["pkg"]]["targets"])
            if not runs_only_while_building and any(kind["kind"] is None for kind in dependency["dep_kinds"]):
                open_ones.append(dependency["pkg"])
    return sorted((packages[one] for one in found if packages[one]["source"]), key=lambda package: (package["name"], package["version"]))


def allowed(expression):
    words = re.sub(r"[()]", " ", expression.replace("/", " OR "))
    return any(all(part.strip() in FREE for part in choice.split(" AND ")) for choice in words.split(" OR "))


def main(target):
    meta = json.loads(subprocess.run(["cargo", "metadata", "--locked", "--offline", "--format-version", "1", "--filter-platform", TARGET],
                                     cwd=HERE.parent, check=True, stdout=subprocess.PIPE).stdout)
    crates, texts, wrong = linked(meta), defaultdict(list), []
    for crate in crates:
        title = "%s %s" % (crate["name"], crate["version"])
        if not allowed(crate["license"] or ""):
            wrong.append("%s: %s" % (title, crate["license"]))
        folder = Path(crate["manifest_path"]).parent
        files = sorted(file for file in folder.iterdir() if file.is_file() and re.match(r"(?i)(licen[cs]e|copying|notice|unlicense)", file.name))
        files = files or sorted(HERE.glob("licences/%s.txt" % crate["name"]))
        if not files:
            wrong.append("%s: no licence file; it says %s, see %s" % (title, crate["license"], crate["repository"]))
        for file in files:
            texts["\n".join(line.rstrip() for line in file.read_text("utf-8", "replace").strip().splitlines())].append(title)
    out = ["Test Queue contains these %d crates. Their licences follow, each text once." % len(crates), ""]
    out += ["%s %s, %s, %s" % (crate["name"], crate["version"], crate["license"], crate["repository"] or "") for crate in crates]
    for text, titles in sorted(texts.items(), key=lambda item: item[1]):
        out += ["", "=" * 100, ", ".join(titles), "-" * 100, text]
    Path(target).write_text("\n".join(out) + "\n", "utf-8")
    print("%d crates, %d different texts" % (len(crates), len(texts)))
    for line in wrong:
        print("look at this: " + line)


if __name__ == "__main__":
    main(sys.argv[1]) if len(sys.argv) == 2 else sys.exit(__doc__)
