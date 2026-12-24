#!/usr/bin/python3 -IB
"""Makes the folder that may be published: the files of one commit as the only commit of a new repository.

  release.py --names FILE --author "NAME <EMAIL>" [--from COMMIT] [--message TEXT] FOLDER

The history of a working repository can hold what its last commit no longer has, so nothing of it comes along: no old commit, no
branch, no tag and no remote. FILE has one regular expression in each line, for names that must not get out; it stays outside the
repository. Every file, every file's name, the message and the author are searched for them, and for keys and tokens as pc-run does it
before a job. On a find there is no folder. It never publishes: that is for a person who has looked at the folder."""
import argparse
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
# Neither the settings of this account nor those that a caller left: no hook, no template, no signing. And no time zone: it says where
# somebody lives.
ENV = {**{key: value for key, value in os.environ.items() if not key.startswith("GIT_")}, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "TZ": "UTC"}


def git(folder, *words, **options):
    return subprocess.run(["git", "-c", "safe.bareRepository=explicit", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *words], cwd=folder, env={**ENV, **options}, check=True, stdout=subprocess.PIPE).stdout


def pc_run():
    loader = SourceFileLoader("pc_run", str(HERE / "pc-run"))
    module = module_from_spec(spec_from_loader("pc_run", loader))
    loader.exec_module(module)
    return module


def patterns(file):
    found = [re.compile(line, re.I) for line in Path(file).read_text(encoding="utf8").splitlines() if line.strip()]
    if not found:
        sys.exit("release.py: %s names nothing to search for" % file)
    return found


def finds(texts, names, client):
    """Where something stands that must not get out, without repeating it. texts: (where, bytes)."""
    for where, data in texts:
        for number, line in enumerate(data.decode("utf8", "replace").splitlines(), 1):
            if any(name.search(line) for name in names):
                yield "%s, line %d: a name" % (where, number)
        if kind := client.secret_in(data):
            yield "%s: %s" % (where, kind)


def release(target, names, author, revision, message):
    client = pc_run()
    who = re.fullmatch(r"([^<>\n]+) <([^<>\s]+)>", author)
    if not who:
        sys.exit('release.py: --author is "NAME <EMAIL>"')
    if os.path.lexists(target):
        sys.exit("release.py: %s is there already; the release goes into a new folder" % target)
    if target == HERE or HERE in target.parents:
        sys.exit("release.py: the release goes to a place outside this repository")
    commit = git(HERE, "rev-parse", "--verify", revision + "^{commit}").decode().strip()
    # It gets its name only when nothing was found.
    with tempfile.TemporaryDirectory(prefix=".release-", dir=target.parent) as temp:
        made, packed = Path(temp) / "made", Path(temp) / "files.tar"
        made.mkdir()
        packed.write_bytes(git(HERE, "archive", "--format=tar", commit))
        with tarfile.open(packed) as tar:
            entries = [entry for entry in tar if not entry.isdir()]
            for entry in entries:
                if not entry.isfile():
                    sys.exit("release.py: %s is a link or something else that is no file" % ascii(entry.name))
                path = made / entry.name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(tar.extractfile(entry).read())
                path.chmod(0o755 if entry.mode & 0o100 else 0o644)
        texts = [(ascii(entry.name) if not any(name.search(entry.name) for name in names) else "a file", (made / entry.name).read_bytes()) for entry in entries]
        texts += [("the names of the files", "\n".join(entry.name for entry in entries).encode("utf8", "surrogateescape")), ("the message", message.encode()), ("the author", author.encode())]
        found = list(finds(texts, names, client)) + ["%s: its name looks secret" % ascii(entry.name) for entry in entries if client.is_secret(entry.name)]
        if found:
            sys.exit("release.py: nothing was made; %d finds:\n  %s" % (len(found), "\n  ".join(found)))
        git(made, "init", "-q", "-b", "main")
        git(made, "add", "-A", "-f")
        git(made, "commit", "-q", "-m", message, GIT_AUTHOR_NAME=who[1], GIT_AUTHOR_EMAIL=who[2], GIT_COMMITTER_NAME=who[1], GIT_COMMITTER_EMAIL=who[2])
        # The very files of the commit, and nothing beside them.
        if git(made, "rev-parse", "HEAD^{tree}") != git(HERE, "rev-parse", commit + "^{tree}"):
            sys.exit("release.py: the files are not those of the commit; does .gitattributes change them?")
        if git(made, "rev-list", "--all", "--count").strip() != b"1" or git(made, "remote").strip():
            sys.exit("release.py: more than one commit, or a remote")
        os.rename(made, target)
    print("%s: %d files of %s in one commit, no remote. Look at it, then publish it by hand." % (target, len(entries), commit[:9]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(usage='release.py --names FILE --author "NAME <EMAIL>" [--from COMMIT] [--message TEXT] FOLDER', allow_abbrev=False)
    parser.add_argument("--names", required=True)
    parser.add_argument("--author", required=True)
    parser.add_argument("--from", dest="revision", default="HEAD")
    parser.add_argument("--message", default="pc-run")
    parser.add_argument("folder")
    given = parser.parse_args()
    release(Path(os.path.abspath(given.folder)), patterns(given.names), given.author, given.revision, given.message)
