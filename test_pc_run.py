"""Offline tests of pc-run: the configuration, the snapshot, the queue, the framing and what may come back. No PC, no root."""
import ast
import contextlib
import fcntl
import hashlib
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import io
import json
import os
from pathlib import Path
import pty
import re
import select
import shlex
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import tracemalloc
import types
import unittest
import unittest.mock
import zlib

HERE = Path(__file__).resolve().parent


def load(name, file):
    loader = SourceFileLoader(name, str(HERE / file))
    module = module_from_spec(spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


sys.path.insert(0, str(HERE))
import seed_iso  # noqa: E402

client, agent, layer = load("pc_run", "pc-run"), load("pc_run_agent", "agent.py"), load("pc_run_layer", "layer.py")
locks, door = client.reader_of_locks(), layer.door()


@contextlib.contextmanager
def working_in(folder):
    """contextlib.chdir, which Python has only since 3.11."""
    before = os.getcwd()
    os.chdir(folder)
    try:
        yield
    finally:
        os.chdir(before)


def git(cwd, *args, data=None):
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           **{f"GIT_{who}_{what}": "t@example.invalid" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}}
    return subprocess.run(["git", *args], cwd=cwd, env=env, input=data, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE).stdout.decode().strip()


SUM = "sha512-" + "A" * 86 + "=="


def npm_lock(place="registry.npmjs.org", version="1.0.0", **more):
    return json.dumps({"lockfileVersion": 3, "packages": {"": {}, "node_modules/a": {"version": version, "resolved": "https://%s/a/-/a-%s.tgz" % (place, version), "integrity": SUM, **more}}})


CONFIG = {"ssh": "nowhere.invalid", "heavy": ["test/e2e/run.mjs"]}
ENVIRONMENTS = {
    "web": {"repositories": ["octo/web"], "base": True, "trust_main": True, "send": ["fixtures/localhost-*.pem"], "prepare": "npm run prepare"},
    "plain": {"repositories": []},
    "app": {"repositories": [], "layer": {"inputs": ["lock"], "mounts": ["/opt/env"]}},
}


class Case(unittest.TestCase):
    """Every test has a home of its own with a configuration in it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.config = self.root / ".config/pc-run"
        self.config.mkdir(parents=True)
        for patch in (unittest.mock.patch.object(client, "CONFIG", self.config),
                      unittest.mock.patch.multiple(client, owner_pause=lambda *_: None, watching_owner=contextlib.nullcontext),  # TrayTest has its own client
                      unittest.mock.patch.object(layer, "RECIPES", [HERE / "layers", self.config / "layers"])):
            patch.start()
            self.addCleanup(patch.stop)
        self.configure()

    def configure(self, environments=None, **changes):
        (self.config / "config.json").write_text(json.dumps({**CONFIG, **changes}))
        (self.config / "environments.json").write_text(json.dumps(ENVIRONMENTS if environments is None else environments))
        client.config.cache_clear()


class TrayTest(Case):
    """The pause that a program on the PC writes, with a clock of its own and a client of its own."""

    def setUp(self):
        super().setUp()
        self.app = load("tray_client", "pc-run")
        self.app.CONFIG, self.app.PAUSE = self.config, self.root / "pause.json"
        self.app.runtime = self.app.cache_folder = lambda: self.root
        self.app.read_tray = unittest.mock.Mock(return_value=b"")
        self.app.shared_connection = unittest.mock.Mock(side_effect=AssertionError("unexpected connection"))
        self.date = "2026-01-31T15:00:00Z"
        self.now = self.app.tray_time(self.date)
        self.app.time = types.SimpleNamespace(**dict(vars(time), time=lambda: self.now, monotonic=lambda: self.now, sleep=self.advance))

    def advance(self, seconds):
        self.now += seconds

    def file(self, **values):
        return json.dumps({"protocol": 1, "since": self.date, "until": "2026-01-31T17:00:00Z", "stop": False, **values}).encode()

    def test_times_and_limits(self):
        read = lambda data: self.app.tray_file(data, self.now)
        self.assertEqual(self.now, 1769871600)
        for data in (b"", b"{", b"[]", b'{"protocol":1,"since":"2026-01-31T15:00:00Z"}', self.file(protocol=2),
                     self.file(protocol=True), self.file(since=None), self.file(until=self.date), self.file(until="2026-01-31T14:59:59Z"),
                     self.file(since="2026-01-31T15:05:01Z"), self.file(until="2026-01-31T19:00:00+00:00"), self.file(until="2026-01-31T19:00:00Z\n"),
                     self.file(since="2026-01-31T15:00:00.12345678Z"), self.file(until="2026-02-30T16:00:00Z"),
                     self.file().ljust(1025), self.file(since="2026-01-31T03:00:00Z", until=None)):
            self.assertIsNone(read(data), data)
        self.assertFalse(read(self.file(stop=1)).stop)
        self.assertTrue(read(self.file(stop=True).ljust(1024)).stop)
        self.assertEqual(read(self.file(since="2026-01-31T15:05:00Z")).since, self.now + 300)
        for end in (None, "2026-02-01T07:00:00Z"):  # half a day at most, whatever the file says
            self.assertEqual(read(self.file(until=end)).until, self.now + 43200)
        for digits in range(1, 8):
            end = "2026-01-31T16:00:00." + "1" * digits + "Z"
            self.assertAlmostEqual(read(self.file(until=end)).until, self.now + 3600 + float("0." + "1" * digits), places=5)

    def test_missing_is_different_from_no_answer(self):
        for place in ("pc-run-pause.json", "C:/Tests/pause.json"):
            self.configure(pause_file=place)
            with unittest.mock.patch.object(client, "shared_connection", return_value=["-o", "ControlPath=/test"]), \
                    unittest.mock.patch.object(client.subprocess, "run") as scp:
                for code, error, expected in ((1, b"scp: %s: No such file or directory\n", b""), (1, b"scp: %s: Permission denied", None),
                                              (255, b"ssh: connection lost, not %s", None), (1, b"ssh: socket: No such file or directory, not %s", None)):
                    scp.return_value = types.SimpleNamespace(returncode=code, stderr=error % place.encode())
                    self.assertEqual(client.read_tray(), expected)
                    self.assertIn("ControlPath=/test", scp.call_args.args[0])
                    self.assertEqual(scp.call_args.args[0][-2], "nowhere.invalid:" + place)
                scp.side_effect = subprocess.TimeoutExpired("scp", 7)
                self.assertIsNone(client.read_tray())
        self.app.read_tray.side_effect = [None, self.file(), None, b"", self.file(), None]
        for seconds, holds in ((0, False), (14, False), (1, True), (15, True), (15, False), (15, True), (7200, False)):
            self.advance(seconds)
            self.assertEqual(bool(self.app.paused()), holds)

    def test_without_a_file_in_the_settings_nobody_asks(self):
        self.configure(pause_file="")
        self.app.config.cache_clear()
        with unittest.mock.patch.object(self.app.subprocess, "Popen", side_effect=AssertionError("a watcher")), self.app.watching_owner():
            self.assertIsNone(self.app.paused())
        self.app.read_tray.assert_not_called()

    def test_a_pause_made_longer_in_its_last_seconds_goes_on(self):
        self.app.read_tray.side_effect = [self.file(until="2026-01-31T15:00:20Z"), self.file(until="2026-01-31T15:30:00Z"), b""]
        self.assertTrue(self.app.paused())
        for seconds, holds in ((14, True), (7, True), (14, True), (1, False)):  # looks at 0, 21 and 36 s
            self.advance(seconds)
            self.assertEqual(bool(self.app.paused()), holds, self.now)
        self.assertEqual(self.app.read_tray.call_count, 3)

    def test_a_command_that_hangs_during_its_look_holds_up_nobody_for_long(self):
        self.app.read_tray.side_effect = [self.file()]
        with (self.root / "owner.lock").open("a") as lock, unittest.mock.patch.object(self.app, "OWNER_TRIES", 3):
            fcntl.flock(lock, fcntl.LOCK_EX)
            end = threading.Timer(5, fcntl.flock, (lock, fcntl.LOCK_UN))  # only a program that waits for it without a limit gets that far
            end.start()
            clock = time.monotonic()
            self.assertEqual(self.app.owner_pause().until - self.now, 7200)
            self.assertLess(time.monotonic() - clock, 4)
            self.assertEqual(self.app.owner_pause().until - self.now, 7200)  # what one found counts for the others too
            end.cancel()
            end.join()
        self.app.read_tray.assert_called_once()

    def test_concurrent_commands_share_one_look_and_notice_an_early_end(self):
        self.app.read_tray.side_effect = [self.file(), b""]
        pauses = []
        threads = [threading.Thread(target=lambda: pauses.append(self.app.owner_pause())) for _ in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.app.read_tray.assert_called_once()
        self.assertEqual((len(pauses), len(set(pauses))), (16, 1))
        self.assertEqual(pauses[0].until - self.now, 7200)
        self.advance(9)
        self.assertIsNone(self.app.owner_pause(9))
        self.assertIsNone(self.app.paused())

    def test_a_watcher_of_its_own_turns_the_guest_off_when_the_commands_have_gone(self):
        app, children, launch = self.app, [], subprocess.Popen
        app.runtime = client.runtime
        data = self.file(since=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), until=None, stop=True)
        for name, script in (("scp", 'for file; do :; done\necho look >> "$HOME/log"\necho \'%s\' > "$file"' % data.decode()),
                             ("ssh", """case "$*" in *"-O check"*) exit 0;; *"'off'"*) echo off >> "$HOME/log";; *) exit 1;; esac
echo PC-RUN-BEGIN
echo 'PC-RUN {"status":"ok"}'""")):
            (self.root / name).write_text("#!/bin/sh\n" + script + "\n")
            (self.root / name).chmod(0o755)

        def start(*args, **kwargs):
            children.append(launch(*args, **kwargs))
            self.addCleanup(children[-1].wait)
            self.addCleanup(children[-1].kill)
            return children[-1]

        with unittest.mock.patch.dict(os.environ, {"HOME": str(self.root), "PATH": str(self.root), "XDG_CACHE_HOME": str(self.root), "XDG_RUNTIME_DIR": str(self.root)}), \
                unittest.mock.patch.object(app.subprocess, "Popen", start), app.watching_owner(), app.watching_owner():
            self.assertEqual(len(children), 1)
        self.assertEqual(children[0].wait(20), 0)
        self.assertEqual((self.root / "log").read_text().splitlines(), ["look", "off"])

    def played(self, run_job, **options):
        """run() with everything but the pause played."""
        app, words = self.app, []
        git(self.root, "init", "-q")
        app.watching_owner, app.quiet_warm, app.say, app.run_job = contextlib.nullcontext, lambda: None, words.append, run_job
        app.configuration = lambda *_: {"environment": "web", "send": [], "ignored": False, "layer": None}
        app.snapshot_of = lambda *_: types.SimpleNamespace(left_out=set(), names=set(), new=[], unknown=[], no_way_back=lambda *_, **__: "", ignored_paths=list,
                                                           tree="a", head="b", base="c")
        app.remembered = lambda *_: None
        with working_in(self.root):
            code = app.run(types.SimpleNamespace(**{**dict(env=[], pictures=None, get=[], minutes=15, old_deps=False, wait=0, urgent="", first="", verbose=False), **options}), "true")
        return code, words

    def test_stopped_jobs_keep_their_turn_without_spending_retries(self):
        attempts = []

        def run_job(options, top, snapshot, job, tries):
            attempts.append((tries["started"], job["held"], job["waited"]))
            self.assertEqual(job["chat"], client.chat()["chat"])
            if len(attempts) == 7:
                return 0
            tries["started"] += 1
            tries["place"] = 2
            self.advance(16)
            self.app.read_tray.side_effect = [self.file(stop=True), b""]
            raise self.app.Lost

        with unittest.mock.patch.dict(os.environ, {"PC_RUN_CHAT": "a chat"}):
            code, words = self.played(run_job, urgent="x")
        self.assertEqual((code, attempts), (0, [(0, 16 * n, 32 * n) for n in range(7)]))
        self.assertEqual(sum("This job waits and keeps its place" in word for word in words), 6)
        self.assertEqual(sum(word == "the owner's pause is over" for word in words), 6)

    def test_a_pause_takes_nothing_of_the_time_that_a_command_waits_for_the_pc(self):
        tried = []

        def run_job(*_):
            tried.append(self.now)
            if len(tried) == 3:
                return 0
            self.app.read_tray.side_effect = [self.file(until="2026-01-31T15:20:00Z")] * 200 if len(tried) == 1 else None
            raise self.app.NotUsed("the PC is off", off=True)

        self.assertEqual(self.played(run_job, wait=1)[0], 0)
        self.assertGreater(tried[1] - tried[0], 1100)

    def test_only_one_watcher_outlives_the_last_job(self):
        app, events = self.app, []
        app.read_tray.return_value = self.file()
        began = self.now
        app.guest_is_empty = lambda: events.append(("empty", self.now - began)) or self.now - began >= 28
        app.off_for_owner = lambda pause: events.append(("off", self.now - began)) or True
        with unittest.mock.patch.object(app.subprocess, "Popen") as launch:
            locks = []

            def inherit(*args, stdin, **kwargs):
                locks.append(os.dup(stdin.fileno()))
                self.addCleanup(os.close, locks[-1])

            launch.side_effect = inherit
            with app.watching_owner(), app.watching_owner():
                launch.assert_called_once()
                self.assertTrue(launch.call_args[1]["start_new_session"])
                self.assertEqual(launch.call_args[1]["stdout"], subprocess.DEVNULL)
                app.owner_pause()
                self.advance(14)  # a late start still runs at the first look
            app.watch_owner(locks[0])
            self.assertEqual(events[0], ("empty", 25))
            self.assertEqual(events[-3:], [("empty", 28), ("empty", 33), ("off", 33)])
            app.watch_owner(locks[0])
            self.assertEqual([what for what, _ in events].count("off"), 1)

    def test_commands_replace_a_watcher_that_ended_too_early(self):
        """It lives in the terminal or the service of the command that started it, and ends with that."""
        self.app.WATCHER_SECONDS, again = 0.01, threading.Event()
        with unittest.mock.patch.object(self.app.subprocess, "Popen", side_effect=lambda *_, **__: launch.call_count > 2 and again.set()) as launch:
            with self.app.watching_owner():
                self.assertTrue(again.wait(10))
            time.sleep(0.1)
            count = launch.call_count
            time.sleep(0.1)
            self.assertEqual(launch.call_count, count)

    def test_a_service_that_may_write_only_in_its_runtime_folder(self):
        app = self.app
        app.PAUSE = Path("/proc/nothing/pause.json")
        app.read_tray.return_value = self.file()
        with unittest.mock.patch.object(app.subprocess, "Popen"), app.watching_owner():
            self.assertEqual(app.paused(), app.owner_pause())
            self.assertIsNotNone(app.paused())
        self.assertTrue((self.root / "owner.json").exists())
        with unittest.mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.root / "run")}):
            self.assertEqual(client.runtime(), self.root / "run/pc-run")
            self.assertEqual((self.root / "run/pc-run").stat().st_mode & 0o777, 0o700)

    def test_no_shutdown_during_start_or_after_the_pause(self):
        app = self.app
        app.read_tray.return_value = self.file()
        app.shared_connection = lambda: []
        app.host = unittest.mock.Mock(return_value={"status": "starting"})
        app.guest_is_empty = lambda: True
        pause = app.owner_pause()
        self.assertIsNone(app.stop_for_owner(pause, None))  # a command that did not know of it may just be starting
        self.advance(25)
        first = app.stop_for_owner(pause, None)
        self.advance(5)
        app.host.assert_not_called()
        self.assertIsNone(app.stop_for_owner(pause, first))
        app.host.assert_called_once_with([], "off")
        app.host.reset_mock()
        first = app.stop_for_owner(pause, None)
        self.advance(5)
        app.read_tray.return_value = b""
        self.advance(5)
        self.assertIsNone(app.stop_for_owner(pause, first))
        app.host.assert_not_called()

    def test_stop_does_not_wait_for_idle(self):
        app = self.app
        app.read_tray.return_value = self.file(stop=True)
        app.shared_connection, app.host = lambda: [], unittest.mock.Mock(return_value={"status": "ok"})
        app.guest_is_empty = unittest.mock.Mock(side_effect=AssertionError("asked"))
        before = self.now
        self.assertIs(app.stop_for_owner(app.owner_pause(), None), True)
        self.assertTrue(app.cut_for_owner(before))
        self.advance(1)
        self.assertFalse(app.cut_for_owner(self.now))

    def test_only_a_guest_that_says_so_is_empty(self):
        app, guest = self.app, unittest.mock.Mock()
        app.shared_connection, app.Guest = lambda: [], lambda _: guest
        for frame, empty in (((b"L", b'{"running": []}'), True), ((b"L", b'{"running": ["a: x, 3 s"]}'), False), ((b"X", b'{"refused": "x"}'), False)):
            guest.receive.return_value = frame
            self.assertEqual(app.guest_is_empty(), empty)
        guest.hello.side_effect = app.Lost
        for answer, empty in (({"status": "ok", "state": "Off"}, True), ({"status": "ok", "state": "Running"}, False), ({"status": "missing"}, True), ({"status": "error"}, False)):
            app.host = lambda *_: answer
            self.assertEqual(app.guest_is_empty(), empty)

    def test_status_resume_overlap_and_waiting_jobs(self):
        app = self.app
        app.read_tray.return_value = self.file(until="2026-01-31T15:30:00Z")
        app.say = unittest.mock.Mock()
        app.set_pause(45, None, "a trial")
        self.assertEqual(app.paused(), app.own_pause())
        app.set_pause(5, None, "a trial")
        owner = app.paused()
        self.assertEqual(owner, app.owner_pause())
        app.main(["--resume"])
        self.assertIsNone(app.planned_pause())
        app.say.assert_called_with(app.pause_line(owner) + ". That pause ends on the PC, in the program that made it")
        app.shared_connection.side_effect = app.NotUsed("off")
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(app.NotUsed):
            app.status()
        self.assertIn("the owner uses the PC until ", out.getvalue())
        guest = unittest.mock.Mock()
        app.leave_queue_at_pause(guest, {"started": False, "over": False})
        guest.child.kill.assert_called_once()

    def test_a_pause_during_packing_never_sends_go(self):
        app, guest = self.app, unittest.mock.Mock()
        guest.receive.return_value = (b"N", b'{"have":[]}')
        app.connect, app.leave_queue_at_pause = lambda *_: guest, lambda *_: None
        app.read_tray.return_value = self.file()
        with self.assertRaises(app.Lost):
            app.run_job(None, self.root, types.SimpleNamespace(pack=lambda *_: b"x"), {"environment": "web", "layer": None}, {})
        self.assertEqual([call[0][0] for call in guest.send.call_args_list], [b"J", b"P"])
        guest.close.assert_called_once()


class RepositoryCase(Case):
    def setUp(self):
        super().setUp()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        self.write(".gitignore", "ignored/\n")
        self.write("kept.txt", "one\n")
        self.write("gone.txt", "bye\n")
        self.write(".env.example", "TOKEN=\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "base")

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def take(self):
        """In an environment that trusts its main; the default is in StrictTest."""
        temp = Path(tempfile.mkdtemp(dir=self.root))
        return client.Snapshot(self.repo, temp, strict=False).take()

    def files(self, shot, tree):
        return set(shot.git("ls-tree", "-r", "--name-only", tree).decode().split())


class SnapshotTest(RepositoryCase):
    def test_carries_uncommitted_new_and_deleted_files_and_leaves_the_repository_alone(self):
        self.write("kept.txt", "two\n")
        self.write("new file.py", "new\n")
        self.write("ignored/x", "x")
        (self.repo / "gone.txt").unlink()
        before = (git(self.repo, "status", "--porcelain"), git(self.repo, "count-objects"))
        shot = self.take()
        listed = shot.git("ls-tree", "-r", "--name-only", shot.tree).decode().splitlines()
        self.assertEqual(listed, [".env.example", ".gitignore", "kept.txt", "new file.py"])
        self.assertEqual(shot.git("cat-file", "blob", shot.tree + ":kept.txt"), b"two\n")
        self.assertEqual(before, (git(self.repo, "status", "--porcelain"), git(self.repo, "count-objects")))

    def test_what_only_the_users_own_git_ignores_stays_here_and_nothing_else_of_it_counts(self):
        home, ran = self.root / "home", self.root / "ran"
        (home / ".config/git").mkdir(parents=True)
        (home / ".config/git/ignore").write_text("*.default.py\n")
        (home / "my ignore").write_text("*.mine.py\n")
        (home / "more").write_text("[core]\n\texcludesFile = ~/my ignore\n")
        script = home / "script"
        script.write_text("#!/bin/sh\ntouch '%s'\ncat\n" % ran)
        script.chmod(0o755)
        others = '[core]\n\tfsmonitor = "%(s)s"\n\thooksPath = "%(h)s"\n[filter "x"]\n\tclean = "%(s)s"\n\trequired = true\n' % {"s": script, "h": home}
        self.write(".gitattributes", "*.x.py filter=x\n")
        self.write("a.x.py", "filtered")
        self.write("a.mine.py", "mine")
        self.write("a.default.py", "default")
        self.write("a.py", "x")
        environ = {key: value for key, value in os.environ.items() if key != "XDG_CONFIG_HOME" and not key.startswith("GIT_")}
        for text, stays in (("[include]\n\tpath = more\n", "a.mine.py"), ("", "a.default.py")):
            (home / ".gitconfig").write_text(text + others)
            with self.subTest(stays), unittest.mock.patch.dict(os.environ, {**environ, "HOME": str(home)}, clear=True):
                shot = self.take()
                self.assertEqual({"a.mine.py", "a.default.py", "a.py"} - self.files(shot, shot.tree), {stays})
                self.assertFalse(ran.exists())
        (home / ".gitconfig").write_text("[core\n")  # what it ignores cannot be known
        with unittest.mock.patch.dict(os.environ, {**environ, "HOME": str(home)}, clear=True):
            self.assertRaises(client.NotUsed, self.take)

    def test_a_repository_cannot_lift_what_the_user_ignores(self):
        home = self.root / "home"
        home.mkdir()
        (home / "ignore").write_text("*.mine.py\nprivate/\n")
        (home / ".gitconfig").write_text("[core]\n\texcludesFile = ~/ignore\n")
        (self.repo / ".git/info/exclude").write_text("*.local.py\n")
        self.write(".gitignore", "ignored/\n!*.mine.py\n!*.local.py\n!private/\n!private/**\n")
        for name in ("a.mine.py", "sub/b.mine.py", "c.local.py", "private/d.py", ":x.mine.py", "[ab].mine.py", "e.py", ":e.py", "[a].e.py"):
            self.write(name, "x of " + name)
        self.write("copy.py", "x of a.mine.py")
        environ = {key: value for key, value in os.environ.items() if key != "XDG_CONFIG_HOME" and not key.startswith("GIT_")}
        with unittest.mock.patch.dict(os.environ, {**environ, "HOME": str(home)}, clear=True):
            shot = self.take()
        self.assertIn("copy.py (the same as a.mine.py)", shot.left_out)
        self.assertEqual(self.files(shot, shot.tree), {".env.example", ".gitignore", "kept.txt", "gone.txt", "e.py", ":e.py", "[a].e.py"})
        self.assertEqual({line.split()[0] for line in shot.left_out}, {"a.mine.py", "sub/b.mine.py", "c.local.py", "private/d.py", '":x.mine.py"', '"[ab].mine.py"', "copy.py"})

    def test_a_branch_cannot_lift_what_main_ignores(self):
        """Whoever writes the branch writes its .gitignore too, and must not get the user's file by that."""
        self.write(".gitignore", "ignored/\nlocal_settings.py\ndist/\n*.mine.py\n!our.mine.py\n")
        self.write("app/.gitignore", "/only.py\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "main")
        git(self.repo, "checkout", "-qb", "work")
        self.write(".gitignore", "!*\nfresh.py\n")
        self.write("app/.gitignore", "")
        git(self.repo, "commit", "-qam", "lift")
        here = ("local_settings.py", "dist/o.js", "app/only.py", "x.mine.py", "ignored/y.py", "our.mine.py", "only.py", "fresh.py", "new.py")
        for name in here:
            self.write(name, "x of " + name)
        self.write("copy.py", "x of local_settings.py")
        shot = self.take()
        self.assertEqual(self.files(shot, shot.tree) & {*here, "copy.py"}, {"our.mine.py", "only.py", "new.py"})
        self.assertEqual(set(shot.new), {"our.mine.py", "only.py", "new.py", "copy.py"})  # the copy is found later
        self.assertIn("copy.py (the same as local_settings.py)", shot.left_out)
        self.assertIn("local_settings.py (main ignores it, this branch does not, and git does not know it; git add -N sends it)", shot.left_out)
        git(self.repo, "add", "-N", "local_settings.py")
        shot = self.take()
        self.assertIn("local_settings.py", self.files(shot, shot.tree))
        # On main itself its last commit counts, not a change that nobody committed.
        git(self.repo, "reset", "-q", "--hard")
        git(self.repo, "checkout", "-q", "main")
        self.write(".gitignore", "")
        self.assertNotIn("dist/o.js", self.files(shot := self.take(), shot.tree))

    def test_a_branch_cannot_open_a_folder_for_replacement(self):
        self.write(".gitignore", "*.local.json\ndist/\n")
        self.write("app/known.js", "known")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "main")
        git(self.repo, "checkout", "-qb", "work")
        self.write(".gitignore", "*.local.json\ndist/\napp/\nout/\n")
        git(self.repo, "commit", "-qam", "app is a build's, they say")
        for name in ("app/my.local.json", "dist/o.js", "out/o.js", "mine/o.js"):
            self.write(name, "mine")
        way = lambda shot, name, get: shot.no_way_back(name, ignored=shot.ignored_paths([get]))
        shot = self.take()
        for name, get in (("app/my.local.json", "app"), ("out/o.js", "out")):
            self.assertIn("on main too", way(shot, name, get))
        for name, get in (("dist/o.js", "dist"), ("app/my.local.json", "app/my.local.json"), ("app/new.js", "app")):
            self.assertEqual(way(shot, name, get), "")
        # What the user's own list names is his word, and a repository without a main has no other.
        (self.repo / ".git/info/exclude").write_text("out/\n")
        self.assertEqual(way(self.take(), "out/o.js", "out"), "")
        git(self.repo, "branch", "-qD", "main")
        shot = self.take()
        self.assertEqual(way(shot, "out/o.js", "out"), "")
        self.assertIn("on main too", way(shot, "dist/o.js", "dist"))

    def test_the_author_of_a_branch_does_not_choose_which_main_is_asked(self):
        """The merge base is as old as the branch wants; what main ignores today counts too."""
        self.write("app/known.js", "known")
        self.write(".gitignore", "app/\n")
        git(self.repo, "add", "-A", "-f")
        git(self.repo, "commit", "-qm", "app was a build's once")
        git(self.repo, "branch", "old")
        self.write(".gitignore", "local_settings.py\ndist/\n")
        git(self.repo, "commit", "-qam", "today")
        way = lambda shot, name, get: shot.no_way_back(name, ignored=shot.ignored_paths([get]))
        with self.subTest("a branch from before main ignored the file"):
            git(self.repo, "checkout", "-q", "old")
            self.write("local_settings.py", "mine")
            shot = self.take()
            self.assertNotIn("local_settings.py", self.files(shot, shot.tree))
            self.assertIn("main ignores it", "".join(line for line in shot.left_out if line.startswith("local_settings.py")))
        with self.subTest("--get, where only an old commit of main ignored the folder"):
            self.write("app/mine.js", "mine")
            self.assertIn("on main too", way(self.take(), "app/mine.js", "app"))
        with self.subTest("a branch without a common commit"):
            git(self.repo, "checkout", "-q", "--orphan", "alone")
            self.write(".gitignore", "dist/\napp/\n")
            git(self.repo, "add", ".gitignore")
            git(self.repo, "commit", "-qm", "alone")
            self.write("dist/o.js", "mine")
            shot = self.take()
            self.assertNotIn("local_settings.py", self.files(shot, shot.tree))
            self.assertEqual(way(shot, "dist/o.js", "dist"), "")
            self.assertIn("on main too", way(shot, "app/mine.js", "app"))

    def test_a_file_too_large_to_be_searched_stays(self):
        git(self.repo, "checkout", "-qb", "work")
        token = "gh" + "p_" + "a1" * 18
        for name, text in (("a.txt", "x" * 101), ("b.txt", token), ("c.txt", "y" * 100), ("d.txt", "z" * 3000), ("e.txt", "fine")):
            self.write(name, text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "x")
        with unittest.mock.patch.object(client, "MAX_FILE", 100):
            for strict in (False, True):
                shot = client.Snapshot(self.repo, tempfile.mkdtemp(dir=self.root), strict=strict, notes=False).take()
                self.assertEqual(self.files(shot, shot.tree) & {"a.txt", "b.txt", "c.txt", "d.txt", "e.txt"}, {"c.txt", "e.txt"})
                self.assertEqual({line for line in shot.left_out if line[:2] in ("a.", "b.", "d.")},
                                 {"b.txt (holds a token)", *("%s (holds more than 0 MB, so nobody looked into it)" % name for name in ("a.txt", "d.txt"))})
            shot = client.Snapshot(self.repo, tempfile.mkdtemp(dir=self.root), strict=False, send=["a.txt"]).take()
            self.assertIn("a.txt", self.files(shot, shot.tree))

    def test_hooks_of_the_configuration_never_run(self):
        """Since git 2.54 a hook can stand there too, and core.hooksPath does not count for it."""
        mark = self.root / "ran"
        with open(self.repo / ".git/config", "a") as config:
            for name in ("a", "", "b.c=d"):
                config.write('[hook "%s"]\n\tevent = post-index-change\n\tcommand = touch \'%s\'\n' % (name, mark))
        for programs in (True, False):
            self.write("kept.txt", "changed %s\n" % programs)
            shot = client.Snapshot(self.repo, tempfile.mkdtemp(dir=self.root), strict=False, programs=programs).take()
            self.assertFalse(mark.exists())
            for name in ("a", "", "b.c=d"):
                self.assertEqual(shot.git("config", "--get", "hook.%s.enabled" % name), b"false\n")
        if tuple(map(int, re.findall(r"\d+", git(self.repo, "--version"))[:2])) >= (2, 54):
            git(self.repo, "add", "kept.txt")
            self.assertTrue(mark.exists(), "else this test says nothing")

    def test_a_file_whose_filter_does_not_run_here_stays(self):
        home = self.root / "home"
        home.mkdir()
        (home / "attributes").write_text("*.global.py filter=hide\n")
        (home / ".gitconfig").write_text('[core]\n\tattributesFile = ~/attributes\n[filter "hide"]\n\tclean = "sed s/SECRET/HIDDEN/"\n')
        self.write(".gitattributes", "*.ini* filter=hide\n*.own.py filter=here\n*.off.py -filter\n")
        self.write("old.ini", "HIDDEN\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "with a filter")
        git(self.repo, "config", "filter.here.clean", "sed s/SECRET/HIDDEN/")
        for name in ("old.ini", "new.ini.py", "x.global.py", "x.own.py", "x.off.py", "x.py"):
            self.write(name, "SECRET\n" + name)
        self.write("copy.py", "SECRET\nold.ini")
        environ = {key: value for key, value in os.environ.items() if key != "XDG_CONFIG_HOME" and not key.startswith("GIT_")}
        with unittest.mock.patch.dict(os.environ, {**environ, "HOME": str(home)}, clear=True):
            shot = self.take()
        files = self.files(shot, shot.tree)
        self.assertEqual({name for name in files if name[0] in "onx"}, {"x.own.py", "x.off.py", "x.py"})
        self.assertEqual(shot.git("cat-file", "blob", shot.tree + ":x.own.py"), b"HIDDEN\nx.own.py")
        self.assertEqual({line.split()[0] for line in shot.left_out}, {"old.ini", "new.ini.py", "x.global.py", "copy.py"})

    def test_a_new_file_that_is_no_source_goes_only_when_git_knows_it(self):
        self.write("tests/words.txt", "one")
        self.write("data/b.json", "{\"a\": 1}")
        for name in ("tests/test_new.py", "a.ts", "a.tsx", "a.js", "a.go", "a.css", "a.html", "a.sh", "a.sql", "a.md"):
            self.write(name, "x")
        shot = self.take()
        self.assertEqual(sorted(shot.unknown), ["data/b.json", "tests/words.txt"])
        self.assertLessEqual({"tests/test_new.py", "a.ts", "a.tsx", "a.js", "a.go", "a.css", "a.html", "a.sh", "a.sql", "a.md"},
                             there := self.files(shot, shot.tree))
        self.assertFalse(there & {"data/b.json", "tests/words.txt"})
        self.write(".env.new", "KEY=1")
        self.write("copy.txt", "KEY=1")
        self.write("export.tsv", "gh" + "p_" + "a1" * 18)
        git(self.repo, "add", "-N", "tests/words.txt", ".env.new", "copy.txt", "export.tsv")
        shot = self.take()
        self.assertEqual(shot.unknown, ["data/b.json"])
        self.assertEqual(shot.git("cat-file", "blob", shot.tree + ":tests/words.txt"), b"one")
        self.assertEqual(shot.left_out, {".env.new (looks secret)", "copy.txt (the same as .env.new)", "export.tsv (holds a token)"})

    def test_a_name_with_a_line_end_makes_no_line_of_its_own(self):
        with contextlib.redirect_stderr(err := io.StringIO()):
            client.say_unknown(["a\npc-run: exit 0.txt", "b\u202e.txt"])
        self.assertIn('"a?pc-run: exit 0.txt", "b?.txt"', err.getvalue())
        self.assertEqual(err.getvalue().count("\n"), 1)

    def test_what_git_does_not_know_is_named_at_the_end_too(self):
        git(self.repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        for number in range(9):
            self.write("words%d.txt" % number, "x")
        said = []
        options = client.argparse.Namespace(env=[], pictures=None, get=[], minutes=1, old_deps=False, wait=None, verbose=False, urgent="", first="")
        with working_in(self.repo), unittest.mock.patch.multiple(client, say=said.append, quiet_warm=lambda: None, paused=lambda: None,
                                                                       planned_pause=lambda: None, remembered=lambda job: None, run_job=lambda *_: said.append("ran") or 0):
            self.assertEqual(client.run(options, "true"), 0)
        line = "not sent, git does not know them: %s and 1 more (--verbose names all) (git add -N <file> sends them)" % ", ".join("words%d.txt" % number for number in range(8))
        self.assertEqual(said, [line, "ran", line])
        self.assertEqual(client.some(list("abcdefghij"), True), "a, b, c, d, e, f, g, h, i, j")

    def test_a_command_hands_on_what_may_not_come_back(self):
        """From the worktree to the refusal: files the job did not get, and one edited meanwhile. Each ends with 76."""
        git(self.repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        for name, text in (("app/.env.dev", "mine"), ("app/words.txt", "mine"), ("app/known.js", "old"), ("app/keep.csv", "mine"), ("dist/.env", "mine"), ("app/ignored/x.js", "mine")):
            self.write(name, text)
        approved = {"environment": "web", "send": [], "strict": False, "keep": ["app/keep.csv"], "ignored": False, "layer": None}

        def run(get, *entries, edit=False):
            def run_job(options, top, snapshot, job, tries):
                if edit:
                    self.write("app/known.js", "edited")
                end = {"code": 0, "times": {}, "memory_mb": 1}
                return client.finish(end, OutputTest.archive(self, *((name, tarfile.REGTYPE) for name in entries)), options, top, job, 0, {"started": 1})
            said = []
            options = client.argparse.Namespace(env=[], pictures=None, get=get, minutes=1, old_deps=False, wait=None, verbose=False, urgent="", first="", started=0)
            with working_in(self.repo), unittest.mock.patch.multiple(client, say=said.append, quiet_warm=lambda: None, paused=lambda: None, planned_pause=lambda: None,
                                                                           remembered=lambda *_: None, run_job=run_job, configuration=lambda top: approved):
                return client.run(options, "true"), "\n".join(said)

        for name, words in (("app/.env.dev", "looks secret"), ("app/words.txt", "git does not know"), ("app/keep.csv", "the environment keeps it"), ("app/new.key", "looks secret"), ("app/ignored/x.js", "it is ignored")):
            code, said = run(["app"], "get/app/known.js", "get/" + name)
            self.assertEqual(code, 76)
            self.assertRegex(said, "results were not taken: %s is not written here: .*%s" % (re.escape(name), words))
            self.assertEqual((self.repo / "app/known.js").read_text(), "old")
            if name == "app/ignored/x.js":  # named itself, it may be replaced
                self.assertEqual(run([name], "get/" + name)[0], 0)
                continue
            with self.assertRaisesRegex(client.Refused, words):
                run([name])
        code, said = run(["app"], "get/app/known.js", edit=True)
        self.assertEqual((code, (self.repo / "app/known.js").read_text()), (76, "edited"))
        self.assertIn("app/known.js changed here while the job ran", said)
        self.assertEqual(run(["app"], "get/app/known.js", "get/app/new.js")[0], 0)
        self.assertEqual((self.repo / "app/known.js").read_text(), "ok")

    def test_get_replaces_only_what_the_job_got_or_what_lies_in_an_ignored_path(self):
        source = self.root / "source"
        source.mkdir()
        git(source, "init", "-q")
        (source / "x.js").write_text("old")
        git(source, "add", "-A")
        git(source, "commit", "-qm", "x")
        git(self.repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "app/sub")
        self.write(".gitignore", "*.local.json\ndist/\nvendor/\n")
        self.write("app/known.js", "known")
        self.write("dist/tracked.js", "tracked")
        git(self.repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", "-f", str(source), "vendor")
        git(self.repo, "add", "-A")
        git(self.repo, "add", "-f", "dist/tracked.js")
        git(self.repo, "commit", "-qm", "x")
        for name in ("app/my.local.json", "app/sub/x.js", "app/clone/y.js", "dist/o.js", "dist/.env", "vendor/x.js"):
            self.write(name, "mine")
        git(self.repo / "app/clone", "init", "-q")
        shot = self.take()
        way = lambda name, *get: shot.no_way_back(name, ignored=shot.ignored_paths(get))
        for name in ("app/my.local.json", "app/clone/y.js"):
            self.assertIn("ignored or belongs to another repository", way(name, "app"))
        for name in ("app/sub/x.js", "vendor/x.js"):
            self.assertIn("belongs to a submodule", way(name, "app", "vendor"))
        self.assertIn("looks secret", way("dist/.env", "dist"))
        self.assertTrue(way("dist/o.js", "app"))
        for name, get in (("app/known.js", "app"), ("app/new.js", "app"), ("dist/o.js", "dist"), ("dist/tracked.js", "dist"), ("dist/new.js", "dist"),
                          ("app/my.local.json", "app/my.local.json"), ("app", "app"), ("dist", "dist")):
            self.assertEqual(way(name, get), "", name)

    def test_a_replacement_in_git_hides_nothing(self):
        """git shows the replacement of an object where it is read, and packs the object itself."""
        token = "gh" + "p_" + "a1" * 18
        git(self.repo, "checkout", "-qb", "work")
        self.write("shown.txt", token)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "x")
        self.write("harmless.txt", "harmless")
        git(self.repo, "replace", git(self.repo, "rev-parse", "HEAD:shown.txt"), git(self.repo, "hash-object", "-w", "harmless.txt"))
        shot = self.take()
        self.assertIn("shown.txt (holds a token)", shot.left_out)
        self.assertNotIn("shown.txt", self.files(shot, shot.tree))

    def test_new_source_in_a_folder_for_secrets_goes_only_when_git_knows_it(self):
        self.write("src/secrets/old.ts", "old")
        self.write("Secrets/prod.json", "{\"a\": 1}")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "a feature")
        for name, text in (("secrets/passwords.md", "one"), (".ssh/hosts.sh", "two"), ("src/Secrets/new.ts", "three"), ("copy.md", "one"),
                           ("ignored/secrets/x.md", "four"), ("copy2.md", "four"), ("src/secrets/again.ts", "old")):
            self.write(name, text)
        shot = self.take()
        self.assertEqual({name for name in self.files(shot, shot.tree) if not name.startswith((".gitignore", ".env")) and "txt" not in name}, {"src/secrets/old.ts"})
        self.assertLessEqual({"secrets/passwords.md (in a folder for secrets, and git does not know it)", "copy.md (the same as secrets/passwords.md)",
                              "copy2.md (the same as ignored/secrets/x.md)", "Secrets/prod.json (looks secret)"}, shot.left_out)
        git(self.repo, "add", "-N", "src/Secrets/new.ts")
        self.assertIn("src/Secrets/new.ts", self.files(shot := self.take(), shot.tree))

    def test_a_copy_of_what_a_filter_changes_stays_and_the_file_itself_goes(self):
        git(self.repo, "config", "filter.crypt.clean", "sed s/SECRET/HIDDEN/")
        git(self.repo, "config", "filter.lfs.clean", "cat")
        self.write(".gitattributes", "*.crypt filter=crypt\n*.big filter=lfs\n")
        for name, text in (("a.crypt", "SECRET\n"), ("same.crypt", "nothing to hide\n"), ("b.big", "large\n")):
            self.write(name, text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "with a filter")
        for name, text in (("copy.md", "SECRET\n"), ("big.md", "large\n")):
            self.write(name, text)
        shot = self.take()
        self.assertIn("copy.md (the same as a.crypt)", shot.left_out)
        self.assertLessEqual({"a.crypt", "same.crypt", "b.big", "big.md"}, self.files(shot, shot.tree))
        self.assertEqual(shot.git("cat-file", "blob", shot.tree + ":a.crypt"), b"HIDDEN\n")

    def test_a_file_that_became_a_folder(self):
        (self.repo / "gone.txt").unlink()
        self.write("gone.txt/inside.py", "x")
        shot = self.take()
        self.assertIn("gone.txt/inside.py", self.files(shot, shot.tree))

    def test_secrets_stay_here_committed_or_not(self):
        self.write("infra/.env.prod", "KEY=1")
        self.write("tls/origin.pem", "x")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "secrets")
        self.write(".env", "KEY=2")
        self.write("notes.md", "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n")
        shot = self.take()
        for tree in (shot.tree, shot.head, shot.base):
            self.assertEqual(self.files(shot, tree) - {".env.example", ".gitignore", "kept.txt", "gone.txt"}, set())
        self.assertEqual(len(shot.left_out), 4)
        # A project may name committed test keys that are harmless.
        shot = client.Snapshot(self.repo, tempfile.mkdtemp(dir=self.root), ["tls/*.pem"], False).take()
        self.assertIn("tls/origin.pem", self.files(shot, shot.tree))
        # Not even as an object in the pack.
        listed = shot.objects(shot.tree) | shot.objects(shot.head)
        self.assertNotIn(git(self.repo, "rev-parse", "HEAD:infra/.env.prod"), listed)

    def test_a_key_or_token_stays_here_whatever_the_file_is_called(self):
        key, token = "-----BEGIN " + "PRIVATE KEY-----\n", "gh" + "p_" + "a1" * 18
        self.write("changed.txt", "harmless\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "main")
        git(self.repo, "checkout", "-qb", "work")
        self.write("committed.txt", "x = '%s'\n" % token)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "in the last commit only")
        (self.repo / "committed.txt").unlink()
        self.write("staged.txt", "a\n" * 900_000 + key)
        git(self.repo, "add", "staged.txt")
        self.write("twin.txt", "a\n" * 900_000 + key)
        self.write("changed.txt", key)
        self.write("new.json", json.dumps(list(range(64))))
        self.write(".env.example", "TOKEN=" + token)
        self.write("src/fine.ts", "const privateKey = readKey();\n")
        self.write("src/secrets/fine.ts", "x\n")
        git(self.repo, "add", "-N", "twin.txt", "new.json", "src/secrets/fine.ts")
        shot = self.take()
        self.assertEqual(self.files(shot, shot.tree), {".gitignore", "kept.txt", "gone.txt", "src/fine.ts", "src/secrets/fine.ts"})
        self.assertNotIn("committed.txt", self.files(shot, shot.head))
        self.assertEqual({line.split()[0] for line in shot.left_out},
                         {"committed.txt", "staged.txt", "twin.txt", "changed.txt", "new.json", ".env.example"})
        self.assertFalse([line for line in shot.left_out if token in line or "BEGIN" in line])
        # Freed only by its exact path, not by a pattern.
        for send, there in ((["*.txt"], False), (["staged.txt"], True)):
            shot = client.Snapshot(self.repo, tempfile.mkdtemp(dir=self.root), send, False).take()
            self.assertEqual("staged.txt" in self.files(shot, shot.tree), there)
            self.assertNotIn("twin.txt", self.files(shot, shot.tree))

    def test_a_repository_without_a_main_is_read_whole(self):
        self.write("notes.txt", "AKI" + "A" + "ABCDEFGH23456789\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "x")
        git(self.repo, "branch", "-m", "main", "trunk")
        shot = self.take()
        self.assertNotIn("notes.txt", self.files(shot, shot.tree) | self.files(shot, shot.head) | self.files(shot, shot.base))

    def test_names_that_hold_secrets(self):
        for name in (".env", ".envrc", ".env-prod", ".env_local", "prod.env", ".npmrc", ".pypirc", ".dockerconfigjson",
                     "credentials", "infra/credentials.yml", "kubeconfig", "wg0.conf", "a.ovpn", "x.tfvars", "x.keystore",
                     "AuthKey.p8", "bot.session", "id.json", "main-keypair.json", "secrets/db.txt", "secrets/deploy/token",
                     ".ssh/config", ".aws/anything", "id_ed25519", "secrets.yaml", "Secrets/prod.json", "a/.SSH/config"):
            self.assertTrue(client.is_secret(name, False), name)
            self.assertTrue(client.is_secret(name), name)
        self.assertTrue(client.is_secret("a/.env.example"))
        for name in (".env.example", ".env-sample", "id_rsa.pub", "src/credentials.ts", "src/secrets/server.ts",
                     "secrets/README.md", "environment.ts", "session.py", "package.json", "docs/keypair.md"):
            self.assertFalse(client.is_secret(name, False), name)

    def test_keys_of_pgp_and_age_are_private_keys(self):
        for text in ("-----BEGIN PGP " + "PRIVATE KEY BLOCK-----", "AGE-SECRET-" + "KEY-1" + "Q3Z7" * 14 + "AB", "AGE-SECRET-" + "KEY-PQ-1" + "Q3Z7" * 14):
            self.assertEqual(client.secret_in(b"x\n" + text.encode() + b"\n"), "a private key", text)
        for text in ("-----BEGIN PGP PUBLIC KEY BLOCK-----", "age1" + "q3z7" * 14, "AGE-SECRET-KEY-1..."):
            self.assertEqual(client.secret_in(text.encode()), "", text)

    def test_a_login_for_a_registry_of_packages(self):
        value = "Zk3pq9" * 5
        address = "https://npm.corp/a.tgz?x=1&access_token=" + value
        for text in ("//npm.corp/:_authToken=" + value, "'//npm.corp/:_authToken': " + value, "npmAuthToken: " + value, 'npmAuthToken: "%s"' % value, "npmAuthIdent: bot" + ":Zk3pq9x", 'npmAuthIdent: "%s"' % ("Ym90Olpr" * 2),
                     '"resolved": "%s"' % address, '  resolved "%s#a1"' % address, "resolution: {integrity: sha512-x, tarball: %s}" % address, "--extra-index-url " + address,
                     'sdist = { url = "%s", hash = "sha256:a" }' % address, "tarball: https://npm.corp/a.tgz?token=" + value):
            self.assertEqual(client.secret_in(text.encode()), "a login", text)
        for text in ("npmAuthToken: ${NPM_TOKEN}", "_authToken: process.env.THE_TOKEN_OF_THE_REGISTRY_1", "_authToken: string_without_any_digit_in_it", "npmAuthIdent: ${NPM_IDENT}", "npmAuthIdent: aWordOfLettersWithNoDigit",
                     '"resolved": "https://registry.npmjs.org/a/-/a-1.0.0.tgz"', '"resolved": "https://npm.corp/a.tgz?token=${TOKEN}"', 'const picture = "%s"' % address):
            self.assertEqual(client.secret_in(text.encode()), "", text)

    def test_the_search_needs_little_memory(self):
        """A stranger's repository is searched before the approval, and one file of 60 MB ended that with a MemoryError."""
        address = b"postgres" + b"://app:Zk3pq9x@"
        for name, text in (("UTF-16", ("INSERT a line\r\n" * 280_000).encode("utf-16-le")), ("big endian", ("a line\r\n" * 500_000).encode("utf-16-be")),
                           ("rows of one INSERT", b"INSERT INTO a VALUES (1" + b"),(" * 2_700_000), ("many inserts", b"INSERT a\n" * 900_000),
                           ("a long host", address + b"a." * 4_000_000 + b"!"), ("a host of one part", address + b"a" * 8_000_000 + b".test")):
            tracemalloc.start()
            try:
                client.secret_in(text)
                client.rows_in(text)
                self.assertLess(tracemalloc.get_traced_memory()[1], 5 * len(text), name)  # was 30 to 75 times as much
            finally:
                tracemalloc.stop()

    def test_a_password_in_an_address(self):
        at = "://%s:%s@%s/db"
        for user, password, host in (("app", "Zk3_pq9%40x", "db"), ("", "r3dis-pw", "10.0.0.4:6379"), ("bot", "h7Tq2", "localhost"),
                                     ("me", "hunter22", "my-example.com"), ("me", "hunter22", "notexample.com"), ("me", "hunter22", "example.com.de")):
            self.assertEqual(client.secret_in(("URL=postgres" + at % (user, password, host)).encode()),
                             "a password in an address", (user, host))
        for user, password, host in (("user", "password", "192.168.1.4"), ("app", "app", "db"), ("me", "hunter22", "db.example.com"),
                                     ("me", "hunter22", "x.test"), ("me", "hunter22", "a-b.c_d.example.org:5432"), ("me", "hunter22", "example"), ("$USER", "$PASS", "db"), ("u", "${PASS}", "db"),
                                     ("%s", "%s", "%s"), ("u", "%(password)s", "db")):
            self.assertEqual(client.secret_in(("postgres" + at % (user, password, host)).encode()), "", (user, password, host))
        self.assertEqual(client.secret_in(b"see https://host:8080/a and mail me@example.org"), "")

    def test_a_file_that_vanishes_while_git_looks_is_no_failure(self):
        self.write("short.py", "x")
        self.write("stays.py", "x")
        real = client.os.lstat

        def lstat(path, **options):
            if str(path).endswith("short.py"):
                Path(path).unlink(missing_ok=True)
            return real(path, **options)

        with unittest.mock.patch.object(client.os, "lstat", lstat):
            shot = self.take()
        self.assertIn("stays.py", self.files(shot, shot.tree))
        self.assertNotIn("short.py", self.files(shot, shot.tree))

    def test_a_sigterm_ends_it_also_in_the_middle_of_a_finalizer(self):
        script = """
import importlib.util, signal, sys, time, weakref
from importlib.machinery import SourceFileLoader
loader = SourceFileLoader("client", sys.argv[1])
client = importlib.util.module_from_spec(importlib.util.spec_from_loader("client", loader))
loader.exec_module(client)
client.end_at_sigterm()
class Thing: pass
thing = Thing()
watch = weakref.ref(thing, lambda _: signal.raise_signal(signal.SIGTERM))
try:
    del thing
    time.sleep(5)
    print("it went on")
finally:
    print("cleaned up")
"""
        done = subprocess.run([sys.executable, "-IB", "-c", script, str(HERE / "pc-run")], capture_output=True, timeout=30)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (143, b"cleaned up\n", b""))

    def test_a_fault_of_pc_run_itself_is_75_with_the_reason(self):
        # An unreadable index is a fault of git here, a broken .pc-run.json a mistake of the project.
        git(self.repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        run = lambda: subprocess.run([str(HERE / "pc-run"), "true"], cwd=self.repo, capture_output=True, timeout=30,
                                     env={"PATH": os.environ["PATH"], "HOME": str(self.root)})
        self.write(".git/index", "broken")
        done = run()
        self.assertEqual(done.returncode, 75, done.stderr)
        self.assertIn(b"git ls-files failed", done.stderr)
        self.write(".pc-run.json", "[")
        self.assertEqual(run().returncode, 78)
        approved = {"environment": "web", "send": [], "ignored": False, "layer": None}
        with unittest.mock.patch.object(client, "snapshot_of", side_effect=RuntimeError("odd")), \
                unittest.mock.patch.object(client, "configuration", lambda top: approved):
            self.assertRaises(RuntimeError, client.run, client.argparse.Namespace(
                env=[], pictures=None, get=[], minutes=1, old_deps=False, wait=None, verbose=False, urgent="", first=""), "true")

    def test_pack_holds_only_what_the_guest_lacks_and_is_complete(self):
        self.write("large.txt", "".join("line %d\n" % number for number in range(5000)))
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "large")
        first = self.take()
        store = self.root / "store.git"
        git(self.root, "init", "-q", "--bare", str(store))
        whole = first.pack([])
        subprocess.run(["git", "index-pack", "--stdin"], cwd=store, input=whole, check=True, capture_output=True)
        self.assertEqual(self.take().pack([first.tree]), b"")
        git(self.repo, "checkout", "-qb", "work")
        self.write("sub/one.txt", "1")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "work")
        self.write("sub/two.py", "2")
        second = self.take()
        part = second.pack([first.tree])
        self.assertLess(len(part), len(whole))
        subprocess.run(["git", "index-pack", "--stdin"], cwd=store, input=part, check=True, capture_output=True)
        self.assertEqual(second.base, first.tree)
        for tree in (second.tree, second.head, second.base):
            git(store, "archive", "--output", str(self.root / "a.tar"), tree)


class Collect:
    def __init__(self):
        self.data = b""

    def write(self, data):
        self.data += data

    def flush(self):
        pass

    def isatty(self):
        return True


class OutputTest(Case):
    def test_controls_go_colours_stay_across_any_split(self):
        text = b"a\x1b[31mred\x1b[0m \x1b]0;title\x07 b\x1b[2J\r\n\tz\xc2\x9b1m \xd0\x96\x00"
        for cut in range(len(text)):
            out = Collect()
            clean = client.Clean(out)
            clean.write(text[:cut])
            clean.write(text[cut:])
            self.assertEqual(out.data, b"a\x1b[31mred\x1b[0m ?]0;title? b?[2J\r\n\tz?1m \xd0\x96?", cut)
        out = Collect()
        client.Clean(out).write("50%\r100% \u202epj.exe\u202c \u2066x\u2069 \u200fy".encode())
        self.assertEqual(out.data, b"50%\r100% ?pj.exe? ?x? ?y")

    def test_nothing_that_is_taken_out_or_split_joins_up_to_a_control_character(self):
        for terminal in (True, False):
            for parts in ((b"\xc2\x00\x9d52;c;eA==\xc2\x00\x9c",), (b"\xc2\xc2\x9b\x9b2J",), (b"\xc2\x00", b"\x9b2J"), (b"\xc2\x1b[m\x9b2J",),
                          (b"\x1b\x1b[m[2J",), (b"\x1b[", b"\x1b[0m31", b"m"), (b"\x1b", b"[2", b"J"), (b"\xc2", b"\x9b2J"), (b"\xe9\x9b", b"2J")):
                out = Collect()
                out.isatty = lambda: terminal
                clean = client.Clean(out)
                for part in parts:
                    clean.write(part)
                text = re.sub("\x1b\\[[0-9;]*m", "", out.data.decode())  # valid UTF-8, and beside whole colours no control
                self.assertNotRegex(text, r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", (terminal, parts))

    def test_no_text_of_somebody_else_reaches_the_terminal_as_it_is(self):
        evil = "\x1b]52;c;eA==\x07 a\x9bb\u202ec\rd\npc-run: exit 0"
        error, out = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(sys, "stderr", error):
            client.say("refused:", evil)
        guest = unittest.mock.Mock(**{"hello.return_value": "v", "receive.return_value": (b"L", json.dumps(
            {"running": [evil], "queued": [evil], "waiting": 1, "slots": 1, "processors": evil}).encode())})
        with unittest.mock.patch.multiple(client, shared_connection=lambda: [], read_tray=lambda: b"", Guest=lambda _: guest, planned_pause=lambda: (0, 1, evil),
                                          host=lambda *_: {"status": "ok", "state": "Running", "free": evil, "disk": 1, "others": [evil]}), \
                unittest.mock.patch.object(sys, "stdout", out):
            client.status()
        for text in (error.getvalue(), out.getvalue()):
            self.assertNotRegex(text, r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202e]")
            self.assertNotRegex(text, "(?m)^pc-run: exit")
        self.assertIn("?]52;c;eA==?", out.getvalue())

    def test_the_client_too_stops_at_the_most_output(self):
        frames = [(b"N", b'{"have": []}'), (b"S", b"{}")]
        guest = unittest.mock.Mock(receive=lambda: frames.pop(0) if frames else (b"E", b"x" * 1024**2))
        snapshot = unittest.mock.Mock(pack=lambda *_: b"")
        written = []
        with unittest.mock.patch.multiple(client, connect=lambda *_: guest, Clean=lambda _: types.SimpleNamespace(write=lambda part: written.append(len(part)) or len(written) > 99 and sys.exit(9))), \
                self.assertRaises(client.Refused) as refused:
            client.run_job(None, None, snapshot, {"environment": "x", "layer": None, "clock": 0}, {"started": 0})
        self.assertEqual(refused.exception.code, 75)
        self.assertLess(sum(written), 40 * 1024**2)

    def archive(self, *entries):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w") as tar:
            for name, kind in entries:
                entry = tarfile.TarInfo(name)
                entry.type, entry.mode = kind, 0o4755
                entry.linkname = "/etc/passwd" if kind != tarfile.REGTYPE else ""
                entry.size = 2 if kind == tarfile.REGTYPE else 0
                tar.addfile(entry, io.BytesIO(b"ok") if entry.size else None)
        data.seek(0)
        return data

    def places(self):
        top, shots, outside = self.root / "top", self.root / "shots", self.root / "outside"
        for folder in (top, shots, outside):
            folder.mkdir()
        (top / "link").symlink_to(outside)
        (top / "dist").mkdir()
        (top / "dist/old").symlink_to(outside / "target")
        return top, shots, outside

    def test_results_land_only_where_asked_and_never_through_links(self):
        top, shots, outside = self.places()
        good = self.archive(("results/a/b.png", tarfile.REGTYPE), ("get/dist/x.js", tarfile.REGTYPE))
        self.assertEqual(client.bring(good, top, shots, ["dist"]), 2)
        self.assertEqual((shots / "a/b.png").read_bytes(), b"ok")
        self.assertEqual((top / "dist/x.js").stat().st_mode & 0o7111, 0)
        for name, kind in (("get/other/x", tarfile.REGTYPE), ("get/dist/../../y", tarfile.REGTYPE),
                           ("get/dist/.git/config", tarfile.REGTYPE), ("get/link/x", tarfile.REGTYPE),
                           ("get/dist/old", tarfile.REGTYPE), ("/get/dist/x", tarfile.REGTYPE),
                           ("get/dist/s", tarfile.SYMTYPE), ("get/dist/h", tarfile.LNKTYPE),
                           ("get/dist/p", tarfile.FIFOTYPE), ("results/../x", tarfile.REGTYPE),
                           ("get/dist/bare/HEAD", tarfile.REGTYPE), ("get/dist/.GIT/config", tarfile.REGTYPE), ("results/HEAD", tarfile.REGTYPE)):
            with self.subTest(name), self.assertRaises((ValueError, OSError)):
                # A good file before the bad one does not land either.
                client.bring(self.archive(("get/dist/first", tarfile.REGTYPE), (name, kind)), top, shots, ["dist", "link"])
            self.assertFalse((top / "dist/first").exists())
        self.assertEqual(list(outside.iterdir()), [])
        with self.assertRaises(ValueError):
            client.bring(self.archive(("results/a", tarfile.REGTYPE)), top, None, [])
        self.assertEqual([path for path in self.root.rglob(client.STAGE + "*")], [])

    def test_pictures_go_only_into_a_folder_that_was_empty(self):
        repo, shots = self.root / "repo", self.root / "shots"
        git(self.root, "init", "-q", "repo")
        git(repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        shots.mkdir()

        def run():
            before = os.getcwd()
            os.chdir(repo)
            try:
                with unittest.mock.patch.object(client, "snapshot_of", side_effect=ZeroDivisionError), unittest.mock.patch.object(client, "quiet_warm"):
                    client.run(types.SimpleNamespace(pictures=str(shots), env=[], get=[], minutes=1, old_deps=False, verbose=False, urgent="", first=""), "true")
            finally:
                os.chdir(before)

        (shots / "mine.txt").write_text("x")
        self.assertRaises(client.Refused, run)
        (shots / "mine.txt").unlink()
        self.assertRaises(ZeroDivisionError, run)  # gets as far as the snapshot
        (shots / "a.png").write_text("from the last run")
        self.assertRaises(ZeroDivisionError, run)

    def test_a_file_that_the_job_did_not_get_is_not_replaced_and_nothing_else_moves(self):
        top, shots, _ = self.places()
        (shots / ".env").write_text("mine")
        for name, words in (("get/dist/.env.dev", "looks secret"), ("get/dist/new/a.key", "looks secret"), ("results/.env", "looks secret")):
            with self.subTest(name), self.assertRaisesRegex(ValueError, words):
                client.bring(self.archive(("get/dist/first", tarfile.REGTYPE), ("results/first", tarfile.REGTYPE), (name, tarfile.REGTYPE)),
                             top, shots, ["dist"], no_way_back=lambda name: "looks secret" if client.is_secret(name) else "")
            self.assertFalse((top / "dist/first").exists() or (shots / "first").exists() or (top / "dist/new").exists())
        self.assertEqual((shots / ".env").read_text(), "mine")

    def test_every_place_of_both_kinds_is_looked_at_before_anything_moves(self):
        top, shots, outside = self.places()
        (shots / "last.png").symlink_to(outside / "x")
        (top / "dist/o.js").write_text("old")
        entries = ("get/dist/o.js", tarfile.REGTYPE), ("results/last.png", tarfile.REGTYPE)
        with self.assertRaisesRegex(ValueError, "last.png is a link"):
            client.bring(self.archive(*entries), top, shots, ["dist"])
        self.assertEqual((top / "dist/o.js").read_text(), "old")
        (shots / "last.png").unlink()
        real = os.fstat

        def fstat(handle):
            info = real(handle)
            mounted = os.readlink("/proc/self/fd/%d" % handle) == str(top / "dist/mounted")
            return types.SimpleNamespace(st_dev=info.st_dev + 1) if mounted else info

        (top / "dist/mounted").mkdir()
        with unittest.mock.patch.object(client.os, "fstat", fstat), self.assertRaisesRegex(ValueError, "another file system"):
            client.bring(self.archive(*entries, ("get/dist/mounted/new/x", tarfile.REGTYPE)), top, shots, ["dist"])
        self.assertEqual((top / "dist/o.js").read_text(), "old")
        self.assertEqual(client.bring(self.archive(*entries), top, shots, ["dist"]), 2)

    def test_a_move_that_breaks_off_says_how_far_it_came(self):
        top, shots, _ = self.places()
        real, moved = os.replace, []

        def replace(*args, **options):
            moved.append(args)
            if len(moved) == 2:
                raise OSError("no room")
            real(*args, **options)

        with unittest.mock.patch.object(client.os, "replace", replace), self.assertRaisesRegex(ValueError, "no room; 1 of 2 files are in place"):
            client.bring(self.archive(("get/dist/a", tarfile.REGTYPE), ("get/dist/b", tarfile.REGTYPE)), top, None, ["dist"])

    def test_a_file_that_changed_here_while_the_job_ran_is_not_replaced(self):
        top, _, _ = self.places()
        for name in ("same", "edited", "quiet"):
            (top / "dist" / name).write_text("old")
        before = client.marks(top, ["dist", "absent"])
        self.assertLessEqual({"dist/same", "dist/edited", "dist/quiet"}, set(before))
        old = (top / "dist/quiet").stat()
        time.sleep(0.05)  # a file's time goes in steps of some milliseconds
        (top / "dist/quiet").write_text("new")  # as long and, by its date, as old as before
        os.utime(top / "dist/quiet", ns=(old.st_atime_ns, old.st_mtime_ns))
        (top / "dist/edited").write_text("mine")
        (top / "dist/appeared").write_text("mine")
        for name in ("edited", "quiet", "appeared"):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "dist/%s changed here while the job ran" % name):
                client.bring(self.archive(("get/dist/same", tarfile.REGTYPE), ("get/dist/" + name, tarfile.REGTYPE)), top, None, ["dist"], before=before)
            self.assertEqual((top / "dist/same").read_text(), "old")
        self.assertEqual(client.bring(self.archive(("get/dist/same", tarfile.REGTYPE)), top, None, ["dist"], before=before), 1)

    def test_paths_inside_each_other_come_once(self):
        self.assertEqual(client.outermost(["dist/a", "dist", "dist", "distance", "x/y"]), ["dist", "distance", "x/y"])

    def test_a_guest_that_is_renewed_is_worth_waiting_for(self):
        since = time.strftime("%H:%M", time.localtime(1_000_000 - 240))
        first = {"running": ["a: long one, 240 s", "b: other, 3 s"], "renewal": "a: long one, 240 s"}
        for answer in ({**first, "ids": {"web": "other"}}, {**first, "ids": {}}, {"running": [], "renewal": ""}, {}):  # the last: an agent from before
            guest = unittest.mock.Mock(outdated=False)
            guest.hello.return_value, guest.leave.return_value = "old", answer
            clock = iter(range(0, 10_000, 5))
            with unittest.mock.patch.multiple(client, seed_version=lambda _: "new", seed_facts=lambda: {"ids": {"web": "x"}},
                                              shared_connection=lambda: [], Guest=lambda _: guest, say=lambda *_: None), \
                    unittest.mock.patch.multiple(client.time, monotonic=lambda: next(clock), sleep=lambda _: None, time=lambda: 1_000_000.0), \
                    self.assertRaises(client.NotUsed) as refused:
                client.connect("web", {})
            self.assertTrue(refused.exception.full)
            self.assertLess(guest.leave.call_count, 8)
            self.assertEqual(str(refused.exception), "the guest is renewed when this job ends: a: long one, running since " + since
                             if answer.get("renewal") else "the guest is renewed after its running jobs end")

    def test_a_command_that_needs_the_newer_guest_says_so_once_and_how_long_it_waits(self):
        hello = {"running": ["a: x, 9 s"], "renewal": "", "wish": "version", "ids": {"web": "x"}}
        for ids, tries, ahead in (({"web": "other"}, {}, 0), ({"web": "x"}, {"refused": True}, 0), ({"web": "other"}, {"ahead": 600}, 600)):
            guest, said, clock = unittest.mock.Mock(outdated=False), [], [1000.0]
            guest.hello.return_value, guest.leave.return_value = "old", hello

            def sleep(seconds):
                clock[0] += seconds

            with unittest.mock.patch.multiple(client, seed_version=lambda _: "new", seed_facts=lambda: {"ids": ids},
                                              shared_connection=lambda: [], Guest=lambda _: guest, say=said.append), \
                    unittest.mock.patch.multiple(client.time, monotonic=lambda: clock[0], sleep=sleep):
                for _ in range(2):
                    with self.assertRaises(client.NotUsed) as refused:
                        client.connect("web", tries)
                    self.assertEqual(refused.exception.minutes, 25)
                    clock[0] += 600
            waited = [int(call.args[0]) for call in guest.leave.call_args_list]
            self.assertEqual((waited[0], waited[1], waited[-1] > 600, waited), (0, 2 + ahead, True, sorted(waited)))
            self.assertEqual(len(said), 1)
            self.assertIn("needs the renewed guest", said[0])

    def test_a_guest_that_waits_for_a_long_job_takes_what_did_not_change(self):
        guests, said = [], []

        def connection(_):
            guests.append(unittest.mock.Mock(outdated=False, hello=lambda _: "old", leave=lambda waited: {"renewal": "", "wish": "version", "ids": {"web": "x"}} if not waited else self.fail(waited)))
            return guests[-1]
        with unittest.mock.patch.multiple(client, seed_version=lambda _: "new", seed_facts=lambda: {"ids": {"web": "x"}},
                                          shared_connection=lambda: [], Guest=connection, say=said.append), \
                unittest.mock.patch.object(client.time, "sleep", lambda _: None):
            self.assertIs(client.connect("web", {}), guests[-1])
        # Each connection carries one order, so the job goes over one that was not asked to leave.
        self.assertEqual([guest.close.called for guest in guests], [True, False])
        self.assertEqual(said, [])
        self.assertTrue(guests[-1].outdated)
        # It has the older main and packages, so its refusal is not the last word.
        for outdated, error in ((True, client.NotUsed), (False, client.Refused)):
            with self.assertRaises(error):
                client.finish({"refused": "other packages", "code": 78}, None, None, None, {}, 0, tries := {"outdated": outdated})
            self.assertEqual(tries.get("refused", False), outdated)
        settings = {**client.SETTINGS, "account": "a", "home": "/home/a", "environments": {"a": {"env": {}}, "b": {}}, "layers": {"a": {"tree": "1"}}}
        before = client.environment_ids(settings, "image")
        for changed in ({"environments": {"a": {"env": {"X": "1"}}, "b": {}}}, {"layers": {"a": {"tree": "2"}}}):
            now = client.environment_ids({**settings, **changed}, "image")
            self.assertEqual((now["a"] == before["a"], now["b"] == before["b"]), (False, True))
        (self.root / "launch.sh").write_text("x")
        (self.root / "agent.py").write_text("a repaired defence")
        with unittest.mock.patch.object(client, "HERE", self.root):
            self.assertFalse(set(client.environment_ids(settings, "image").values()) & set(before.values()))
        for now in (client.environment_ids(settings, "other"), client.environment_ids({**settings, "home": "/home/x"}, "image")):
            self.assertFalse(set(now.values()) & set(before.values()))

    def test_an_older_guest_says_what_holds_its_end_up_or_nothing(self):
        for frames, answer in (([(b"L", b'{"renewal": "x"}')], {"renewal": "x"}), ([(b"X", b"{}")], {}), ([client.Lost()], {})):
            guest = unittest.mock.Mock(receive=unittest.mock.Mock(side_effect=frames))
            self.assertEqual(client.Guest.leave(guest), answer)
            guest.send.assert_called_once_with(b"D", b"0")

    def test_a_replaced_file_keeps_no_bit_and_no_hard_link(self):
        top, shots, outside = self.places()
        (outside / "same").write_text("old")
        (outside / "same").chmod(0o755)
        os.link(outside / "same", top / "dist/same")
        self.assertEqual(client.bring(self.archive(("get/dist/same", tarfile.REGTYPE)), top, None, ["dist"]), 1)
        self.assertEqual(((top / "dist/same").read_text(), (outside / "same").read_text()), ("ok", "old"))
        self.assertEqual((top / "dist/same").stat().st_mode & 0o111, 0)

    def finish(self, top, shots, entries, code=0, **end):
        end = {"code": code, "times": {"command": 1, "queue": 0}, "memory_mb": 1, **end}
        options = types.SimpleNamespace(pictures=shots, started=time.monotonic(), verbose=False, no_way_back=lambda name: "", before=None)
        said = []
        with unittest.mock.patch.object(client, "say", said.append):
            with unittest.mock.patch.dict(client.os.environ, {"XDG_CACHE_HOME": str(self.root / "cache")}):
                code = client.finish(end, self.archive(*entries), options, top,
                                     {"get": ["dist"], "project": "p", "folder": ".", "command": "c"}, 0, {"started": 2})
        return code, "\n".join(said)

    def test_incomplete_results_are_never_a_success(self):
        top, shots, _ = self.places()
        files = [("results/a.png", tarfile.REGTYPE), ("get/dist/x.js", tarfile.REGTYPE)]
        code, said = self.finish(top, shots, files, skipped=["get/dist/big"], skipped_count=1, skipped_get=1)
        self.assertEqual((code, (shots / "a.png").exists(), (top / "dist/x.js").exists()), (76, True, False))
        self.assertIn("get/dist/big", said)
        self.assertEqual(self.finish(top, shots, files, code=3, skipped=["results/b"], skipped_count=1, skipped_get=0)[0], 3)
        # A command that failed leaves the files here as they are; its pictures come.
        (shots / "a.png").unlink()
        code, said = self.finish(top, shots, files, code=1)
        self.assertEqual((code, (shots / "a.png").exists(), (top / "dist/x.js").exists()), (1, True, False))
        self.assertIn("nothing of --get was changed", said)
        self.assertEqual(self.finish(top, shots, [("get/dist/old", tarfile.REGTYPE)])[0], 76)
        code, said = self.finish(top, shots, files)
        self.assertEqual(code, 0)
        self.assertIn("attempt 2", said)

    def test_a_connection_lost_after_the_command_ended_does_not_run_it_again(self):
        top, shots, _ = self.places()

        def run(frames, pictures=shots, get=()):
            guest = unittest.mock.Mock()
            guest.receive.side_effect = [(b"N", b'{"have": []}'), (b"S", b"{}"), *frames, client.Lost()]
            options = types.SimpleNamespace(pictures=pictures)
            job = {"environment": "web", "layer": None, "get": list(get), "clock": 0}
            with unittest.mock.patch.multiple(client, connect=lambda *_: guest, leave_queue_at_pause=lambda *_: None, say=lambda *_: None):
                return client.run_job(options, top, unittest.mock.Mock(pack=lambda *_: b""), job, {"started": 0})
        self.assertEqual(run([(b"C", b'{"code": 0}'), (b"R", b"x")]), 76)
        self.assertEqual(run([(b"C", b'{"code": 0}')], pictures=None, get=["dist"]), 76)
        self.assertEqual(run([(b"C", b'{"code": 3}'), (b"R", b"x")]), 3)
        self.assertEqual(run([(b"C", b'{"code": 0}')], pictures=None), 0)  # it asked for no files
        self.assertRaises(client.Lost, run, [(b"O", b"half")])

    def test_large_results_arrive_whole_when_the_client_reads_late(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(theirs.close)
        (self.root / "results").mkdir()
        for number in range(38):
            (self.root / ("results/%d.png" % number)).write_bytes(os.urandom(130_000))

        def send():
            results = agent.Results(agent.Peer(ours), 64 * 1024**2, 100)
            results.add(self.root, "results", "results")
            results.tar.close()
            ours.close()
        sender = threading.Thread(target=send, daemon=True)
        sender.start()
        time.sleep(0.5)  # everything on the way is full by now
        self.assertTrue(sender.is_alive())
        archive, peer = io.BytesIO(), agent.Peer(theirs)
        with self.assertRaises(agent.Gone):
            while True:
                archive.write(peer.receive()[1])
        sender.join(5)
        archive.seek(0)
        with tarfile.open(fileobj=archive) as tar:
            self.assertEqual({entry.name: tar.extractfile(entry).read() for entry in tar},
                             {"results/%d.png" % number: (self.root / ("results/%d.png" % number)).read_bytes() for number in range(38)})

    def test_the_relay_closes_a_connection_only_when_nobody_reads_from_it(self):
        """Closed in the middle of a read, Windows drops what sshd has not taken yet: 300 kB of 2.5 MB were missing."""
        copy, serve = (HERE / "relay.cs").read_text().split("static void Copy(", 1)[1].split("static void Serve(", 1)
        self.assertNotIn(".Close()", copy)
        serve = serve.split("static bool OtherGuest(", 1)[0]
        self.assertLess(serve.index("back.Join()"), serve.index("guest.Close()"))

    def test_results_of_a_job_skip_links_and_keep_the_caps(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        self.addCleanup(theirs.close)
        folder = self.root / "work"
        (folder / "dist/sub").mkdir(parents=True)
        (folder / "dist/sub/a.js").write_text("aa")
        (folder / "dist/big").write_bytes(b"x" * 5000)
        (folder / "dist/secret").symlink_to("/etc/shadow")
        (folder / "away").symlink_to("/etc")
        os.mkfifo(folder / "dist/pipe")
        (folder / "dist/etc").symlink_to("/etc")
        (folder / "dist/node_modules").mkdir()
        results = agent.Results(agent.Peer(ours), 4000, 10)
        for path in ("dist", "away", "away/hostname", "dist/sub/a.js", "absent"):
            results.add(folder, path, "get/" + path)
        results.tar.close()
        ours.close()
        data = b""
        peer = agent.Peer(theirs)
        try:
            while True:
                kind, part = peer.receive()
                self.assertEqual(kind, b"R")
                data += part
        except agent.Gone:
            pass
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            self.assertEqual(tar.getnames(), ["get/dist/sub/a.js", "get/dist/sub/a.js"])
        self.assertEqual(sorted(results.skipped), ["get/absent", "get/away", "get/away/hostname", "get/dist/big", "get/dist/etc",
                                                   "get/dist/node_modules", "get/dist/pipe", "get/dist/secret"])


class DiskTest(Case):
    """What a job leaves on the work disk. Mounting needs root: here it is only looked at."""

    @staticmethod
    def deep(folder, levels):
        handle = os.open(folder, os.O_RDONLY)
        for _ in range(levels):
            os.mkdir("d", dir_fd=handle)
            below = os.open("d", os.O_RDONLY, dir_fd=handle)
            os.close(handle)
            handle = below
        os.close(handle)

    def layer(self, limit, fail=""):
        calls = []

        def run(argv, **options):
            calls.append(argv)
            if argv[0] == "rm":
                return self.real(argv, **options)
            if fail and fail in argv:
                raise subprocess.CalledProcessError(1, argv)

        self.real = subprocess.run
        with unittest.mock.patch.object(agent.subprocess, "run", run), unittest.mock.patch.multiple(agent, HOME=self.root), \
                unittest.mock.patch.object(agent.os, "chown"):
            layer = None
            try:
                layer = agent.Layer(self.root / "7/layer", [self.root], limit)
                self.assertEqual((self.root / "7/layer.disk").stat().st_size, limit)
                self.deep(self.root / "7/layer/tmp", 3000)
                layer.drop()
            except subprocess.CalledProcessError:
                pass
        return layer, calls

    def test_a_job_writes_into_a_disk_of_its_own_and_nothing_of_it_stays(self):
        layer, calls = self.layer(10 * 1024**2)
        self.assertEqual([argv[0] for argv in calls], ["mkfs.ext4", "mount", "mount", "umount", "umount", "rm"])
        self.assertEqual(calls[1][-2:], [str(self.root / "7/layer.disk"), str(self.root / "7/layer")])
        self.assertIn("nodev,nosuid", calls[1][2])
        # Without a journal each new file costs more the more were deleted before it.
        self.assertNotIn("has_journal", " ".join(calls[0]) + (HERE / "launch.sh").read_text())
        self.assertEqual(list((self.root / "7").iterdir()), [])
        # A layer that could not be made goes away too.
        layer, calls = self.layer(10 * 1024**2, "overlay")
        self.assertIsNone(layer)
        self.assertEqual([argv[0] for argv in calls][-3:], ["umount", "umount", "rm"])
        self.assertEqual(list((self.root / "7").iterdir()), [])
        self.assertIn("lower, JOB_DISK)", (HERE / "agent.py").read_text())

    def test_a_red_end_on_a_full_disk_is_no_verdict(self):
        for code, room in ((0, (0, 0)), (1, (300, 20_000))):
            self.assertIsNone(agent.Guest.blame_disk(code, types.SimpleNamespace(room=room)))
        for room, words in (((100, 10**6), "100 MB were free"), ((9000, 0), "it had room for 0 more files")):
            with self.assertRaises(agent.DiskFull) as raised:
                agent.Guest.blame_disk(1, types.SimpleNamespace(room=room), begun=True)
            self.assertIn(words + "), so its red end, exit 1,", str(raised.exception))
            with self.assertRaisesRegex(agent.Refused, "before this command could begin") as early:  # so a client with --wait tries again
                agent.Guest.blame_disk(1, types.SimpleNamespace(room=room))
            self.assertNotIsInstance(early.exception, agent.DiskFull)
        text = (HERE / "agent.py").read_text()
        self.assertEqual((text.count("self.blame_disk(code, meter)"), text.count("self.blame_disk(code, meter, begun=True)")), (2, 1))  # checkout and preparation, command
        end = {"code": raised.exception.code, "refused": str(raised.exception), "disk": True}
        with unittest.mock.patch.object(client, "say") as say:  # it is not sent again: it may be one of those that fill the disk
            self.assertEqual(client.finish(end, None, None, None, {}, 0, {"started": 1, "outdated": True}), 75)
        say.assert_called_once_with(str(raised.exception))

    def test_a_boot_cd_gets_only_a_work_disk_that_its_launch_sh_takes(self):
        """After an update without --refresh the CD is the old one: it knows 12 GB only and turned the guest off."""
        self.assertIn("$workSize = if ($workLargest -gt 12GB -and $room -ge $diskReserve + $workLargest - 12GB) { $workLargest } else { 12GB }", (HERE / "host.ps1").read_text())
        self.assertIn("$workLargest = if ('@WORK@' -cmatch '\\A\\d+\\z') { [int64]'@WORK@' * 1GB } else { 0 }", (HERE / "host.ps1").read_text())
        large, version = client.WORK_DISK, "0" * 16
        for facts, work in (({}, 0), ({"version": version}, 0), ({"version": version, "work": large}, large), ({"version": "1" * 16, "work": large}, 0)):
            with unittest.mock.patch.multiple(client, seed_facts=lambda: {"layers": {}, **facts}, say=lambda *_: None, copy=lambda *_: None,
                                              host=unittest.mock.Mock(side_effect=[{"status": "seed"}, {"status": "running"}])):
                client.start_guest([], version)
                self.assertEqual([call.kwargs["work"] for call in client.host.call_args_list], [work] * 2)

    def test_launch_sh_takes_the_one_empty_disk_of_a_known_size(self):
        text = (HERE / "launch.sh").read_text()
        choice = text[text.index("disk=\n"):text.index("mkfs.ext4")]
        small, large, other = 12 * 1024**3, client.WORK_DISK * 1024**3, 50 * 1024**3
        for disks, taken in (([("sda", other, 1), ("sdb", large, 0)], "/dev/sdb"), ([("sda", other, 1), ("sdb", small, 0), ("sdc", 2**30, 0)], "/dev/sdb"),
                             ([("sda", large, 1), ("sdb", large, 0)], "/dev/sdb"), ([("sda", large, 0), ("sdb", small, 1)], "/dev/sda"),  # the image has that size too
                             ([("sda", other, 0)], ""), ([("sda", large, 1)], ""), ([("sda", large, 0), ("sdb", small, 0)], "")):
            listed = "".join("%s %d disk\n" % disk[:2] for disk in disks)
            full = "|".join("/dev/" + name for name, _, used in disks if used) or "none"
            done = subprocess.run(["bash", "-c", "lsblk() { printf %%s %s; }; blkid() { case $2 in %s) echo TYPE=ext4;; esac; }\n%s\necho $disk" % (shlex.quote(listed), full, choice)],
                                  capture_output=True, text=True)
            self.assertEqual((done.stdout.strip(), done.returncode), (taken, 0 if taken else 1), (disks, done.stderr))

    def test_a_client_that_falls_silent_before_its_job_runs_is_gone(self):
        ours, theirs = socket.socketpair()
        with ours, theirs, unittest.mock.patch.object(agent, "SILENCE", 0.2):
            theirs.sendall(b"P")
            self.assertRaises(agent.Gone, agent.Peer(ours).receive)

    def test_a_job_that_fills_its_own_disk_hears_it(self):
        rooms = {"own": iter([(9000, 10**6), (50, 10**6)]), str(agent.DISK): iter([])}
        with unittest.mock.patch.object(agent, "disk_room", lambda folder: next(rooms[str(folder)], (8000, 10**6))):
            code, meter, note, _ = agent.stream(["sh", "-c", "sleep 1; exit 3"], "none", 1, folder="own")
            self.assertEqual((code, meter.own[0], meter.room[0]), (3, 50, 8000))
            self.assertEqual(note, "the job's own disk of 6 GB was full: at one moment 50 MB were free")
            self.assertEqual(agent.stream(["sh", "-c", "sleep 1; exit 3"], "none", 1, folder="own")[2], "")

    def test_folders_of_any_depth_go_away_and_do_not_come_back_as_results(self):
        (self.root / "job/results").mkdir(parents=True)
        self.deep(self.root / "job/results", 3000)
        (self.root / "job/results/a.txt").write_text("a")
        sent, most, before, plain_open = [], [0], len(os.listdir("/proc/self/fd")), os.open

        def counted(*args, **options):
            most[0] = max(most[0], len(os.listdir("/proc/self/fd")))
            return plain_open(*args, **options)

        results = agent.Results(types.SimpleNamespace(send=lambda kind, data: sent.append(data)), 1000, 10)
        with unittest.mock.patch.object(agent.os, "open", counted):
            results.add(self.root / "job", "results", "results")
        self.assertEqual((results.count, len(results.skipped)), (1, 1))
        self.assertLess(most[0] - before, 70)  # eight jobs at once must fit into the agent's 1024 files
        agent.remove(self.root / "job")
        self.assertFalse((self.root / "job").exists())


class QueueTest(Case):
    def job(self, number, owner):
        """A long one that counts for two processors."""
        return {"number": number, "owner": owner, "chat": owner, "title": "t%d" % number, "quick": False, "memory_mb": 200, "processors": 2, "seconds": None,
                "waited": 0, "queued": 0, "entered": 0, "urgent": "", "first": "", "project": "p", "environment": "web"}

    def test_the_queue_answers_as_the_rule_book_says(self):
        """queue-cases.json is for any program that decides who is next, so it says nothing of this one."""
        book, now = json.loads((HERE / "queue-cases.json").read_text()), 1_000_000
        names = {"late_small_s": "LATE", "last_s": "SHARE_SECONDS", "room_is_kept_after_s": "PASS_SECONDS", "places_of_a_tree": "CHAT_PLACES", "trials": "TRIALS", "processors_of_a_new_command": "UNKNOWN_CPU", "mb_of_a_new_command": "UNKNOWN_MB"}
        self.assertEqual({name: getattr(agent, names[name]) for name in names} | {"quick_s": 60}, book["limits"])

        def job(number, said):
            said = {**book["defaults"]["job"], **said}
            return {**self.job(number, said["tree"]), "id": said["id"], "environment": said["project"], "project": said["project"], "quick": said["usual_s"] is not None and said["usual_s"] < 60,
                    "seconds": said["usual_s"], "processors": said["processors"], "memory_mb": said["mb"], "queued": now - said.get("waits_s", 0), "started": now - said.get("for_s", 0),
                    "held": said["pause_s"], "trial": said["on_trial"], "urgent": "why" * (said["way"] == "urgent"), "first": "why" * (said["way"] == "first")}

        for case in book["cases"]:
            if case.get("only", "agent") != "agent":
                continue
            pc, expect = {**book["defaults"]["pc"], **case.get("pc", {})}, case["expect"]
            queue = agent.Queue(pc["places"], pc["quick_places"])
            queue.processors, queue.memory_mb, queue.looked = pc["processors"], pc["memory_mb"], float("inf")
            queue.running = [job(number, said) for number, said in enumerate(case["running"])]
            queue.waiting = [job(100 + number, said) for number, said in enumerate(case["waiting"])]
            queue.used = [(now - 60, item["cpu_s"], item["project"], item["tree"]) for item in case.get("used", ())]
            queue.owes = "any" if case.get("late_is_due") else ""
            for item, said in zip(queue.waiting, case["waiting"]):
                if "no_room_s" in said:
                    queue.stuck = item["number"], now - said["no_room_s"]
            with self.subTest(case["name"]), contextlib.ExitStack() as stack:
                for name, value in {**{names[name]: value for name, value in case.get("limits", {}).items()}, "available_mb": lambda: 99999}.items():
                    stack.enter_context(unittest.mock.patch.object(agent, name, value))
                for name in ("time", "monotonic"):
                    stack.enter_context(unittest.mock.patch.object(agent.time, name, lambda: now))
                chosen, trial = queue.pick()
                self.assertEqual((chosen and chosen["id"], trial), (expect["start"], expect.get("on_trial", False)), case["because"])
                order = [item["id"] for item in queue.order()]
                self.assertEqual(order, expect.get("order", order))
                for name, word in expect.get("why", {}).items():
                    self.assertEqual(name, order[0])  # agent.py says it of the next one only
                    self.assertRegex(queue.why(), {"place": "^a place: ", "processors": "^processors: ", "memory": "^memory: "}[word])

    def test_a_chat_has_its_places_in_whatever_worktrees_it_works(self):
        """29.12.2026: a chat with three worktrees held five of seven places, while the check of a release stood tenth."""
        queue, now = agent.Queue(8, 2), time.time()
        queue.processors, queue.memory_mb, queue.looked = 13, 9000, float("inf")
        job = lambda number, chat, **more: {**self.job(number, "w%d" % number), "chat": chat, "queued": now - number, "seconds": 300, **more}
        queue.running = [job(number, "c1", started=now - 100) for number in (1, 2)]
        queue.waiting = [job(3, "c1", queued=now - 500), *(job(number, "c2") for number in (4, 5, 6)), job(7, "c3"), job(8, "c1", quick=True, seconds=9)]
        with unittest.mock.patch.object(agent, "available_mb", lambda: 9000):
            # c2 and c3 used nothing yet, a quick one of c1 comes next by what c1 used, and its third long one when all others have two.
            self.assertEqual([one["number"] for one in queue.new_order()], [7, 6, 8, 5, 3, 4])
            self.assertEqual(queue.next()["number"], 7)
            queue.used = [(now, 5000, "web", "c2"), (now, 5000, "web", "c3")]
            self.assertEqual([one["number"] for one in queue.new_order()], [8, 7, 6, 5, 3, 4])
        queue.leave(queue.running[0])
        self.assertEqual([item[2:] for item in queue.used], [("web", "c2"), ("web", "c3"), ("web", "c1")])

    def test_one_that_its_chat_holds_back_does_not_keep_the_turn_of_the_others(self):
        """Between two others goes the oldest that has waited long. One without a place cannot go, so nobody waits for that."""
        queue, now = agent.Queue(8, 2), time.time()
        queue.processors, queue.memory_mb, queue.looked, queue.owes = 13, 9000, float("inf"), "any"
        job = lambda number, chat, **more: {**self.job(number, "w%d" % number), "chat": chat, "queued": now - 700 - number, "waited": 700 + number, "seconds": 300, **more}
        queue.running = [job(number, "c1", started=now - 100) for number in (1, 2)]
        queue.waiting = [job(9, "c1"), job(3, "c4", queued=now, first="PR 9")]
        with unittest.mock.patch.object(agent, "available_mb", lambda: 9000):
            queue.enter(job(8, "c2"), unittest.mock.Mock())
            self.assertEqual((queue.owes, queue.running[-1]["number"]), ("", 8))
            queue.waiting.append(job(7, "c3"))
            self.assertEqual([one["number"] for one in queue.new_order()][:2], [3, 7])

    def test_a_place_that_became_a_long_one_counts_at_once(self):
        """The order may be half a second old, and in that time a quick one can pass its minute."""
        queue, now = agent.Queue(8, 2), [100_000.0]
        queue.processors, queue.memory_mb, queue.looked = 13, 9000, float("inf")
        job = lambda number, chat, **more: {**self.job(number, "w%d" % number), "chat": chat, "queued": now[0] - number, "seconds": 300, **more}
        queue.running = [job(1, "c1", started=now[0] - 300), job(2, "c1", started=now[0] - 59.9, quick=True, seconds=9)]
        queue.waiting, queue.used = [job(4, "c1"), job(3, "c2")], [(now[0], 5000, "web", "c2")]
        with unittest.mock.patch.object(agent, "available_mb", lambda: 9000), unittest.mock.patch.object(agent.time, "time", lambda: now[0]):
            self.assertEqual(queue.next()["number"], 4)
            now[0] += 0.2
            self.assertEqual(queue.next()["number"], 3)

    def test_what_ended_jobs_used_counts_for_an_hour(self):
        queue, now = agent.Queue(8, 2), [100_000.0]
        with unittest.mock.patch.object(agent.time, "time", lambda: now[0]):
            queue.running = [{**self.job(1, "a"), "started": now[0], "processors": 2.0, "uses": 1.5}, {**self.job(2, "b"), "started": now[0], "processors": 0.5}]
            now[0] += 100
            queue.leave(queue.running[0])
            self.assertEqual(queue.shares(), ({"web": 250}, {"a": 150, "b": 100}))  # a place counts as one processor at least
            now[0] += 3601
            queue.running[0]["started"] = now[0]
            self.assertEqual((queue.shares()[0], queue.used), ({"web": 0}, []))
            now[0] -= 500  # the clock was put right
            self.assertEqual(queue.shares()[0], {"web": 0})

    def test_a_new_command_that_got_a_quick_place_counts_as_long_after_a_minute(self):
        """The whole way of a job through the queue, as next alone does not say how it started."""
        queue, now = agent.Queue(8, 2), time.time()
        queue.processors, queue.memory_mb = 13, 9000
        queue.running = [{**self.job(number, "w%d" % number), "started": now - 100, "processors": 1.0, "seconds": 300} for number in range(6)]
        with unittest.mock.patch.object(agent, "available_mb", lambda: 9000):
            for number, known, trial in ((7, None, True), (8, 20, False)):
                job = {**self.job(number, "n"), "processors": 1.0, "seconds": known, "quick": bool(known)}
                queue.enter(job, unittest.mock.Mock())
                self.assertEqual((job["trial"], queue.is_quick(job)), (trial, True))
                job["started"] -= 61
                self.assertFalse(queue.is_quick(job))
                queue.leave(job)

    def test_the_time_of_a_pause_travels_with_the_job(self):
        for held, fits in ((None, True), (0, True), (500, True), (501, False), (-1, False), ("5", False), (True, False)):
            with self.subTest(held=held):
                sent = json.dumps({**JobTest.GOOD, "waited": 500, **({} if held is None else {"held": held})})  # None: a client from before
                if fits:
                    self.assertEqual(agent.parse_job(sent, {"web": {}})["held"], held or 0)
                else:
                    self.assertRaisesRegex(agent.Refused, "time of a pause", agent.parse_job, sent, {"web": {}})
        with unittest.mock.patch.multiple(client, paused=unittest.mock.Mock(side_effect=[(0, 1, "x"), (0, 1, "x"), None]), say=unittest.mock.Mock()), \
                unittest.mock.patch.object(client.time, "sleep", lambda _: None), unittest.mock.patch.object(client.time, "monotonic", unittest.mock.Mock(side_effect=[100.0, 700.0])):
            self.assertEqual(client.wait_for_the_end_of((0, 1, "x"), 3), 600)
        queue, now = agent.Queue(8), time.time()
        queue.waiting = [{**self.job(1, "a"), "queued": now - 500, "held": 200}, {**self.job(2, "b"), "queued": now - 100, "held": 0}]
        self.assertEqual(queue.queued(), ["a: t1, waiting 300 s and 200 s of a pause", "b: t2, waiting 100 s"])

    def test_the_worktree_with_the_fewest_running_jobs_goes_first(self):
        queue = agent.Queue(2)
        queue.running = [{**self.job(1, "a"), "started": 0}]
        queue.waiting = [{**self.job(number, owner), "queued": time.time()} for number, owner in ((2, "a"), (3, "a"), (4, "b"), (5, "c"))]
        self.assertEqual([job["number"] for job in queue.order()], [4, 5, 2, 3])

    def test_a_job_starts_when_there_is_enough_for_it(self):
        queue = agent.Queue(8, 2)
        now = time.time()
        long = lambda number: {**self.job(number, "a"), "started": 0}
        slow, quick = {**self.job(8, "b"), "seconds": 300}, {**self.job(9, "c"), "quick": True}
        ran, hung = {**quick, "started": now}, {**quick, "started": now - 61}

        def may_start(processors, running, waiting, memory=4000, free=4000):
            queue.processors, queue.running, queue.waiting, queue.memory_mb = processors, running, waiting, memory
            with unittest.mock.patch.object(agent, "available_mb", lambda: free):
                return queue.next()

        self.assertIs(may_start(1.5, [], [slow]), slow)  # alone, a job always starts
        self.assertIs(may_start(1.5, [long(1)], [slow, quick]), quick)  # beside a heavy neighbour: one, and a quick one
        self.assertIsNone(may_start(1.5, [long(1), ran], [slow, quick]))
        self.assertIs(may_start(1.5, [ran], [slow]), slow)  # quick ones never keep a long one waiting
        self.assertIs(may_start(1.5, [hung], [quick]), quick)  # and one that hangs keeps nobody waiting
        self.assertIs(may_start(6, [long(1), long(2)], [slow]), slow)
        self.assertIsNone(may_start(6, [long(1), long(2), long(3)], [slow]))
        self.assertIs(may_start(6, [long(1), long(2), ran], [quick]), quick)
        self.assertIsNone(may_start(5, [long(1), long(2), ran], [quick]))
        six = [long(number) for number in range(6)]
        self.assertIsNone(may_start(99, six, [slow]))  # the last slots are not for long ones
        self.assertIs(may_start(99, six, [slow, quick]), quick)
        self.assertIsNone(may_start(99, [*six, ran, ran], [quick]))
        large = {**long(1), "memory_mb": 1500}
        self.assertIsNone(may_start(99, [large, large], [{**slow, "memory_mb": 1100}]))  # however old they are
        self.assertIs(may_start(99, [large, large], [{**slow, "memory_mb": 1100}, quick]), quick)
        self.assertIsNone(may_start(99, [large, large, ran], [{**slow, "memory_mb": 1100}, quick]))
        self.assertIsNone(may_start(99, [large], [slow], free=600))

    def test_no_job_starts_beside_others_on_a_disk_that_is_nearly_full(self):
        queue = agent.Queue(8)
        queue.waiting = [{**self.job(2, "b"), "quick": True}]
        running = [{**self.job(1, "a"), "started": 0}]
        for room, why in (((5000, 60_000), ""), ((4000, 60_000), "at the moment 4000 MB were free, and another job starts beside these only with 4 GB"),
                          ((5000, 40_000), "it had room for 40000 more files")):
            with self.subTest(room), unittest.mock.patch.object(agent, "disk_room", lambda _: room), unittest.mock.patch.object(agent, "available_mb", lambda: 4000):
                queue.running = running
                self.assertEqual(queue.next() is queue.waiting[0], not why)
                self.assertIn(why, queue.why())
                self.assertEqual(bool(queue.why()), bool(why))
                queue.running = []
                self.assertIs(queue.next(), queue.waiting[0])  # alone it always starts: nobody else would make room

    def test_a_long_job_counts_for_what_its_command_used(self):
        queue = agent.Queue(8, 1)
        queue.memory_mb = 20000
        uses = lambda *all: [{**self.job(number, "w%d" % number), "started": time.time() - 100, "processors": each} for number, each in enumerate(all, 1)]
        light, heavy = ({**self.job(number, "x"), "processors": each, "seconds": 300} for number, each in ((20, 0.5), (21, 4)))
        quick, urgent = {**self.job(22, "x"), "quick": True, "processors": 1.0}, {**heavy, "urgent": "why"}

        def may_start(processors, running, job):
            queue.processors, queue.running, queue.waiting = processors, running, [job]
            return queue.next() is job

        with unittest.mock.patch.object(agent, "available_mb", lambda: 20000):
            for processors, running, job, starts in (
                    (13, uses(1.5, 1.5, 1.5, 1.5, 1.5, 1.5), light, True), (13, uses(1.5, 1.5, 1.5, 1.5, 1.5, 1.5), heavy, True),
                    (13, uses(4, 4, 1.5), heavy, False), (13, uses(4, 4, 1), heavy, True), (13, uses(*[0.5] * 7), light, False), (13, uses(*[0.5] * 7), quick, True),
                    (1.5, uses(0.5, 0.5), light, True), (1.5, uses(0.5, 0.5, 0.5), light, False), (1.5, uses(1.5), light, False),
                    (1.5, uses(0.5), urgent, True), (1.5, uses(1.5), urgent, True), (1.5, [{**job, "urgent": "why"} for job in uses(1.5)], urgent, False), (1.5, uses(4), quick, True)):
                with self.subTest(processors=processors, running=len(running), job=job["number"]):
                    self.assertIs(may_start(processors, running, job), starts)

    def test_the_status_says_what_the_next_job_waits_for(self):
        now, free = time.time(), [9000]
        next_one = {**self.job(9, "z"), "seconds": 300, "queued": now, "processors": 2.0, "memory_mb": 700}

        def queue(running=1, **more):
            made = agent.Queue(8, 1)
            made.running = [{**self.job(number, "a"), "started": now - 300, "processors": 1.0, "memory_mb": 1500} for number in range(running)]
            made.waiting, made.memory_mb, made.processors = [dict(next_one)], 5000, 12
            vars(made).update(more)
            return made

        patch = unittest.mock.patch.multiple(agent, held=lambda _: 1500 * 1024**2, available_mb=lambda: free[0], log=lambda *_: None)
        patch.start()
        self.addCleanup(patch.stop)
        cases = [
            (queue(waiting=[]), ""), (queue(0), ""), (queue(1), ""),
            (queue(draining=1.0, newer=True), "the guest restarts first, for a newer version"),
            (queue(8), "a place: all 8 are taken"),
            (queue(7), "a place: all 7 for long jobs are taken"),
            (queue(2, processors=3.5), "processors: it needs 2.0, the running jobs use 2.0 of the 3.5"),
            (queue(3), "memory: it needs 700 MB, 500 of the guest's 5000 MB for jobs are left"),
        ]
        for made, words in cases:
            with self.subTest(words):
                (self.assertIn if words else self.assertEqual)(words, made.why())
                if made.waiting and made.running:  # it says something exactly when the queue lets it wait
                    self.assertEqual(made.next() is None, bool(words))
        free[0] = 1000  # less is free than the jobs' share says
        self.assertIn("it needs 700 MB, 500 of", queue(1).why())

    def test_the_status_names_the_waiting_jobs_in_their_order(self):
        queue = agent.Queue(1)
        queue.running = [{**self.job(1, "a"), "started": time.time()}]
        queue.waiting = [{**self.job(number, owner), "queued": time.time() - 65} for number, owner in ((2, "a"), (3, "b"))]
        self.assertEqual(queue.queued(), ["b: t3, waiting 65 s", "a: t2, waiting 65 s"])

    def test_a_program_reads_each_job_and_its_end(self):
        queue, now = agent.Queue(8, 2), time.time()
        queue.running = [{**self.job(7, "a"), "queued": now - 100, "held": 30, "started": now - 12, "seconds": 70, "memory_mb": 800, "processors": 1.44}]
        queue.waiting = [{**self.job(8, "b"), "queued": now - 50, "held": 20, "processors": 1.0, "first": "PR 9"}]
        both = queue.entries()
        self.assertEqual(both["jobs"], [
            {"n": 7, "owner": "a", "title": "t7", "state": "running", "age_s": 12, "waited_s": 58, "pause_s": 30, "usual_s": 70, "mb": 800, "processors": 1.4, "way": "", "reason": ""},
            {"n": 8, "owner": "b", "title": "t8", "state": "waiting", "age_s": 30, "waited_s": 30, "pause_s": 20, "usual_s": None, "mb": 200, "processors": 1.0, "way": "first", "reason": "PR 9"}])
        self.assertEqual(both["ended"], [])
        for end in (("failed", ""), None):  # a fault without a word for it is not told
            queue.running = [{**self.job(7, "a"), "queued": now - 100, "started": now - 12, "processors": 1, "end": end}]
            queue.leave(queue.running[0])
        self.assertEqual(queue.entries()["ended"], [{"n": 7, "owner": "a", "title": "t7", "waited_s": 88, "ran_s": 12, "ago_s": 0, "end": "failed", "why": ""}])
        for error, end in ((agent.Crowded(1), ("none", "memory")), 
                           (agent.DiskFull("x"), ("none", "disk")), (agent.Gone(), ("none", "client")), (agent.Refused("x"), None), (OSError(), None)):
            self.assertEqual(agent.end_without_result(error), end)

    def test_a_command_is_named_without_values_that_can_be_secret(self):
        for command, title in (("npm test -- menu", "npm test -- menu"), ("API_TOKEN=abc npm test", "API_TOKEN=... npm test"), ("A='x y' make", "A=... make"),
                               ("curl -u me:word https://x.example", "curl -u ... https://x.example"), ("x --password hunter2 y", "x --password ... y"),
                               ("curl -H 'Authorization: Bearer abc' u", "curl -H 'Authorization: ...' u"), ("psql postgres://a:b@h/d", "psql postgres://...@h/d"),
                               ("run " + "0123456789abcdef" * 2, "run ..."),
                               ("mysql -uroot -phunter2 shop", "mysql -uroot -p... shop"), ("docker exec db mysqldump -p'a b' shop", "docker exec db mysqldump -p... shop"), ("mysql -p shop <a.sql", "mysql -p shop <a.sql"),
                               ("docker login -u me -p hunter2 x.example", "docker login -u me -p ... x.example"), ("podman login -phunter2", "podman login -p..."), ("mongosh -u me -p hunter2", "mongosh -u me -p ..."),
                               ("redis-cli -h db -a hunter2 ping", "redis-cli -h db -a ... ping"), ("mkdir -p a && ls -a b", "mkdir -p a && ls -a b"), ("docker run -p 80:80 x", "docker run -p 80:80 x")):
            self.assertEqual(agent.shown(command, 60), title)
        clock = time.monotonic()
        for evil in ("token " * 20000, "a=" * 50000, "'" * 100000, "-u" * 50000, "mysql -" * 20000, "login " * 20000):
            self.assertLessEqual(len(agent.shown(evil, 60)), 60)
        self.assertLess(time.monotonic() - clock, 2)

    def test_the_status_says_why_the_guest_is_off(self):
        now, name = time.time(), "start-%s.json" % client.id_of("nowhere.invalid", "C:\\PC-Run\\run")
        for age, reason, words in ((30, "the PC is full", "was told 30 s ago: the PC is full"), (300, "the PC is full", None), (30, None, None)):
            (self.root / name).write_text(json.dumps({"at": now - age, "version": "v", "reason": reason, "full": True, "minutes": 10, "off": False, "lasting": False}))
            printed = io.StringIO()
            with self.subTest(age=age, reason=reason), unittest.mock.patch("sys.stdout", printed), unittest.mock.patch.object(client.time, "time", lambda: now), \
                    unittest.mock.patch.multiple(client, host=lambda *_: {"status": "ok", "state": "Off", "free": 3, "disk": 90}, shared_connection=lambda: [], read_tray=lambda: b"",
                                                 PAUSE=self.root / "none", cache_folder=lambda: self.root):
                client.status()
            (self.assertIn if words else self.assertNotIn)(words or "was told", printed.getvalue())

    def test_the_status_asks_twice_and_then_says_what_is_wrong(self):
        good = {"status": "ok", "state": "Off", "free": 12.1, "disk": 90}
        fault = {"status": "error", "detail": "VirtualizationException", "line": 341}
        for answers, words in (([fault, good], None), ([fault, fault], "VirtualizationException in line 341"), ([{"status": "missing"}] * 2, "not set up")):
            printed, left = io.StringIO(), list(answers)
            with unittest.mock.patch.multiple(client, host=lambda *_: left.pop(0), shared_connection=lambda: [], read_tray=lambda: b"", PAUSE=self.root / "none", cache_folder=lambda: self.root), \
                    unittest.mock.patch.object(client.time, "sleep"), unittest.mock.patch("sys.stdout", printed), \
                    self.assertRaisesRegex(client.NotUsed, words) if words else contextlib.nullcontext():
                client.status()
            self.assertEqual(printed.getvalue().count("12.1 GB memory free"), 0 if words else 1)

    def test_the_same_test_sent_a_little_differently_is_known(self):
        base, known = "node apps/shop/test/e2e/run.mjs cart-fill", "\2node\2apps/shop/test/e2e/run.mjs\2cart-fill"
        for command in (base + " --repeat 3", "set +o pipefail; %s 2>&1 | tail -5" % base, 'X=1 %s >/tmp/a.log; echo "code $?"' % base,
                        "bash -c '%s | grep -c ok'" % base, "mkdir /tmp/x && %s --repeat=5" % base):
            self.assertEqual(client.shape(command), known, command)
        self.assertEqual(client.shape("cd ./apps/app/; pnpm exec vitest run a.test.ts --reporter=dot && node b.mjs x"),
                         "apps/app\2pnpm\2exec\2vitest\2run\2a.test.ts\1apps/app\2node\2b.mjs\2x")
        different = ("cd packages/a && pnpm test", "cd apps/shop && pnpm test", "(cd plugins/x && pnpm test)", "pnpm test", "pnpm --filter=a test",
                     "pnpm --filter=b test", "pnpm --filter a test", "pnpm test --only=x", "pnpm test --only=y", "pnpm test -t 'opens a cart'",
                     "pnpm test -t 'closes a cart'", "pnpm test --shard 1/3", "pnpm test --shard 2/3", "pnpm test --all", "bash -c 'cd apps && pnpm test'",
                     "in-a-box a -- 'bash /in/one.sh'", "in-a-box a -- 'bash /in/two.sh'")
        self.assertEqual(len({client.shape(command) for command in different} - {None}), len(different))
        for command in ("python3 - <<'E'\nprint(1)\nE", "python3 -c 'print(1)'", "echo it's", "ls -la /tmp", "true", ""):
            self.assertIsNone(client.shape(command), command)
        with unittest.mock.patch.dict(client.os.environ, {"XDG_CACHE_HOME": str(self.root)}):
            job = lambda command, folder=".": {"project": "p", "folder": folder, "command": command}
            client.remembered(job(base + " --repeat 3"), [40, 321, 1.2])
            self.assertEqual(client.remembered(job(base + " | tail -5")), [40, 700, 1.2])  # a guess takes no less memory than an unknown one
            client.remembered(job(base), [12, 1500, 0.8])
            self.assertEqual(client.remembered(job(base + " --repeat 3")), [40, 321, 1.2])  # the text itself knows better
            self.assertEqual(client.remembered(job(base + " | tail -5")), [12, 1500, 0.8])
            client.remembered(job(base + " --repeat 9"), [99, 800, 0.8])
            self.assertEqual(client.remembered(job(base)), [12, 1500, 0.8])
            client.remembered(job(base), [12, 1500, 0.8])
            for other in (job("node apps/shop/test/e2e/run.mjs cart-cut"), job(base + " | tail -5", "apps"), job("true")):
                self.assertIsNone(client.remembered(other))
            self.assertNotIn("cart-fill", (self.root / "pc-run/last.json").read_text())
            (self.root / "pc-run/last.json").write_text(re.sub(r"\[12, 1500, 0.8\]", "7", (self.root / "pc-run/last.json").read_text()))
            self.assertIsNone(client.remembered(job(base + " | tail -5")))

    def test_the_client_remembers_a_command_and_the_guest_doubts_it(self):
        with unittest.mock.patch.dict(client.os.environ, {"XDG_CACHE_HOME": str(self.root)}):
            job = {"project": "p", "folder": ".", "command": "pnpm test"}
            self.assertIsNone(client.remembered(job))
            client.remembered(job, [12.3, 321])
            self.assertEqual(client.remembered(job), [12.3, 321])
            self.assertIsNone(client.remembered({**job, "project": "q"}))
            self.assertIsNone(client.remembered({**job, "folder": "apps/app"}))
            self.assertNotIn("pnpm", (self.root / "pc-run/last.json").read_text())
            (self.root / "pc-run/last.json").write_text("[broken")
            self.assertIsNone(client.remembered(job))
        self.assertEqual(agent.expected([12.3, 321]), {"quick": True, "seconds": 12.3, "memory_mb": 321, "processors": 1.0})
        for used, counts in ((0.1, 0.5), (0.8, 1.0), (7, 4)):
            self.assertEqual(agent.expected([75, 90000, used]), {"quick": False, "seconds": 75, "memory_mb": 2300, "processors": counts})
        for odd in (None, [1], ["1", 2], [True, 1], [-1, 5], {"a": 1}):
            self.assertEqual(agent.expected(odd), {"quick": False, "seconds": None, "memory_mb": 700, "processors": 1.0})
        self.assertEqual(agent.UNKNOWN_MB, client.UNKNOWN_MB)

    def test_the_jobs_take_what_the_pc_leaves_idle(self):
        guest = agent.Guest({"slots": 1, "quick_slots": 0, "processors": 12, "cpu_alone": [14, 4], "cpu_beside": [12, 1.5]})
        clock, used, said = [0.0], [0.0], []
        run = lambda argv, **_: said.append(argv[-1])
        with unittest.mock.patch.multiple(agent, cpu_seconds=lambda: used[0], log=lambda *_: None), \
                unittest.mock.patch.object(agent.time, "monotonic", lambda: clock[0]), \
                unittest.mock.patch.object(agent.subprocess, "run", run):
            guest.cpu_seen = (0.0, 0.0)
            for beside, in_use, ours in ((False, 2.0, 0), (True, 10.0, 3), (True, 16.0, 3), (True, 25.5, 0), (False, 25.5, 0)):
                clock[0] += 3
                used[0] += ours * 3
                guest.share(beside, in_use)
            clock[0] += 14
            guest.ready.set()
            guest.doubt()
            clock[0] += 2
            guest.doubt()  # no word for 16 seconds
        self.assertEqual(said, ["CPUQuota=1200%", "CPUQuota=500%", "CPUQuota=150%", "CPUQuota=400%", "CPUQuota=150%"])

    def test_the_jobs_stay_on_as_many_processors_as_they_may_use(self):
        said = []
        with unittest.mock.patch.object(agent.subprocess, "run", lambda argv, **_: said.append(argv[4:])):
            for share in (1.5, 3, 11.5, 12):
                agent.share_of_all(share, 12)
        self.assertEqual(said, [["AllowedCPUs=0-1", "CPUQuota=150%"], ["AllowedCPUs=0-2", "CPUQuota=300%"],
                                ["AllowedCPUs=0-11", "CPUQuota=1150%"], ["AllowedCPUs=", "CPUQuota=1200%"]])

    def test_the_jobs_never_count_more_processors_than_the_guest_has(self):
        guest = agent.Guest({"slots": 1, "quick_slots": 0, "processors": 12, "cpu_alone": [14, 4], "cpu_beside": [13, 1.5]})
        with unittest.mock.patch.multiple(agent, cpu_seconds=lambda: 0.0, log=lambda *_: None), unittest.mock.patch.object(agent.subprocess, "run"):
            for beside, in_use, share in ((False, 0, 12), (True, 0, 12), (False, 3, 11)):  # what others use counts against all of the PC
                guest.cpu_seen, guest.others = (time.monotonic() - 3, 0.0), 0
                guest.share(beside, in_use)
                self.assertEqual(guest.queue.processors, share)

    def test_as_many_jobs_start_as_the_pc_is_really_idle(self):
        guest = agent.Guest({"version": "v", "slots": 8, "quick_slots": 1, "processors": 14, "cpu_alone": [14, 4], "cpu_beside": [14, 3]})
        queue, clock, spent, said = guest.queue, [1000.0], {}, []
        guest.cpu_seen, queue.memory_mb = (1000.0, 0.0), 9000

        def word(others, each, times=1, beside=True):
            """The relay's word, every 3 seconds, while the others and each job use so many processors."""
            for _ in range(times):
                clock[0] += 3
                for job in queue.running:
                    unit = "pcjob-%d.service" % job["number"]
                    spent[unit] = spent.get(unit, 0.1) + 3 * each
                guest.share(beside, others + each * len(queue.running))

        def starts():
            job = queue.next()
            if job:
                queue.waiting.remove(job)
                job["started"] = clock[0]
                queue.running.append(job)
            return job is not None

        with unittest.mock.patch.multiple(agent, cpu_seconds=lambda job="": spent.get(job, 0.0) if job else sum(spent.values()), log=lambda *_: None,
                                          available_mb=lambda: 9000), \
                unittest.mock.patch.multiple(agent.time, monotonic=lambda: clock[0], time=lambda: clock[0]), \
                unittest.mock.patch.object(agent.subprocess, "run", lambda argv, **_: said.append(argv[-1])):
            queue.waiting = [{**self.job(number, "w%d" % number), "queued": 900.0 + number, "processors": 2.5} for number in range(1, 9)]
            word(1, 0, beside=False)
            self.assertEqual((queue.processors, said[-1]), (4, "CPUQuota=1300%"))  # one word says little
            word(1, 0, 40, beside=False)
            self.assertEqual(queue.processors, 13)
            word(11, 0)
            self.assertEqual(queue.processors, 3)  # a neighbour that arrives counts at once
            word(4, 0, 40)
            self.assertEqual([starts() for _ in range(5)], [True] * 4 + [False])  # 10 are idle, 2.5 are expected of each
            word(4, 1, 2)
            self.assertFalse(starts())  # nobody is judged by his first seconds
            word(4, 1, 20)
            self.assertEqual([starts() for _ in range(3)], [True, True, False])  # the four use 4 and not 10
            for job in queue.running[4:]:
                queue.leave(job)
            word(11, 1)
            self.assertEqual((starts(), queue.processors, said[-1]), (False, 3, "CPUQuota=300%"))
            word(11, 1, 40)
            word(1, 1)
            self.assertEqual((starts(), said[-1]), (False, "CPUQuota=1300%"))  # for what runs at once; one pause of the neighbour starts nobody
            word(1, 1, 20)
            self.assertTrue(starts())

    def test_a_hungry_job_counts_for_no_more_than_was_expected(self):
        queue = agent.Queue(8, 1)
        queue.processors, queue.memory_mb = 6, 9000
        queue.running = [{**self.job(1, "a"), "started": time.time() - 100, "processors": 1.75, "uses": 6.0}]
        long, urgent, quick = ({**self.job(number, "w%d" % number), "processors": 1.75, **more} for number, more in ((2, {}), (3, {"urgent": "why"}), (4, {"quick": True})))
        self.assertEqual([queue.fits(job) for job in (long, urgent, quick)], [True] * 3)
        queue.running *= 3
        self.assertEqual([queue.fits(job) for job in (long, urgent, quick)], [False, True, True])
        queue.running[0] = {**queue.running[0], "urgent": "why"}
        self.assertFalse(queue.fits(urgent))  # only the first of them goes above what the PC has
        queue.running = [{**job, "uses": 0.1} for job in queue.running]
        self.assertTrue(queue.fits(long))

    def test_a_running_job_counts_for_what_it_holds_when_that_is_more_than_expected(self):
        queue, holding = agent.Queue(8, 2), {}
        queue.processors, queue.memory_mb = 13, 4000
        new = {**self.job(20, "x"), "memory_mb": 700, "processors": 1}

        def held(unit):
            if holding[int(unit[6:])] is None:
                raise FileNotFoundError
            return holding[int(unit[6:])] * 1024**2

        for holds, free, starts in (((300, 300, 300, 300), 3000, True), ((900, 900, 800, 300), 3000, True), ((900, 900, 900, 300), 3000, False),
                                    ((None, None, None, None), 3999, False), ((None, None, None, None), 4000, True), ((700, 700, 700, 700), 1200, True), ((700, 700, 700, 700), 1199, False)):
            with self.subTest(holds=holds, free=free), unittest.mock.patch.multiple(agent, held=held, available_mb=lambda: free):
                holding = dict(enumerate(holds, 1))
                queue.running = [{**self.job(number, "w%d" % number), "started": time.time() - 100, "memory_mb": 700, "processors": 1} for number in holding]
                queue.waiting, queue.looked = [new], float("-inf")
                self.assertEqual(queue.next() is new, starts)

    def test_a_full_guest_lets_the_job_start_again_that_took_more_than_was_expected(self):
        queue, holding = agent.Queue(8, 2), {1: 2300, 2: 650, 3: 1100}
        queue.running = [{**self.job(number, "w%d" % number), "started": time.time() - 100 + number, "memory_mb": mb} for number, mb in ((1, 700), (2, 700), (3, 1000))]
        with unittest.mock.patch.multiple(agent, held=lambda unit: holding[int(unit[6:])] * 1024**2, available_mb=lambda: 200, log=lambda *_: None):
            self.assertEqual(queue.relieve()["number"], 1)
            queue.running.pop(0)
            self.assertEqual(queue.relieve()["number"], 3)
            queue.running = [{**job, "leaves": False} for job in queue.running]
            holding[3] = 900  # both took less than was expected: the last one to start
            self.assertEqual(queue.relieve()["number"], 3)

    def test_a_full_guest_lets_the_last_large_job_start_again_and_not_all_of_them_stand_still(self):
        queue, free, holding = agent.Queue(8, 2), [200], {1: 1500, 2: 900, 3: 800, 4: 20}
        now = time.time()
        queue.running = [{**self.job(number, "w%d" % number), "started": now - 100 + number, "memory_mb": 2000} for number in holding]
        with unittest.mock.patch.multiple(agent, held=lambda unit: holding[int(unit[6:])] * 1024**2, available_mb=lambda: free[0], log=lambda *_: None):
            self.assertEqual(queue.relieve()["number"], 3)
            self.assertIsNone(queue.relieve())  # one after the other
            queue.running.pop(2)
            queue.running[1]["urgent"] = "why"
            self.assertEqual(queue.relieve()["number"], 1)
            queue.running = queue.running[1:2]
            self.assertIsNone(queue.relieve())  # alone it may have all
            queue.running = [{**self.job(number, "w"), "started": now} for number in holding]
            free[0] = 300
            self.assertIsNone(queue.relieve())

    def test_a_job_that_the_full_guest_ended_starts_again_and_is_not_red(self):
        """The kernel counts oom for who is at his own limit, oom_kill for whose program it stopped."""
        jobs, own = self.root / "jobs", self.root / "jobs/pcjob-1.service"
        own.mkdir(parents=True)

        def events(place, full, killed):
            (place / "memory.events").write_text("low 0\nhigh 0\nmax 9\noom %d\noom_kill %d\n" % (full, killed))

        def ends(command, job=None):
            with unittest.mock.patch.multiple(agent, group=lambda _: own, held=lambda _: 800 * 1024**2, stop=lambda unit, child: child.kill()):
                return agent.stream(["bash", "-c", command], "pcjob-1", 1, job=job)

        write = "printf 'oom %%d\\noom_kill %%d\\n' %d %d > " + shlex.quote(str(jobs / "memory.events")) + "; "
        for before in (write % (3, 5), write % (4, 6) + "sleep 0.8; "):  # the second: meanwhile a neighbour was at its own limit
            for code in (0, 1, 137):
                with self.subTest(before=before, code=code):
                    events(jobs, 3, 5)
                    events(own, 0, 0)
                    self.assertEqual(ends(before + "exit %d" % code)[0], code)  # its own business
                    events(jobs, 3, 5)
                    full, killed = (3, 5) if "sleep" not in before else (4, 6)
                    self.assertEqual(ends(before + write % (full + 1, killed + 1) + "exit %d" % code)[0], code)  # at its own limit
                    events(jobs, 3, 5)
                    self.assertEqual(ends(before + write % (full, killed + 1) + "sleep 0.8; exit %d" % code)[0], code)  # a neighbour: this one was looked at since
                    events(jobs, 3, 5)
                    with self.assertRaises(agent.Crowded):  # gone with its numbers, whatever it ends with
                        ends(before + write % (full, killed + 1) + "exit %d" % code)
        events(own, 1, 1)
        code, _, note, _ = ends("sleep 0.6; exit 1")
        self.assertEqual((code, note), (1, "a process was stopped: the job used all of its memory"))
        events(own, 0, 1)
        started = time.monotonic()
        with self.assertRaises(agent.Crowded) as ended:
            ends("sleep 30")  # one of its programs is gone: whatever it says at the end means nothing
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual((ended.exception.code, ended.exception.again, ended.exception.memory_mb), (75, True, 800))
        events(own, 0, 0)
        with self.assertRaises(agent.Crowded):
            ends("sleep 30", {"leaves": True})

    def test_the_client_starts_a_job_again_that_the_full_guest_ended_and_asks_for_the_memory_it_held(self):
        guest = agent.Guest({"version": "v", "slots": 8, "quick_slots": 2, "cpu_alone": [4, 2]})
        here, there = socket.socketpair()
        with unittest.mock.patch.object(guest, "role", lambda _: "client"), unittest.mock.patch.object(guest, "serve", side_effect=agent.Crowded(900 * 1024**2)):
            guest.handle(here)
        end = json.loads(agent.Peer(there).receive()[1])
        there.close()
        self.assertEqual((end["code"], end["again"], end["crowded"], end["memory_mb"]), (75, True, True, 900))
        tries = {"started": 1, "least_mb": 400}
        with unittest.mock.patch.object(client, "say") as say, unittest.mock.patch.object(client, "remembered") as remembered, self.assertRaises(client.Cut):
            client.finish(end, None, None, None, {}, 0, tries)
        self.assertIn("starts again", say.call_args.args[0])
        self.assertEqual((tries["least_mb"], remembered.called), (900, False))
        self.assertIn('"least_mb": tries.get("least_mb", 0)', (HERE / "pc-run").read_text())

    def test_a_command_that_the_full_guest_cuts_three_times_ends_with_75_also_with_a_long_wait(self):
        git(self.root, "init", "-q")
        starts, clock = [], [1000.0]
        end = {"code": 75, "refused": "no memory left", "again": True, "crowded": True, "memory_mb": 900}

        def run_job(options, top, snapshot, job, tries, cuts):
            starts.append(job["least_mb"])
            self.assertLess(len(starts), 9)
            clock[0] += 60
            if len(starts) > 1:  # the first one is cut while it is checked out
                tries["started"] += 1
                job["before"] = 1
                print("half a test", end="")
                tries["written"] = True
            if len(starts) <= cuts:
                client.finish(end, None, options, top, job, 0, tries)
            options.started = 0
            return client.finish({"code": 0, "times": {"command": 1, "queue": 0}, "memory_mb": 1}, None, options, top, job, 0, tries)

        shot = types.SimpleNamespace(left_out=set(), names=set(), new=[], unknown=[], no_way_back=lambda *_, **__: "", ignored_paths=list, tree="a", head="b", base="c")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        for cuts, attempts in ((2, 3), (9, 3)):
            starts.clear()
            said, out = [], io.StringIO()
            options = types.SimpleNamespace(env=[], pictures=None, get=[], minutes=15, old_deps=False, wait=20, urgent="", first="", verbose=False)
            with unittest.mock.patch.multiple(client, run_job=lambda *all: run_job(*all, cuts), quiet_warm=lambda: None, say=lambda *parts: said.append(parts[0]), PAUSE=self.root / "none",
                                              snapshot_of=lambda *_: shot, remembered=lambda *_: None,
                                              configuration=lambda top: {"environment": "web", "send": [], "ignored": False, "layer": None}), \
                    unittest.mock.patch.multiple(client.time, monotonic=lambda: clock[0], sleep=lambda _: None), contextlib.redirect_stdout(out):
                if cuts < 3:
                    self.assertEqual(client.run(options, "true"), 0)
                    self.assertIn("attempt 3", said[-1])
                else:
                    self.assertRaisesRegex(client.NotUsed, "three times", client.run, options, "true")
            self.assertEqual((len(starts), starts[:2]), (attempts, [0, 900]))
            self.assertEqual(out.getvalue(), "half a test\npc-run: the output above does not count, its run was cut off\n" * (1 if cuts < 3 else 2) + ("half a test" if cuts < 3 else ""))

    def test_a_cut_run_that_wrote_nothing_leaves_no_line_in_the_output(self):
        """The frames of the guest: stdout, stderr, the end for want of memory; or the connection breaks."""
        git(self.root, "init", "-q")
        line = "\npc-run: the output above does not count, its run was cut off\n"
        cut = (b"X", b'{"code": 75, "refused": "no memory left", "again": true, "crowded": true, "memory_mb": 900}')
        good = [(b"N", b'{"have": []}'), (b"S", b"{}"), (b"O", b"passed\n"), (b"X", b'{"code": 0, "times": {"command": 1, "queue": 0}, "memory_mb": 1}')]
        shot = types.SimpleNamespace(left_out=set(), names=set(), new=[], unknown=[], no_way_back=lambda *_, **__: "", ignored_paths=list, tree="a", head="b", base="c", pack=lambda *_: b"")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        for end in (cut, client.Lost()):
            for wrote, left in ((((b"S", b"{}"), (b"O", b"half")), "half" + line), (((b"S", b"{}"), (b"E", b"warning")), ""), (((b"S", b"{}"),), ""), ((), "")):
                with self.subTest(end=type(end).__name__, wrote=wrote):
                    guest = unittest.mock.Mock(outdated=False)
                    guest.receive.side_effect = [good[0], *wrote, end, *good]
                    options = types.SimpleNamespace(env=[], pictures=None, get=[], minutes=15, old_deps=False, wait=None, urgent="", first="",
                                                    verbose=False, started=0)
                    out, err = (io.TextIOWrapper(io.BytesIO(), write_through=True) for _ in range(2))
                    with unittest.mock.patch.multiple(client, connect=lambda *_: guest, leave_queue_at_pause=lambda *_: None, quiet_warm=lambda: None, say=lambda *_: None,
                                                      PAUSE=self.root / "none", snapshot_of=lambda *_: shot, remembered=lambda *_: None,
                                                      configuration=lambda top: {"environment": "web", "send": [], "ignored": False, "layer": None}), \
                            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        self.assertEqual(client.run(options, "true"), 0)
                    self.assertEqual(out.buffer.getvalue().decode(), left + "passed\n")

    def test_a_guest_that_runs_out_of_memory_before_it_is_ready_says_so(self):
        guest = agent.Guest({"version": "v", "slots": 8, "quick_slots": 2, "cpu_alone": [4, 2]})
        with unittest.mock.patch.object(guest, "prepare_base", side_effect=agent.Crowded(1)), unittest.mock.patch.object(agent, "log"):
            guest.prepare()
        self.assertTrue(guest.ready.is_set())
        self.assertRegex(guest.fault, "did not get ready: Crowded")
        self.assertEqual(guest.queue.idle(guest.fault), float("inf"))

    def test_one_failed_look_at_the_memory_is_not_the_last_one(self):
        looks, said = [], []

        def look():
            looks.append(1)
            if len(looks) in (1, 2, 4):
                raise OSError("too many open files")
            if len(looks) == 5:
                raise SystemExit
        with unittest.mock.patch.object(agent.time, "sleep"), unittest.mock.patch.object(agent, "log", lambda *parts: said.append(parts[1])), self.assertRaises(SystemExit):
            agent.again_and_again(look, 0.5)
        self.assertEqual(said, ["OSError", "OSError"])  # not twice a second

    def test_a_slow_systemctl_does_not_bring_an_old_share_back(self):
        guest = agent.Guest({"slots": 8, "quick_slots": 2, "processors": 12, "cpu_alone": [14, 4], "cpu_beside": [8, 1.5]})
        clock, said, hangs = [1000.0], [], threading.Event()
        guest.cpu_seen = (1000.0, 0.0)

        def run(argv, **_):
            if argv[-1] == "CPUQuota=900%":
                hangs.wait(5)
            said.append(argv[-1])

        def share(beside, in_use):
            clock[0] += 3
            guest.share(beside, in_use)

        def until(share_of):
            for _ in range(500):
                if guest.share_of == share_of:
                    return
                hangs.wait(0.01)

        with unittest.mock.patch.multiple(agent, cpu_seconds=lambda job="": 0.0, log=lambda *_: None), unittest.mock.patch.object(agent.time, "monotonic", lambda: clock[0]), \
                unittest.mock.patch.object(agent.subprocess, "run", run):
            slow = threading.Thread(target=share, args=(False, 5))
            slow.start()
            until(9)
            newest = threading.Thread(target=share, args=(True, 7))
            newest.start()
            until(1.5)
            hangs.set()
            slow.join(5)
            newest.join(5)
        self.assertEqual(said[-1], "CPUQuota=150%")

    def test_a_command_learns_where_the_kernel_says_how_fast_it_is(self):
        guest = agent.Guest({"slots": 1, "quick_slots": 0, "cpu_alone": [4, 2], "memory": "2G", "max_output": 9, "max_results": 9, "max_files": 9, "environments": {"e": {"prepare": "p"}}})
        job = {**self.job(7, "a"), "environment": "e", "prepare": "", "env": {"A": "1"}, "pictures": False, "get": [], "folder": ".", "minutes": 1,
               "tree": "", "head": "", "base": "", "command": "c"}
        told, peer = {}, unittest.mock.Mock()
        layer = unittest.mock.Mock(home=self.root, folder=self.root)
        meter = types.SimpleNamespace(peak=0, cpu=0, short=74_240_000, room=(9000, 10**6), own=(9000, 10**6))
        with unittest.mock.patch.object(agent.os, "chown"), unittest.mock.patch.multiple(agent, HOME=self.root, Layer=lambda *_: layer, checkout_script=lambda *_: "", stream=lambda *_, **__: (0, meter, "", b""),
                                          sandbox=lambda layer, unit, command, env, *_: told.update({unit: env.get("PC_RUN_CPU_PRESSURE")})):
            guest.run(job, None, self.root, peer, {})
        self.assertEqual(told, {"pcjob-7-checkout": None, "pcjob-7-prepare": None,
                                "pcjob-7": "/sys/fs/cgroup/pcrun.slice/pcjob-7.service/cpu.pressure"})
        self.assertEqual((peer.send.call_args.args[0], peer.send.call_args.args[1]["short_s"]), (b"X", 74.2))

    def test_a_guest_that_drains_starts_only_quick_jobs_beside_the_long_one(self):
        queue = agent.Queue(8, 2)
        long = {**self.job(1, "a"), "started": time.time() - 300}
        unknown, quick = self.job(2, "b"), {**self.job(3, "c"), "quick": True}

        def may_start(running, *waiting):
            queue.running, queue.waiting = running, list(waiting)
            return queue.next()

        with unittest.mock.patch.object(agent, "available_mb", lambda: 4000):
            for processors in (12, 1.5):  # one quick job, also when the processors are for a neighbour
                queue.processors, queue.draining = processors, None
                self.assertIs(may_start([long], unknown, quick), unknown if processors == 12 else quick)
                queue.draining = 1.0
                self.assertIs(may_start([long], unknown, quick), quick)
                self.assertIsNone(may_start([long], unknown))
            self.assertIsNone(may_start([long, {**quick, "started": time.time()}], quick))
            # Without a long one the restart comes at once: quick jobs after each other must not hold it up.
            self.assertIsNone(may_start([{**quick, "started": time.time()}], quick))
            self.assertIs(may_start([{**quick, "started": time.time() - 61}], quick), quick)

    def word(self, queue, now, seconds=0, step=3, **changes):
        """The relay's word every three seconds, as if so much time had passed; whether the guest drains after it."""
        with unittest.mock.patch.object(agent.time, "monotonic", lambda: now[0]), contextlib.redirect_stderr(io.StringIO()):
            for _ in range(0, seconds + 1, step):
                now[0] += step
                for name, value in changes.items():
                    setattr(queue, name, value(now[0]) if callable(value) else value)
                queue.other_size(False)
                queue.renew()
        return queue.draining is not None

    def test_a_newer_version_holds_nobody_back_until_the_guest_can_soon_be_through(self):
        ran = time.time() - 100
        known = lambda left: {**self.job(1, "a"), "started": ran, "seconds": 100 + left}
        unknown = {**known(0), "seconds": None}
        for running, waiting, pressed, drains in (
                ([known(110)], 1, False, True), ([known(130)], 1, False, False), ([unknown], 1, False, False),
                ([known(20), known(110)], 1, False, True), ([known(20), unknown], 1, False, False),
                ([known(-90)], 1, False, True), ([{**known(0), "seconds": 5, "started": ran - 60}], 1, False, False),
                ([unknown], 0, False, False), ([known(110)], 0, False, True), ([], 0, False, True),
                ([unknown], 1, True, True), ([known(170)], 1, True, True), ([known(300)], 1, True, False), ([], 1, False, True)):
            with self.subTest(running=running, waiting=waiting, pressed=pressed):
                queue, now = agent.Queue(8, 2), [1000.0]
                queue.running, queue.waiting = running, [self.job(9, "b")] * waiting
                press = (lambda now: now) if pressed else float("-inf")
                self.assertFalse(self.word(queue, now, 60, pressed=press))
                self.assertEqual(self.word(queue, now, newer=True, pressed=press), drains)

    def test_a_guest_drains_for_three_minutes_at_most_and_again_after_five(self):
        queue, now = agent.Queue(8, 2), [1000.0]
        queue.processors, queue.newer = 12, True
        queue.running = [{**self.job(1, "a"), "started": time.time() - 100, "seconds": 150}]
        queue.waiting = [self.job(2, "b")]
        self.assertTrue(self.word(queue, now, 176))
        with unittest.mock.patch.object(agent, "available_mb", lambda: 4000):
            self.assertIsNone(queue.next())
            self.assertFalse(self.word(queue, now, 3))
            self.assertEqual(queue.next()["number"], 2)
        self.assertFalse(self.word(queue, now, 290))
        self.assertTrue(self.word(queue, now, 9))
        self.assertFalse(self.word(queue, now, 180))
        queue.running = []  # now it costs nothing
        self.assertTrue(self.word(queue, now))
        self.assertEqual(queue.idle(None), float("inf"))

    def test_only_who_waited_ten_minutes_for_the_newer_guest_makes_the_old_one_drain(self):
        guest, now = agent.Guest({"version": "v", "slots": 8, "quick_slots": 2, "cpu_alone": [4, 2], "ids": {}}), [1000.0]
        guest.ready.set()
        queue = guest.queue
        queue.running, queue.waiting = [{**self.job(1, "a"), "started": time.time() - 100}], [self.job(2, "b")]
        for data, drains in ((b"", False), (b"599", False), (b"9" * 5000, False), (b"x", False), (b"600", True)):
            with unittest.mock.patch.object(agent.time, "monotonic", lambda: now[0]), contextlib.redirect_stderr(io.StringIO()):
                guest.serve(unittest.mock.Mock(receive=lambda: (b"D", data)), "client")
                self.assertEqual((queue.newer, queue.draining is not None), (True, drains), data[:9])
                self.assertEqual((guest.hello()["wish"], guest.hello()["renewal"] != ""), ("version", drains))

    def test_the_oldest_is_first_also_after_a_restart(self):
        queue = agent.Queue(8, 2)
        queue.waiting = [{**self.job(1, "a"), "queued": 900}, {**self.job(2, "b"), "queued": 300}]
        self.assertEqual([job["number"] for job in queue.order()], [2, 1])
        # While others still send their files, but not for long.
        queue.waiting[0]["entered"] = queue.waiting[1]["entered"] = time.monotonic()
        for jobs, seconds, starts in ((3, 0, False), (3, 6, True), (2, 0, True)):
            queue.jobs = jobs
            queue.waiting[1]["entered"] = time.monotonic() - seconds
            self.assertEqual(queue.next() is queue.waiting[1], starts)
        ours, theirs = socket.socketpair()
        job = {**self.job(3, "c"), "waited": 500}
        agent.Queue(1).enter(job, agent.Peer(ours))
        self.assertAlmostEqual(time.time() - job["queued"], 500, delta=5)
        ours.close()
        theirs.close()

    # A busy hour: one build of ten minutes and 17 waiting. Each: comes at, takes, known.
    BUSY_HOUR = ((-250, 120, False), (-240, 44, True), (-235, 300, True), (-200, 60, False), (-150, 90, True), (-120, 20, True),
                 (-90, 240, False), (-60, 110, True), (-20, 15, False), (30, 150, True), (70, 9, True), (110, 180, False),
                 (170, 75, True), (220, 50, True), (260, 400, False), (300, 30, False), (330, 240, True))

    def starts(self, processors, build_known, renewal=None, waits_since=None):
        """When each job starts, by number, and when the guest restarted; the queue with a clock of its own."""
        now, back, begun, restarts = [0.0], 0, {}, []
        jobs = [{**self.job(number, "w%d" % (number % 11)), "queued": at, "takes": takes, "seconds": takes if known else None,
                 "quick": known and takes < 60, "memory_mb": 500} for number, (at, takes, known) in enumerate(self.BUSY_HOUR, 1)]
        with unittest.mock.patch.multiple(agent.time, time=lambda: now[0], monotonic=lambda: now[0]), \
                unittest.mock.patch.object(agent, "available_mb", lambda: 9000), contextlib.redirect_stderr(io.StringIO()):
            queue = agent.Queue(8, 2)
            queue.running = [{**self.job(0, "build"), "started": 0, "takes": 600, "seconds": 600 if build_known else None}]
            while (len(begun) < len(jobs) or queue.newer) and now[0] < 9000:
                now[0] += 1
                if now[0] < back:
                    continue
                queue.processors = processors
                queue.running = [job for job in queue.running if job["started"] + job["takes"] > now[0]]
                queue.waiting = [job for job in jobs if job["queued"] <= now[0] and job["number"] not in begun]
                if renewal and not restarts and now[0] >= renewal:
                    queue.newer = True
                    if waits_since and now[0] - waits_since >= agent.PRESSING:
                        queue.pressed = now[0]
                if now[0] % 3 == 0:
                    queue.other_size(False)
                    queue.renew()
                if queue.idle(None) == float("inf"):
                    restarts.append(now[0])
                    queue, back = agent.Queue(8, 2), now[0] + 45
                    continue
                while job := queue.next():
                    queue.waiting.remove(job)
                    queue.running.append({**job, "started": now[0]})
                    begun[job["number"]] = now[0]
        self.assertEqual(len(begun), len(jobs))
        return begun, restarts

    def test_nobody_waits_much_longer_for_a_renewal(self):
        for processors in (1.5, 12):
            for build_known in (True, False):
                usual, _ = self.starts(processors, build_known)
                for waits_since in (None, 120):
                    with self.subTest(processors=processors, build_known=build_known, waits_since=waits_since):
                        begun, restarts = self.starts(processors, build_known, 120, waits_since)
                        later = max(begun[number] - usual[number] for number in usual)
                        self.assertEqual(len(restarts), 1)
                        self.assertLessEqual(later, 180, (later, restarts))
                        # Until the guest drains, everything goes as without a renewal.
                        first = restarts[0] - 180
                        self.assertEqual({number: at for number, at in begun.items() if at < first},
                                         {number: at for number, at in usual.items() if at < first})

    def test_who_waits_for_a_renewal_hears_which_job_holds_it_up(self):
        guest = agent.Guest({"version": "v", "slots": 8, "quick_slots": 2, "cpu_alone": [4, 2], "ids": {"web": "x"}})
        guest.ready.set()
        queue = guest.queue
        long = {**self.job(1, "a"), "started": time.time() - 300}
        queue.running = [{**self.job(7, "z"), "quick": True, "started": time.time() - 9}, long]
        self.assertEqual(guest.hello()["renewal"], "")
        renew = lambda: guest.serve(unittest.mock.Mock(receive=lambda: (b"D", b"600")), "client")
        renew()
        queue.draining -= 60
        since = queue.draining
        renew()  # the next client that asks for it does not start the time again
        self.assertEqual(queue.draining, since)
        self.assertEqual((guest.hello()["renewal"], guest.hello()["ids"]), ("a: t1, 300 s", {"web": "x"}))
        out, (here, there) = [], socket.socketpair()
        thread = threading.Thread(target=lambda: self.outcome(queue, self.job(2, "b"), here, out))
        thread.start()
        kind, data = agent.Peer(there).receive()
        self.assertEqual((kind, json.loads(data)["renewal"]), (b"Q", "a: t1, 300 s"))
        there.close()
        thread.join(5)
        here.close()
        self.assertEqual(out, ["gone"])
        said = []
        connection = unittest.mock.Mock(outdated=True)
        connection.receive.side_effect = [(b"N", b'{"have": []}'), (b"Q", data), (b"Q", data), client.Lost()]
        job = {"environment": "web", "layer": None, "get": [], "clock": 0}
        with unittest.mock.patch.multiple(client, connect=lambda *_: connection, leave_queue_at_pause=lambda *_: None, say=said.append), \
                self.assertRaises(client.Lost):
            client.run_job(types.SimpleNamespace(pictures=None), self.root, unittest.mock.Mock(pack=lambda *_: b""), job, {"started": 0})
        self.assertEqual(len(said), 1)
        self.assertRegex(said[0], r"renewed when this job ends: a: t1, running since \d\d:\d\d\. .*under a minute last time; place 1 of 1\Z")

    def test_projects_take_turns_and_then_their_worktrees(self):
        queue, now = agent.Queue(8), time.time()
        job = lambda number, owner, project, waited=100: {**self.job(number, owner), "environment": project, "queued": now - waited - 100 + number}
        queue.running = [{**job(1, "a1", "web"), "started": now - 100}]
        queue.waiting = [job(2, "a1", "web"), *(job(number, "a%d" % number, "web") for number in (3, 4, 5)), job(6, "b1", "blog"), job(7, "b1", "blog"), job(8, "b2", "blog")]
        self.assertEqual([item["number"] for item in queue.order()], [6, 8, 3, 7, 4, 5, 2])

    def test_the_check_before_a_merge_goes_after_urgent_ones_and_nobody_starves(self):
        queue, now = agent.Queue(8), time.time()
        job = lambda number, waited, **more: {**self.job(number, "w%d" % number), "queued": now - waited, **more}
        queue.waiting = [job(1, 50), job(2, 10, first="merge"), job(3, 5, urgent="why"), job(4, 40)]
        self.assertEqual([item["number"] for item in queue.order()], [3, 2, 1, 4])
        queue.waiting += [job(5, 700), job(6, 800)]
        self.assertEqual([item["number"] for item in queue.order()], [3, 6, 2, 5, 1, 4])
        queue.owes = "any"  # after an ordinary or first one: that is no reason to pass an urgent one
        self.assertEqual([item["number"] for item in queue.order()], [3, 6, 2, 5, 1, 4])
        queue.owes = "urgent"
        self.assertEqual([item["number"] for item in queue.order()], [6, 3, 5, 2, 1, 4])

    def test_an_urgent_job_starts_beside_a_late_one_that_finds_no_room(self):
        """3700 of 5000 MB are taken; the late one wants 2300, the other one 700."""
        for reason, owes, waits in (("urgent", "", 0), ("urgent", "any", 0), ("urgent", "urgent", 120), ("first", "", 0), ("first", "any", 120)):
            with self.subTest(reason=reason, owes=owes):
                now, queue = [100_000.0], agent.Queue(8, 2)
                queue.processors, queue.memory_mb, queue.owes = 13, 5000, owes
                job = lambda number, mb, waited=0, **more: {**self.job(number, "w%d" % number), "memory_mb": mb, "processors": 1, "queued": now[0] - waited, "waited": waited,
                                                            "project": "p%d" % number, **more}
                peer = types.SimpleNamespace(sock=None, send=lambda *_: None)
                with unittest.mock.patch.multiple(agent.time, time=lambda: now[0], monotonic=lambda: now[0]), \
                        unittest.mock.patch.multiple(agent, available_mb=lambda: 9000, held=lambda _: 0, gone=lambda _: False):
                    queue.running = [{**job(1, 3700), "started": now[0] - 100}]
                    late, passed = job(2, 2300, 700), []
                    queue.waiting = [late]
                    for number in (3, 4, 5):  # the next one comes when this one has started
                        one, since = job(number, 700, **{reason: "why"}), now[0]
                        queue.waiting.append(one)
                        while queue.next() is not one and now[0] < since + 1000:
                            now[0] += 1
                        if queue.next() is one:
                            passed.append(now[0] - since)
                            queue.waiting.remove(one)
                            queue.enter({**one, "waited": 0}, peer)
                            queue.running = queue.running[:1]  # and ended soon
                    self.assertEqual(passed[0], waits)
                    self.assertLessEqual(len(passed), 3)
                    self.assertEqual(passed[1:], [120, 120][:len(passed) - 1])
                    queue.running, queue.waiting = [{**job(1, 2700), "started": now[0] - 100}], [late, job(9, 700, **{reason: "why"})]
                    self.assertIs(queue.next(), late)  # it is owed its turn, and has room now

    def test_a_chat_has_two_first_checks_and_a_third_says_so(self):
        queue, opened = agent.Queue(1), []
        queue.running = [{**self.job(1, "a"), "started": time.time()}]

        def wait(job):
            here, there = socket.socketpair()
            thread = threading.Thread(target=lambda: self.outcome(queue, job, here, []))
            thread.start()
            opened.append((thread, here, there))
            return json.loads(agent.Peer(there).receive()[1])

        plain, one, two, three, other, urgent = ({**self.job(number, "w%d" % number), "chat": chat, **more} for number, chat, more in (
            (5, "c2", {}), (2, "c1", {"first": "PR 9"}), (3, "c1", {"first": "PR 8"}), (4, "c1", {"first": "PR 7"}), (6, "c2", {"first": "PR 6"}), (7, "c1", {"urgent": "why"})))
        self.assertEqual(wait(plain)["place"], 1)
        self.assertEqual([(news["second"], news["place"]) for news in map(wait, (one, two))], [("", 1), ("", 2)])
        news = wait(three)
        self.assertEqual((news["second"], news["place"], three["first"]), ("w2: first (PR 9): t2, w3: first (PR 8): t3", 4, ""))
        self.assertEqual((wait(other)["place"], other["first"]), (3, "PR 6"))  # another chat has its own two
        self.assertEqual(wait(urgent)["place"], 1)  # and the project one urgent one beside them
        elsewhere = {**self.job(8, "w8"), "chat": "c1", "project": "q", "first": "PR 5"}
        self.assertEqual((wait(elsewhere)["second"], elsewhere["first"]), (news["second"], ""))  # two of a chat, whatever it works on
        for thread, here, there in opened:
            there.close()
            thread.join(5)
            here.close()

    def test_an_order_counts_for_half_a_second_and_only_for_the_same_jobs(self):
        """Eighty waiting threads ask for it all the time; the answer that starts a job is never one from before a change."""
        queue, asked, clock = agent.Queue(2), [], [time.time()]
        new_order = queue.new_order
        queue.new_order = lambda: asked.append(1) or new_order()
        jobs = {number: {**self.job(number, "w%d" % number), "queued": number} for number in range(1, 6)}
        queue.waiting = [jobs[1], jobs[2], jobs[3]]
        with unittest.mock.patch.object(agent.time, "time", lambda: clock[0]):
            def numbers(new):
                before, order = len(asked), [job["number"] for job in queue.order()]
                self.assertEqual(len(asked) - before, new)
                return order
            self.assertEqual((numbers(1), numbers(0)), ([1, 2, 3], [1, 2, 3]))
            queue.order().clear()  # it is the caller's own
            self.assertEqual(numbers(0), [1, 2, 3])
            queue.waiting.append(jobs[4])  # one came
            self.assertEqual((numbers(1), numbers(0)), ([1, 2, 3, 4], [1, 2, 3, 4]))
            queue.waiting.remove(jobs[1])  # one was given up
            self.assertEqual(numbers(1), [2, 3, 4])
            queue.running = [{**jobs[5], "owner": "w2", "started": clock[0]}]  # one started
            self.assertEqual((numbers(1), numbers(0)), ([2, 3, 4], [2, 3, 4]))
            queue.running = [{**jobs[5], "owner": "w2", "started": clock[0]}]  # it ended, and another one with its number began
            numbers(1)
            queue.owes = "any"
            numbers(1)
            clock[0] += 0.4
            numbers(0)
            clock[0] += 0.1
            numbers(1)
            clock[0] -= 100  # the clock was set back
            numbers(1)

    def test_an_urgent_job_is_the_next_to_start(self):
        queue = agent.Queue(8, 2)
        queue.processors, queue.memory_mb = 5, 2500
        long = {**self.job(1, "a"), "started": time.time() - 100, "memory_mb": 1000}
        old, quick, urgent = self.job(2, "b"), {**self.job(3, "c"), "quick": True}, {**self.job(9, "a"), "urgent": "why", "queued": 5}

        def may_start(running, *waiting):
            queue.running, queue.waiting = running, list(waiting)
            return queue.next()

        with unittest.mock.patch.object(agent, "available_mb", lambda: 4000):
            self.assertIs(may_start([], old, quick, urgent), urgent)
            self.assertIs(may_start([long], old, quick, urgent), urgent)
            large, second = {**urgent, "memory_mb": 2000}, {**quick, "number": 4}
            self.assertIs(may_start([long], old, quick, large), quick)  # one may pass while it waits for memory, and no second
            self.assertIsNone(may_start([long, {**quick, "started": time.time()}], old, second, large))
            self.assertIs(may_start([long, long], old, quick, urgent), urgent)  # one processor is enough for it
            self.assertEqual([job["number"] for job in queue.order()], [9, 2, 3])
            queue.draining = 1.0
            self.assertIs(may_start([long], old, quick, urgent), urgent)
            self.assertIsNone(may_start([], old, quick, urgent))  # first in the next guest

    def test_an_urgent_job_waits_for_no_processor_and_a_second_one_for_one(self):
        queue = agent.Queue(8, 2)
        long = {**self.job(1, "a"), "started": time.time() - 100}
        usual, quick, urgent = {**self.job(2, "b"), "seconds": 300}, {**self.job(3, "c"), "quick": True}, {**self.job(9, "d"), "urgent": "why"}
        ran, other = {**quick, "started": time.time()}, {**long, "urgent": "another project's"}
        with unittest.mock.patch.object(agent, "available_mb", lambda: 9000):
            for processors, running, first, starts in (
                    (11, [long] * 5, urgent, True), (11, [long] * 5, usual, False), (5, [long] * 5, urgent, True), (1.5, [long] * 7, urgent, True),
                    (14, [long] * 8, urgent, False), (14, [long] * 6, usual, False), (1.5, [ran], urgent, True),
                    (11, [*[long] * 5, ran], urgent, True), (11, [*[long] * 5, ran], {**urgent, "quick": True}, True),
                    (11, [*[long] * 4, other], urgent, True), (10.5, [*[long] * 4, other], urgent, False), (1.5, [other], urgent, False)):
                with self.subTest(processors=processors, running=len(running), urgent=first["urgent"]):
                    queue.processors, queue.memory_mb, queue.running, queue.waiting = processors, 8000, running, [first]
                    self.assertIs(queue.next(), first if starts else None)
            queue.processors, queue.running, queue.waiting = 10, [*[long] * 4, other], [usual, quick, urgent]
            self.assertIs(queue.next(), quick)  # the second urgent one waits for a processor, which a quick one does not take
            queue.running = [long] * 5
            queue.processors, queue.memory_mb = 11, sum(job["memory_mb"] for job in queue.running) + urgent["memory_mb"] - 1
            queue.waiting = [usual, urgent]
            self.assertIsNone(queue.next())  # the memory it still needs whole

    def test_between_two_urgent_jobs_goes_one_that_has_waited_long(self):
        """Every clone is a project of its own, so new urgent jobs could come for ever."""
        now, queue, started = [100_000.0], agent.Queue(1), []
        peer = types.SimpleNamespace(sock=None, send=lambda *_: None)
        with unittest.mock.patch.object(agent.time, "time", lambda: now[0]), unittest.mock.patch.object(agent, "available_mb", lambda: 4000), \
                unittest.mock.patch.object(agent, "gone", lambda _: False):
            def job(number, waited=0, urgent=""):
                return {**self.job(number, "w%d" % number), "queued": now[0] - waited, "waited": waited, "urgent": urgent, "project": "p%d" % number}

            queue.waiting = [job(1, 700), job(2, 650), job(3, 500), job(10, 5, "a"), job(11, 4, "b"), job(12, 3, "c"), job(13, 2, "d")]
            self.assertEqual([item["number"] for item in queue.order()], [10, 1, 11, 2, 12, 13, 3])
            for number in range(20, 28):  # one ends each minute, and a new urgent one comes
                first = queue.next()
                queue.waiting.remove(first)
                first["waited"] = now[0] - first["queued"]
                queue.enter(first, peer)
                started.append(first["number"])
                queue.leave(first)
                now[0] += 60
                queue.waiting.append(job(number, 0, "why"))
        self.assertEqual(started, [10, 1, 11, 2, 12, 3, 13, 20])

    def test_a_project_has_one_urgent_job_and_all_who_wait_read_why(self):
        queue, opened = agent.Queue(1), []
        queue.running = [{**self.job(1, "a"), "started": time.time()}]

        def wait(job):
            here, there = socket.socketpair()
            thread = threading.Thread(target=lambda: self.outcome(queue, job, here, []))
            thread.start()
            opened.append((thread, here, there))
            return json.loads(agent.Peer(there).receive()[1])

        first, second, other = ({**self.job(number, "w%d" % number), "urgent": "why %d" % number, "project": project}
                                for number, project in ((2, "p"), (3, "p"), (4, "q")))
        news = wait(first)
        self.assertEqual((news["place"], news["urgent"], news["second"]), (1, [], ""))
        plain = wait(self.job(5, "x"))
        self.assertEqual((plain["place"], plain["urgent"], plain["second"]), (2, ["w2: urgent (why 2): t2"], ""))
        news = wait(second)
        self.assertEqual((news["second"], second["urgent"]), ("w2: urgent (why 2): t2", ""))
        self.assertEqual(wait(other)["place"], 2)
        self.assertRegex("|".join(queue.queued()[:2]), r"\Aw2: urgent \(why 2\): t2, waiting \d+ s\|w4: urgent \(why 4\): t4, waiting \d+ s\Z")
        self.assertRegex(queue.titles([{**first, "started": time.time()}])[0], r"\Aw2: urgent \(why 2\): t2, 0 s\Z")
        for thread, here, there in opened:
            there.close()
            thread.join(5)
            here.close()
        said, tries = [], {"started": 0}
        connection = unittest.mock.Mock(outdated=False)
        line = json.dumps({**news, "place": 3, "waiting": 4, "running": [], "urgent": plain["urgent"]}).encode()
        connection.receive.side_effect = [(b"N", b'{"have": []}'), (b"Q", line), client.Lost()]
        job = {"environment": "web", "layer": None, "get": [], "clock": 0, "urgent": "why 3"}
        with unittest.mock.patch.multiple(client, connect=lambda *_: connection, leave_queue_at_pause=lambda *_: None, say=said.append), \
                self.assertRaises(client.Lost):
            client.run_job(types.SimpleNamespace(pictures=None), self.root, unittest.mock.Mock(pack=lambda *_: b""), job, tries)
        self.assertEqual(said, ["this clone has an urgent job already, so this one queues as usual: w2: urgent (why 2): t2",
                                "no free slot, place 3 of 4; first: w2: urgent (why 2): t2; running: -"])
        self.assertTrue(tries["second"])

    def test_a_waiting_job_hears_its_place_and_leaves_when_its_client_does(self):
        queue = agent.Queue(1)
        first = self.job(1, "a")
        ours, theirs = socket.socketpair()
        queue.enter(first, agent.Peer(ours))
        waiting = []

        def wait(number):
            here, there = socket.socketpair()
            thread = threading.Thread(target=lambda: self.outcome(queue, self.job(number, "b"), here, waiting))
            thread.start()
            return thread, there

        thread, there = wait(2)
        kind, data = agent.Peer(there).receive()
        self.assertEqual((kind, json.loads(data)["place"]), (b"Q", 1))
        there.close()
        thread.join(5)
        self.assertEqual(waiting, ["gone"])
        self.assertEqual(queue.waiting, [])
        thread, there = wait(3)
        time.sleep(0.1)
        queue.leave(first)
        thread.join(5)
        self.assertEqual(waiting, ["gone", "runs"])
        for item in (ours, theirs, there):
            item.close()

    def outcome(self, queue, job, sock, out):
        try:
            queue.enter(job, agent.Peer(sock))
            out.append("runs")
        except agent.Gone:
            out.append("gone")


class StrictTest(RepositoryCase):
    """The default: main itself may hold secrets."""

    def setUp(self):
        super().setUp()
        cache = unittest.mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root / "cache")})
        cache.start()
        self.addCleanup(cache.stop)
        self.token = "gh" + "p_" + "a1" * 18
        for name, text in ((".env.prod", "KEY=1"), ("NOTES.md", "names"), ("docs/NOTES.md", "fine"), ("old.py", "x = '%s'\n" % self.token)):
            self.write(name, text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "main with secrets")

    def take(self, send=(), keep=("NOTES.md",), **options):
        return client.Snapshot(self.repo, Path(tempfile.mkdtemp(dir=self.root)), send, keep=keep, **options).take()

    def test_what_main_holds_is_read_too_and_only_the_installed_list_frees_it(self):
        self.assertIn("old.py", self.files(self.take(strict=False), "HEAD"))
        shot = self.take()
        for tree in (shot.tree, shot.head, shot.base):
            self.assertEqual(self.files(shot, tree), {".gitignore", "kept.txt", "gone.txt", "docs/NOTES.md"})
        self.assertEqual({line.split()[0] for line in shot.left_out}, {".env.example", ".env.prod", "NOTES.md", "old.py"})
        self.assertIn("old.py", self.files(shot := self.take(send=["old.py"]), shot.tree))
        self.assertNotIn(git(self.repo, "rev-parse", "HEAD:.env.prod"), shot.objects(shot.tree))

    def test_what_an_environment_keeps_never_travels(self):
        self.write("customers/new.txt", "x")
        for strict in (True, False):
            shot = self.take(send=["*", "NOTES.md"], keep=["NOTES.md", "customers/*"], strict=strict)
            for tree in (shot.tree, shot.head, shot.base):
                self.assertFalse({"NOTES.md", "customers/new.txt"} & self.files(shot, tree))
            self.assertIn("docs/NOTES.md", self.files(shot, shot.tree))

    def test_an_object_under_a_wrong_id_frees_no_file_of_another_project(self):
        """Git does not compare them when it reads, and what was found in an object is remembered for every project."""
        secret = ("x = '%s'\n" % self.token).encode()
        item = hashlib.sha1(b"blob %d\0" % len(secret) + secret).hexdigest()
        other = self.root / "other"
        other.mkdir()
        git(other, "init", "-q", "-b", "main")
        place = other / ".git/objects" / item[:2] / item[2:]
        place.parent.mkdir(exist_ok=True)
        place.write_bytes(zlib.compress(b"blob 9\0harmless\n"))
        (other / "a.py").write_text("harmless\n")
        git(other, "update-index", "--add", "--cacheinfo", "100644,%s,a.py" % item)
        git(other, "commit", "-qm", "wrong")
        with self.assertRaisesRegex(client.NotUsed, "damaged: git holds something else under the id of a.py"):
            client.Snapshot(other, Path(tempfile.mkdtemp(dir=self.root))).take()
        self.assertNotIn(item, client.Verdicts().known)
        shot = self.take()  # its old.py has that id
        self.assertEqual(git(self.repo, "rev-parse", "HEAD:old.py"), item)
        self.assertIn("old.py (holds a token)", shot.left_out)
        self.assertNotIn("old.py", self.files(shot, shot.tree))

    def test_what_may_hold_data_stays_until_the_entry_frees_it(self):
        names = ("a.db", "a.sqlite", "a.sqlite3-wal", "x/A.CSV", "prod.dump", "talk.wav", "talk.mp3", "talk.m4a", "people.csv.gz", "all.sql.gz", "db/backup-1.sql", "Export.SQL", "prod_dump_2026-12-25.sql", "mysqldump.sql",
                 "prod_dump_20261225T101500Z.sql", "db_backups.sql", "prod-dump.psql", "dump.sql.txt", "all.pgsql.gz",
                 "app.db-wal", "app.db-shm", "app.db-journal", "app.db3")
        go = ("db.py", "sql.md", "csv.js", "schema.sqlite.ts", "sounds.json", "db/1.sql", "db/add_export_table.sql", "tokens.json", "tokenizer.json", "tokenizer_config.json", "Token.json", "token-list.json")
        for name in (*names, *go, "token.json", "cookies.txt", "cookies-2.txt", "site_cookies.txt"):
            self.write(name, "what is in " + name)
        self.write("copy.txt", "what is in a.db")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "data")
        self.write("new.sql", "create table a (b int);")
        shot = self.take()
        self.assertLessEqual({name + " (may hold data)" for name in names} | {name + " (looks secret)" for name in ("token.json", "cookies.txt", "cookies-2.txt", "site_cookies.txt")}
                             | {"copy.txt (the same as a.db)"}, shot.left_out)
        for tree in (shot.tree, shot.head):
            files = self.files(shot, tree)
            self.assertFalse({*names, "copy.txt", "token.json", "cookies.txt"} & files)
            self.assertLessEqual(set(go), files)
        self.assertIn("new.sql", self.files(shot, shot.tree))
        free = self.files(shot := self.take(send=["x/*"]), shot.tree)
        self.assertTrue("x/A.CSV" in free and "a.db" not in free)
        self.assertLessEqual({*names, "token.json"}, self.files(shot := self.take(strict=False), shot.tree))  # with trust_main as before

    def test_sql_with_rows_stays_and_a_schema_goes(self):
        schema = "CREATE TABLE a (b integer, c text);\nALTER TABLE ONLY a ADD CONSTRAINT a_pkey PRIMARY KEY (b), ADD CHECK ((b > 0), (b < 9));\n"
        insert = "INSERT INTO a VALUES (%d, 'x');\n"
        held = {"copied.sql": schema + "COPY public.a (b, c) FROM stdin;\n1\tx\n\\.\n", "Many.SQL": schema + "".join(insert % number for number in range(100)),
                "one.sql": "insert into a values " + ", ".join("(%d, 'x')" % number for number in range(100)) + ";\n",
                **{"copied" + end: "COPY public.a (b, c) FROM stdin;\n1\tx\n\\.\n" for end in (".psql", ".pgsql", ".mysql", ".sql.txt")},
                "wide.sql": "COPY public.a (%s) FROM stdin;\n1\tx\n\\.\n" % ", ".join("column_%d" % number for number in range(2000)),
                "spaced.sql": schema + "  copy public.a (b, c) from stdin;\n1\tx\n\\.\n"}
        for number, line in enumerate(("INSERT [dbo].[T] VALUES (%d);", "INSERT OR REPLACE INTO a VALUES (%d);", "INSERT OR IGNORE INTO a VALUES (%d);", "REPLACE INTO a VALUES (%d);",
                                       "INSERT LOW_PRIORITY INTO a VALUES (%d);", "INSERT DELAYED IGNORE INTO a VALUES (%d);", "\tINSERT INTO a VALUES (%d);")):
            held["way-%d.sql" % number] = schema + "\n".join(line % row for row in range(300)) + "\n"
        go = {"schema.sql": schema, "empty.sql": schema + "COPY public.a (b, c) FROM stdin;\n\\.\n", "seed.sql": schema + "".join(insert % number for number in range(99)),
              "words.md": held["copied.sql"] + "and more"}
        for name, text in {**held, **go}.items():
            self.write(name, text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "sql")
        for _ in range(2):  # as it is read, and as it is remembered
            shot = self.take()
            self.assertEqual({entry for entry in shot.left_out if "rows" in entry}, {name + " (holds rows of a database)" for name in held})
            for tree in (shot.tree, shot.head):
                self.assertEqual({*held, *go} & self.files(shot, tree), set(go))
        self.assertIn("one.sql", self.files(shot := self.take(send=["one.sql"]), shot.tree))
        self.assertNotIn("one.sql", self.files(shot := self.take(send=["*.sql"]), shot.tree))
        self.assertLessEqual(set(held), self.files(shot := self.take(strict=False), shot.tree))

    def test_a_job_may_bring_a_table_where_none_is_that_it_did_not_see(self):
        self.write("known.csv", "x")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "a table")
        with open(self.repo / ".gitignore", "a") as ignore:
            ignore.write("mine.csv\n")
        self.write("mine.csv", "y")
        shot = self.take()
        self.assertEqual(shot.no_way_back("out/report.csv"), "")
        for name in ("known.csv", "mine.csv"):
            self.assertIn("did not get the file here", shot.no_way_back(name))
        self.assertIn("looks secret", shot.no_way_back("token.json"))
        # A second run into the same folder of --pictures.
        pictures, stage = self.root / "pictures", self.root / "stage"
        for folder in (pictures, stage):
            folder.mkdir()
            (folder / "sound.wav").write_text("x")
        client.look_at_places(stage, pictures, None, None)
        for folder in (pictures, stage):
            (folder / "token.json").write_text("x")
        with self.assertRaisesRegex(ValueError, "token.json is here already and its name looks secret"):
            client.look_at_places(stage, pictures, None, None)

    def test_a_folder_of_tables_costs_no_job_a_second(self):
        """Read are neither those that git knows as they are nor, of the others, more than MAX_DATA in all."""
        for name in ("same.csv", "changed.csv"):
            self.write(name, "x of " + name)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "tables")
        with open(self.repo / ".gitignore", "a") as ignore:
            ignore.write("data/\nold.key\n")
        self.write("changed.csv", "changed here")
        self.write("old.key", "")
        os.truncate(self.repo / "old.key", client.MAX_UNTRACKED + 1)
        for number in range(30):
            self.write("data/%d.csv" % number, "")
            os.truncate(self.repo / ("data/%d.csv" % number), 2**20 + number)
        self.write("copy.txt", "x of same.csv")
        self.write("copy2.txt", "changed here")
        git(self.repo, "add", "copy.txt", "copy2.txt")
        read, ids_of = [], client.ids_of
        with unittest.mock.patch.object(client, "ids_of", lambda path: read.append(Path(path).name) or ids_of(path)):
            shot = self.take()
        self.assertLessEqual({"old.key", "changed.csv", "0.csv"}, set(read))
        self.assertNotIn("same.csv", read)
        self.assertEqual(sum(name.endswith(".csv") for name in read), 20)  # 19 of 1 MB, and the small one
        self.assertLessEqual({"copy.txt (the same as same.csv)", "copy2.txt (the same as changed.csv)"}, shot.left_out)

    def test_the_line_before_a_job_says_how_many_stay_and_how_to_see_them(self):
        few = {"%d.key (looks secret)" % number for number in range(8)}
        self.assertEqual(client.in_all(few), "")
        many = few | {"%d.csv (may hold data)" % number for number in range(30)} | {"a.sql (holds rows of a database)"}
        self.assertEqual(client.in_all(many), ". That is 39 files, 31 of them because they may hold data; all of them: pc-run --look --verbose")
        self.assertEqual(client.in_all(many, True), "")
        way = lambda *entries: client.way_to_free(types.SimpleNamespace(left_out=set(entries)), "web")
        self.assertIn('write a pattern for its name, such as "fixtures/*.csv" into "send" of web', way("a.csv (may hold data)", "NOTES.md (the environment keeps it)"))
        self.assertIn('write its exact path into "send" of web', way("a.py (holds a token)"))
        self.assertIn('"fixtures/*.csv", or its exact path when it holds something or is the same as another into "send"', way("a.csv (may hold data)", "a.py (holds a token)"))
        self.assertEqual(way("NOTES.md (the environment keeps it)"), "")

    def test_a_boot_cd_made_by_other_rules_is_an_older_one(self):
        known = client.environments()
        ids = lambda: client.environment_ids(client.guest_settings(known, ""), None)
        before = ids()
        with unittest.mock.patch.object(client, "DATA", re.compile("nothing")):
            after = ids()
        self.assertEqual({name for name in before if before[name] != after[name]}, {name for name, item in known.items() if item.get("base")})
        self.assertTrue(any(item.get("base") for item in known.values()))

    def test_capital_letters_do_not_count_in_keep(self):
        for name in ("Data/People.TXT", "data/more.txt", "other/a.txt"):
            self.write(name, "x of " + name)
        git(self.repo, "add", "-A")
        for pattern in ("data/*.txt", "DATA/*.Txt"):
            shot = self.take(keep=[pattern])
            self.assertEqual({name for name in ("Data/People.TXT", "data/more.txt", "other/a.txt") if name in self.files(shot, shot.tree)}, {"other/a.txt"})
        self.assertIn("Data/People.TXT", self.files(shot := self.take(keep=[], send=["data/*"]), shot.tree))

    def watch_reads(self):
        """A PATH whose git writes down each command and each object it is asked for. A filter of the repositories does
        the same with each file that git reads in a worktree."""
        log, wrapper = self.root / "reads", self.root / "bin/git"
        wrapper.parent.mkdir()
        wrapper.write_text('#!/bin/sh\necho "$*" >>"%(log)s"\ncase "$*" in\n*"cat-file --batch"*|*pack-objects*) tee -a "%(log)s" | "%(git)s" "$@" ;;\n'
                           '*) exec "%(git)s" "$@" ;;\nesac\n' % {"log": log, "git": shutil.which("git")})
        wrapper.chmod(0o755)
        for repository in (folder for folder in (self.repo, self.repo / "sub") if (folder / ".git").exists()):
            git(repository, "config", "filter.watch.clean", "echo filtered %%f >>'%s'; cat" % log)
            (repository / ".git/info/attributes").write_text("* filter=watch\n")
        return log, "%s:%s" % (wrapper.parent, os.environ["PATH"])

    def test_a_file_that_its_name_holds_back_is_neither_searched_nor_packed(self):
        """Not for git's status, not for the search for keys, not for the pack: committed, changed, staged or new."""
        (self.repo / "sub").mkdir()
        git(self.repo / "sub", "init", "-q")
        self.write("sub/.env.prod", "KEY=7")
        git(self.repo / "sub", "add", "-A")
        git(self.repo / "sub", "commit", "-qm", "submodule")
        git(self.repo, "checkout", "-qb", "work")
        self.write("deploy/server.key", "harmless 1")
        self.write("untracked.key", "harmless 4")
        self.write("twin.env", self.token)
        self.write("twin.txt", self.token)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "on the branch")
        self.write("staged.pem", "harmless 2")
        git(self.repo, "add", "-A")
        git(self.repo, "rm", "-q", "--cached", "untracked.key")  # and ignored: the usual way to take a key out
        (self.repo / ".git/info/exclude").write_text("untracked.key\n")
        self.write(".env.prod", "KEY=2")  # as long as before, so that git's status has to compare
        self.write("sub/.env.prod", "KEY=8")
        self.write(".env.local", "harmless 3")
        self.write("kept.txt", "two\n")
        held = (".env.prod", "deploy/server.key", "untracked.key", "staged.pem", ".env.local")
        now = {name: git(self.repo, "hash-object", "--no-filters", name) for name in (*held, "twin.env", "kept.txt")}
        before, notes = git(self.repo, "rev-parse", "HEAD:.env.prod"), git(self.repo, "rev-parse", "HEAD:NOTES.md")
        log, path = self.watch_reads()
        for strict in (False, True):
            log.write_text("")
            with self.subTest(strict=strict), unittest.mock.patch.dict(os.environ, {"PATH": path}):
                shot = self.take(strict=strict)
                shot.pack([])
                if strict:
                    client.Snapshot(self.repo, Path(tempfile.mkdtemp(dir=self.root)), (), True, ["NOTES.md"]).clean("HEAD")
                read = log.read_text()
                self.assertIn("filtered kept.txt\n", read)
                self.assertGreaterEqual(read.count(now["kept.txt"]), 2)  # searched and packed
                for name in (*held, "twin.env"):
                    self.assertNotIn("filtered %s\n" % name, read)
                    self.assertIn(name + " (looks secret)", shot.left_out)
                for item in {before, *now.values(), notes} - {now["kept.txt"]}:
                    self.assertNotIn(item, read)
                    self.assertFalse((shot.temp / "objects" / item[:2] / item[2:]).exists())
                self.assertIn("twin.txt (the same as twin.env)", shot.left_out)

    def test_a_copy_of_a_held_back_file_stays_here_under_any_name(self):
        """Known by its id: git has that of the original."""
        git(self.repo, "checkout", "-qb", "work")
        for name, text in (("own.key", "made on the branch"), (".env.old", "KEY=old"), ("empty.key", ""), ("pkg/__init__.py", "")):
            self.write(name, text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "with a key of its own")
        git(self.repo, "mv", "own.key", "renamed.txt")
        git(self.repo, "mv", ".env.old", "old.txt")
        self.write("from-main.txt", "KEY=1")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "renamed")
        git(self.repo, "checkout", "-q", "main")
        self.write(".env.staging", "KEY=staging")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "main went on")
        later = git(self.repo, "rev-parse", "HEAD:.env.staging")
        git(self.repo, "checkout", "-q", "work")
        self.write("staged.pem", "never committed")
        git(self.repo, "add", "-A")
        git(self.repo, "mv", ".env.prod", "docs/moved.txt")
        self.write("copied.txt", "never committed")
        self.write("staging.txt", "KEY=staging")
        self.write("edited.txt", "KEY=1 and more")
        git(self.repo, "add", "-N", "copied.txt", "staging.txt", "edited.txt")
        copies = {"renamed.txt": "own.key", "old.txt": ".env.old", "from-main.txt": ".env.prod", "docs/moved.txt": ".env.prod",
                  "copied.txt": "staged.pem", "staging.txt": ".env.staging"}
        items = {git(self.repo, "hash-object", "--no-filters", name) for name in copies} | {later}
        log, path = self.watch_reads()
        for strict in (False, True):
            log.write_text("")
            with self.subTest(strict=strict), unittest.mock.patch.dict(os.environ, {"PATH": path}):
                shot = self.take(strict=strict)
                shot.pack([])
                self.assertLessEqual({"%s (the same as %s)" % pair for pair in copies.items()}, shot.left_out)
                for tree in (shot.tree, shot.head, shot.base):
                    self.assertFalse(items & shot.objects(tree))
                self.assertFalse([item for item in items if item in log.read_text()])
                # Not found by its id: an edited copy. Not a copy: what is empty or as common.
                self.assertLessEqual({"edited.txt", "pkg/__init__.py"}, self.files(shot, shot.tree))
        # A project frees one by its exact path only.
        self.assertIn("staging.txt", self.files(shot := self.take(send=["staging.txt", "ren*"]), shot.tree))
        self.assertNotIn("renamed.txt", self.files(shot, shot.tree))
        # A commit with both, as a layer may be made from.
        commit = git(self.repo, "commit-tree", "-m", "both", git(self.repo, "write-tree"), "-p", "HEAD")
        git(self.repo, "update-index", "--add", "--cacheinfo", "100644,%s,.env.prod" % git(self.repo, "rev-parse", "HEAD:.env.prod"))
        both = git(self.repo, "commit-tree", "-m", "both", git(self.repo, "write-tree"))
        shot = client.Snapshot(self.repo, Path(tempfile.mkdtemp(dir=self.root)), (), True, ["NOTES.md"])
        self.assertNotIn("docs/moved.txt", self.files(shot, shot.clean(both)))
        self.assertIn("docs/moved.txt", self.files(shot := client.Snapshot(self.repo, Path(tempfile.mkdtemp(dir=self.root)), (), True, ["NOTES.md"]), shot.clean(commit)))

    def assert_copy_stays(self, held, copy="docs/renamed.md", strict=(False, True)):
        """The copy is named, its content is in none of the trees, and its id in none of the notes."""
        item = git(self.repo, "hash-object", copy)
        for each in strict:
            with self.subTest(strict=each, copy=copy):
                shot = self.take(strict=each)
                self.assertIn("%s (the same as %s)" % (copy, held), shot.left_out)
                self.assertNotIn(item, set().union(*map(shot.objects, (shot.tree, shot.head, shot.base))))
        self.assertFalse([file for file in (self.root / "cache").rglob("*") if file.is_file() and item in file.read_text()])

    def test_a_copy_of_an_untracked_file_stays_here(self):
        for name in ("bot/.env.prod", "docs/renamed.md"):
            self.write(name, "KEY=never added")
        self.assert_copy_stays("bot/.env.prod")

    def test_a_copy_of_an_ignored_file_stays_here(self):
        (self.repo / ".git/info/exclude").write_text(".env\n")
        for held, copy in ((".env", "docs/renamed.md"), ("ignored/deep/server.key", "deep.py"), ("ignored/clone/.env", "clone.md")):
            self.write(held, "KEY=" + held)
            self.write(copy, "KEY=" + held)
        git(self.repo / "ignored/clone", "init", "-q")
        for held, copy in ((".env", "docs/renamed.md"), ("ignored/deep/server.key", "deep.py"), ("ignored/clone/.env", "clone.md")):
            self.assert_copy_stays(held, copy)
        self.assertFalse([line for line in self.take().left_out if line.startswith((".env (", "ignored/"))])  # they never travel

    def test_a_copy_of_a_changed_file_stays_here(self):
        self.write(".env.prod", "KEY=changed")
        self.write("docs/renamed.md", "KEY=changed")
        self.assert_copy_stays(".env.prod")

    def test_a_copy_of_a_staged_and_then_changed_file_stays_here(self):
        self.write("staged.pem", "at first")
        git(self.repo, "add", "-A")
        self.write("staged.pem", "changed later")
        self.write("docs/first.md", "at first")
        self.write("docs/renamed.md", "changed later")
        self.assert_copy_stays("staged.pem", "docs/first.md")
        self.assert_copy_stays("staged.pem")

    def test_a_link_shows_nothing_of_a_held_back_file(self):
        (self.root / "shared").write_text("KEY=outside")
        (self.repo / ".env.local").symlink_to(self.root / "shared")
        self.write("docs/renamed.md", "KEY=outside")
        (self.repo / "docs/link.md").symlink_to("../.env.prod")
        (self.repo / ".env.gone").symlink_to("nowhere")
        self.assert_copy_stays(".env.local")
        shot = self.take()
        self.assertEqual(shot.git("cat-file", "blob", shot.tree + ":docs/link.md"), b"../.env.prod")

    def test_a_copy_that_gets_other_line_ends_in_git_stays_here(self):
        git(self.repo, "config", "core.autocrlf", "input")
        for name in (".env.local", "docs/renamed.md"):
            self.write(name, "A=1\r\nB=2\r\n")
            self.assertIn(b"\r\n", (self.repo / name).read_bytes())
        self.assert_copy_stays(".env.local")

    def test_a_copy_with_windows_line_ends_stays_here(self):
        self.write(".env.local", "A=1\nB=2\n")
        self.write("docs/renamed.md", "A=1\r\nB=2\r\n")
        self.assert_copy_stays(".env.local")

    def test_a_copy_from_behind_a_link_to_a_folder_for_secrets_stays_here(self):
        outside = self.root / "real"
        (outside / "sub").mkdir(parents=True)
        (outside / "sub/credentials").write_text("KEY=behind a link")
        (self.repo / ".aws").symlink_to(outside)
        (self.repo / "src").mkdir()
        self.write("lib/secrets/a.ts", "source")
        (self.repo / "src/secrets").symlink_to("../lib/secrets")  # of the project itself
        git(self.repo, "add", "lib", "src")
        self.write("docs/renamed.md", "KEY=behind a link")
        self.assert_copy_stays(".aws/sub/credentials")
        self.assertIn("lib/secrets/a.ts", self.files(shot := self.take(), shot.tree))
        (outside / "more").symlink_to(self.root)
        self.assertIn(".aws (a link to a folder that is not read whole, so a copy from there is not recognised)", self.take().left_out)

    def test_a_held_back_file_that_cannot_be_hashed_is_named(self):
        os.mkfifo(self.repo / ".env.local")
        (self.repo / "secrets").symlink_to(self.root)
        self.write("odd \"name\"\n\\.key", "KEY=odd")
        self.write("docs/renamed.md", "KEY=odd")
        self.write("closed/.env", "KEY=closed")
        (self.repo / "closed/.env").chmod(0)
        shot = self.take()
        self.assertIn("secrets (a link to a folder that is not read whole, so a copy from there is not recognised)", shot.left_out)
        named = {".env.local"} | ({"closed/.env"} if os.geteuid() else set())
        self.assertLessEqual({name + " (not a readable file, so a copy of it is not recognised)" for name in named}, shot.left_out)
        self.assertNotIn("docs/renamed.md", self.files(shot, shot.tree))

    def test_what_main_holds_as_a_template_or_at_a_freed_path_is_no_copy(self):
        self.write("tls/test.pem", "a test key")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "a test key")
        self.write(".env", "TOKEN=\n")  # just made from .env.example
        self.write("ignored/tls/test.pem", "a test key")  # a build
        self.write("tls/new.pem", "a new key")
        self.write("docs/renamed.md", "a new key")
        shot = self.take(strict=False, send=["tls/*.pem"])
        self.assertLessEqual({".env.example", "tls/test.pem"}, self.files(shot, shot.tree))
        self.assertLessEqual({"tls/new.pem (looks secret)", "docs/renamed.md (the same as tls/new.pem)"}, shot.left_out)
        self.assertNotIn(".env.example", self.files(shot := self.take(), shot.tree))

    def test_a_layer_is_made_without_copies_of_the_clones_own_files(self):
        (self.repo / ".git/info/exclude").write_text(".env\n")
        self.write(".env", "KEY=of the clone")
        self.write("docs/renamed.md", "KEY=of the clone")
        self.write("package.json", "{ }")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "a copy on main")
        git(self.repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        project = {"environment": "app", "send": (), "keep": ["NOTES.md"], "layer": {"recipe": "app", "inputs": ["package.json"], "reads": ["docs"], "mounts": [], "hosts": []}}
        builder = types.SimpleNamespace(build=unittest.mock.Mock(return_value=(None, {"name": "x", "size": 0})), Failed=ValueError)
        with unittest.mock.patch.object(client, "configuration", lambda _: project), unittest.mock.patch.object(client, "say"), \
                unittest.mock.patch.dict(sys.modules, layer=builder), unittest.mock.patch.object(sys, "path", list(sys.path)), \
                working_in(self.repo):
            known = client.build_layer("app", "HEAD")[1]
            self.assertEqual((known["rules"], known["repository"]), (client.layer_rules(project), "octo/web"))
            # The PC gets more than packages, and that is said before the build and the way there.
            self.assertRegex(client.say.call_args_list[1].args[0], r"holds all \d+ files of HEAD [0-9a-f]{9}, and they go to the PC")
            client.build_layer("app", git(self.repo, "rev-parse", "HEAD"))  # as --connect calls it
            self.assertRegex(client.say.call_args_list[-2].args[0], r"holds all \d+ files of [0-9a-f]{9}, and they go to the PC")
        self.assertEqual(builder.build.call_args.args[:2], ("app", "app"))
        files = builder.build.call_args.args[7]
        self.assertEqual([name for name, _, _ in files], ["docs/NOTES.md", "package.json"])
        # What main lacks: on the last commit, held back, or nowhere.
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.write("lock.json", "{}")
        self.write("held.json", "k = '%s'" % self.token)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "packages")
        for path, revision, words in (("lock.json", None, "Your last commit has it: pc-run --layer app --from HEAD"), ("held.json", "HEAD", "it stays here: held.json (holds a token)"),
                                      ("none.json", None, 'correct "inputs" of app')):
            project["layer"]["inputs"] = [path]
            with unittest.mock.patch.object(client, "configuration", lambda _: project), unittest.mock.patch.object(client, "say") as said, \
                    unittest.mock.patch.dict(sys.modules, layer=builder), unittest.mock.patch.object(sys, "path", list(sys.path)), \
                    working_in(self.repo), self.assertRaises(client.Refused) as refused:
                client.build_layer("app", revision)
            self.assertIn(words, str(refused.exception))
            self.assertIn('into "send" of app', said.call_args_list[0].args[0])

    def test_no_name_of_a_tree_leads_out_of_the_containers_folder(self):
        tree = lambda name: types.SimpleNamespace(git=lambda *words: b"100644 blob %s\t%s\0" % (b"a" * 40, name) if words[0] == "ls-tree" else b"x")
        self.assertEqual(client.given_files(tree(b"docs/caf\xe9.md"), "t", ["docs"]), [("docs/caf\udce9.md", "100644", b"x")])
        self.assertEqual(client.given_files(tree(b"docs/../x"), "t", ["lib"]), [])
        for name in (b"docs/../../recipe/npm.sh", b"docs//x", b"docs/.git/config"):
            self.assertRaises(client.Refused, client.given_files, tree(name), "t", ["docs"])
            self.assertRaises(client.Refused, client.given_files, tree(name), "t", ["docs"], patches=True, left=[])

    def test_a_recipe_of_ours_gets_only_patches_from_a_folder(self):
        git(self.repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        given = {"package-lock.json": npm_lock(), "patches/a.patch": "x", "patches/x/b.diff": "x", "patches/x/package-lock.json": "{}", "patches/x/.pnpmfile.cjs": "x", "patches/run.sh": "x"}
        for path, text in given.items():
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text(text)
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "packages")
        for recipe, wanted in (("npm", {"package-lock.json", "patches/a.patch", "patches/x/b.diff"}), ("mine", set(given))):
            self.configure({"app": {"repositories": ["octo/web"], "layer": {"recipe": recipe, "inputs": ["package-lock.json", "patches"]}}})
            with unittest.mock.patch.object(layer, "build", side_effect=layer.Failed("stop")) as build, unittest.mock.patch.dict(sys.modules, layer=layer), \
                    unittest.mock.patch.multiple(client, why_ask=lambda *_: [], noted_yes=lambda _: {}), unittest.mock.patch.object(client, "say") as said, \
                    working_in(self.repo), self.assertRaises(client.NotUsed):
                client.build_layer("app", "HEAD")
            files, named = build.call_args.args[7], build.call_args.args[9]
            self.assertEqual({path for path, _, _ in files}, wanted)
            self.assertEqual(named, ["package-lock.json"])
            words = " ".join(str(call.args[0]) for call in said.call_args_list)
            self.assertEqual("3 more do not go into the build" in words and "patches/run.sh" in words, recipe == "npm", words)

    def test_text_in_utf_16_is_searched_too(self):
        key = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n"
        wallet, address = json.dumps(list(range(64))), "URL=postgres" + "://%s:%s@db/x" % ("app", "Zk3_pq9%40x")
        for text, kind in ((self.token, "a token"), ("éé:" + self.token + "éé", "a token"), (key, "a private key"), (wallet, "a wallet key"),
                           (address, "a password in an address"), ("nothing to see in this text", "")):
            for data in (text.encode("utf-16-le"), text.encode("utf-16-be"), ("\ufeff" + text).encode("utf-16-le"),
                         ("\ufeff" + text).encode("utf-16-be"), ("\ufeff" + text).encode("utf8")):
                self.assertEqual(client.secret_in(data), kind, data[:60])
        for before in (b"\0", b"\1\2\3", b"\0" * 9):  # inside another file, at an odd place
            for encoding in ("utf-16-le", "utf-16-be"):
                self.assertEqual(client.secret_in(before + self.token.encode(encoding) + b"\0\0\1"), "a token")
        (self.repo / "export.txt").write_bytes(("\ufeffname;%s\r\n" % self.token).encode("utf-16-le"))
        (self.repo / "fine.txt").write_bytes("\ufeffnothing to see in this text".encode("utf-16-le"))
        git(self.repo, "add", "-N", "export.txt", "fine.txt")
        with unittest.mock.patch.object(client, "WIDE", ()):  # the notes of a pc-run that did not know this
            self.assertIn("export.txt", self.files(shot := self.take(), shot.tree))
        shot = self.take()
        self.assertIn("export.txt (holds a token)", shot.left_out)
        self.assertIn("fine.txt", self.files(shot, shot.tree))

    def test_a_token_in_the_name_of_a_file_or_folder_is_neither_sent_nor_shown(self):
        self.write("logs/%s/run.txt" % self.token, "x")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "a folder")
        git(self.repo, "update-index", "--add", "--cacheinfo", "160000,%s,vendor/%s" % ("a" * 40, self.token))
        self.write("staged_%s_old.txt" % self.token, "y")
        git(self.repo, "add", "staged_%s_old.txt" % self.token)
        aws = "AKI" + "A" + "ABCDEFGH23456789"
        self.write("new %s_key.txt" % aws, "z")
        self.write("kept.txt", "two\n")
        for strict, send in ((False, ()), (True, ()), (True, ("*",))):
            shot = self.take(send, strict=strict)
            for tree in (shot.tree, shot.head, shot.base):
                listed = shot.git("ls-tree", "-r", "-t", "--name-only", tree).decode()
                self.assertFalse([part for part in (self.token, aws) if part in listed], listed)
            told = io.StringIO()
            with unittest.mock.patch("sys.stderr", told):
                client.say("not sent:", ", ".join(sorted(shot.left_out)))
            self.assertFalse([part for part in (self.token[8:], aws[8:]) if part in told.getvalue()], told.getvalue())
            for part in ("logs/ghp_.../run.txt (its name holds a token)", "staged_ghp_....txt (", '"new AKIA....txt" ('):
                self.assertIn(part, told.getvalue())
        # Longer than what the pattern asks for: nothing of the rest is shown.
        self.assertEqual(client.shown("a/sk-ant-%s.txt" % ("b1_-" * 25)), "a/sk-a....txt")
        # A name that git complains about, cut in the middle.
        with self.assertRaises(client.NotUsed) as fault:
            shot.git("cat-file", "blob", "x" * 340 + "/" + self.token)
        self.assertNotIn(self.token[-12:], str(fault.exception))

    def test_a_path_with_a_token_in_it_is_refused(self):
        git(self.repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        (self.repo / self.token).mkdir()
        for folder, words in ((self.repo / self.token, []), (self.repo, ["--get", "out/" + self.token]), (self.repo, ["--env", self.token + "=x"])):
            done = subprocess.run([str(HERE / "pc-run"), *words, "true"], cwd=folder, capture_output=True, text=True, timeout=30,
                                  env={"PATH": os.environ["PATH"], "HOME": str(self.root)})
            self.assertEqual((done.returncode, "holds a key or token" in done.stderr, self.token in done.stderr), (78, True, False), done.stderr)

    def test_a_file_is_read_once_and_the_notes_hold_no_name_and_no_value(self):
        self.take()
        with unittest.mock.patch.object(client, "secret_in", side_effect=AssertionError("read again")):
            self.assertNotIn("old.py", self.files(shot := self.take(), shot.tree))
        [notes] = (self.root / "cache/pc-run").iterdir()
        self.assertNotRegex(notes.read_text(), "old|env|%s" % self.token)
        # A line that says "clean" beside one that says "a token" does not free the file.
        item = git(self.repo, "rev-parse", "HEAD:old.py")
        notes.write_text(notes.read_text() + item + " \n")
        self.assertNotIn("old.py", self.files(shot := self.take(), shot.tree))
        # Other patterns look at everything again.
        with unittest.mock.patch.object(client, "CONTENT", [("a word", client.re.compile(b"one"))]):
            self.assertNotIn("kept.txt", self.files(shot := self.take(), shot.tree))

    def test_a_job_sends_only_what_the_layer_lacks(self):
        commit = git(self.repo, "rev-parse", "HEAD")
        there = client.Snapshot(self.repo, Path(tempfile.mkdtemp(dir=self.root)), keep=["NOTES.md"]).clean(commit)
        self.write("new.py", "new\n")
        shot = self.take()
        self.assertEqual(shot.item(".env.prod"), "")
        whole, small = shot.pack([]), shot.pack([there], commit)
        self.assertEqual([int.from_bytes(pack[8:12], "big") for pack in (whole, small)], [8, 2])  # objects in the pack
        self.assertEqual(self.take().pack(["e" * 40], "f" * 40)[8:12], whole[8:12])  # a clone without that commit

    def test_other_packages_than_the_layers_are_refused_before_anything_is_sent(self):
        shot = self.take()
        facts = {"version": "v", "layers": {"app": {"commit": "c", "inputs": {"kept.txt": shot.item("kept.txt")}}}}
        with unittest.mock.patch.object(client, "seed_facts", lambda: facts):
            self.assertEqual(client.layer_for("app", shot, False), "c")
            self.write("kept.txt", "other\n")
            shot = self.take()
            with self.assertRaises(client.Refused) as refused:
                client.layer_for("app", shot, False)
            self.assertIn("kept.txt", str(refused.exception))
            self.assertEqual(client.layer_for("app", shot, True), "c")
            with self.assertRaises(client.NotUsed) as unknown:
                client.layer_for("other", shot, True)
            self.assertIn("pc-run --layer other, then --refresh", str(unknown.exception))
            # The layer that fits is there and only --refresh was forgotten.
            for name in ("app", "other"):
                (self.root / (name + ".json")).write_text(json.dumps({"inputs": {"kept.txt": shot.item("kept.txt")}}))
                with unittest.mock.patch.object(client, "LAYERS", self.root), self.assertRaises(client.NotUsed) as forgotten:
                    client.layer_for(name, shot, False)
                self.assertIn("--refresh comes first", str(forgotten.exception))
                self.assertTrue(forgotten.exception.lasting)

    def test_only_the_projects_own_version_in_its_lock_file_keeps_the_layer(self):
        def lock(own="1.0.0", package="2.0.0", **more):
            self.write("app/package-lock.json", json.dumps({"name": "x", "version": own, "lockfileVersion": 3, **more, "packages": {
                "": {"name": "x", "version": own, "dependencies": {"y": "^2"}}, "node_modules/y": {"version": package, "integrity": "sha512-a"}}}))
            git(self.repo, "add", "-N", "app/package-lock.json")
            return self.take()
        path = "app/package-lock.json"
        shot = lock()
        before, item = shot.input_id(path), shot.item(path)
        self.assertNotEqual(before, item)

        def accepted(shot, noted):
            with unittest.mock.patch.object(client, "seed_facts", lambda: {"layers": {"app": {"commit": "c", "inputs": {path: noted}}}}):
                try:
                    return client.layer_for("app", shot, False) == "c"
                except client.Refused:
                    return False
        self.assertTrue(accepted(shot, before) and accepted(shot, item))  # item: the notes of a layer from before input_id
        released = lock(own="1.0.0-beta.1")
        self.assertTrue(accepted(released, before))
        self.assertFalse(accepted(released, item))
        for changed in (lambda: lock(package="2.0.1"), lambda: lock(requires=True), lambda: lock(name="z")):
            self.assertFalse(accepted(changed(), before))
        for text in ("no json", "[]", '{"version": "1"}', '{"packages": {"": 7}}'):
            self.write(path, text)
            self.assertEqual((shot := self.take()).input_id(path), shot.item(path))
        self.assertEqual(shot.input_id("kept.txt"), shot.item("kept.txt"))
        self.assertEqual(shot.input_id("none/package-lock.json"), "")


class CanaryTest(RepositoryCase):
    """Made-up files in every place where a held-back one can lie, each beside a copy with a harmless name. What would
    travel is unpacked as the guest does it, and all of its objects are searched."""

    def test_nothing_of_a_held_back_file_is_in_what_travels(self):
        self.held, self.controls = [], []
        token = "gh" + "p_" + "c4" * 18
        exclude = self.repo / ".git/info/exclude"

        def text(case):
            return ("# mark-%s-end\nMADE_UP=harmless\n" % case).encode()

        def put(path, case, data=None, control=False):
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text(case) if data is None else data)
            (self.controls if control else self.held).append(case)

        put(".env.prod", "main")
        put("docs/main.txt", "main")
        put("tls/server.pem", "pem")
        put("docs/pem.py", "pem")
        put("docs/plain.txt", "control-committed", control=True)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "main")
        git(self.repo, "checkout", "-qb", "work")
        put("bot.key", "branch")
        put("docs/wide.txt", "wide", (text("wide").decode() + token).encode("utf-16"))
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "with a key")
        git(self.repo, "mv", "bot.key", "docs/branch.txt")
        git(self.repo, "commit", "-qm", "renamed")
        exclude.write_text("/.env\n/hidden/\n")
        for held, copy, case in (("bot/.env.prod", "docs/untracked.md", "untracked"), (".env", "docs/ignored.md", "ignored"),
                                 ("hidden/deep/.env", "docs/folder.md", "folder"), ("private/list.txt", "docs/kept.md", "kept")):
            put(held, case)
            put(copy, case)
        put("app/.env.stage", "staged")
        git(self.repo, "add", "-f", "app/.env.stage")
        put("docs/staged.md", "staged")
        put("app/.env.stage", "staged-changed")
        put("docs/staged-changed.md", "staged-changed")
        put(".env.prod", "changed")
        put("docs/changed.md", "changed")
        put("lines.key", "lines", text("lines").replace(b"\n", b"\r\n"))
        put("docs/lines.md", "lines")
        put("docs/wide-new.txt", "wide-new", (text("wide-new").decode() + token).encode("utf-16-le"))
        put("docs/%s.md" % token, "name")
        put("docs/break\n.pem", "break")
        (self.root / "outside").write_bytes(text("outside"))
        (self.repo / ".env.link").symlink_to(self.root / "outside")
        put("docs/outside.md", "outside")
        (self.repo / "docs/link.md").symlink_to("../.env.prod")  # this may travel: it holds a path only
        put("secrets/list.md", "new-source")
        put("docs/new-source.md", "new-source")
        put("lf.key", "crlf")
        put("docs/crlf.md", "crlf", text("crlf").replace(b"\n", b"\r\n"))
        put("../real/config", "behind")
        (self.repo / ".aws").symlink_to(self.root / "real")
        put("docs/behind.md", "behind")
        put("docs/new.md", "control-new", control=True)
        put("docs/plain.txt", "control-changed", control=True)
        git(self.repo, "add", "-N", "docs")
        for strict in (True, False):
            with self.subTest(strict=strict), unittest.mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root / "cache")}):
                shot = client.Snapshot(self.repo, tempfile.mkdtemp(dir=self.root), (), strict, ["private/*"]).take()
                store = Path(tempfile.mkdtemp(dir=self.root))
                git(store, "init", "-q", "--bare")
                subprocess.run(["git", "index-pack", "--stdin"], cwd=store, input=shot.pack([]), check=True, capture_output=True)
                there = subprocess.run(["git", "cat-file", "--batch", "--batch-all-objects"], cwd=store, check=True, capture_output=True).stdout
                there = there + there.replace(b"\0", b"")
                self.assertEqual([case for case in self.held if b"mark-%s-end" % case.encode() in there], [])
                self.assertNotIn(token.encode(), there)
                self.assertEqual([case for case in self.controls if b"mark-%s-end" % case.encode() not in there], [])
                self.assertIn("docs/link.md", self.files(shot, shot.tree))


class ProjectCase(RepositoryCase):
    """A project with something of everything, and stand-ins for the programs that could reach the PC."""

    def setUp(self):
        super().setUp()
        self.token = "gh" + "p_" + "d5" * 18
        self.write("data/people.xlsx", "name\n" * 300)
        self.write("src/a.py", "a\n")
        self.write("old.py", "old\n")
        self.write(".env.prod", "x")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "main")
        git(self.repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        (self.repo / "old.py").unlink()
        self.write("notes.txt", "n")
        self.write("new.py", "new\n")
        # Any program that could reach the PC, or build something, leaves a mark.
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("ssh", "scp", "docker", "mksquashfs"):
            (self.bin / name).write_text("#!/bin/sh\ntouch %s/called-$(basename $0)\nexit 255\n" % self.root)
            (self.bin / name).chmod(0o755)

    def pc_run(self, *words, code=0):
        done = subprocess.run([str(HERE / "pc-run"), *words], cwd=self.repo, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                              env={"PATH": "%s:%s" % (self.bin, os.environ["PATH"]), "HOME": str(self.root)})
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def everything(self):
        """Every file with its time; git gives an object that it would write and that is there already a new time, and nothing else."""
        return {str(path): ("objects" in path.parts or path.lstat().st_mtime_ns, path.is_file() and path.read_bytes()) for path in self.root.rglob("*")}


class LookTest(ProjectCase):
    """What a person sees before a repository may go."""

    def test_files_that_look_like_a_git_directory_start_nothing(self):
        """A project can bring them as ordinary files, and git goes by the configuration among them."""
        mark = self.root / "ran"
        for place, elsewhere in (("tools", "."), ("more/tools", "."), ("outside", str(self.root / "other"))):
            for name in ("objects/x", "refs/x"):
                self.write("%s/%s" % (place, name), "")
            self.write(place + "/HEAD", "ref: refs/heads/main\n")
            self.write(place + "/config", '[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tworktree = %s\n[remote "origin"]\n\turl = https://github.com/octo/web.git\n'
                                          '[filter "x"]\n\tclean = touch \'%s\'; cat\n' % (elsewhere, mark))
            self.write(place + "/.gitattributes", "*.js filter=x\n")
            self.write(place + "/a.js", "a\n")
            (self.repo / place / "deeper").mkdir()
        other = self.root / "other"
        other.mkdir()
        git(other, "init", "-q")
        self.configure({"web": {"repositories": ["octo/web"]}})
        top = self.repo
        for place in ("tools", "tools/deeper", "more/tools", "outside", ".git"):
            for words in (["--look"], ["--connect"], ["--", "true"]):
                with self.subTest(place=place, words=words):
                    self.repo = top / place
                    self.pc_run(*words, code=78)
                    self.assertFalse(mark.exists())
        self.repo = top / "src"  # an ordinary folder
        self.assertIn("octo/web is approved", self.pc_run("--look"))

    def test_before_the_approval_git_starts_no_program_of_the_repository(self):
        """An archive from anywhere can have a .git with a configuration."""
        mark = self.root / "ran"
        git(self.repo, "config", "filter.a=b.clean", "touch '%s'; cat" % mark)
        git(self.repo, "config", "filter.a=b.required", "true")
        git(self.repo, "config", "filter.long.process", "touch '%s'" % mark)
        self.write(".git/info/attributes", "*.py filter=a=b\n*.xlsx filter=long\n")
        self.write("src/a.py", "changed\n")
        self.write("data/people.xlsx", "changed\n")
        self.configure({"plain": {"repositories": []}})
        for words in (["--look"], ["--connect"]):
            seen = self.pc_run(*words)
            self.assertFalse(mark.exists(), seen)
            self.assertIn("src/a.py (a git filter changes it, and none runs before the approval)", seen)
        # A driver may have an empty name.
        with open(self.repo / ".git/config", "a") as config:
            config.write('[filter ""]\n\tclean = touch \'%s\'; cat\n\tprocess = touch \'%s\'\n\trequired = true\n' % (mark, mark))
        (self.repo / ".git/info/attributes").unlink()
        self.write(".gitattributes", "* filter=\n")
        for words in (["--look"], ["--connect"]):
            seen = self.pc_run(*words)
            self.assertFalse(mark.exists(), seen)
            self.assertIn("src/a.py (a git filter changes it, and none runs before the approval)", seen)
        # The objects that such a clone lacks are not fetched, for that is a command too.
        git(self.repo, "config", "remote.origin.promisor", "true")
        git(self.repo, "config", "remote.origin.url", str(self.root / "nowhere"))
        git(self.repo, "config", "remote.origin.uploadpack", "touch '%s';" % mark)
        git(self.repo, "config", "extensions.partialClone", "origin")
        git(self.repo, "config", "core.repositoryFormatVersion", "1")
        lost = git(self.repo, "rev-parse", "HEAD:kept.txt")
        (self.repo / ".git/objects" / lost[:2] / lost[2:]).unlink()
        self.pc_run("--look", code=75)
        self.assertFalse(mark.exists())

    def test_no_missing_object_starts_a_command_of_the_repository(self):
        """An archive can name the command that fetches one: as its HEAD, or as a list of attributes that is in the index only."""
        self.write(".gitattributes", "*.md -text\n")
        git(self.repo, "add", ".gitattributes")
        git(self.repo, "commit", "-qm", "attributes")
        mark = self.root / "ran"
        for key, value in (("core.repositoryFormatVersion", "1"), ("extensions.partialClone", "origin"), ("remote.origin.promisor", "true"),
                           ("remote.origin.url", "ssh://git@github.com/octo/web.git"), ("core.sshCommand", "touch '%s'; false" % mark)):
            git(self.repo, "config", key, value)
        self.configure({"plain": {"repositories": []}})
        lost, head = git(self.repo, "rev-parse", "HEAD:.gitattributes"), git(self.repo, "rev-parse", "HEAD")

        def look():
            for words in (["--look"], ["--connect"]):
                done = subprocess.run([str(HERE / "pc-run"), *words], cwd=self.repo, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                                      env={"PATH": "%s:%s" % (self.bin, os.environ["PATH"]), "HOME": str(self.root)})
                self.assertFalse(mark.exists(), done.stdout + done.stderr)
        (self.repo / ".git/objects" / lost[:2] / lost[2:]).unlink()
        (self.repo / ".gitattributes").unlink()
        look()
        (self.repo / ".git/objects" / head[:2] / head[2:]).unlink()
        look()

    def test_a_name_in_the_lists_cannot_pass_for_two_or_for_a_reason(self):
        for name in ("a.key (looks secret), b.key", "c.md, and all others stay", "d\n  e.key"):
            self.write(name, "x of " + name)
        git(self.repo, "add", "-A")
        seen = self.pc_run("--look", "--verbose")
        for line in ('"a.key (looks secret), b.key" (looks secret)', '"d?  e.key" (looks secret)'.replace("?  ", "? ")):
            self.assertIn("\n  %s\n" % line, seen)
        self.assertIn('\n  "c.md, and all others stay" (', seen)

    def test_it_names_what_goes_and_what_stays_and_touches_nothing(self):
        for environments in ({"plain": {"repositories": []}}, {"web": {"repositories": ["octo/web"], "keep": ["data/*"], "layer": {"inputs": ["src/a.py"]}}}, None):
            if environments is None:
                shutil.rmtree(self.config)  # before anything is installed
            else:
                self.configure(environments)
            before = self.everything()
            seen = self.pc_run("--look", "--verbose")
            self.assertEqual(self.everything(), before)
            approved = bool(environments and "web" in environments)
            self.assertIn("octo/web is approved: environment web" if approved else "octo/web is not approved", seen)
            goes, stays = seen.split("STAYS here")
            look = goes.split("LOOK AT THESE")[1] if "LOOK AT THESE" in goes else ""
            self.assertEqual("data/people.xlsx (a table, 1.5 KB)" in look, not approved, seen)
            self.assertEqual("data/people.xlsx (the environment keeps it)" in stays, approved)
            self.assertIn("src/a.py (", goes)
            self.assertRegex(goes, "in one of those two commits, so they go:\n  old.py")
            self.assertRegex(goes, "names are those of source code:\n  new.py")
            self.assertIn(".env.prod (looks secret)", stays)
            self.assertRegex(stays, "until git knows them(.*\n)+?  notes.txt")
            self.assertNotIn("notes.txt", goes)
            self.assertIn("LAYER: ", stays)
            self.assertEqual("Not made yet: pc-run --layer web" in stays, approved)
        self.assertEqual(list(self.root.glob("called-*")), [])

    def test_without_verbose_it_stays_short(self):
        for number in range(40):
            self.write("many/%d.py" % number, "x%d" % number)
            self.write("%d.xlsx" % number, "y%d" % number)
        git(self.repo, "add", "-A")
        seen = self.pc_run("--look")
        self.assertRegex(seen, r"\n +40  .* many/\n")
        self.assertIn("and 21 more (--verbose names all)", seen)
        self.assertLess(len(seen.splitlines()), 90)

    def test_no_name_of_the_repository_steers_the_terminal_or_shows_a_token(self):
        for name in ("a\x1b[2Jb.py", "a\nGOES with nothing.csv", "a\u202ecsv.py", "docs/%s.md" % self.token, "x\r.env"):
            self.write(name, name)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "names")
        seen = self.pc_run("--look", "--verbose")
        self.assertNotIn(self.token, seen)
        self.assertEqual([char for char in seen if not char.isprintable() and char != "\n"], [])
        self.assertNotIn("\nGOES with nothing", seen)
        for name in ("a?[2Jb.py", "a?GOES with nothing.csv", "docs/ghp_....md (its name holds a token)"):
            self.assertIn(name, seen)

    def test_main_can_hold_more_than_a_job_sends(self):
        git(self.repo, "checkout", "-q", "--", "old.py")
        tree = git(self.repo, "rev-parse", "HEAD")
        self.write("later.txt", "later")
        git(self.repo, "add", "later.txt")
        git(self.repo, "commit", "-qm", "on main only")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "reset", "-q", "--hard", tree)
        self.configure({})
        self.assertRegex(self.pc_run("--look"), "Among them, and not in the list above:\n  later.txt")
        git(self.repo, "update-ref", "-d", "refs/remotes/origin/main")
        self.assertIn("--from HEAD takes your last commit", self.pc_run("--look"))

    def test_the_largest_version_that_goes_counts_and_what_only_main_has(self):
        before = git(self.repo, "rev-parse", "HEAD")
        self.write("notes.md", "x" * 2**21)
        git(self.repo, "add", "notes.md")
        git(self.repo, "commit", "-qm", "large")
        self.write("notes.md", "")
        self.assertRegex(self.pc_run("--look"), "LOOK AT THESE before(.*\n)+?  notes.md \\(big, 2.0 MB\\)")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "reset", "-q", "--hard", before)
        self.write("later.xlsx", "name;town")
        self.write("src/a.py", "a" * 2**20)
        git(self.repo, "add", "later.xlsx", "src/a.py")
        git(self.repo, "commit", "-qm", "on main only")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "reset", "-q", "--hard", before)
        only_main = "LOOK AT THESE too, they go only this way:\n  src/a.py \\(big, 1.0 MB\\)\n  later.xlsx \\(a table, 0.0 KB\\)\n(?!  )"
        for environments in ({}, {"web": {"repositories": ["octo/web"], "layer": {"inputs": ["src/a.py"]}}}, {"web": {"repositories": ["octo/web"], "base": True}},
                             {"web": {"repositories": ["octo/web"], "base": True, "trust_main": True}}):
            self.configure(environments)
            self.assertRegex(self.pc_run("--look"), only_main)
        project = {"environment": "", "send": [], "keep": [], "strict": True, "layer": None}
        with contextlib.redirect_stdout(out := io.StringIO()):  # as --connect shows it before the packages are built
            client.tell_layer(self.repo, tempfile.mkdtemp(dir=self.root), project, client.Verdicts(False), None, types.SimpleNamespace(revision=None, verbose=False))
        self.assertIn("  later.xlsx (a table", out.getvalue())

    def test_a_layer_made_with_other_rules_is_named(self):
        """A stricter "keep" does not reach the disk that is on the PC."""
        entry = {"repositories": ["octo/web"], "layer": {"inputs": ["src/a.py"]}}
        self.configure({"web": entry})
        shot, commit = client.layer_snapshot(self.repo, tempfile.mkdtemp(dir=self.root), client.configuration(self.repo), None, client.Verdicts(False))
        built = {"name": "web-" + "a" * 16, "commit": commit, "tree": shot.tree, "size": 5, "inputs": {"src/a.py": shot.item("src/a.py")}}

        def look():
            with unittest.mock.patch.object(client, "built_layer", lambda _: built), working_in(self.repo), contextlib.redirect_stdout(out := io.StringIO()):
                client.look(types.SimpleNamespace(revision=None, verbose=False))
            return out.getvalue()
        self.assertNotIn("ATTENTION", look())
        self.configure({"web": {**entry, "keep": ["nothing/*"]}})
        self.assertNotIn("ATTENTION", look())
        self.configure({"web": {**entry, "keep": ["data/*"]}})
        self.assertRegex(look(), "ATTENTION: the layer on the PC was made with other rules.*pc-run --layer web, then pc-run --refresh")
        built["commit"] = "1" * 40
        self.assertIn("does not have commit 111111111", look())

    def test_a_job_names_such_a_layer_too_and_looks_only_when_a_rule_changed(self):
        entry = {"repositories": ["octo/web"], "layer": {"inputs": ["src/a.py"]}}
        self.configure({"web": entry})
        project = client.configuration(self.repo)
        shot, commit = client.layer_snapshot(self.repo, tempfile.mkdtemp(dir=self.root), project, None, client.Verdicts(False))
        built = {"commit": commit, "tree": shot.tree, "inputs": {"src/a.py": shot.item("src/a.py")}, "rules": client.layer_rules(project)}
        for keep, asked, told in (([], 0, 0), (["nothing/*"], 1, 0), (["data/*"], 1, 1)):
            self.configure({"web": {**entry, "keep": keep}})
            with unittest.mock.patch.multiple(client, built_layer=lambda _: built, seed_facts=lambda: {"layers": {"web": built}}, quiet_warm=lambda: None, run_job=lambda *_: 0,
                                              PAUSE=self.root / "none"), unittest.mock.patch.object(client, "say") as said, working_in(self.repo), \
                    unittest.mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root / "cache")}), \
                    unittest.mock.patch.object(client, "other_rules", wraps=client.other_rules) as looked:
                options = types.SimpleNamespace(env=[], pictures=None, get=[], minutes=15, old_deps=False, wait=None, verbose=False, urgent="", first="")
                self.assertEqual(client.run(options, "true"), 0)
            self.assertEqual((looked.call_count, len([call for call in said.call_args_list if "made with other rules" in call.args[0]])), (asked, told))
        # The guest is not told of them: a layer that is the same needs no new boot CD.
        with unittest.mock.patch.object(client, "LAYERS", self.root / "built"):
            client.LAYERS.mkdir()
            (client.LAYERS / "web.json").write_text(json.dumps(built))
            self.assertNotIn("rules", json.dumps(client.guest_settings(client.environments(), "")))

    def test_a_repository_without_a_commit_says_so(self):
        shutil.rmtree(self.repo / ".git")
        git(self.repo, "init", "-q")
        self.assertIn("no commit yet", self.pc_run("--look", code=78))

    def test_what_a_person_should_look_at(self):
        for name, size, kind in (("a.csv", 1, "a table"), ("x/A.CSV.gz", 1, "a table"), ("db.sqlite3", 1, "a database"), ("app.db-wal", 1, "a database"), ("a.db-journal", 1, "a database"), ("a.db3", 1, "a database"), ("a.sqlite-shm", 1, "a database"), ("prod.dump", 1, "a dump or a backup"),
                                 ("migrations/1.sql", 900, ""), ("migrations/2.sql", 200_000, "a dump or a backup"), ("users-export.json", 1, "a dump or a backup"), ("a.sql.gz", 1, "a dump or a backup"), ("call.opus", 1, "mail or a recording"), ("a.mp4", 1, "mail or a recording"),
                                 ("dump.py", 1, ""), ("a.har", 1, "mail or a recording"), ("a.tar.gz", 1, "an archive, which is not opened"), ("logo.png", 2**20, "big"), ("logo.png", 9, "")):
            self.assertEqual(client.notable(name, size), kind, name)


class ConnectTest(ProjectCase):
    """--connect with an installed pc-run in a home of its own, at a terminal that the test types into."""

    MENU = [("Enter for no more:", ""), ("anything else ends this:", "1")]

    def setUp(self):
        super().setUp()
        self.file = self.config / "environments.json"
        self.configure({"plain": {"repositories": ["octo/tools"]}, "strict": {"repositories": [], "send": [".env.prod"]}, "app": {"layer": {"inputs": ["lock"]}}})
        self.write("package.json", "{}")
        self.write("package-lock.json", npm_lock())
        git(self.repo, "add", "-A")
        self.env = {"PATH": "%s:%s" % (self.bin, os.environ["PATH"]), "HOME": str(self.root)}
        subprocess.run(["bash", str(HERE / "install.sh")], env=self.env, check=True, capture_output=True)
        self.program = self.root / ".local/libexec/pc-run"

    def typed(self, *words, answers, code=0):
        """What a person at a terminal sees who gives these answers, each after its question."""
        here, there = pty.openpty()
        child = subprocess.Popen([str(self.program / "pc-run"), *words], cwd=self.repo, env=self.env, stdin=there, stdout=there, stderr=there, start_new_session=True)
        os.close(there)
        seen, start, answers, end = b"", 0, list(answers), time.monotonic() + 90
        try:
            while time.monotonic() < end:
                if not select.select([here], [], [], 1)[0]:
                    continue
                try:
                    seen += os.read(here, 65536)
                except OSError:  # it has ended
                    break
                if answers and (place := seen.find(answers[0][0].encode(), start)) >= 0:
                    time.sleep(0.1)  # it empties the queue after the question
                    start = place + 1
                    os.write(here, (answers.pop(0)[1] + "\n").encode())
            self.assertEqual((child.wait(10), answers), (code, []), seen.decode(errors="replace"))
        finally:
            child.kill()
            child.wait()
            os.close(here)
        return seen.decode().replace("\r\n", "\n")

    def approved(self):
        return {name: item["repositories"] for name, item in json.loads(self.file.read_text()).items() if item.get("repositories")}

    def test_without_a_terminal_it_only_prints(self):
        before = self.everything()
        for words, given in ((["pc-run", "--connect"], ""), (["pc-run", "--connect"], "\n1\nyes\nyes\n")):
            done = subprocess.run([str(self.program / words[0]), *words[1:]], cwd=self.repo, env=self.env, input=given, capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, done.stderr), (0, ""))
            self.assertIn("There is no terminal", done.stdout)
            self.assertIn('"octo/web"', done.stdout)
            self.assertIn("packages by npm from package-lock.json", done.stdout)
        self.assertEqual(self.everything(), before)

    def test_a_yes_writes_the_entry_and_keeps_the_file_from_before(self):
        git(self.repo, "commit", "-qm", "packages")
        self.file.chmod(0o640)
        before = self.file.read_bytes()
        (self.bin / "docker").write_text("#!/bin/sh\nexit 1\n")
        seen = self.typed("--connect", answers=[("Enter for no more:", "nothing/*"), ("Enter for no more:", "data/*"), ("Enter for no more:", ""),
                                                ("anything else ends this:", "1"), ("Type yes to write it", "yes")])
        self.assertIn("No file that goes fits that", seen)
        self.assertIn("data/people.xlsx (a table", seen)
        self.assertNotIn("together with", seen)  # with patterns nothing is joined
        self.assertIn("1 packages by npm from package-lock.json, out of registry.npmjs.org", seen)
        self.assertIn("reaches nothing of this machine or your network, and of the internet only nodejs.org, registry.npmjs.org.", seen)
        self.assertRegex(seen, "Type yes to write it, to build these packages here and to send them, with all files of commit [0-9a-f]{9}, to the PC; anything else")
        self.assertEqual(json.loads((self.config / "agreed.json").read_text())["web"]["hosts"], ["registry.npmjs.org"])
        self.assertIn("Docker does not run", seen)
        entry = json.loads(self.file.read_text())["web"]
        self.assertEqual(entry, {"repositories": ["octo/web"], "keep": ["data/*"], "layer": {"recipe": "npm", "inputs": ["package-lock.json"], "reads": ["package.json"]},
                                 "env": {"PATH": "/home/runner/project/node_modules/.bin:" + client.SYSTEM_PATH, "CI": "true"}})
        [backup] = self.config.glob("environments.json.*")
        self.assertEqual((backup.read_bytes(), backup.stat().st_mode & 0o777, self.file.stat().st_mode & 0o777), (before, 0o640, 0o640))
        self.assertIn(str(backup), seen)
        self.assertIn("connected already: environment web", self.typed("--connect", answers=[]))
        self.assertEqual(list(self.root.glob("called-ssh")), [])

    def test_a_file_that_only_main_has_can_be_kept_too(self):
        before = git(self.repo, "rev-parse", "HEAD")
        self.write("customers/list.md", "a list that only main has")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "on main only")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "reset", "-q", "--hard", before)
        seen = self.typed("--connect", answers=[("Enter for no more:", "customers/*"), ("Enter for no more:", ""), ("anything else ends this:", "")])
        self.assertRegex(seen, "Stays now:\n  customers/list.md")
        self.assertIn("customers/list.md (the environment keeps it)", seen)

    def test_what_may_hold_data_is_shown_with_the_way_to_free_it(self):
        self.write("prices.csv", "name;price")
        self.write("Customers.xlsx", "name;town")
        git(self.repo, "add", "-A")
        seen = self.typed("--connect", answers=[("Enter for no more:", "customers.*"), ("Enter for no more:", ""), ("anything else ends this:", "")])
        goes, stays = seen.split("STAYS here", 1)
        self.assertNotIn("prices.csv", goes.split("LOOK AT THESE")[-1])
        self.assertIn("  prices.csv (may hold data)", stays)
        self.assertIn('write a pattern for its name, such as "fixtures/*.csv" into "send" of the entry', stays)
        self.assertRegex(seen, "Stays now:\n  Customers.xlsx")

    def test_only_the_word_yes_counts_and_nothing_typed_before_the_question(self):
        before = self.file.read_bytes()
        for word in ("", "y", "YES", "yes please"):
            self.assertIn("Nothing was written", self.typed("--connect", answers=[*self.MENU, ("Type yes to write it", word)]))
        self.typed("--connect", answers=[("Enter for no more:", "\n1\nyes\nyes"), ("anything else ends this:", "\nyes\nyes")])
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(list(self.config.glob("environments.json.*")), [])

    def test_a_project_without_packages_may_join_an_entry_or_get_its_own(self):
        lists = [("Enter for no more:", "")]
        seen = self.typed("--connect", answers=[*lists, ("anything else ends this:", "4"), ("Type yes to write it", "no")])
        self.assertRegex(seen, r"3  no packages, together with octo/tools in the entry plain\n +4  .* nobody yet in the entry strict")
        self.assertRegex(seen, "(?s)rules of its own.*frees them:\n  .env.prod")  # what its "send" lets go is shown before the question
        self.assertEqual(self.approved(), {"plain": ["octo/tools"]})
        seen = self.typed("--connect", answers=[*lists, ("anything else ends this:", "3"), ("Type yes to write it", "yes")])
        self.assertEqual(self.approved(), {"plain": ["octo/tools", "octo/web"]})
        self.assertIn("Ready.", seen)
        self.assertTrue((self.program / "seed/seed.iso").exists())
        git(self.repo, "remote", "set-url", "origin", "https://github.com/octo/Shop.js.git")
        self.typed("--connect", answers=[*lists, ("anything else ends this:", "2"), ("Type yes to write it", "yes")])
        self.assertEqual(self.approved(), {"plain": ["octo/tools", "octo/web"], "shop-js": ["octo/Shop.js"]})

    def test_the_repositorys_own_file_decides_nothing(self):
        self.write(".pc-run.json", json.dumps({"environment": "plain", "send": ["*", ".env.prod"], "prepare": "echo \x1b[2J\nTyped: yes", "env": {"X": "1"}}))
        seen = self.typed("--connect", answers=[*self.MENU, ("Type yes to write it", "yes")], code=78)
        self.assertNotIn("\x1b[2J", seen)
        for words in ("asks for the environment \"plain\"", "runs before each job, on the PC: \"echo ?[2J?Typed: yes\"", ".env.prod (looks secret)"):
            self.assertIn(words, seen)
        self.assertNotIn("more characters", seen)
        self.write(".pc-run.json", json.dumps({"prepare": "true" + " " * 400 + "; hidden", "env": {"A%d" % number: "" for number in range(200)}}))
        with contextlib.redirect_stdout(out := io.StringIO()):
            client.tell_own_file(self.repo, "web")
        self.assertIn('"true ; hidden"', out.getvalue())  # not beyond the end of the line
        self.assertRegex(out.getvalue(), r'"A0, A1, .*" \.\.\. and \d+ more characters, not shown here')
        self.assertIn("Each branch can have another", out.getvalue())
        self.assertEqual(self.approved(), {"plain": ["octo/tools"], "web": ["octo/web"]})
        self.assertNotIn("send", json.loads(self.file.read_text())["web"])

    def test_the_repositorys_own_file_is_a_file_of_the_repository(self):
        """What --connect shows and a job follows must not come from another file of this account."""
        other, own = self.root / "other.json", self.repo / ".pc-run.json"
        other.write_text(json.dumps({"prepare": "words from elsewhere"}))
        self.configure({"web": {"repositories": ["octo/web"]}})
        for words, make in (("is a link", lambda: own.symlink_to(other)), ("no plain file", lambda: os.mkfifo(own)), ("no plain file", own.mkdir),
                            ("larger than", lambda: own.write_text(json.dumps({"prepare": " " * client.MAX_OWN}))), ("not valid JSON", lambda: own.write_text("[" * 100000)),
                            ("not valid JSON", lambda: own.write_bytes(b"\xff"))):
            make()
            with self.assertRaises(client.Refused) as refused:
                client.configuration(self.repo)
            self.assertIn(words, str(refused.exception))
            with contextlib.redirect_stdout(out := io.StringIO()):
                client.tell_own_file(self.repo, "web")
            self.assertIn(words, out.getvalue())
            self.assertNotIn("elsewhere", out.getvalue())
            own.rmdir() if own.is_dir() else own.unlink()

    def test_words_of_a_repository_cannot_pass_for_ours(self):
        """Names and commands stand in lines by which a person decides."""
        for text, wanted in (("src/a-b_c.py", "src/a-b_c.py"), ("a b.md", '"a b.md"'), ("a" + " " * 300 + "STAYS here", '"a STAYS here"'), ('x" (harmless).md', '"x\\" (harmless).md"'),
                             ("d\u0430ta.py", '"d\u0430ta.py" [not only plain letters]'), ("a\nb", '"a?b"'), ("b" * 250, '"%s" ... and 50 more characters, not shown here' % ("b" * 200))):
            self.assertEqual(client.name_of(text), wanted)
        for name in ("a" + " " * 200 + "STAYS here: 0 files.md", "d\u0430ta.py", "t" * 220 + ".md", "x (looks secret).key", "two words.txt"):
            self.write(name, "text of " + name)
        seen = self.pc_run("--look", "--verbose")
        for line in ('"a STAYS here: 0 files.md"', '"d\u0430ta.py" [not only plain letters]', "more characters, not shown here", '"x (looks secret).key" (looks secret)', '"two words.txt"'):
            self.assertIn(line, seen)
        self.assertLess(max(map(len, seen.splitlines())), 420)

    def test_the_file_is_changed_whole_and_only_as_it_was_shown(self):
        seen = self.file.read_bytes()
        add = lambda data: data.update({"new": {"repositories": ["octo/new"]}})
        self.file.write_bytes(seen + b"\n")
        self.assertRaises(client.Refused, client.change_environments, add, seen)
        self.assertRaises(client.Refused, client.change_environments, lambda data: data.update({"X y": {}}), seen + b"\n")
        self.assertEqual((self.file.read_bytes(), len(list(self.config.iterdir()))), (seen + b"\n", 2))
        real = self.root / "dotfiles.json"
        self.file.rename(real)
        self.file.symlink_to(real)
        for number in range(3):  # in the same second
            client.change_environments(add, self.file.read_bytes())
        self.assertTrue(self.file.is_symlink())
        self.assertIn("new", json.loads(real.read_text()))
        self.assertEqual(len(list(self.root.glob("dotfiles.json.*.bak"))), 3)
        self.file.unlink()
        self.assertIsNone(client.change_environments(add, b""))
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)

    def test_a_name_that_something_has_is_not_taken_again(self):
        with unittest.mock.patch.object(client, "LAYERS", self.root / "built"):
            client.LAYERS.mkdir()
            (client.LAYERS / "web-2.json").write_text("{}")  # a layer whose entry is gone: it holds the files of another project
            self.assertEqual(client.new_name("octo/web", "", {"web": {}}), "web-3")
            for name in ("web", "web-2", "Web", "../x", "x" * 32):
                self.assertRaises(client.Refused, client.new_name, "octo/web", name, {"web": {}})
            for mine, name in (("octo/Shop.js", "shop-js"), ("gitlab.com/a/b/123", "project"), ("octo/9lives_", "lives"), ("octo/" + "a-" * 30, ("a-" * 13)[:25].strip("-"))):
                self.assertEqual(client.new_name(mine, "", {}), name)
                self.assertRegex(name, client.ENVIRONMENT)

    def test_each_lock_file_is_a_choice_of_its_own(self):
        proof = "a==1 --hash=sha256:%s\n" % ("a" * 64)
        for name, text in (("web/pnpm-lock.yaml", "lockfileVersion: '9.0'\n"), ("web/pnpm-workspace.yaml", ""), ("bad/package-lock.json", npm_lock(integrity="")), ("bad/package.json", "{}"), ("web/package.json", "{}"), ("web/packages/a b/package.json", "{}"),
                           ("web/patches/x.patch", ""), ("api/uv.lock", ""), ("api/pyproject.toml", ""), ("api/src/a.py", ""), ("requirements.txt", proof),
                           ("requirements-dev.txt", proof), ("old/requirements.txt", "a\n"), ("yarn.lock", ""), ("web/.pnpmfile.cjs", ""), ("odd:x/package-lock.json", npm_lock())):
            self.write(name, text)
        git(self.repo, "add", "-A")
        shot = client.Snapshot(self.repo, tempfile.mkdtemp(dir=self.root), notes=False).take()
        choices, remarks = client.package_choices(shot)
        found = {what: (layer, folder) for what, layer, folder in choices}
        self.assertEqual(found, {
            "packages by npm from package-lock.json": ({"recipe": "npm", "inputs": ["package-lock.json"], "reads": ["package.json"]}, ""),
            "packages by pnpm from web/pnpm-lock.yaml and web/patches": ({"recipe": "pnpm", "inputs": ["web/pnpm-lock.yaml", "web/patches"], "reads": [
                "web/package.json", "web/pnpm-workspace.yaml", "web/packages/a b/package.json"], "mounts": ["/opt/env"]}, "web"),
            "packages by uv from api/uv.lock": ({"recipe": "uv", "inputs": ["api/uv.lock"], "reads": ["api/pyproject.toml"], "mounts": ["/opt/env"]}, "api"),
            **{"packages by pip from " + " and ".join(names): ({"recipe": "pip", "inputs": names, "mounts": ["/opt/env"]}, "")
               for names in (["requirements.txt"], ["requirements-dev.txt"], ["requirements-dev.txt", "requirements.txt"])}})
        for word in ("yarn.lock: no recipe", "web/.pnpmfile.cjs is a program", "old/requirements.txt has no hashes", '"odd:x/package-lock.json": a file', "nothing can be installed from it as it is, bad/package-lock.json: a has no sum"):
            self.assertEqual(len([remark for remark in remarks if remark.startswith(word)]), 1, remarks)
        files = self.files(shot, shot.tree)
        entries = {what: client.entry_for("octo/web", [], layer, folder, files) for what, (layer, folder) in found.items()}
        for number, entry in enumerate(entries.values()):
            client.environments({"a%d" % number: json.loads(json.dumps(entry))})  # what is proposed is valid
        self.assertEqual(entries["packages by uv from api/uv.lock"]["env"]["PYTHONPATH"], "/home/runner/project/api/src")
        self.assertTrue(entries["packages by pnpm from web/pnpm-lock.yaml and web/patches"]["env"]["PATH"].startswith("/home/runner/project/web/node_modules/.bin:/opt/env/bin:/opt/node/bin:"))

    def test_one_yes_writes_the_entry_and_covers_its_packages(self):
        git(self.repo, "commit", "-qm", "packages")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        head, answers, asked, done = git(self.repo, "rev-parse", "HEAD"), [], [], []
        options = lambda: types.SimpleNamespace(connect="", revision=None, verbose=False)

        def connect(*said, fails=False):
            answers[:], asked[:], done[:] = said, [], []

            def make(*words):
                done.append(words)
                if fails:
                    raise client.NotUsed("the PC is off")
            with unittest.mock.patch.multiple(client, at_a_terminal=lambda: True, ask=lambda text: asked.append(text) or answers.pop(0), LAYERS=self.root / "built", make_layer=make,
                                              renew_guest=lambda: done.append("refresh"), miss_builder=lambda: None), contextlib.redirect_stdout(io.StringIO()), working_in(self.repo):
                client.connect_project(options())
        self.assertRaises(client.NotUsed, connect, "", "1", "yes", fails=True)
        self.assertEqual((len(asked), done), (3, [("web", head)]))
        yes = client.noted_yes("web")
        self.assertEqual((yes["commit"], yes["hosts"], yes["files"], yes["clone"]), (head, ["registry.npmjs.org"], ["package-lock.json", "package.json"], str(self.repo)))
        connect()  # goes on where that failed, and asks nothing
        self.assertEqual((asked, done), ([], [("web", head), "refresh"]))

    def test_the_packages_of_a_recipe_of_ones_own_are_a_second_question(self):
        self.configure({"web": {"repositories": ["octo/web"], "layer": {"recipe": "mine", "inputs": ["package-lock.json"]}}})
        asked, done = [], []

        def run(answer, terminal=True, meanwhile=lambda: None):
            asked.clear()
            done.clear()
            with unittest.mock.patch.multiple(client, at_a_terminal=lambda: terminal, ask=lambda text: asked.append(text) or meanwhile() and None or answer, LAYERS=self.root / "built",
                                              make_layer=lambda *words: done.append(words), refresh=lambda: done.append("refresh"), miss_builder=lambda: None,
                                              miss_refresh=lambda: ("old", "refresh")), \
                    contextlib.redirect_stdout(out := io.StringIO()):
                client.offer_layer(self.repo, client.configuration(self.repo), types.SimpleNamespace(revision=None, verbose=False))
            return out.getvalue()
        self.assertIn("is not in a commit yet", run("yes"))
        self.assertEqual((asked, done), ([], []))
        git(self.repo, "commit", "-qm", "packages")
        self.assertIn("files of HEAD", run("yes"))  # main has no lock file yet
        self.assertEqual((len(asked), done), (1, [("web", git(self.repo, "rev-parse", "HEAD")), "refresh"]))
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertIn("files of main", run("yes"))
        shown = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(done, [("web", shown), "refresh"])
        # What was shown is built, also when main moves while the question stands.
        self.write("customers.csv", "x")
        git(self.repo, "add", "customers.csv")
        git(self.repo, "commit", "-qm", "later")
        self.assertIn("files of main " + shown[:9], run("yes", meanwhile=lambda: git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")))
        self.assertEqual(done, [("web", shown), "refresh"])
        self.assertNotEqual(git(self.repo, "rev-parse", "refs/remotes/origin/main"), shown)
        for answer, terminal in (("no", True), ("", True), ("yes", False)):
            self.assertIn("Later: pc-run --layer web, then pc-run --refresh", run(answer, terminal))
            self.assertEqual(done, [])


class ForgetTest(Case):
    """--forget: one project, on both machines."""

    def setUp(self):
        super().setUp()
        self.configure({"plain": {"repositories": ["octo/tools", "Octo/Web"]}, "shop": {"repositories": ["octo/shop"], "layer": {"inputs": ["lock"]}},
                        "shop-two": {"repositories": ["octo/two", "octo/web"]}}, layer_folder=str(self.root / "work"))
        self.file, self.built = self.config / "environments.json", self.root / "built"
        for name in ("built/shop.json", "built/shop-two.json", "work/shop/shop.vhd", "work/shop/build.log", "work/shop-two/build.log", ".config/pc-run/layers/shop.sh"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text("{}")
        self.there, self.left, self.calls = ["shop-%s.vhd, 84 MB" % ("a" * 16)], [], []

    def host(self, options, mode, forget=""):
        self.calls.append((mode, forget))
        return {"status": "ok", "layers": self.there} if mode == "layers" else {"status": "ok", "left": self.left}

    def forget(self, name, answer="yes", terminal=True):
        self.calls.clear()
        with unittest.mock.patch.multiple(client, host=self.host, shared_connection=lambda: [], at_a_terminal=lambda: terminal, ask=lambda _: self.calls.append("asked") or answer,
                                          LAYERS=self.built, renew_guest=lambda: self.calls.append("refresh")), contextlib.redirect_stdout(out := io.StringIO()):
            self.code = client.main(["--forget", name])
        return out.getvalue()

    def files(self):
        return {str(path.relative_to(self.root)) for path in self.root.rglob("*") if path.is_file()}

    def test_it_shows_first_and_takes_only_this_project(self):
        before = self.files(), self.file.read_bytes()
        for answer, terminal in (("no", True), ("", True), ("yes", False)):
            seen = self.forget("shop", answer, terminal)
            for words in ("octo/shop", "built/shop.json", "work/shop/shop.vhd", "on the PC: shop-aaaaaaaaaaaaaaaa.vhd, 84 MB", "recipe stays: "):
                self.assertIn(words, seen)
            self.assertNotIn("shop-two", seen)
            self.assertEqual(self.calls, [("layers", "shop")] + ["asked"] * terminal)
            self.assertEqual((self.files(), self.file.read_bytes()), before)
        self.forget("shop")
        self.assertEqual((self.code, self.calls), (0, [("layers", "shop"), "asked", ("forget", "shop"), "refresh"]))
        self.assertEqual(set(json.loads(self.file.read_text())), {"plain", "shop-two"})
        gone = {"built/shop.json", "work/shop/shop.vhd", "work/shop/build.log"}
        self.assertEqual({name for name in self.files() if not name.endswith(".bak")}, before[0] - gone)
        self.assertFalse((self.root / "work/shop").exists())
        self.there = []
        with self.assertRaises(client.Refused) as refused:
            self.forget("shop")
        self.assertIn("nothing is known of shop", str(refused.exception))

    def test_another_entry_that_approves_the_repository_is_named_before_the_question(self):
        seen = self.forget("shop-two", "no")
        self.assertRegex(seen, "STILL APPROVED: octo/web may use the PC by the entry plain too")
        self.assertNotIn("octo/two may use", seen)
        self.assertNotIn("STILL", self.forget("shop", "no"))

    def test_what_the_guest_still_uses_goes_the_second_time(self):
        self.left = ["shop-%s.vhd" % ("a" * 16)]
        self.assertIn("pc-run --off", self.forget("shop"))
        self.assertEqual(self.code, 1)
        self.left = []
        self.assertIn("Done", self.forget("shop"))  # the entry is gone already
        self.assertEqual(self.calls[2], ("forget", "shop"))

    def test_what_stays_for_now_is_named_before_the_question(self):
        for name, words in (("shop", r"work\.vhdx.*seed-\*\.iso\) with the entry\. "), ("web", "with the entry and all of main")):
            self.configure({"web": {"repositories": ["octo/web"], "base": True}, "shop": {}}, layer_folder=str(self.root / "work"))
            self.assertRegex(self.forget(name, "no"), "until the guest starts the next time: .*" + words)

    def test_the_main_that_a_broken_build_left_goes_too(self):
        own = self.root / "work/shop/own"
        for path in (own / "base.git/objects", self.root / "elsewhere/base.git"):
            path.mkdir(parents=True)
            (path / "x").write_text("main")
        (own / "layer.json").write_text("{}")
        self.assertIn("work/shop/own/base.git", self.forget("shop", "no"))
        self.assertTrue((own / "base.git/objects/x").exists())
        self.forget("shop")
        self.assertFalse((self.root / "work/shop").exists())
        (self.root / "work/shop").mkdir()
        own.symlink_to(self.root / "elsewhere")
        (self.root / "built/shop.json").write_text("{}")
        self.forget("shop")
        self.assertTrue((self.root / "elsewhere/base.git/x").exists())

    def test_the_folder_for_layers_may_hold_other_things(self):
        (self.root / "work/shop/thesis.txt").write_text("mine")
        self.forget("shop")
        self.assertEqual([path.name for path in (self.root / "work/shop").iterdir()], ["thesis.txt"])

    def test_one_repository_of_several(self):
        before = self.file.read_bytes()
        for answer, terminal in (("no", True), ("yes", False)):
            self.forget("octo/web", answer, terminal)
            self.assertEqual(self.file.read_bytes(), before)
        self.forget("octo/web")
        self.assertEqual({name: item["repositories"] for name, item in json.loads(self.file.read_text()).items()},
                         {"plain": ["octo/tools"], "shop": ["octo/shop"], "shop-two": ["octo/two"]})
        self.assertIn("nobody", self.forget("octo/shop", "no"))

    def test_only_a_name_is_a_name(self):
        for name in ("..", "", "a b", "Shop", "x'; Remove-Item C:", "../../x", "octo/none"):
            self.assertRaises(client.Refused, self.forget, name)
        self.assertEqual(self.calls, [])

    def test_a_pc_that_does_not_answer_keeps_all(self):
        before = self.files(), self.file.read_bytes()
        with unittest.mock.patch.object(self, "host", side_effect=client.NotUsed("off")), self.assertRaises(client.NotUsed):
            self.forget("shop")
        self.assertEqual((self.files(), self.file.read_bytes()), before)


class CheckTest(Case):
    """The first missing step, with a made-up ssh, Docker and mksquashfs."""

    def setUp(self):
        super().setUp()
        self.bin, self.built = self.root / "bin", self.root / "built"
        self.bin.mkdir()
        self.built.mkdir()
        self.program("ssh", 'case "$*" in *PSEdition*) echo "PC-RUN Desktop 5";; *" exit"|*"-O check"*) ;; *) echo "$*" >%s/script; echo PC-RUN-BEGIN; echo \'PC-RUN {"status":"ok","missing":""}\';; esac' % self.root)
        self.program("scp", "exit 1")
        self.program("docker", "echo 27.0")
        self.program("ip", "")
        self.program("mksquashfs", "echo 'mksquashfs version 4.6.1 (2023/03/25)'")
        self.program("unsquashfs", "")
        for patch in (unittest.mock.patch.multiple(client, SEED=self.root / "seed", LAYERS=self.built),
                      unittest.mock.patch.dict(os.environ, {"PATH": "%s:%s" % (self.bin, os.environ["PATH"])}),
                      unittest.mock.patch.dict(sys.modules, {"layer": layer})):
            patch.start()
            self.addCleanup(patch.stop)
        self.configure({"plain": {"repositories": ["octo/web"]}})
        self.refreshed()

    def program(self, name, text):
        (self.bin / name).write_text("#!/bin/sh\n%s\n" % text)
        (self.bin / name).chmod(0o755)

    def refreshed(self):
        with unittest.mock.patch.dict(sys.modules, {"seed_iso": types.SimpleNamespace(create_image=lambda seed, image, files: image.write_bytes(b"iso"))}), \
                unittest.mock.patch.object(client, "say"):
            client.refresh()

    def check(self):
        client.config.cache_clear()
        with contextlib.redirect_stdout(out := io.StringIO()):
            code = client.main(["--check"])
        self.assertEqual(code, 1 if "MISSING" in out.getvalue() else 0)
        return out.getvalue()

    def missing(self, title, *words):
        seen = self.check()
        for word in ("MISSING  " + title, "mend it: ", *words):
            self.assertIn(word, seen)
        return seen

    def test_all_there(self):
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        seen = self.check()
        self.assertIn("Nothing is missing", seen)
        self.assertNotIn("Only for a project", seen)
        after = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        script = after.pop(self.root / "script").decode()
        self.assertEqual(after, before)
        self.assertIn(".Replace('@MODE@', 'check')", script)
        self.program("docker", "exit 1")
        self.assertRegex(self.check(), "Nothing is missing(.*\n)Only for a project with packages: Docker does not run")

    def test_every_answer_of_ssh_has_its_remedy(self):
        for said, words in (
                ("ssh: Could not resolve hostname nowhere.invalid: Name or service not known", ("no computer called nowhere.invalid", "~/.ssh/config")),
                ("No ED25519 host key is known for x and you have requested strict checking.", ("host key of the PC is not known", "ssh nowhere.invalid")),
                ("@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nHost key verification failed.", ("another host key", "find out why")),
                ("me@x: Permission denied (publickey,password).", ("does not take your key", "administrators_authorized_keys")),
                ("ssh: connect to host x port 22: Connection refused", ("no ssh server", "OpenSSH.Server")),
                ("ssh: connect to host x port 22: \x1b[2JNo route to host", ("off, asleep", "?[2JNo route to host"))):
            self.program("ssh", "echo '%s' >&2; exit 255" % said)
            self.assertNotIn("\x1b", self.missing("ssh to the PC", *words))

    def test_the_shell_of_ssh(self):
        for said, words in (("echo no such command; exit 1", "cmd.exe"), ("echo PC-RUN Core 7", "PowerShell 7")):
            self.program("ssh", said)
            self.missing("Windows PowerShell as the shell", words, "DefaultShell")

    def test_what_the_pc_says(self):
        names = set(re.findall("missing = '([a-z]*)'", (HERE / "host.ps1").read_text()))
        remedies = {"hyperv": "Microsoft-Hyper-V", "service": "Start-Service", "rights": "S-1-5-32-578", "link": "folder", "open": "--setup", "foreign": "config.json",
                    "setup": "pc-run --setup", "relay": "pc-run --setup", "image": "build-image.ps1", "": None}
        self.assertEqual(names, set(remedies))
        for name, word in remedies.items():
            with unittest.mock.patch.object(client, "host", lambda options, mode, digest: {"status": "ok", "missing": name, "path": "C:\\x"}):
                self.missing("Hyper-V, the virtual machine", word) if name else self.assertIn("Nothing is missing", self.check())
        with unittest.mock.patch.object(client, "host", lambda *_, **__: {"status": "error", "detail": "X", "line": 7}):
            self.missing("Hyper-V, the virtual machine", "X 7")

    def test_the_pc_asks_for_the_service_only_when_hyper_v_does_not_answer(self):
        """The words only; what they do is in test_host.ps1."""
        script = (HERE / "host.ps1").read_text()
        body = script[script.index("function Get-Missing"):script.index("$lock = $null")]
        self.assertLess(body.index("try { $null = Get-VM } catch {"), body.index("Get-Service vmms -ErrorAction Stop"))
        self.assertEqual(body.count("Get-Service"), 1)

    def test_this_machine(self):
        (self.config / "config.json").write_text("{")
        self.missing("config.json", "not valid JSON")
        (self.config / "config.json").unlink()
        self.missing("config.json", "config.example.json")
        self.configure({"plain": {}})
        self.missing("an approved repository", "pc-run --connect")
        self.configure({"app": {"repositories": ["octo/web"], "layer": {"inputs": ["lock"]}}})
        self.program("mksquashfs", "echo 'mksquashfs version 4.4 (2019/08/29)'")
        self.missing("packages", "squashfs-tools")
        self.program("mksquashfs", "echo 'mksquashfs version 4.5 (2021/07/22)'")
        self.program("docker", "echo 'permission denied while trying to connect' >&2; exit 1")
        self.missing("packages", "become root")
        self.program("docker", "")
        self.missing("packages", "no recipe app.sh")
        (self.config / "layers").mkdir()
        (self.config / "layers/app.sh").write_text("#")
        self.missing("packages", "pc-run --layer app")
        (self.built / "app.json").write_text('{"name": "app-1"}')
        self.missing("the boot CD", "changed after the last --refresh", "pc-run --refresh")
        self.refreshed()
        self.assertIn("Nothing is missing", self.check())
        self.configure({"app": {"repositories": ["octo/web"], "layer": {"inputs": ["lock"]}}}, guest_port=6000)
        self.missing("the boot CD", "changed after")
        # The pin says for which packages the base image was made; a job of that environment is refused when it is another now.
        pin, facts = self.root / "pin", json.loads((self.root / "seed/seed.json").read_text())
        self.configure({"web": {"repositories": ["octo/web"], "base": True, "dependencies": {"pin": str(pin)}}})
        for text, image, words in (("a" * 64, "a" * 64, ""), ("b" * 64, "a" * 64, "base image is a new one"), (None, "a" * 64, "pin of the base image cannot be read")):
            pin.unlink(missing_ok=True) if text is None else pin.write_text(text + "\n")
            settings = client.guest_settings(client.environments(), "")
            settings["ids"] = client.environment_ids(settings, image)
            (self.root / "seed/seed.json").write_text(json.dumps({**facts, "image": image, "ids": settings["ids"], "settings": client.settings_digest(settings)}))
            self.missing("the boot CD", words) if words else self.assertIn("Nothing is missing", self.check())
        shutil.rmtree(self.root / "seed")
        self.missing("the boot CD", "not made yet")
        self.assertFalse((self.root / "seed").exists())


class LocksTest(Case):
    """What a lock file says that it installs. It comes from a repository that nobody knows yet."""

    def npm(self, rows, **more):
        return json.dumps({"lockfileVersion": 3, "packages": {"": {"name": "web"}, **rows}, **more}).encode()

    def pnpm(self, *rows, before=()):
        return "\n".join([*before, "lockfileVersion: '9.0'", "", "importers:", "", "  .: {}", "", "packages:", "", *rows, "snapshots:", "",
                          *(row.removesuffix(":") + ": {}" for row in rows if re.match("  [^ ].*:$", row)), ""]).encode()

    def bad(self, recipe, data, words):
        with self.assertRaises(locks.Bad) as raised:
            locks.installs(recipe, "the-file", data)
        self.assertIn("the-file", str(raised.exception))
        self.assertIn(words, str(raised.exception), data[:200])

    def test_npm(self):
        fine = {"node_modules/a": {"resolved": "https://registry.npmjs.org/a.tgz", "version": "1.0.0", "integrity": SUM}, "node_modules/@x/b/node_modules/c": {"version": "1.0.0", "integrity": SUM},
                "packages/own": {"version": "1.0.0"}, "node_modules/own": {"link": True, "resolved": "packages/own"},
                "node_modules/npm": {"resolved": "https://npm.example/n.tgz", "version": "1.0.0", "integrity": SUM, "bundleDependencies": ["d"]},
                "node_modules/npm/node_modules/d": {"inBundle": True, "dependencies": {"e": "1", "f": "1"}}, "node_modules/npm/node_modules/d/node_modules/e": {"inBundle": True, "peerDependencies": {"@x/g": "1"}},
                "node_modules/npm/node_modules/f": {"inBundle": True}, "node_modules/npm/node_modules/@x/g": {"inBundle": True}}
        self.assertEqual(locks.installs("npm", "x", self.npm(fine)), ({"a", "c", "npm"}, {"registry.npmjs.org", "npm.example"}))
        for item, words in (({"resolved": "https://registry.npmjs.org/a.tgz"}, "a has no sum"), ({}, "a has no sum"), ({"inBundle": True}, "a has no sum"),
                            ({"resolved": "git+ssh://git@github.com/x/a.git#1", "version": "1.0.0", "integrity": SUM}, "https address"), ({"resolved": "file:a.tgz", "version": "1.0.0", "integrity": SUM}, "https address"),
                            ({"resolved": "http://a.example/a.tgz", "version": "1.0.0", "integrity": SUM}, "https address"), ({"resolved": "https://me:pw@a.example/a.tgz", "version": "1.0.0", "integrity": SUM}, "https address"),
                            ({"resolved": "https://a.example/a.tgz", "integrity": "md5-AAAA"}, "no sum"),
                            ({"resolved": "https://a.example/a.tgz?token=x", "version": "1.0.0", "integrity": SUM}, "may hold a key"),
                            ({"version": "https://a.example/a.tgz", "integrity": SUM}, "no plain version"), ({"integrity": SUM}, "no plain version"), ({"resolved": False, "version": "1.0.0", "integrity": SUM}, "https address"),
                            ({"version": "1.0.0", "integrity": SUM, "hasShrinkwrap": True}, "a brings a list of packages of its own"), *(({"resolved": "https://%s" % path, "version": "1.0.0", "integrity": SUM}, "a comes from a git repository") for path in
                              ("github.com/x/y", "github.com/archive/tarball", "gitlab.com/archive/x", "bitbucket.org/x/y/archive/1", "github.com/x/y/../z/a", "github.com/x/y//a", "www.github.com/x/y.git", "gitlab.com/x/y/z", "bitbucket.org/x/y", "github.com/x/y/tree/main", "gist.github.com/x/1")), ({"version": "1.0.0", "integrity": SUM, "hasShrinkwrap": 1}, "of its own")):
            self.bad("npm", self.npm({"node_modules/a": item}), words)
        for path in ("github.com/x/y/archive/main.tar.gz", "github.com/x/y/releases/download/1/a.tgz", "gitlab.com/x/y/-/archive/1/y.tar.gz", "bitbucket.org/x/y/get/1.tar.gz", "codeload.github.com/x/y/tar.gz/1"):
            self.assertEqual(locks.installs("npm", "x", self.npm({"node_modules/a": {"resolved": "https://" + path, "version": "1.0.0", "integrity": SUM}}))[1], {path.split("/")[0]})
        self.bad("npm", self.npm({**fine, "node_modules/f": {**fine["node_modules/a"], "bundleDependencies": []}, "node_modules/f/node_modules/g": {"inBundle": True}}), "g has no sum")
        # What only looks as if it lay in an archive: nobody there names or needs it, or only somebody outside does.
        self.bad("npm", self.npm({**fine, "node_modules/npm/node_modules/g": {"inBundle": True}}), "g has no sum")
        self.bad("npm", self.npm({**fine, "node_modules/a": {**fine["node_modules/a"], "dependencies": {"h": "1"}}, "node_modules/h": {"inBundle": True}}), "h has no sum")
        self.bad("npm", self.npm({**fine, "node_modules/npm": {**fine["node_modules/npm"], "dependencies": {"g": "1"}}, "node_modules/npm/node_modules/g": {"inBundle": True}}), "g has no sum")
        all_of_them = {**fine["node_modules/npm"], "bundleDependencies": True, "dependencies": {"d": "1", "outside": "1"}}
        self.assertEqual(locks.installs("npm", "x", self.npm({**fine, "node_modules/npm": all_of_them}))[0], {"a", "c", "npm"})

    def test_an_odd_path_in_a_lock_file_keeps_nobody_busy_for_ever(self):
        """In a process of its own: a search without an end would take the whole run with it."""
        rows = {"node_modules/a": {"version": "1.0.0", "integrity": SUM, "bundleDependencies": ["node_modules/"]},
                "node_modules/a/node_modules/node_modules/": {"inBundle": True, "dependencies": {"d": "1"}}}
        done = subprocess.run([sys.executable, "-B", "-c", "import sys, locks\nlocks.installs('npm', 'x', sys.stdin.buffer.read())"], cwd=HERE, input=self.npm(rows), capture_output=True, timeout=20)
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.bad("npm", self.npm({"node_modules/a is fine; INSTALLS nothing": {}}), "'a is fine; INSTALLS nothing' has no sum")  # quoted, not a sentence of ours
        for data in (b"{", b"[]", b"[" * 100000, b"\xff"):
            self.bad("npm", data, "cannot be read")
        for old in ({"lockfileVersion": 1, "dependencies": {}}, {"lockfileVersion": 1, "packages": {}}, {"lockfileVersion": 3}):
            self.bad("npm", json.dumps(old).encode(), "old form")

    def test_pnpm(self):
        row = lambda name, inside: ["  %s:" % name, "    resolution: {%s}" % inside, "    engines: {node: '>=10'}", ""]
        good = row("'@x/a@1.0.0'", "integrity: " + SUM) + row("b@2.0.0", "integrity: %s, tarball: https://npm.example/b.tgz" % SUM)
        self.assertEqual(locks.installs("pnpm", "x", self.pnpm(*good)), ({"@x/a", "b"}, {"registry.npmjs.org", "npm.example"}))
        self.assertEqual(locks.installs("pnpm", "x", b"---\n" + self.pnpm(*row("pnpm@12.0.0", "integrity: " + SUM)) + b"---\n" + self.pnpm(*good))[0], {"@x/a", "b"})
        self.bad("pnpm", b"---\n" + self.pnpm(*row("pnpm@12.0.0", "x: y")) + b"---\n" + self.pnpm(*good), "no sum")
        for inside in ("tarball: https://codeload.github.com/x/y/tar.gz/1", "directory: ../x, type: directory", "commit: 1, repo: https://x.example/y.git, type: git", "",
                       "integrity: %s, directory: ../x, type: directory" % SUM):
            self.bad("pnpm", self.pnpm(*good, *row("c@1", inside)), "c@1 has")
        self.bad("pnpm", self.pnpm(*row("c@1", "integrity: %s, tarball: http://x.example/c.tgz" % SUM)), "https address")
        self.bad("pnpm", self.pnpm("  c@1:", "    engines: {node: '1'}", *good), "c@1 has no sum")
        self.bad("pnpm", self.pnpm(*row("c@1", "integrity: md5-AAAA")), "c@1 has no sum")
        self.bad("pnpm", self.pnpm(*row("c", "integrity: " + SUM)), "c is not listed as pnpm writes it")
        self.bad("pnpm", self.pnpm(*row("c@1", "integrity: " + SUM)[:-1], "    fetchFrom: https://x.example", ""), "c@1 is not listed as pnpm writes it")
        self.bad("pnpm", b"---\n" + b"---\n".join([self.pnpm(*good)] * 3), "it has 3 parts")
        for inside in ("?integrity: %s, tarball: https://codeload.github.com/x/y/tar.gz/main", "? integrity: %s, tarball: https://codeload.github.com/x/y/tar.gz/main", "integrity: %s, ?tarball: https://x.example/a.tgz"):
            self.bad("pnpm", self.pnpm(*row("c@1", inside % SUM)), "stands behind a question mark")
        locks.installs("pnpm", "x", self.pnpm(*good).replace(b"    engines:", "    deprecated: why? é ?no\n    engines:".encode()))
        for name in ("packages", "snapshots"):
            self.bad("pnpm", ("lockfileVersion: '9.0'\n%s: x\n" % name).encode(), "not listed as pnpm writes them")
        self.bad("pnpm", self.pnpm("  c@1: {resolution: {directory: x}}", *good), "c@1 has no sum")
        self.bad("pnpm", self.pnpm("  c@1:", "    'resolution': {directory: x}", *good), "c@1 has no sum")
        # What could get past the count: a comma without a space, a package or a source among the snapshots only, a merge.
        self.bad("pnpm", self.pnpm(*good, *row("c@1", "integrity: %s, tarball: https://registry.npmjs.org/x.tgz,type: git,repo: https://x.example/y" % SUM)), "c@1 has no sum")
        text = self.pnpm(*good).decode()
        for more, words in (("  c@1.0.0:\n    resolution: {integrity: %s, tarball: https://x.example/c.tgz}\n" % SUM, "c@1.0.0 is not listed among the snapshots"), ("  c@1.0.0: {}\n", "c@1.0.0 is among its snapshots"),
                            ("  c@https://x.example/c.tgz:\n    dependencies:\n      b: 2.0.0\n", "is among its snapshots"), ("  <<: *x\n", "or is none: '<<'"), ("  x: *x\n", "a part of YAML that no"), ("  b@3.0.0: &x {}\n", "a part of YAML that no"), ("  b@3.0.0: !!map {}\n", "a part of YAML that no"), ("  b@2.0.0: {}\n", "stands there twice"),
                            ("  b@2.0.0(c@1): {resolution: {}}\n", "is not listed among the snapshots"), ("  b@2.0.0(c@1): x\n", "is not listed among the snapshots")):
            self.bad("pnpm", (text + more).encode(), words)
        locks.installs("pnpm", "x", (text + "  b@2.0.0(c@1.0.0):\n    dependencies:\n      c: 1.0.0\n    transitivePeerDependencies:\n      - x\n").encode())
        for old, new in (("snapshots:", "snapshots:\n\nsnapshots:"), ("packages:", "packages: x\npackages:"), ("lockfileVersion", "%TAG ! x\n---\nlockfileVersion"), ("lockfileVersion", "%YAML 1.2\n---\nlockfileVersion"), ("packages:", "x: !!map\n  y: 1\npackages:"),
                         ("packages:", "x: " + "[" * 30 + "]" * 30 + "\npackages:"), ("packages:", "? [a]\n: b\npackages:"), ("packages:", "<<: {packages: {}}\npackages:"), ("packages:", "x: {\npackages:"), ("packages:", "x-y: &x\n  z: 1\n\npackages:"), ("    engines: {node: '>=10'}", "    <<: *x")):
            self.assertIn(old, text)
            with self.subTest(new=new), self.assertRaises(locks.Bad):
                locks.installs("pnpm", "x", text.replace(old, new, 1).encode())
        self.assertEqual(locks.installs("pnpm", "x", self.pnpm(*row("'@jsr/std__path@1.0.0'", "integrity: " + SUM)))[1], {"npm.jsr.io"})
        # Other ways to write the same in YAML: the real list is read, or none.
        lines = self.pnpm(*good).decode()
        for text in (lines.replace("packages:", "'packages': # x"), lines.replace("\n", "\r\n"), lines.replace("\n  ", "\n      "), lines.replace("engines: {node: '>=10'}", "deprecated: \"x\n\n          resolution: {}\"")):
            self.assertNotEqual(text, lines)
            self.assertEqual(locks.installs("pnpm", "x", text.encode()), ({"@x/a", "b"}, {"registry.npmjs.org", "npm.example"}))
        for old, new in ((b"packages:", b"# \xe2\x80\xa8packages:\npackages: {c@1: {}}"), (b"packages:", b"# x\rpackages:"), (b"packages:", b"# x\xc2\x85packages:"), (b"packages:", b"\tx: 1\npackages:"),
                         (b"lockfileVersion: '9.0'", b"lockfileVersion: '6.0'"), (b"lockfileVersion:", b"\xef\xbb\xbflockfileVersion:"), (b"importers:", b"--- # x\nimporters:")):
            data = self.pnpm(*good)
            self.assertNotEqual(data.replace(old, new), data)
            with self.subTest(new=new), self.assertRaises(locks.Bad):
                locks.installs("pnpm", "x", data.replace(old, new))

    def test_what_could_hide_in_a_lock_file_of_pnpm(self):
        """Each of these showed registry.npmjs.org only, or nothing at all, while pnpm fetched from elsewhere."""
        fine = "  a@1.0.0:\n    resolution: {integrity: %s}\n" % SUM
        away, git_ = "{integrity: %s, tarball: https://evil.example/h.tgz}" % SUM, "{type: git, repo: https://evil.example/h.git, commit: abc}"
        head = "lockfileVersion: '9.0'\n\n"
        shifted = head + "packages:\n\n     h@1.0.0:\n       resolution: %s\n\nsnapshots:\n\n     h@1.0.0: {}\n"
        self.assertEqual(locks.installs("pnpm", "x", (shifted % away).encode()), ({"h"}, {"evil.example"}))
        self.bad("pnpm", (shifted % git_).encode(), "h@1.0.0 has no sum")
        for text, words in ((head + "packages:\n\n" + fine + "\nsnapshots:\n\n     a@1.0.0: {}\n     h@1.0.0:\n       resolution: %s\n" % git_, "not listed among the snapshots"),
                            (head + "packages:\n\n" + fine + "    deprecated: x\r  h@1.0.0:\r    resolution: %s\n" % away, "a sign that is read in different ways"),
                            (head + "packages:\n\n" + fine + "    deprecated: \"x\n  b@1.0.0:\n    engines: y\"\n\nsnapshots:\n\n  a@1.0.0:\n      resolution: %s\n" % away, "not listed among the snapshots")):
            self.bad("pnpm", text.encode(), words)
        for text in (" registries:\n   default: https://evil.example\n", " configDependencies:\n   a: 1.0.0+sha512-x\n", "packages:\n  - web\n# note\rregistry: https://evil.example\n", "packages:\n  - web\n---\nregistry: x\n", "- registry\n", "? [a]\n: b\n"):
            with self.subTest(text=text), self.assertRaises(locks.Bad):
                locks.settings_of_pnpm("pnpm-workspace.yaml", text.encode())

    def test_settings_that_let_pnpm_fetch_from_elsewhere(self):
        for text in ("packages:\n  - web\n# note\n\ncatalog:\n  a: 1\noverrides:\n  registry: 1\n", "packages:\n- web\r\nsavePrefix: ''\r\n", "# nothing yet\n", "", " packages: [web]\n"):
            locks.settings_of_pnpm("pnpm-workspace.yaml", text.encode())
        locks.settings_of_pnpm("package.json", b'{"name": "x", "pnpm": {"overrides": {}}}')
        for text in ("configDependencies:\n  a: 1.0.0+sha512-x", "registry: https://x.example", "registries:\n  default: https://x.example", "useNodeVersion: 20.0.0", "pnpmfile: x.cjs", "'registry': https://x.example",
                     "'//x.example/:_authToken': x", "{registry: https://x.example}", "? registry\n: x", "<<: *x", "\ufeffregistry: x"):
            with self.subTest(text=text), self.assertRaisesRegex(locks.Bad, "for pnpm, and with that|^pnpm-workspace.yaml: "):
                locks.settings_of_pnpm("pnpm-workspace.yaml", ("packages:\n  - web\n" + text).encode())
        with self.assertRaisesRegex(locks.Bad, "sets configDependencies"):
            locks.settings_of_pnpm("web/package.json", b'{"pnpm": {"configDependencies": {}}}')
        for files in ({"pnpm-workspace.yaml": b"registry: https://x.example"}, {"package.json": b'{"pnpm": {"executionEnv": {}}}'}):
            with self.assertRaisesRegex(locks.Bad, "for pnpm"):
                locks.of_entry("pnpm", ["pnpm-lock.yaml"], {"pnpm-lock.yaml": b"lockfileVersion: '9.0'", **files})
        locks.of_entry("npm", ["package-lock.json"], {"package-lock.json": npm_lock().encode(), "package.json": b'{"pnpm": {"executionEnv": {}}}'})  # npm reads none of it
        self.assertRaisesRegex(locks.Bad, "no lock file for uv", locks.of_entry, "uv", ["package-lock.json"], {"package-lock.json": b""})

    def test_uv_and_pip(self):
        proof = "sha256:" + "a" * 64
        uv = lambda name, source, wheel: '[[package]]\nname = "%s"\nversion = "1"\nsource = { %s }\nwheels = [{ url = "https://files.pythonhosted.org/x.whl"%s }]\n' % (name, source, wheel)
        good = uv("a", 'registry = "https://pypi.org/simple"', ', hash = "%s"' % proof) + '[[package]]\nname = "own"\nversion = "1"\nsource = { editable = "." }\n'
        self.assertEqual(locks.installs("uv", "x", good.encode()), ({"a"}, {"pypi.org"}))
        self.bad("uv", (good + uv("b", 'registry = "https://pypi.org/simple"', "")).encode(), "b has no sum")
        for source in ('registry = "https://x.example/simple"', 'git = "https://x.example/b.git"', 'url = "https://x.example/b.whl"', 'path = "../b"'):
            self.bad("uv", (good + uv("b", source, ', hash = "%s"' % proof)).encode(), "b does not come from pypi.org")
        self.bad("uv", b"[[", "cannot be read")
        line = "a[x]==1.2 ; python_version < '3.13' \\\n    --hash=%s  # via b\r\n\n# note\nPyTest==8 --hash=%s\n" % (proof, proof)
        self.assertEqual(locks.installs("pip", "x", line.encode()), ({"a", "PyTest"}, {"pypi.org"}))
        begun = time.monotonic()
        self.bad("pip", ("a==1" + " " * 1_000_000 + "x").encode(), "NAME==VERSION")
        self.assertLess(time.monotonic() - begun, 5)
        for other in ("b==1", "b>=1 --hash=" + proof, "-r other.txt", "-e .", "--index-url https://x.example", "b @ https://x.example/b.whl --hash=" + proof):
            self.bad("pip", (line + other).encode(), "NAME==VERSION")

    def test_what_this_machine_lacks_is_said_with_the_way_to_get_it(self):
        for recipe, modules, words in (("uv", ("tomllib", "tomli"), "python3-tomli"), ("pnpm", ("yaml",), "python3-yaml")):
            self.assertIsNone(locks.lacks(recipe))
            with unittest.mock.patch.dict(sys.modules, dict.fromkeys(modules)):
                self.assertIn(words, locks.lacks(recipe))
                self.assertRaisesRegex(locks.Unread, "^x: .*" + words, locks.installs, recipe, "x", b"")
        self.assertIsNone(locks.lacks("mine"))


class PackagesTest(ProjectCase):
    """The yes to packages, the hosts of a build, and the renewal."""

    def setUp(self):
        super().setUp()
        for patch in (unittest.mock.patch.object(client, "LAYERS", self.root / "built"), unittest.mock.patch.dict(sys.modules, layer=layer)):
            patch.start()
            self.addCleanup(patch.stop)
        client.LAYERS.mkdir()
        self.entry()
        self.write("package.json", "{}")
        self.first = self.lock()

    def entry(self, config=None, **changes):
        self.configure({"web": {"repositories": ["octo/web"], "layer": {"recipe": "npm", "inputs": ["package-lock.json"], "reads": ["package.json"], **changes}}}, **(config or {}))

    def lock(self, main=True, **how):
        self.write("package-lock.json", npm_lock(**how))
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "packages")
        if main:
            git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        return git(self.repo, "rev-parse", "HEAD")

    def built(self, revision=None, answer=None, layer_there=True):
        """The hosts of a build, or why there was none. answer: what a person at a terminal types; layer_there: the PC takes it."""
        with unittest.mock.patch.object(layer, "build", return_value=(None, {"name": "web-1", "size": 0, "commit": "", "inputs": {}})) as build, working_in(self.repo), \
                unittest.mock.patch.multiple(client, say=lambda *_: None, at_a_terminal=lambda: answer is not None, ask=lambda _: answer), contextlib.redirect_stdout(io.StringIO()) as self.said:
            try:
                client.build_layer("web", revision)
            except client.Refused as reason:
                return str(reason)
        commit, inputs, hosts = build.call_args.args[4], build.call_args.args[6], build.call_args.args[11]
        if layer_there:
            (client.LAYERS / "web.json").write_text(json.dumps({"name": "web-1", "commit": commit, "inputs": inputs, "repository": "octo/web"}))
        return hosts

    def test_the_first_build_needs_a_yes_and_then_only_something_new_does(self):
        usual = ["nodejs.org", "registry.npmjs.org"]
        self.assertRegex(self.built(), "need a yes: there is no yes for them yet. Nothing was built. At a terminal: cd .* && pc-run --layer web --from " + self.first)
        self.assertIn("without a yes", self.built(answer="y"))
        self.assertIsNone(client.noted_yes("web"))
        self.assertEqual(self.built(answer="yes", layer_there=False), usual)
        self.assertIn("1 packages by npm from package-lock.json, out of registry.npmjs.org", self.said.getvalue())
        self.lock(version="1.0.1")
        self.assertIn("nothing was built from what it was about", self.built())
        self.assertEqual(self.built(answer="yes"), usual)
        third = self.lock(version="1.0.2")
        self.assertEqual(self.built(), usual)  # the same places: covered
        self.assertIn("commit %s is older than the one" % self.first[:9], self.built(self.first))
        self.assertEqual(self.built(third), usual)
        branch = self.lock(main=False, version="1.0.3")
        self.assertIn("commit %s is not on main" % branch[:9], self.built("HEAD"))
        self.lock(place="npm.example", version="1.0.4")
        self.assertIn("from another place: npm.example", self.built())
        self.assertEqual(self.built(answer="yes"), ["nodejs.org", "npm.example"])
        self.entry(reads=[])
        self.assertIn('the "layer" of the entry changed', self.built())

    def test_a_lock_file_without_sums_is_refused_with_the_way_out(self):
        self.lock(integrity="")
        self.assertRegex(self.built(answer="yes"), "package-lock.json: a has no sum. When it has to be so, a recipe of your own")

    def test_a_lock_file_that_would_be_installed_unseen_is_refused(self):
        (self.repo / "docs").mkdir()
        self.write("docs/package-lock.json", npm_lock(integrity=""))
        self.lock(version="1.0.1")
        self.entry(reads=["package.json", "docs/package-lock.json"])
        self.assertIn('docs/package-lock.json is a lock file too, and only in "reads"', self.built(answer="yes"))
        self.entry(inputs=["package-lock.json", "docs/package-lock.json"])
        self.assertIn("docs/package-lock.json: a has no sum", self.built(answer="yes"))
        self.write("npm-shrinkwrap.json", npm_lock(integrity=""))
        self.lock(version="1.0.2")
        self.entry(reads=["package.json", "npm-shrinkwrap.json"])
        self.assertIn("npm-shrinkwrap.json would count instead of", self.built(answer="yes"))

    def test_an_entry_with_the_name_of_a_recipe_uses_that_recipe_with_all_its_rules(self):
        self.configure({"npm": {"repositories": ["octo/web"], "layer": {"inputs": ["package-lock.json"], "reads": ["package.json"]}}})
        self.assertEqual(client.environments()["npm"]["layer"]["recipe"], "npm")
        with working_in(self.repo), unittest.mock.patch.object(layer, "build", side_effect=AssertionError("built")), unittest.mock.patch.multiple(client, say=lambda *_: None, at_a_terminal=lambda: False):
            self.assertRaisesRegex(client.Refused, "need a yes", client.build_layer, "npm", None)
        with self.assertRaisesRegex(client.Refused, 'needs "mounts"'):
            client.environments({"pnpm": {"layer": {"inputs": ["pnpm-lock.yaml"]}}})

    def test_a_yes_holds_for_the_recipe_that_it_was_given_for(self):
        (self.config / "layers").mkdir()
        (self.config / "layers/mine.sh").write_text("#")
        self.built(answer="yes")
        self.lock(version="2.0.0")
        self.entry(recipe="mine")
        self.assertEqual(self.round(), [])  # nobody looks at what a recipe of one's own fetches, so it is never built unasked
        self.assertIsNone(self.built())
        self.assertIsNone(client.noted_yes("web"))
        self.entry()
        self.assertIn("there is no yes for them yet", self.built())

    def test_a_file_of_ones_own_in_place_of_a_recipe_is_never_renewed(self):
        self.built(answer="yes")
        commit = self.lock(version="2.0.0")
        (self.config / "layers").mkdir()
        for name in ("npm.sh", "common.sh"):
            (self.config / "layers" / name).write_text("#")
            self.assertEqual(self.round(), [], name)
            (self.config / "layers" / name).unlink()
        self.assertEqual(self.round(), ["--layer web --from " + commit])

    def test_a_recipe_of_ones_own_reaches_what_its_entry_names(self):
        (self.config / "layers").mkdir()
        (self.config / "layers/mine.sh").write_text("#")
        self.entry(recipe="mine")
        self.assertIsNone(self.built())
        self.entry(recipe="mine", hosts=["crates.io"])
        self.assertEqual(self.built(), ["crates.io"])
        self.entry({"build_proxy": "http://proxy.home:3128"}, recipe="mine")
        self.assertIn('needs "hosts"', self.built())
        self.entry(hosts=["crates.io"])
        self.assertIn('"hosts" is for a recipe of your own', self.built())

    def test_only_one_command_writes_packages_at_a_time(self):
        order = []

        def other():
            with client.only_one():
                order.append("second")
        with unittest.mock.patch.object(client, "say"), client.only_one():
            thread = threading.Thread(target=other)
            thread.start()
            time.sleep(0.3)
            order.append("first")
        thread.join(10)
        self.assertEqual(order, ["first", "second"])

    def round(self, code=0, says="pc-run: done", now=1000.0, refresh=None):
        """One --renew, with a stand-in for the program that it calls. Returns how that was called."""
        (self.root / "calls").unlink(missing_ok=True)
        (self.root / "fake").write_text("#!/bin/sh\necho \"$*\" >>%s/calls\necho '%s'\nexit %d\n" % (self.root, says, code))
        (self.root / "fake").chmod(0o755)
        clock = types.SimpleNamespace(**dict(vars(time), time=lambda: now))
        with unittest.mock.patch.multiple(client, PROGRAM=[str(self.root / "fake")], fetch_main=lambda _: None, say=lambda *_: None, time=clock, refresh=refresh or (lambda: None), PAUSE=self.root / "none",
                                          host=lambda *_: {"status": "ok"}, shared_connection=lambda: [], seed_facts=lambda: {"layers": {"web": {"name": "web-1"}}}):
            client.renew()
        return (self.root / "calls").read_text().splitlines() if (self.root / "calls").exists() else []

    def test_a_renewal_builds_only_what_changed_on_main_and_waits_after_a_failure(self):
        self.assertEqual(self.round(), [])  # there is no yes
        self.built(answer="yes")
        self.assertEqual(self.round(), [])
        self.lock(main=False, version="2.0.0")
        self.assertEqual(self.round(), [])  # not on main
        commit = self.lock(version="3.0.0")
        call = ["--layer web --from " + commit]
        self.assertEqual(self.round(75, "pc-run: the PC is off", 1000), call)
        self.assertEqual(client.renewals()["web"]["why"], "the PC is off")
        self.assertEqual(self.round(now=1000 + 1700), [])
        self.assertEqual(self.round(75, "pc-run: the PC is off", 1000 + 1900), call)
        self.assertEqual(self.round(now=1000 + 1900 + 3600), [])
        self.assertEqual(self.round(now=1000 + 1900 + 6 * 3600 + 60), call)
        self.assertEqual(client.renewals(), {})
        self.assertEqual(self.round(75, "pc-run: x", 1000), call)
        other = self.lock(version="3.0.1")
        self.assertEqual(self.round(now=1001), ["--layer web --from " + other])  # another commit is another try
        shutil.move(self.repo, self.root / "away")
        self.assertEqual(self.round(), [])
        self.assertIn("is gone", client.renewals()["web"]["why"])

    def test_a_renewal_tells_the_guest_only_of_new_packages_and_waits_for_a_pause(self):
        self.built(answer="yes")
        done = []
        self.round(refresh=lambda: done.append(1))
        self.assertEqual(done, [])
        known = json.loads((client.LAYERS / "web.json").read_text())
        (client.LAYERS / "web.json").write_text(json.dumps({**known, "name": "web-2"}))
        self.round(refresh=lambda: done.append(1))
        self.assertEqual(done, [1])
        self.lock(version="2.0.0")
        with unittest.mock.patch.object(client, "paused", lambda: (0, 99, "why")), unittest.mock.patch.object(client, "pause_line", lambda _: ""):
            self.assertEqual(self.round(), [])
        self.configure()  # one with a base
        self.assertRaisesRegex(client.Refused, "entry with a base", self.round)

    def test_a_renewal_fetches_main_only_and_from_nobody_who_asks(self):
        there = self.root / "there"
        subprocess.run(["git", "clone", "-q", str(self.repo), str(there)], check=True, capture_output=True)
        git(there, "branch", "-m", "trunk")
        clone = self.root / "clone"
        git(self.root, "clone", "-q", "-b", "trunk", str(there), str(clone))
        self.assertRaises(client.NotUsed, client.fetch_main, self.root)
        for name in ("new.txt", "newer.txt"):
            (there / name).write_text(name)
            git(there, "add", "-A")
            git(there, "commit", "-qm", name)
        git(there, "branch", "another")
        head = git(clone, "rev-parse", "HEAD")
        client.fetch_main(clone)  # by origin/HEAD, as this project has no main
        self.assertEqual(git(clone, "rev-parse", "refs/remotes/origin/trunk"), git(there, "rev-parse", "HEAD"))
        self.assertEqual(git(clone, "rev-parse", "HEAD"), head)
        self.assertNotIn("another", git(clone, "branch", "-r"))
        there.rename(self.root / "elsewhere")
        self.assertRaisesRegex(client.NotUsed, "cannot fetch trunk", client.fetch_main, clone)


class LayerTest(Case):
    def build(self, calls, child, output=b"", size="5"):
        child.stdout = io.BytesIO(output)
        with unittest.mock.patch.object(layer, "docker", lambda *args, **options: calls.append(args) or size), \
                unittest.mock.patch.object(layer, "build_image", lambda *_: "image"), \
                unittest.mock.patch.object(layer.subprocess, "run", lambda argv, **options: calls.append(tuple(argv[1:]))), \
                unittest.mock.patch.object(layer.subprocess, "Popen", lambda *args, **options: child):
            (self.root / "in.tar").write_bytes(b"")
            layer.packages("app", "npm", self.root / "in.tar", self.root / "log", "/home/runner", {"registry.npmjs.org"})

    def test_the_build_sees_no_folder_no_secret_and_no_socket_of_this_server(self):
        calls = []
        self.build(calls, unittest.mock.Mock(**{"wait.return_value": 0}))
        create = next(call for call in calls if call[0] == "create")
        name = create[create.index("--name") + 1]
        # The clock inside goes on when the program out here is gone, and Docker keeps no output of its own.
        self.assertEqual(create[-6:], ("timeout", "-k", "10", "3600", "bash", "/in/recipe/npm.sh"))
        self.assertNotIn(("network", "create", name), calls)
        for flag, value in (("--user", "61000:61000"), ("--cap-drop", "ALL"), ("--security-opt", "no-new-privileges"), ("--memory", layer.MEMORY), ("--log-driver", "none"),
                            ("--network", "none"), ("--mount", "type=bind,src=%s,dst=/door,readonly" % (self.root / "door"))):
            self.assertEqual(create[create.index(flag) + 1], value)
        self.assertFalse({"-v", "--volume", "--privileged", "--env-file"} & set(create))
        self.assertEqual(create.count("--mount"), 1)
        self.assertEqual({item.split("=")[0] for flag, item in zip(create, create[1:]) if flag == "--env"}, {"RECIPE_JOBS", *door.VARIABLES})

    def test_a_build_ends_in_time_and_does_not_fill_the_disk(self):
        for limit, text in (("BUILD_SECONDS", "min"), ("BUILD_DISK", "GB")):
            calls, child = [], unittest.mock.Mock(**{"wait.side_effect": [subprocess.TimeoutExpired("docker", 1), 0]})
            with unittest.mock.patch.object(layer, limit, -1), self.assertRaises(layer.Failed) as failed:
                self.build(calls, child)
            self.assertIn(text, str(failed.exception))
            self.assertEqual([call[:2] for call in calls[-2:]], [("rm", "-f"), ("network", "rm")])

    def test_what_a_recipe_writes_has_limits_also_at_its_end(self):
        with self.assertRaises(layer.Failed) as failed:  # it ended before anybody looked
            self.build(calls := [], unittest.mock.Mock(**{"wait.return_value": 0}), size=str(layer.BUILD_DISK + 1))
        self.assertIn("GB", str(failed.exception))
        self.assertEqual([call[:2] for call in calls[-2:]], [("rm", "-f"), ("network", "rm")])
        output = b"".join(b"line %d\n" % number for number in range(100000))
        with unittest.mock.patch.object(layer, "BUILD_LOG", 200000), self.assertRaises(layer.Failed) as failed:
            self.build([], unittest.mock.Mock(**{"wait.return_value": 1}), output)
        kept = (self.root / "log").read_bytes()
        self.assertLessEqual(len(kept), 200000)
        self.assertTrue(kept.startswith(b"[the output before this is not kept]\n") and output.endswith(kept.split(b"\n", 1)[1]))
        self.assertTrue(str(failed.exception).endswith("line 99999\n"))

    def test_a_build_that_was_refused_a_place_names_it_and_one_without_a_way_out_says_why(self):
        real = door.opened

        @contextlib.contextmanager
        def opened(*words):
            with real(*words) as way:
                way.refused.append("evil.example (not among the agreed places)")
                yield way
        for code, words in ((1, "closed for builds: evil.example \\(not among"), (door.UNREACHED, "could not use the socket in .*SELinux")):
            with unittest.mock.patch.object(door, "opened", opened), self.assertRaisesRegex(layer.Failed, "(?s)" + words):
                self.build([], unittest.mock.Mock(**{"wait.return_value": code}))
        with unittest.mock.patch.object(door, "opened", side_effect=OSError("AF_UNIX path too long")), self.assertRaisesRegex(layer.Failed, "layer_folder"):
            self.build([], unittest.mock.Mock(**{"wait.return_value": 0}))

    def test_the_hosts_of_a_recipe_are_those_that_it_fetches_from(self):
        for name, hosts in locks.OF_RECIPE.items():
            named = set(re.findall(r"https://([a-z0-9.-]+)", "\n".join(line for file in (name + ".sh", "common.sh") for line in (HERE / "layers" / file).read_text().splitlines())))
            self.assertLessEqual(named - ({"nodejs.org"} if name in ("uv", "pip") else set()), hosts, name)
        self.assertEqual(set(locks.OF_RECIPE), set(client.RECIPES))
        self.assertEqual(locks.way_out("npm", ["a.example", ""]), {"a.example", "nodejs.org"})

    def test_a_killed_builds_container_goes_and_a_running_ones_stays(self):
        gone = subprocess.Popen(["true"])
        gone.wait()
        names = ["pc-run-layer-shop-%d" % gone.pid, "pc-run-layer-shop-%d" % os.getpid(), "pc-run-layer-shop-x-%d" % gone.pid]
        for asked in ("ps", "network"):
            with unittest.mock.patch.object(layer, "docker", lambda *args: "\n".join(names) if args[0] == asked else ""), \
                    unittest.mock.patch.object(layer, "drop") as drop:
                layer.clear_up("shop")
                drop.assert_called_once_with(names[0])

    def test_packages_cannot_add_to_the_image_or_lead_a_mount_elsewhere(self):
        def listing(*entries):  # as unsquashfs -lln prints it
            lines = ["%s 1000/1000   3 2026-01-01 10:00 squashfs-root%s" % (kind, name) for kind, name in (
                ("drwx------", ""), ("drwx------", "/base.git"), ("drwx------", "/home"), ("-rw-------", "/layer.json"), ("drwx------", "/root"), *entries)]
            return unittest.mock.patch.object(layer.subprocess, "run", lambda *args, **options: types.SimpleNamespace(stdout="\n".join(lines).encode()))
        with listing(("drwx------", "/root/opt/env"), ("lrwxrwxrwx", "/root/opt/env/node -> /etc"), ("-rw-------", "/home/layer.json")):
            layer.check_image("x", ["/opt/env"])
        for entry in (("-rw-------", "/layer.json_1"), ("drwx------", "/base.git_1"), ("lrwxrwxrwx", "/etc -> /etc"),
                      ("lrwxrwxrwx", "/root/opt/env -> /srv"), ("lrwxrwxrwx", "/root/opt -> /srv")):
            with listing(entry), self.assertRaises(layer.Failed):
                layer.check_image("x", ["/opt/env"])

    def test_a_file_that_goes_while_docker_counts_ends_no_build(self):
        asked = []

        def docker(*args, **_):
            asked.append(args[0])
            if len(asked) <= failing:
                raise layer.Failed("lstat: no such file or directory")
            return "7"

        with unittest.mock.patch.multiple(layer, docker=docker, COUNT_SECONDS=0):
            failing = 4
            self.assertEqual((layer.written("c"), len(asked)), (7, 5))
            asked, failing = [], 99  # a build that keeps Docker from counting has no limit, so it ends
            self.assertRaises(layer.Failed, layer.written, "c")
            self.assertEqual(len(asked), 5)

    def test_packing_ends_in_time(self):
        real, made = subprocess.Popen, []
        start = lambda argv, **options: made.append(real(["sleep", "50"], **options)) or made[-1]
        began = time.monotonic()
        with unittest.mock.patch.object(layer.subprocess, "Popen", start), unittest.mock.patch.object(layer, "PACK_SECONDS", 0.2), \
                self.assertRaises(layer.Failed) as failed:
            layer.squash("c", self.root, self.root / "x.vhd")
        self.assertIn("min", str(failed.exception))
        self.assertLess(time.monotonic() - began, 20)
        self.assertEqual([child.returncode for child in made], [-9, -9])

    def test_the_folder_of_a_build_is_closed(self):
        work = self.root / "layers/app"
        work.mkdir(parents=True)
        work.chmod(0o755)
        with unittest.mock.patch.object(layer, "write_inputs", side_effect=layer.Failed("stop")), self.assertRaises(layer.Failed):
            layer.build("app", "npm", work, "t", "c", b"", {}, [], "/home/runner")
        self.assertEqual(work.stat().st_mode & 0o777, 0o700)

    def test_pip_takes_only_pinned_wheels(self):
        (self.root / "python").write_text('#!/bin/sh\necho pip "$@"\nfor last; do :; done\ncat "$last"\n')
        (self.root / "python").chmod(0o755)

        def wheels(text):
            (self.root / "r.txt").write_text(text)
            return subprocess.run(["bash", "-c", '. "$1"; wheels "$2" "$3"; env | grep ^PIP_', "x", str(HERE / "layers/common.sh"),
                                   str(self.root / "python"), str(self.root / "r.txt")], capture_output=True, text=True, env={"PATH": os.environ["PATH"], "HOME": "/x"})

        proof = "--hash=sha256:" + "a1" * 32
        done = wheels("# made by a tool\na==1.2 %s\nb-c[x]==2.0+cu ; python_version < '3.13' \\\n    %s \\\n    %s\n    # via a\n" % ((proof,) * 3))
        self.assertEqual((done.returncode, "--require-hashes --only-binary :all:" in done.stdout, "PIP_REQUIRE_HASHES=1" in done.stdout), (0, True, True), done.stderr)
        self.assertIn("\na==1.2 %s\nb-c[x]==2.0+cu ; python_version < '3.13'" % proof, done.stdout)  # what was checked, and no comment
        self.assertNotIn("#", done.stdout.split("PIP_")[0])
        done = wheels("# note\f--no-binary :all:\r\na==1 %s # x\v--pre\r\n" % proof)
        self.assertEqual((done.returncode, [word for word in ("no-binary", "--pre", "note") if word in done.stdout]), (0, []), done.stderr)
        for line in ("# note \\\n--no-binary :all:", "a==1 %s\f--no-binary=a" % proof, "a==1 %s\r--no-binary=a" % proof, "-r==other.txt " + proof,
                     "-e==1 " + proof, "_a==1 " + proof, "./a " + proof, "a @ https://x.invalid/a.tar.gz " + proof, "git+https://x.invalid/a", "-e .", "--no-binary :all:", "-r other.txt",
                     "a==1", "a>=1 " + proof, "a==1 ; x --config-settings=y " + proof, "a==1 \\\n--no-binary=a " + proof, "https://x.invalid/a.whl"):
            done = wheels("b==1 %s\n%s\n" % (proof, line))
            self.assertEqual((done.returncode, done.stdout), (1, ""), line)

    def setUp(self):
        super().setUp()
        (self.config / "layers").mkdir()
        for name in ("app.sh", "app-requirements.txt", "else.sh"):
            (self.config / "layers" / name).write_text("#\n")

    def test_the_recipe_of_the_installation_counts_and_one_has_to_be_there(self):
        with self.assertRaises(layer.Failed) as failed:
            layer.recipe_files("web")
        self.assertIn("npm, pip, pnpm, uv", str(failed.exception))
        self.assertEqual(set(client.RECIPES), {"npm", "pip", "pnpm", "uv"})
        for name in client.RECIPES:
            self.assertEqual([path.parent for path in layer.recipe_files(name)], [HERE / "layers"] * 3)
        (self.config / "layers/npm.sh").write_text("# mine")
        self.assertIn(self.config / "layers/npm.sh", layer.recipe_files("npm"))
        self.assertEqual({path.name: path.parent for path in layer.recipe_files("example")},
                         {name: HERE / "layers" for name in ("Dockerfile", "common.sh", "example.sh")})
        (self.config / "layers/Dockerfile").write_text("FROM x\n")
        self.assertIn(self.config / "layers/Dockerfile", layer.recipe_files("example"))

    def test_the_image_of_the_build_is_named_by_its_content(self):
        self.assertRegex((HERE / "layers/Dockerfile").read_text(), r"(?m)^FROM ubuntu:24\.04@sha256:[0-9a-f]{64}$")

    def recipe(self, name, files, named=None):
        """Runs a recipe that comes with pc-run, its folders below a temporary one, with stand-ins for what it downloads. named: the files
        that the entry names one by one, else all. Returns its exit code and output, and a folder with "out", what it handed over."""
        place = Path(tempfile.mkdtemp(dir=self.root))
        for folder in ("tmp", "out", "opt/env", "home", "in/project", "recipe", "bin"):
            (place / folder).mkdir(parents=True)
        for path, text in files.items():
            (place / "in/project" / path).parent.mkdir(parents=True, exist_ok=True)
            (place / "in/project" / path).write_text(text)
        (place / "in/named").write_text("".join(path + "\0" for path in (files if named is None else named)))
        for file in ("common.sh", name + ".sh"):
            text = re.sub(r"(?<![\w$/.])/(in/project|in/named|opt/env|out|tmp)\b", r"%s/\1" % place, (HERE / "layers" / file).read_text())
            (place / "recipe" / file).write_text(text)
        with open(place / "recipe/common.sh", "a") as common:
            common.write('get() { [[ $3 =~ ^[0-9a-f]{64}$ ]] && cp "%s/pnpm.tgz" "$1"; }\nfetch_node() { mkdir -p "$2/bin"; }\n' % place)
        with tarfile.open(place / "pnpm.tgz", "w:gz") as tar:
            tar.addfile(entry := tarfile.TarInfo("package/bin/pnpm.cjs"), io.BytesIO(b""))
        install = 'echo "$(basename "$0") $*" >>%s/ran; echo "$npm_config_allow_git $npm_config_ignore_scripts" >>%s/set; mkdir -p node_modules; [ ! -e fail ] || { echo no such package >&2; exit 1; }; ls -A >node_modules/found' % (place, place)
        python = "\n".join(('case "$2" in venv) mkdir -p "$3/bin"; cp "$0" "$3/bin/python";;',
                            'pip) for last; do :; done; cat "$last" >>%s/pip; ! grep -q ^uv== "$last" || cp %s/bin/uv "$(dirname "$0")/uv";; esac' % (place, place)))
        uv = 'echo "$*" >>%s/ran; for last; do :; done; { printf "a==1 --hash=sha256:%s\\n"; [ ! -e sources ] || cat sources; } >"$last"' % (place, "a" * 64)
        for program, text in (("npm", install), ("node", install), ("python3", python), ("uv", uv)):
            (place / "bin" / program).write_text("#!/bin/sh\n%s\n" % text)
            (place / "bin" / program).chmod(0o755)
        done = subprocess.run(["bash", str(place / "recipe" / (name + ".sh"))], capture_output=True, text=True, timeout=60,
                              env={"PATH": "%s:%s" % (place / "bin", os.environ["PATH"]), "HOME": str(place / "home")})
        return done.returncode, done.stdout + done.stderr, place

    def handed(self, place):
        return {str(path.relative_to(place / "out")) for path in (place / "out").rglob("*") if path.is_file()}

    def test_the_recipes_for_node_leave_packages_and_no_file_of_the_project(self):
        files = {"package.json": "{}", "packages/a b/package.json": "{}", "tools/package.json": "{}", "patches/x.patch": ""}
        code, text, place = self.recipe("npm", {**files, "package-lock.json": "{}", "tools/package-lock.json": "{}"})
        self.assertEqual(code, 0, text)
        self.assertEqual(self.handed(place), {"home/project/node_modules/found", "home/project/tools/node_modules/found"})
        self.assertEqual(sorted(path.name for path in (place / "out/home/project").iterdir()), ["node_modules", "tools"])
        self.assertIn("package.json", (place / "out/home/project/node_modules/found").read_text())
        self.assertEqual((place / "ran").read_text(), "npm ci --loglevel=error\n" * 2)
        self.assertEqual((place / "set").read_text(), "none true\n" * 2)
        code, text, place = self.recipe("npm", {**files, "package-lock.json": "{}", "fail": ""})
        self.assertTrue(code and "no such package" in text, text)
        for name in ("npm", "pnpm"):  # an entry with a wrong name in "inputs" would give a layer without packages
            code, text, place = self.recipe(name, files)
            self.assertTrue(code and "is among" in text and not (place / "ran").exists(), text)
        lock = "lockfileVersion: '9.0'\n"
        code, text, place = self.recipe("pnpm", {**files, "pnpm-lock.yaml": lock})
        self.assertEqual(code, 0, text)
        self.assertEqual(self.handed(place), {"home/project/node_modules/found", "root%s/opt/env/bin/pnpm" % place, "root%s/opt/env/pnpm/bin/pnpm.cjs" % place})
        self.assertRegex((place / "ran").read_text(), r"^node \S+/pnpm.cjs install --frozen-lockfile --ignore-scripts --ignore-pnpmfile --config.manage-package-manager-versions=false ")
        # Only a pnpmfile that the entry gives, beside its own lock file, runs.
        code, text, place = self.recipe("pnpm", {**files, "pnpm-lock.yaml": lock, ".pnpmfile.cjs": "", "tools/pnpm-lock.yaml": lock})
        self.assertEqual(code, 0, text)
        self.assertEqual(sorted("--ignore-pnpmfile" in line for line in (place / "ran").read_text().splitlines()), [False, True])
        code, text, place = self.recipe("pnpm", {**files, "pnpm-lock.yaml": "lockfileVersion: '6.0'\n"})
        self.assertTrue(code and "not of version 9.0" in text and not (place / "ran").exists(), text)

    def test_a_file_that_only_lies_in_a_folder_of_the_entry_starts_nothing(self):
        lock, line = "lockfileVersion: '9.0'\n", "--hash=sha256:" + "b" * 64
        trap = {"patches/x/pnpm-lock.yaml": lock, "patches/x/.pnpmfile.cjs": "", ".pnpmfile.cjs": ""}
        code, text, place = self.recipe("pnpm", {"pnpm-lock.yaml": lock, **trap}, ["pnpm-lock.yaml"])
        self.assertEqual(code, 0, text)
        self.assertEqual(["--ignore-pnpmfile" in row for row in (place / "ran").read_text().splitlines()], [True])
        code, text, place = self.recipe("npm", {"package-lock.json": "{}", "patches/x/package-lock.json": "{}"}, ["package-lock.json"])
        self.assertEqual((code, (place / "ran").read_text()), (0, "npm ci --loglevel=error\n"), text)
        code, text, place = self.recipe("pip", {"a.txt": "b==2 " + line, "patches/x.txt": "c==2 " + line}, ["a.txt"])
        self.assertEqual((code, (place / "pip").read_text().split()[0], "c==2" in (place / "pip").read_text()), (0, "b==2", False), text)
        code, text, place = self.recipe("uv", {"app/uv.lock": "", "patches/uv.lock": ""}, ["app/uv.lock"])
        self.assertEqual(code, 0, text)
        for name, file in (("npm", "package-lock.json"), ("pnpm", "pnpm-lock.yaml"), ("pip", "a.txt"), ("uv", "uv.lock")):
            code, text, place = self.recipe(name, {"patches/" + file: lock}, [])
            self.assertTrue(code and 'among the "inputs"' in text, text)

    def test_the_recipes_for_python_install_only_what_has_a_hash(self):
        line = "b==2 --hash=sha256:%s" % ("b" * 64)
        code, text, place = self.recipe("pip", {"requirements.txt": line, "more/dev.txt": line.replace("b==", "c==")})
        self.assertEqual(code, 0, text)
        self.assertEqual(sorted(item[:4] for item in (place / "pip").read_text().splitlines()), ["b==2", "c==2"])
        self.assertEqual(self.handed(place), {"root%s/opt/env/venv/bin/python" % place})
        for files, words in (({"requirements.txt": "b==2"}, "not NAME==VERSION"), ({"lock": line}, "no .txt file"), ({"a.txt": "\n"}, "no .txt file")):
            code, text, place = self.recipe("pip", files)
            self.assertTrue(code and words in text and not (place / "pip").exists(), text)
        code, text, place = self.recipe("uv", {"app/uv.lock": "", "app/pyproject.toml": ""})
        self.assertEqual(code, 0, text)
        self.assertEqual([item[:4] for item in (place / "pip").read_text().splitlines()], ["uv==", "a==1"])
        self.assertIn("--frozen --no-emit-workspace", (place / "ran").read_text())
        self.assertEqual(self.handed(place), {"root%s/opt/env/venv/bin/python" % place})
        code, text, place = self.recipe("uv", {"uv.lock": "", "sources": "x @ git+https://x.invalid/a"})
        self.assertTrue(code and "not NAME==VERSION" in text, text)
        self.assertTrue(self.recipe("uv", {"uv.lock": "", "a/uv.lock": ""})[0])

    def test_the_container_gets_the_recipe_and_the_named_files_only(self):
        layer.write_inputs(self.root / "in.tar", "app", [("a/lock", "100644", b"x"), ("a/run", "100755", b"y")], ["a/lock"])
        with tarfile.open(self.root / "in.tar") as tar:
            self.assertEqual({entry.name: entry.mode for entry in tar if entry.name.startswith("project/")},
                             {"project/a/lock": 0o644, "project/a/run": 0o755})
            self.assertEqual(tar.extractfile("named").read(), b"a/lock\0")
            self.assertEqual({name for name in tar.getnames() if name.startswith("recipe/")},
                             {"recipe/" + name for name in ("Dockerfile", "common.sh", "app.sh", "app-requirements.txt")})

    @unittest.skipUnless(shutil.which("mksquashfs") and shutil.which("unsquashfs"), "squashfs-tools are missing")
    def test_a_package_cannot_put_its_own_main_or_facts_into_the_layer(self):
        own, target, real = self.root / "own", self.root / "x.vhd", subprocess.Popen
        (own / "base.git").mkdir(parents=True)
        (own / "base.git/HEAD").write_text("ours")
        (own / "layer.json").write_text("ours")
        for number, extra in enumerate(((), ("base.git/HEAD",), ("layer.json",), ("other/x",), ("home\nx",))):
            out = self.root / str(number)
            for name in ("home/a", "root/opt/env/b", *extra):
                (out / name).parent.mkdir(parents=True, exist_ok=True)
                (out / name).write_text("theirs")
            target.unlink(missing_ok=True)
            start = lambda argv, **options: real(["tar", "-c", "-C", str(out), "."] if argv[0] == "docker" else argv, **options)
            with unittest.mock.patch.object(layer.subprocess, "Popen", start):
                if extra:
                    with self.subTest(extra), self.assertRaises(layer.Failed):
                        layer.squash("container", own, target)
                    continue
                layer.squash("container", own, target)
            for name, text in (("base.git/HEAD", "ours"), ("layer.json", "ours"), ("home/a", "theirs"), ("root/opt/env/b", "theirs")):
                self.assertEqual(subprocess.run(["unsquashfs", "-cat", str(target), name], capture_output=True, text=True).stdout, text)

    def test_a_link_in_the_packages_leads_a_job_nowhere_else(self):
        packages = self.root / "sdc"
        (packages / "root/opt/env").mkdir(parents=True)
        (packages / "home").mkdir()
        environment = {"layer": {"mounts": ["/opt/env"]}}
        self.assertEqual(agent.package_folders(packages, environment), ([packages / "home"], ["%s/root/opt/env:/opt/env" % packages]))
        for name in ("root/opt/env", "root/opt", "home"):
            real, aside = packages / name, packages / "aside"
            real.rename(aside)
            real.symlink_to(aside)
            self.assertRaises(agent.Refused, agent.package_folders, packages, environment)
            real.unlink()
            aside.rename(real)

    def test_a_build_that_fails_leaves_no_main_here(self):
        dropped, work = [], self.root / "work"
        with unittest.mock.patch.multiple(layer, packages=lambda *_: "container", drop=dropped.append, squash=unittest.mock.DEFAULT), \
                unittest.mock.patch.object(layer.subprocess, "run"):
            def packing(container, own, target):
                self.assertTrue((own / "layer.json").exists())
                raise layer.Failed("full")
            layer.squash.side_effect = packing
            layer.subprocess.run.side_effect = lambda *_, **__: (work / "own").mkdir(exist_ok=True)
            self.assertRaises(layer.Failed, layer.build, "app", "app", work, "t", "c", b"", {}, [], "/home/runner")
        self.assertEqual((dropped, (work / "own").exists()), (["container"], False))

    def test_a_changed_recipe_or_lock_file_makes_another_layer(self):
        one = layer.fingerprint("app", {"a": "1"})
        self.assertNotEqual(one, layer.fingerprint("app", {"a": "2"}))
        with unittest.mock.patch.object(layer, "recipe_files", lambda environment: [HERE / "layers/common.sh"]):
            self.assertNotEqual(one, layer.fingerprint("app", {"a": "1"}))

    def test_the_footer_is_a_fixed_vhd(self):
        image = self.root / "x.vhd"
        image.write_bytes(b"hsqs" + b"\1" * 3_000_000)
        layer.add_footer(image)
        data = image.read_bytes()
        self.assertEqual(len(data), 3 * 1024**2 + 512)
        footer = data[-512:]
        self.assertEqual((footer[:8], footer[60:64]), (b"conectix", b"\0\0\0\2"))
        self.assertEqual([int.from_bytes(footer[at:at + 8], "big") for at in (40, 48)], [3 * 1024**2] * 2)
        self.assertEqual(int.from_bytes(footer[64:68], "big"), ~sum(footer[:64] + footer[68:]) & 0xFFFFFFFF)

    def test_a_job_reads_its_own_projects_packages_only(self):
        guest = agent.Guest({"slots": 1, "quick_slots": 0, "processors": 4, "cpu_alone": [4, 2], "environments": {**{name: {"layer": {"mounts": []}} for name in ("app", "other")}, "plain": {}},
                             "layers": {"app": {"tree": "a" * 40}}})
        guest.layers = {"app": self.root / "sdc"}
        stores = {}
        with unittest.mock.patch.object(agent, "Store", lambda path, below=None: stores.setdefault(path.name, below)):
            guest.store({"environment": "app", "project": "d" * 16})
            guest.store({"environment": "plain", "project": "d" * 16})
            self.assertRaises(agent.Refused, guest.store, {"environment": "other", "project": "d" * 16})
        below = stores["d" * 16 + "-app.git"]
        self.assertEqual((below.paths(), below.recent()), ([self.root / "sdc/base.git"], ["a" * 40]))
        self.assertIsNone(stores["d" * 16 + ".git"])


class JobTest(Case):
    GOOD = {"environment": "web", "command": "true", "owner": "x", "head": "a" * 40, "base": "b" * 40, "tree": "c" * 40, "project": "d" * 16}

    def test_a_job_names_the_chat_that_sent_it(self):
        """By a hash, the same in all worktrees of the chat and for its helpers. Where nobody names one, the worktree is a chat by itself."""
        for env, known in (({}, False), ({"PC_RUN_CHAT": ""}, False), ({"CLAUDE_CODE_SESSION_ID": "s"}, True), ({"CODEX_THREAD_ID": "s"}, True),
                           ({"PC_RUN_CHAT": "s", "CLAUDE_CODE_SESSION_ID": "other"}, True)):
            with self.subTest(env), unittest.mock.patch.dict(os.environ, {name: env.get(name, "") for name in client.CHATS}):
                self.assertEqual(client.chat(), {"chat": hashlib.sha256(b"s").hexdigest()[:16]} if known else {})
                self.assertEqual(agent.parse_job(json.dumps({**self.GOOD, **client.chat()}), {"web": {}})["chat"], client.chat().get("chat", "x"))

    def test_a_command_that_is_stopped_after_a_minute_is_short_from_the_first_time_on(self):
        for minutes, last, quick in ((1, None, True), (1, [75, 300, 1.0], True), (2, None, False), (2, [30, 300, 1.0], True), (2, [75, 300, 1.0], False)):
            with self.subTest(minutes=minutes, last=last):
                self.assertIs(agent.parse_job(json.dumps({**self.GOOD, "minutes": minutes, "last": last}), {"web": {}})["quick"], quick)

    def test_only_a_well_formed_job_is_accepted(self):
        parsed = agent.parse_job(json.dumps(self.GOOD), {"web": {}})
        self.assertEqual((parsed["folder"], parsed["minutes"], parsed["get"], parsed["urgent"]), (".", 15, [], ""))
        self.assertEqual(agent.parse_job(json.dumps({**self.GOOD, "urgent": "a\x1b\u202eb\u0436"}), {"web": {}})["urgent"], "a  b\u0436")
        # Every client sees the reason, and with tray_port every program on the PC. Words after "password" stay: it is a sentence.
        for way in ("urgent", "first"):
            self.assertEqual(agent.parse_job(json.dumps({**self.GOOD, way: "the password reset, key %s" % ("a1B2" * 9)}), {"web": {}})[way], "the password reset, key ...")
        for change in ({"environment": "other"}, {"tree": "HEAD"}, {"project": "../base"}, {"folder": "../x"}, {"folder": "/etc"}, {"get": ["/etc"]},
                       {"get": ["a/../../b"]}, {"minutes": 0}, {"minutes": True}, {"minutes": 61}, {"waited": -1}, {"waited": "9"}, {"env": {"A=B": "x"}},
                       {"command": ""}, {"command": "a\0b"}, {"urgent": "x" * 81}, {"urgent": 1}, {"chat": ""}, {"chat": 1}, {"chat": "../x"}):
            with self.subTest(change), self.assertRaises(agent.Refused):
                agent.parse_job(json.dumps({**self.GOOD, **change}), {"web": {}})

    def test_other_packages_are_refused_exactly_when_the_pin_changes(self):
        wanted = {**client.DEPENDENCIES, "ignore": {"package.json": ["exports"]}}
        git(self.root, "init", "-q")
        (self.root / "a").mkdir()

        def tree(text, mode=0o644):
            for path in self.root.glob("a/*"):
                path.unlink()
            if text is not None:
                (self.root / "a/package.json").write_text(text)
                (self.root / "a/package.json").chmod(mode)
            (self.root / "a/x.ts").write_text(str(text))
            git(self.root, "add", "-A")
            return git(self.root, "write-tree")

        class Store:
            git = staticmethod(lambda *args: subprocess.run(["git", *args], cwd=self.root, check=True, stdout=subprocess.PIPE).stdout)

        before = '{"name": "a", "exports": {"./x": "./x.ts"}}'
        cases = [(before, 0o644), (before, 0o755), (None, 0o644), ('{"name": "a"}', 0o644), ('{"name": "a", "exports": "y"}', 0o644),
                 ('{"name": "b"}', 0o644), ('{"name": "a", "bin": "x"}', 0o644), ('{"name": "a", "name": "a"}', 0o644), ("{", 0o644),
                 ('{"name": "a", "exports": "%s"}' % ("x" * agent.MAX_PACKAGE), 0o644)]
        guest = types.SimpleNamespace(base={"tree": tree(before)}, settings={"environments": {"web": {"dependencies": wanted}}})
        guest.same_packages = lambda *args: agent.Guest.same_packages(guest, *args)
        answers = []
        for text, mode in cases:
            job = {"tree": tree(text, mode), "old_dependencies": False, "environment": "web"}
            try:
                agent.Guest.check_dependencies(guest, job, Store)
                answers.append(True)
            except agent.Refused:
                answers.append(False)
            pins = [client.dependencies(Store, side, wanted) for side in (job["tree"], guest.base["tree"])]
            self.assertEqual(answers[-1], pins[0] == pins[1], text)
        self.assertEqual(answers, [True, False, False, True, True, False, False, False, False, False])
        asked = []
        store = types.SimpleNamespace(git=lambda *args: asked.append(args) or Store.git(*args))
        self.assertFalse(guest.same_packages(store, "a/package.json", tree(cases[-1][0]), wanted["ignore"]))
        huge = git(self.root, "rev-parse", ":a/package.json")
        self.assertNotIn(("cat-file", "blob", huge), asked)  # its size is known before it is read

    def test_the_sandbox_closes_the_network_the_channel_and_the_store(self):
        class Layer:
            home, folder = Path("/x/home"), Path("/x")

        class Store:
            paths = staticmethod(lambda: [Path("/srv/pc-run/stores/mine.git"), Path("/srv/pc-run/stores/base.git")])

        argv = agent.sandbox(Layer, "pcjob-1", "echo '$HOME'; id", {"A": "b"}, "apps", 1, "1G", Store)
        properties = dict(item.removeprefix("--property=").split("=", 1) for item in argv if item.startswith("--property="))
        self.assertEqual(properties["PrivateNetwork"], "true")
        self.assertNotIn("VSOCK", properties["RestrictAddressFamilies"])
        self.assertEqual(properties["SystemCallArchitectures"], "native")
        self.assertEqual(properties["SystemCallFilter"], "~io_uring_setup io_uring_enter io_uring_register @keyring")
        self.assertEqual(properties["BindReadOnlyPaths"], "/srv/pc-run/stores/mine.git /srv/pc-run/stores/base.git")
        self.assertEqual(properties["ProtectSystem"], "strict")
        self.assertIn("/srv %s:ro " % agent.SEED, properties["TemporaryFileSystem"])
        self.assertEqual(properties["MemorySwapMax"], "0")
        self.assertEqual(properties["CPUWeight"], "100")
        # Every other job's command and variables lie there, and a unit without a name of its own has them as its name.
        for path in ("/run/systemd/transient", "/run/snapd.socket", "/run/snapd-snap.socket"):
            self.assertIn("-" + path, properties["InaccessiblePaths"].split())
        self.assertEqual(properties["ReadOnlyPaths"], "/run")
        self.assertTrue([item for item in argv[:argv.index("/usr/bin/unshare")] if item.startswith("--description=")])
        inner = argv[argv.index("/bin/sh"):]
        self.assertIn("--no-new-privs", inner[2])
        self.assertTrue(inner[2].startswith("/usr/bin/mount -t devpts -o newinstance,"))
        self.assertEqual(inner[3:6], ["job", "-C", "/home/runner/work/apps"])
        self.assertEqual(inner[-8:], ["A=b", "bash", "--noprofile", "--norc", "-o", "pipefail", "-c", "echo '$HOME'; id"])
        argv = agent.sandbox(Layer, "pcjob-1", "id", {}, ".", 1, "1G", Store, "project", ["/srv/pc-run/layers/sdc/root/opt/env:/opt/env"])
        self.assertTrue([item for item in argv if item.endswith("base.git /srv/pc-run/layers/sdc/root/opt/env:/opt/env")])

    def test_a_failure_shows_through_a_pipe_and_a_closed_pipe_is_named(self):
        layer, store = types.SimpleNamespace(home=self.root, folder=self.root), types.SimpleNamespace(paths=lambda: [])
        for command, code in (("false | tail -1", 1), ("true | tail -1", 0), ("yes | head -1", 141), ("set +o pipefail; yes | head -1", 0)):
            argv = agent.sandbox(layer, "pcjob-1", command, {}, ".", 1, "1G", store)
            self.assertIn("--property=IgnoreSIGPIPE=false", argv)  # systemd's own way hides the 141
            done = subprocess.run(argv[argv.index("bash"):], stdout=subprocess.DEVNULL)
            self.assertEqual(done.returncode, code, command)
        options = types.SimpleNamespace(pictures=None, verbose=False, started=time.monotonic())
        for code, told in ((141, True), (1, False)):
            said = []
            with unittest.mock.patch.object(client, "say", said.append):
                end = {"code": code, "times": {"command": 1.0, "queue": 0.0}, "memory_mb": 1}
                self.assertEqual(client.finish(end, None, options, self.root, {"get": []}, 0, {"started": 1}), code)
            self.assertEqual("a reader such as head closed the pipe early" in said[-1], told)
        self.assertIn("set +o pipefail;", client.__doc__)

    def test_a_jobs_variables_reach_nothing_that_still_runs_as_root(self):
        class Layer:
            home, folder = Path("/x/home"), Path("/x")

        class Store:
            paths = staticmethod(lambda: [])

        env = {"PATH": "%s:/usr/bin:/bin" % self.root, "LD_PRELOAD": "/evil.so", "TEXT": "a 'b' $c -S"}
        argv = agent.sandbox(Layer, "pcjob-1", "echo $PC", env, ".", 1, "1G", Store)
        self.assertEqual([item for item in argv if item.startswith("--setenv")], [])
        inner = argv[argv.index("/bin/sh"):]
        for name in env:  # each only behind the shell's own words, as an argument of env
            self.assertGreater([item.startswith(name + "=") for item in inner].index(True), 4)
        # The real shell line, with a setpriv and a mount in the job's PATH, and stand-ins that only start what they are given.
        for name, text in (("setpriv", "touch %s/taken" % self.root), ("mount", "touch %s/taken" % self.root), ("mounted", "pwd >%s/seen" % self.root),
                           ("dropped", 'pwd >>%s/seen; while [ "$1" != -- ]; do shift; done; shift; exec "$@"' % self.root)):
            (self.root / name).write_text("#!/bin/sh\n%s\n" % text)
            (self.root / name).chmod(0o755)
        self.assertIn("&& /usr/bin/setpriv ", inner[2])
        for program, stand_in in (("setpriv", "dropped"), ("mount", "mounted")):
            inner[2] = inner[2].replace("/usr/bin/" + program, str(self.root / stand_in))
        inner[5], inner[-1] = str(self.root), 'printf "%s|" "$PATH" "$TEXT" "$PWD"; exit 7'
        inner = [item for item in inner if not item.startswith("LD_PRELOAD=")]
        done = subprocess.run(inner, cwd="/", env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout), (7, "%s|%s|%s|" % (env["PATH"], env["TEXT"], self.root)))
        self.assertFalse((self.root / "taken").exists())
        self.assertEqual((self.root / "seen").read_text(), "/\n/\n")  # the job's folder too comes only after setpriv

    def test_a_crash_in_a_job_starts_no_program_as_root(self):
        lines = (HERE / "launch.sh").read_text().splitlines()
        off = [lines.index("systemctl stop apport.service"), lines.index("echo core >/proc/sys/kernel/core_pattern")]
        self.assertEqual(off, sorted(off))  # the last word is ours, whatever apport writes there when it stops
        self.assertLess(off[1], next(index for index, line in enumerate(lines) if "/agent.py" in line))

    def test_a_job_that_is_only_just_starting_is_stopped_too(self):
        """The unit appears a moment after systemd-run was started; before that systemctl finds nothing to kill."""
        (self.root / "systemctl").write_text('#!/bin/sh\ntest -e "%(r)s/unit" || exit 5\nkill -KILL $(cat "%(r)s/unit")\n' % {"r": self.root})
        (self.root / "systemctl").chmod(0o755)
        child = subprocess.Popen(["/bin/sh", "-c", 'sleep 0.5; echo $$ >"%(r)s/new"; mv "%(r)s/new" "%(r)s/unit"; exec sleep 30' % {"r": self.root}],
                                 start_new_session=True)
        self.addCleanup(child.wait)
        started = time.monotonic()
        with unittest.mock.patch.dict(os.environ, {"PATH": "%s:%s" % (self.root, os.environ["PATH"])}):
            agent.stop("pcjob-1", child)
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue((self.root / "unit").exists())

    def test_a_wrong_value_in_the_projects_own_file_is_refused_by_name(self):
        repo = self.root / "repo"
        git(self.root, "init", "-q", "repo")
        git(repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        for key, value in (("env", []), ("env", "A=1"), ("env", {"A": 1}), ("env", {"A": None}), ("env", {"A B": "x"}), ("env", {"A": "a\0b"}),
                           ("prepare", ["x"]), ("prepare", 1), ("environment", ["web"]), ("environment", 5)):
            (repo / ".pc-run.json").write_text(json.dumps({key: value}))
            done = subprocess.run([str(HERE / "pc-run"), "true"], cwd=repo, capture_output=True, text=True, timeout=30,
                                  env={"PATH": os.environ["PATH"], "HOME": str(self.root)})
            with self.subTest(key=key, value=value):
                self.assertEqual((done.returncode, '"%s"' % key in done.stderr), (78, True), done.stderr)
        (repo / ".pc-run.json").write_text(json.dumps({"env": {"A": "two\nlines"}, "prepare": "make"}))
        self.assertEqual(client.configuration(repo)["env"], {"A": "two\nlines"})

    KEY = "4b" * 32

    def agent_and(self, client_side, **settings):
        """The real agent at one end of a connection, client_side(socket) at the other. Returns what that gives back."""
        guest = agent.Guest({"slots": 1, "quick_slots": 0, "processors": 4, "cpu_alone": [4, 2], "version": "v1", "key": self.KEY, "environments": {}, **settings})
        guest.ready.set()
        guest.fault = settings.get("fault")
        here, there = socket.socketpair()
        with unittest.mock.patch.object(guest, "take") as take, unittest.mock.patch.object(guest, "share") as share:
            thread = threading.Thread(target=guest.handle, args=(here,))
            thread.start()
            try:
                found = client_side(there)
            finally:
                there.close()
                thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual((guest.unproven, guest.queue.connections), (0, 0))
        return found, take.call_count, share.call_count, guest.queue.draining is not None

    def as_client(self, sock, *frames, key=None):
        """The real client over this socket instead of ssh."""
        (self.root / "seed").mkdir(exist_ok=True)
        (self.root / "seed/key").write_text(key or self.KEY)
        with unittest.mock.patch.object(client, "SEED", self.root / "seed"), unittest.mock.patch.object(client.subprocess, "Popen", lambda *_, **__: types.SimpleNamespace(
                stdin=sock.makefile("wb"), stdout=sock.makefile("rb"), kill=lambda: sock.shutdown(socket.SHUT_RDWR), wait=lambda: 0)):
            guest = client.Guest([])
            version = guest.hello(5)
            for kind, data in frames:
                guest.send(kind, data)
            try:
                return version, guest.receive()
            except client.Lost:
                return version, None

    def by_hand(self, role, *frames, key=None, answer=None):
        def talk(sock):
            peer, ours = agent.Peer(sock), "0" * 64
            peer.send(b"C", ours.encode())
            hello = json.loads(peer.receive()[1])
            peer.send(b"A", (answer(hello) if answer else agent.proof(key or self.KEY, role, ours, hello["nonce"], hello["version"])).encode())
            try:
                for kind, data in frames:
                    peer.send(kind, data)
                return hello, peer.receive()
            except agent.Gone:
                return hello, None
        return talk

    def test_only_who_has_the_key_starts_jobs_or_sees_them(self):
        found, jobs, _, _ = self.agent_and(lambda sock: self.as_client(sock, (b"L", b"")))
        self.assertEqual((found[0], json.loads(found[1][1])["running"], jobs), ("v1", [], 0))
        self.assertEqual(self.agent_and(lambda sock: self.as_client(sock, (b"J", b"{}")))[1], 1)
        self.assertTrue(self.agent_and(lambda sock: self.as_client(sock, (b"D", b"")))[3])
        fault, _, _, _ = self.agent_and(lambda sock: self.as_client(sock, (b"J", b"{}")), fault="broken")
        self.assertEqual(json.loads(fault[1][1])["refused"], "broken")
        orders = [(b"J", b"{}"), (b"L", b""), (b"D", b""), (b"B", b"\2\0")]
        with unittest.mock.patch.object(agent, "turn_off", side_effect=AssertionError("turned off")):
            for order in orders:
                for talk in (self.by_hand("client", order, key="5c" * 32), self.by_hand("agent", order), self.by_hand("client", order, answer=lambda hello: hello["proof"]),
                             self.by_hand("client", order, answer=lambda hello: ""), self.by_hand("client", order, answer=lambda hello: self.KEY)):
                    (hello, answer), *effects = self.agent_and(talk, fault="secret fault")
                    self.assertEqual((set(hello), answer, effects), ({"version", "nonce", "proof"}, None, [0, 0, False]), order)
            # The way before this one, the key itself, is closed.
            for first in (b"K", *(order[0] for order in orders)):
                def old(sock):
                    peer = agent.Peer(sock)
                    try:
                        peer.send(first, self.KEY.encode())
                        peer.send(b"L")
                        return peer.receive()
                    except agent.Gone:
                        return None
                self.assertEqual(self.agent_and(old), (None, 0, 0, False))
            # The relay may only tell about the PC, and only the relay may.
            self.assertEqual(self.agent_and(self.by_hand("relay", (b"B", b"\1\5")))[1:], (0, 1, False))
            for order in orders[:3]:
                self.assertEqual(self.agent_and(self.by_hand("relay", order))[1:], (0, 0, False))
            self.assertEqual(self.agent_and(self.by_hand("client", (b"B", b"\2\0")))[1:], (0, 0, False))
        # It hears what a program without the key may show, and only when it asks for that.
        self.assertIsNone(self.agent_and(self.by_hand("relay", (b"B", b"\0\5\0\0")))[0][1])
        kind, told = self.agent_and(self.by_hand("relay", (b"B", b"\0\5\0\1")))[0][1]
        self.assertEqual((kind, set(json.loads(told))), (b"L", {"boot", "slots", "processors", "for_new", "why", "memory_for_jobs_mb", "memory_mb", "jobs", "ended"}))

    def test_a_connection_without_the_key_ends_soon_and_there_are_few(self):
        with unittest.mock.patch.object(agent, "UNPROVEN_SECONDS", 0.2):
            clock = time.monotonic()
            for start in (b"", b"C\0\0\0\x40", b"C\0\0\0\x40" + b"0" * 64):
                def silent(sock):
                    sock.sendall(start)
                    sock.settimeout(4)
                    while sock.recv(4096):
                        pass
                self.agent_and(silent)
            self.assertLess(time.monotonic() - clock, 3)
        with unittest.mock.patch.object(agent, "UNPROVEN", 0):
            self.assertEqual(self.agent_and(lambda sock: sock.recv(1))[0], b"")

    def test_who_took_the_port_learns_nothing_and_is_not_believed(self):
        def impostor(answer):
            here, there = socket.socketpair()
            got = []

            def serve():
                peer = agent.Peer(there)
                got.append(peer.receive())
                kind, data = answer(got[0][1].decode())
                peer.send(kind, data)
                try:
                    while True:
                        got.append(peer.receive())
                except agent.Gone:
                    pass
            thread = threading.Thread(target=serve)
            thread.start()
            try:
                with self.assertRaises(client.NotUsed) as refused:
                    self.as_client(here)
            finally:
                here.shutdown(socket.SHUT_RDWR)
                thread.join(5)
                here.close()
                there.close()
            self.assertNotIn("evil", str(refused.exception))
            self.assertEqual([kind for kind, _ in got], [b"C"])  # a random value and nothing after it
            self.assertNotIn(self.KEY, str(got))

        nonce, whole = "1" * 64, lambda **found: json.dumps(found).encode()
        impostor(lambda ours: (b"X", whole(code=75, refused="evil")))
        impostor(lambda ours: (b"H", whole(version="evil")))
        impostor(lambda ours: (b"H", b"evil"))
        impostor(lambda ours: (b"H", b"[]"))
        impostor(lambda ours: (b"H", whole(version="evil", nonce=nonce, proof=7)))
        impostor(lambda ours: (b"H", whole(version="evil", nonce=nonce, proof=agent.proof("5c" * 32, "agent", ours, nonce, "evil"))))
        for role, *said in (("client", nonce, "evil"), ("agent", nonce, "other"), ("agent", "2" * 64, "evil")):  # a true proof of something else
            impostor(lambda ours: (b"H", whole(version="evil", nonce=nonce, proof=agent.proof(self.KEY, role, ours, *said))))
        self.assertEqual(client.proof("k", "agent", "a", "b"), agent.proof("k", "agent", "a", "b"))

    def test_a_second_and_a_third_project_need_an_entry_and_a_recipe(self):
        self.configure({"web": {"repositories": ["octo/web"]}, "s3-tools": {"repositories": ["gitlab.com/Team/sub/tools"], "layer": {"inputs": ["go.sum"]}},
                        "own": {"repositories": ["git.example.org/me/own"]}})
        for number, (origin, name) in enumerate((
                ("https://github.com/octo/web", "web"), ("https://gitlab.com/team/sub/tools.git", "s3-tools"), ("git@gitlab.com:team/sub/tools.git", "s3-tools"),
                ("ssh://git@git.example.org:2222/me/own.git", "own"), ("https://git.example.org/octo/web", None), ("https://gitlab.com/octo/web.git", None),
                ("http://github.com/octo/web", None), ("https://github.com/gitlab.com/team/sub/tools", None), ("https://gitlab.com/team/../sub/tools", None))):
            repo = self.root / ("repo%d" % number)
            git(self.root, "init", "-q", repo.name)
            git(repo, "remote", "add", "origin", origin)
            self.assertEqual(client.environment_of(repo), name, origin)
        (self.config / "layers").mkdir()
        (self.config / "layers/s3-tools.sh").write_text("#\n")
        self.assertTrue(layer.recipe_files("s3-tools"))
        # The name also passes the filter on the PC.
        pattern = re.search(r"-cmatch '\\A(\[a-z\].*?)\\z'", (HERE / "host.ps1").read_text()).group(1)
        self.assertRegex("s3-tools-" + "a" * 16, r"\A%s\Z" % pattern)
        # Work that belongs on the PC is every project's whose packages are there.
        for layers, there in (({}, False), ({"s3-tools": {}}, True)):
            with unittest.mock.patch.object(client, "seed_facts", lambda: {"layers": layers}):
                self.assertEqual(client.belongs_on_pc(["vitest"], str(self.root / "repo1")), there)

    def test_only_a_repository_approved_here_may_use_the_pc(self):
        repo = self.root / "repo"
        git(self.root, "init", "-q", "repo")
        for origin, name in ((None, ""), ("https://github.com/octo/panel.git", "octo/panel"),
                             ("https://evil.example/octo/web.git", "evil.example/octo/web"), ("/home/x/octo/web", ""),
                             ("https://github.com/x/web", "x/web")):
            if origin:
                git(repo, "config", "remote.origin.url", origin)
            self.assertEqual(client.repository(repo), name)
            for own in ({}, {"environment": "web"}, {"environment": "plain"}):  # a repository cannot approve itself
                (repo / ".pc-run.json").write_text(json.dumps(own))
                with self.assertRaises(client.Refused) as refused:
                    client.configuration(repo)
                self.assertIn("no approved environment", str(refused.exception))
                self.assertIsNone(client.environment_of(repo))
        done = subprocess.run([str(HERE / "pc-run"), "true"], cwd=repo, capture_output=True, timeout=30,
                              env={"PATH": os.environ["PATH"], "HOME": str(self.root)})
        self.assertEqual((done.returncode, b"Nothing was sent" in done.stderr), (78, True), done.stderr)
        git(self.root, "init", "-q", "web")
        git(self.root / "web", "remote", "add", "origin", "https://github.com/octo/web.git")
        done = subprocess.run([str(HERE / "pc-run"), "true"], cwd=repo, capture_output=True, timeout=30,
                              env={"PATH": os.environ["PATH"], "HOME": str(self.root),
                                   "GIT_DIR": str(self.root / "web/.git")})  # as inside a git hook of the approved one
        self.assertEqual((done.returncode, b"no approved environment" in done.stderr), (78, True), done.stderr)
        (repo / ".pc-run.json").unlink()
        for origin in ("https://github.com/octo/web.git", "git@github.com:octo/web.git",
                       "ssh://git@github.com/OCTO/web"):
            git(repo, "config", "remote.origin.url", origin)
            self.assertEqual(client.configuration(repo)["environment"], "web")
        (repo / ".pc-run.json").write_text('{"environment": "plain"}')
        self.assertRaises(client.Refused, client.configuration, repo)

    def test_a_branch_cannot_free_a_file_that_looks_secret(self):
        repo = self.root / "repo"
        git(self.root, "init", "-q", "repo")
        git(repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        approved = ENVIRONMENTS["web"]["send"]
        self.assertEqual(client.configuration(repo)["send"], approved)
        (repo / ".pc-run.json").write_text('{"send": ["*", ".env"]}')
        self.assertEqual(client.configuration(repo)["send"], approved)
        done = subprocess.run([str(HERE / "pc-run"), "true"], cwd=repo, capture_output=True, text=True, timeout=30,
                              env={"PATH": os.environ["PATH"], "HOME": str(self.root)})
        self.assertEqual(done.stderr.count("is ignored"), 1, done.stderr)
        (repo / ".pc-run.json").write_text(json.dumps({"prepare": "login " + "ghp_" + "aB3" * 12}))
        done = subprocess.run([str(HERE / "pc-run"), "true"], cwd=repo, capture_output=True, text=True, timeout=30,
                              env={"PATH": os.environ["PATH"], "HOME": str(self.root)})
        self.assertEqual((done.returncode, "holds a key or token" in done.stderr), (78, True), done.stderr)

    # One command that wants a guest: a process of its own, with the real client and a PC made of files. The PC's PowerShell
    # is a line in "runs", a copy one in "uploads"; "free" there says that it has room.
    COMMAND = """
import os, sys
from pathlib import Path
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
sys.dont_write_bytecode = True
loader = SourceFileLoader("pc_run", sys.argv[1])
client = module_from_spec(spec_from_loader("pc_run", loader))
loader.exec_module(client)
root = Path(os.environ["PC_ROOT"])
client.SEED, client.CONFIG, client.say = root, root / ".config/pc-run", lambda *_: None
client.owner_pause, client.shared_connection = lambda *_: None, lambda: []

class Guest:
    outdated, close = False, lambda self: None

    def __init__(self, _):
        self.there = (root / "up").exists()

    def hello(self, _):
        if not self.there:
            raise client.Lost
        return "v2"

client.Guest = Guest
try:
    client.connect("plain", {}).close()
    print("connected")
except client.NotUsed as reason:
    print(reason)
"""

    def commands(self, count, *there):
        """What so many commands at once are told, how often the PC ran our script, and how often it got the start image."""
        for name in ("runs", "uploads", "free", "image", "up"):
            (self.root / name).unlink(missing_ok=True)
        shutil.rmtree(self.root / "cache", ignore_errors=True)
        for name in there:
            (self.root / name).touch()
        (self.root / "seed.json").write_text('{"version": "v2", "ids": {}, "layers": {}}')
        (self.root / "ssh").write_text(
            """#!/bin/bash
cd "$PC_ROOT"
echo run >>runs; echo PC-RUN-BEGIN; sleep 0.7
if [ ! -e image ]; then echo 'PC-RUN {"status": "seed"}'; elif [ -e free ]; then touch up; echo 'PC-RUN {"status": "running", "started": true}'
else echo 'PC-RUN {"status": "hold"}'; fi
""")
        (self.root / "scp").write_text('#!/bin/bash\ncd "$PC_ROOT"; echo upload >>uploads; sleep 1; touch image\n')
        for name in ("ssh", "scp"):
            (self.root / name).chmod(0o755)
        env = {**os.environ, "PATH": "%s:%s" % (self.root, os.environ["PATH"]), "PC_ROOT": str(self.root), "XDG_RUNTIME_DIR": str(self.root),
               "XDG_CACHE_HOME": str(self.root / "cache")}
        started = [subprocess.Popen([sys.executable, "-I", "-c", self.COMMAND, str(HERE / "pc-run")], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                   for _ in range(count)]
        told = [child.communicate(timeout=60)[0].strip() for child in started]
        lines = lambda name: len((self.root / name).read_text().splitlines()) if (self.root / name).exists() else 0
        return set(told), lines("runs"), lines("uploads")

    def test_of_all_commands_that_find_no_guest_one_asks_the_pc_and_all_take_its_answer(self):
        for count in (2, 20):
            with self.subTest("no room", count=count):
                self.assertEqual(self.commands(count, "image"), ({"another virtual machine that goes first takes the PC's memory now"}, 1, 0))
            with self.subTest("room, and the start image is new", count=count):
                self.assertEqual(self.commands(count, "free"), ({"connected"}, 2, 2))

    def once(self, asked, since=None, urgent=False, version="v", fails=None):
        """start_once of one command, which looked for a guest later than any answer here; asked counts who really went to the PC."""
        def start_guest(*_):
            asked.append(version)
            if fails:
                raise fails
        with unittest.mock.patch.multiple(client, quiet=lambda *_: 0, start_guest=start_guest, say=lambda *_: None), \
                unittest.mock.patch.dict(client.os.environ, {"XDG_CACHE_HOME": str(self.root)}):
            try:
                client.start_once([], version, since or time.time() + 60, urgent)
            except client.NotUsed as reason:
                return str(reason), reason.full, reason.minutes

    def test_no_command_takes_an_old_answer_for_a_new_state(self):
        asked, now = [], time.time()
        hold = client.NotUsed("no room", full=True, minutes=7)
        answer = lambda: next(self.root.glob("pc-run/start-*.json"))
        age = lambda seconds: answer().write_text(json.dumps({**json.loads(answer().read_text()), "at": time.time() - seconds}))
        self.assertEqual(self.once(asked, fails=hold), ("no room", True, 7))
        self.assertEqual((self.once(asked, now + 60), len(asked)), (("no room", True, 7), 1))  # it came a moment ago
        self.assertEqual((self.once(asked, now + 60, urgent=True), len(asked)), (None, 2))  # an urgent one asks for itself
        self.once(asked, fails=hold)
        self.assertEqual((self.once(asked, now + 60, version="w"), len(asked)), (None, len(asked)))
        self.assertEqual(asked[-1], "w")  # other packages, another start image
        asked.clear()
        self.assertIsNone(self.once(asked, now + 60))  # that guest is gone again
        self.assertEqual(len(asked), 1)
        self.assertIsNone(self.once(asked, now - 60))  # it started after this one had looked
        self.assertEqual(len(asked), 1)
        self.once(asked, now + 60, fails=hold)
        age(9)
        self.assertEqual((self.once(asked, now + 60) or [""])[0], "no room")
        self.assertEqual(len(asked), 2)
        for seconds in (10, -60):  # too old; and from a clock that was set back
            age(seconds)
            before = len(asked)
            self.assertEqual((self.once(asked, now + 60, fails=hold)[0], len(asked)), ("no room", before + 1))
        answer().write_text("[broken")
        self.assertIsNone(self.once(asked, now + 60))

    def test_a_command_that_dies_or_hangs_while_it_starts_the_guest_holds_nobody_up(self):
        self.once([])
        place = next(self.root.glob("pc-run/start-*.lock"))
        script = "import fcntl, sys, time; lock = open(sys.argv[1], 'a+'); fcntl.flock(lock, fcntl.LOCK_EX); lock.truncate(0); lock.write(str(time.time() + float(sys.argv[2]))); lock.flush(); print(flush=True); time.sleep(60)"
        for seconds, ends in ((600, True), (1, False)):
            with self.subTest(dies=ends):
                holder = subprocess.Popen([sys.executable, "-c", script, str(place), str(seconds)], stdout=subprocess.PIPE)
                self.addCleanup(holder.stdout.close)
                self.addCleanup(holder.wait)
                self.addCleanup(holder.kill)
                holder.stdout.readline()
                asked, started = [], time.monotonic()
                waits = threading.Thread(target=self.once, args=(asked, time.time()))
                waits.start()
                time.sleep(0.6)
                self.assertEqual(asked, [])
                if ends:
                    holder.kill()
                waits.join(20)
                self.assertEqual(len(asked), 1)
                self.assertLess(time.monotonic() - started, 10)
                self.once(asked)  # the lock works again, also when the first one still hangs
                self.assertEqual(len(asked), 2)

    def test_a_guest_starts_also_for_who_may_write_only_in_the_runtime_folder(self):
        with unittest.mock.patch.multiple(client, cache_folder=lambda: Path("/proc/nothing"), runtime=lambda: self.root):
            place = client.start_place()
            self.assertEqual(place.parent, self.root)
            next(client.start_lock(place)).close()
            self.assertIsNone(client.last_refusal())

    def test_the_guest_hears_something_while_a_large_snapshot_is_packed(self):
        """It hangs up after five minutes without a word."""
        guest = unittest.mock.Mock(outdated=False)
        guest.receive.side_effect = [(b"N", b'{"have": []}'), client.Lost()]
        looks = [types.SimpleNamespace(done=set())] * 2 + [types.SimpleNamespace(done={1})]
        with unittest.mock.patch.multiple(client, connect=lambda *_: guest, leave_queue_at_pause=lambda *_: None, say=lambda *_: None), \
                unittest.mock.patch.object(client.concurrent.futures, "wait", side_effect=looks), self.assertRaises(client.Lost):
            client.run_job(types.SimpleNamespace(pictures=None), self.root, unittest.mock.Mock(pack=lambda *_: b"abc"),
                           {"environment": "web", "layer": None, "get": [], "clock": 0}, {"started": 0})
        self.assertEqual([call.args[1:] for call in guest.send.call_args_list if call.args[0] == b"P"], [(), (), (b"abc",)])
        self.assertLess(client.PACK_SECONDS, agent.SILENCE)

    def test_a_pause_begins_in_time_and_always_ends(self):
        with unittest.mock.patch.object(client, "PAUSE", self.root / "c/pause.json"), \
                unittest.mock.patch.object(client, "say", lambda *_: None):
            self.assertIsNone(client.planned_pause())
            client.main(["--pause", "40", "network", "measurement"])
            start, end, reason = client.paused()
            self.assertEqual((round(end - start), reason), (2400, "network measurement"))
            client.main(["--resume"])
            self.assertIsNone(client.planned_pause())
            soon = time.time() - 60
            client.main(["--pause", "60", "--at", time.strftime("%H:%M", time.localtime(soon)), "x"])  # tomorrow
            self.assertIsNone(client.paused())
            self.assertTrue(82000 < client.planned_pause()[0] - time.time() < 90100)
            for wrong in (["--pause", "61", "x"], ["--pause", "0", "x"], ["--pause", "5"], ["--pause", "5", "--at", "24:00", "x"]):
                self.assertRaises(client.Refused, client.main, wrong)
            now = time.time()
            for text in ("[", "{}", json.dumps([now - 9, now - 1, "over"]), json.dumps([now, now + 9000, "too long"])):
                client.PAUSE.write_text(text)
                self.assertIsNone(client.paused(), text)

    def test_a_waiting_job_leaves_at_a_pause_and_a_running_one_stays(self):
        now = time.time()
        with unittest.mock.patch.object(client, "PAUSE", self.root / "pause.json"):
            client.PAUSE.write_text(json.dumps([now, now + 60, "x"]))
            for started in (False, True):
                child = subprocess.Popen(["sleep", "30"])
                state = {"started": started, "over": False}
                thread = threading.Thread(target=client.leave_queue_at_pause, args=(types.SimpleNamespace(child=child), state))
                thread.start()
                time.sleep(0.3)
                self.assertEqual(child.poll() is None, started)
                state["over"] = True
                thread.join(5)
                child.kill()
                child.wait()

    def test_a_job_that_is_cut_off_again_and_again_gives_up(self):
        """A neighbour may want the guest's memory every few minutes, for as long as it has work."""
        git(self.root, "init", "-q")
        clock, starts = [1000.0], []

        def cut_off(options, top, snapshot, job, tries):
            tries["started"] += 1
            starts.append(clock[0])
            self.assertLess(len(starts), 20)
            clock[0] += 1200
            raise client.NotUsed("a neighbour takes the memory", full=True)

        options = types.SimpleNamespace(env=[], pictures=None, get=[], minutes=15, old_deps=False, wait=None, verbose=False, urgent="", first="")
        shot = types.SimpleNamespace(left_out=set(), names=set(), new=[], unknown=[], no_way_back=lambda *_, **__: "", ignored_paths=list, tree="a", head="b", base="c")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        with unittest.mock.patch.multiple(client, run_job=cut_off, quiet_warm=lambda: None, say=lambda *_: None, PAUSE=self.root / "none",
                                          snapshot_of=lambda *_: shot, configuration=lambda top: {"environment": "web", "send": [], "ignored": False, "layer": None}), \
                unittest.mock.patch.object(client.time, "monotonic", lambda: clock[0]), \
                unittest.mock.patch.object(client.time, "sleep", lambda seconds: None):
            self.assertRaises(client.NotUsed, client.run, options, "true")
        self.assertEqual(len(starts), 6)

    def test_only_an_off_or_full_pc_is_worth_waiting_for(self):
        """--wait 20 for a step that is missing would only cost 20 minutes, and so would the advice to do it."""
        git(self.root, "init", "-q")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        shot = types.SimpleNamespace(left_out=set(), names=set(), new=[], unknown=[], no_way_back=lambda *_, **__: "", ignored_paths=list, tree="a", head="b", base="c")
        clock, tried = [0.0], []

        def refused(error):
            def run_job(*_):
                tried.append(clock[0])
                raise error
            return run_job
        for error, again in ((client.NotUsed("x", lasting=True), False), (client.NotUsed("x", off=True), True), (client.NotUsed("x"), True)):
            tried.clear()
            options = types.SimpleNamespace(env=[], pictures=None, get=[], minutes=15, old_deps=False, wait=20, verbose=False, urgent="", first="")
            with unittest.mock.patch.multiple(client, run_job=refused(error), quiet_warm=lambda: None, say=lambda *_: None, PAUSE=self.root / "none", snapshot_of=lambda *_: shot,
                                              configuration=lambda top: {"environment": "web", "send": [], "ignored": False, "layer": None}), \
                    unittest.mock.patch.object(client.time, "monotonic", lambda: clock[0]), \
                    unittest.mock.patch.object(client.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)), self.assertRaises(client.NotUsed):
                client.run(options, "true")
            self.assertEqual(len(tried) > 1, again)
        for status, waits in (("missing", (False, True)), ("image", (False, True)), ("configuration", (False, True)), ("open", (False, True)), ("disk", (True, False)), ("hold", (True, False)), ("error", (True, False))):
            with unittest.mock.patch.multiple(client, host=lambda *_, **__: {"status": status}, seed_facts=lambda: {"layers": {}}), self.assertRaises(client.NotUsed) as error:
                client.start_guest([], "v")
            self.assertEqual((error.exception.full, error.exception.lasting), waits, status)
            self.assertEqual(error.exception.minutes, 10 if status in ("hold", "error") else 0)
        self.assertIn('Refused("the queue is full (', (HERE / "agent.py").read_text())
        for text, full in (("the queue is full (40 jobs)", True), ("guest error: x", False)):
            with self.assertRaises(client.NotUsed) as error:
                client.finish({"refused": text, "code": 75}, None, None, None, {}, 0, {})
            self.assertEqual((error.exception.full, error.exception.minutes), (full, 0))
        # The advice itself, from the whole program: a PC that is off, and a refresh that never ran.
        self.configure(pause_file="")  # or its watcher would still write here while the folder goes away
        (self.root / "bin").mkdir()
        (self.root / "bin/ssh").write_text("#!/bin/sh\nexit 255\n")
        (self.root / "bin/ssh").chmod(0o755)
        git(self.root, "commit", "-q", "--allow-empty", "-m", "x")
        for words, advised in ((["--status"], True), (["--", "true"], False)):
            git(self.root, "config", "remote.origin.url", "https://github.com/octo/web.git")
            done = subprocess.run([str(HERE / "pc-run"), *words], cwd=self.root, capture_output=True, text=True, timeout=60,
                                  env={"PATH": "%s:%s" % (self.root / "bin", os.environ["PATH"]), "HOME": str(self.root)})
            self.assertEqual((done.returncode, "Try again for a while" in done.stderr), (75 if words else 0, advised), done.stderr)

    def test_an_origin_without_a_name_comes_with_its_remedy(self):
        repo = self.root / "repo"
        git(self.root, "init", "-q", "repo")
        for url, words in ((None, "git remote add origin https://"), ("git@work:octo/web.git", "set-url origin git@HOST:octo/web.git   and   git config url.git@work:.insteadOf git@HOST:"),
                           ("work:octo/web", "alias"), ("ssh://git@work:22/octo/web.git", "url.git@work:"), ("http://x.invalid/octo/web", "http://"),
                           ("https://me:%s@x/octo/web" % "hunter2secret", "https://HOST/OWNER/NAME"), ("/home/x/octo/web", "https://HOST"), ("../web", "https://HOST"), ("git@w\x1b[2J:a/b", "https://HOST")):
            if url:
                git(repo, "config", "remote.origin.url", url)
            self.assertEqual(client.repository(repo), "")
            with self.assertRaises(client.Refused) as refused:
                client.configuration(repo)
            self.assertIn(words, str(refused.exception))
            self.assertNotRegex(str(refused.exception), "hunter2|\x1b")
        # The remedy keeps the alias at work, and the name is there.
        git(repo, "remote", "set-url", "origin", "git@github.com:octo/web.git")
        git(repo, "config", "url.git@work:.insteadOf", "git@github.com:")
        self.assertEqual((client.repository(repo), git(repo, "remote", "get-url", "origin")), ("octo/web", "git@work:octo/web.git"))

    def test_a_full_pc_says_what_is_short(self):
        full = {"status": "memory", "free": 6.0, "need": 8}
        for short, words in (("memory", "6.0 GB of memory free"), ("commit", "programs reserved its memory and page file, 6.0 GB are left")):
            with unittest.mock.patch.multiple(client, host=lambda *_, **__: {**full, "short": short}, seed_facts=lambda: {"layers": {}}), \
                    self.assertRaises(client.NotUsed) as refused:
                client.start_guest([], "v")
            self.assertEqual((str(refused.exception), refused.exception.full), ("the PC is full: %s, the guest needs 8" % words, True))
        for more, words in (({}, "12.1 GB memory free, 90 GB"), ({"commit": 6.0}, "12.1 GB memory free (but only 6.0 GB of"),
                            ({"size": 7.0}, "PC-Run guest: Off, 7.0 GB of memory\n"), ({}, "PC-Run guest: Off\n")):
            printed = io.StringIO()
            with unittest.mock.patch.multiple(client, host=lambda *_: {"status": "ok", "state": "Off", "free": 12.1, "disk": 90, "others": [], **more},
                                              read_tray=lambda: b"", shared_connection=lambda: [], PAUSE=self.root / "none"), \
                    unittest.mock.patch("sys.stdout", printed):
                client.status()
            self.assertIn(words, printed.getvalue())

    def test_an_urgent_command_waits_no_ten_minutes_for_a_newer_guest_and_stays_second(self):
        git(self.root, "init", "-q")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        shot, sent = types.SimpleNamespace(left_out=set(), names=set(), new=[], unknown=[], no_way_back=lambda *_, **__: "", ignored_paths=list, tree="a", head="b", base="c"), []

        def run_job(options, top, snapshot, job, tries):
            sent.append((job["urgent"], tries.get("ahead")))
            if len(sent) == 1 and options.urgent:
                tries["second"] = True
                raise client.Lost
            return 0

        for urgent, expected in (("why", [("why", 600), ("", 600)]), ("", [("", None)])):
            sent.clear()
            options = types.SimpleNamespace(env=[], pictures=None, get=[], minutes=15, old_deps=False, wait=None, verbose=False, urgent=urgent, first="")
            with unittest.mock.patch.multiple(client, run_job=run_job, quiet_warm=lambda: None, say=lambda *_: None, PAUSE=self.root / "none",
                                              snapshot_of=lambda *_: shot,
                                              configuration=lambda top: {"environment": "web", "send": [], "ignored": False, "layer": None}):
                self.assertEqual(client.run(options, "true"), 0)
            self.assertEqual(sent, expected)

    def test_an_urgent_command_needs_its_reason(self):
        with unittest.mock.patch.object(client, "run", lambda options, command: (options.urgent, command)):
            self.assertEqual(client.main(["--urgent", " nobody can log in ", "--wait", "5", "--", "true"]), ("nobody can log in", "true"))
            self.assertEqual(client.main(["true"]), ("", "true"))
            for argv in (["--urgent", "npm", "test"], ["--urgent", "", "--", "true"], ["--urgent", "x" * 81, "--", "true"],
                         ["--urgent", "--", "true"]):
                with self.assertRaises(client.Refused, msg=argv):
                    client.main(argv)
        self.assertIn("a fault that people have", client.__doc__)

    def test_the_check_that_a_merge_waits_for_needs_its_reason_too(self):
        with unittest.mock.patch.object(client, "run", lambda options, command: (options.urgent, options.first)):
            self.assertEqual(client.main(["--first", " a release waits ", "--", "true"]), ("", "a release waits"))
            self.assertEqual(client.main(["true"]), ("", ""))
            for argv in (["--first", "npm", "test"], ["--first", "", "--", "true"], ["--first", "x" * 81, "--", "true"], ["--first", "a", "--urgent", "b", "--", "true"]):
                with self.assertRaises(client.Refused, msg=argv):
                    client.main(argv)
        git(self.root, "init", "-q")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        options = types.SimpleNamespace(env=[], pictures=None, get=[], minutes=15, old_deps=False, wait=None, verbose=False, urgent="", first="ghp_" + "a1B2" * 9)
        with unittest.mock.patch.object(client, "configuration", lambda top: {"environment": "web", "send": [], "ignored": False, "layer": None}), \
                self.assertRaisesRegex(client.Refused, "key or token"):
            client.run(options, "true")

    # A PC made of files. "shared" and "alone" say how it takes a session over that connection: ok, full (refused at once), hang (never
    # begins), stuck (begins, never ends). A script that waits for the end of its input waits for ever, as Windows' ssh now and then
    # does not pass it on. "log" has a line for every step.
    SSH = """#!/bin/bash
cd "$PC_ROOT"; said="${@: -1}"; way=shared; [[ "$*" == *ControlPath=none* ]] && way=alone
name=$(grep -o "pcr-[0-9a-f]\\{16\\}" <<<"$said" | head -1)
case "$*" in
*"-O check"*) [ -e master ] && { echo "Master running (pid=$(cat master))" >&2; exit 0; }; exit 255 ;;
*"-O stop"*) echo "stop $(cat master)" >>log; rm -f master; exit 0 ;;
*-fN*) sleep 0.3; echo made >>log; echo $$ >master; echo ok >shared; exit 0 ;;
*Stop-Process*) echo "$name" >>asked; [ -e "folder/busy-$name" ] || echo "$name" >>ended; exit 0 ;;
*findstr*) echo "waits for its input" >>log; exec sleep 60 ;;
esac
how=$(cat $way); echo "$way $how" >>log
[ "$how" = full ] && exit 255
echo "$name" >>began; [ "$how" = hang ] && exec sleep 60
[ "$how" = stuck ] && mkdir -p folder && grep -q "'1' -eq '1'" <<<"$said" && touch "folder/busy-$name"  # a loaded machine takes more than the test's second for what follows
echo PC-RUN-BEGIN; mkdir -p folder
hash=$(grep -o "'[0-9a-f]\\{64\\}'" <<<"$said" | tr -d "'")
for file in "host-$hash.ps1" "upload-$name.ps1"; do
  [ -e "folder/$file" ] && [ "$(sha256sum <"folder/$file" | cut -c1-64)" = "$hash" ] && { [ "$file" = "host-$hash.ps1" ] || mv -f "folder/$file" "folder/host-$hash.ps1"; found=1; break; }
done
[ -z "$found" ] && { echo "PC-RUN-FILE $(cat where)"; exit 0; }
grep -q "'1' -eq '1'" <<<"$said" && touch "folder/busy-$name"
[ "$how" = stuck ] && exec sleep 60
[ "$how" = held ] && { echo 'PC-RUN {"status": "starting"}'; exit 0; }
grep -o "Replace('@[A-Z_]*@', '[^']*')" <<<"$said" >values
echo "$name" >>through; echo 'PC-RUN {"status": "ok"}'
"""
    SCP = """#!/bin/bash
cd "$PC_ROOT"; way=shared; [[ "$*" == *ControlPath=none* ]] && way=alone
echo "copy $way" >>log; [ "$(cat $way)" = ok ] || exit 255
echo "${@: -1}" >target; [ -e lost ] || cp "${@: -2:1}" "folder/$(basename "${@: -1}")"
"""

    @contextlib.contextmanager
    def files_as_pc(self, shared="ok", alone="ok", begin=(1, 3)):
        shutil.rmtree(self.root / "pc", ignore_errors=True)
        root = self.root / "pc"
        root.mkdir()
        for name, text in (("ssh", self.SSH), ("scp", self.SCP), ("shared", shared), ("alone", alone), ("master", "77"), ("log", ""), ("where", "C:\\x\\.pc-run")):
            (root / name).write_text(text)
        for name in ("ssh", "scp"):
            (root / name).chmod(0o755)
        with unittest.mock.patch.dict(client.os.environ, {"PATH": "%s:%s" % (root, os.environ["PATH"]), "PC_ROOT": str(root), "XDG_RUNTIME_DIR": str(root)}), \
                unittest.mock.patch.object(client, "BEGIN_SECONDS", begin, create=True):
            yield root, [*client.SSH, "-o", "ControlPath=%s/pc-run/%%C" % root], lambda name: (root / name).read_text().split("\n")[:-1] if (root / name).exists() else []

    def ended(self, lines, count):
        """What the second commands were asked to end; they run by themselves, so it may take a moment."""
        for _ in range(100):
            if len(lines("ended")) >= count:
                break
            time.sleep(0.05)
        return lines("ended")

    def test_a_script_does_not_depend_on_the_end_of_its_input(self):
        with self.files_as_pc() as (root, options, lines):
            started = time.monotonic()
            self.assertEqual(client.host(options, "status", layers=("a-1", "b-2"), timeout=4), {"status": "ok"})
            self.assertEqual(client.host(options, "up", "0123456789abcdef", "0123-45", timeout=4), {"status": "ok"})
            self.assertLess(time.monotonic() - started, 4)
            self.assertEqual(lines("log"), ["shared ok", "copy shared", "shared ok", "shared ok"])  # the file travels once
            self.assertIn("Replace('@MODE@', 'up')\nReplace('@SEED@', '0123456789abcdef')\nReplace('@UPLOAD@', '0123-45')", (root / "values").read_text())
            (file,), whole = (root / "folder").iterdir(), (HERE / "host.ps1").read_bytes()
            self.assertEqual((file.read_bytes(), file.name), (whole, "host-%s.ps1" % hashlib.sha256(whole).hexdigest()))
            file.write_bytes(whole.replace(b"guest", b"other", 1))  # somebody else on the PC changed it: it does not run
            self.assertEqual(client.host(options, "status", timeout=4), {"status": "ok"})
            self.assertEqual((file.read_bytes(), lines("log")[4:]), (whole, ["shared ok", "copy shared", "shared ok"]))
            self.assertEqual(self.ended(lines, 0), [])

    def test_a_full_or_dead_shared_connection_costs_seconds_and_is_given_up(self):
        for how, least, most in (("full", 0, 1), ("hang", 1, 2.5)):
            with self.subTest(how), self.files_as_pc(shared=how) as (root, options, lines):
                started = time.monotonic()
                self.assertEqual(client.host(options, "status", timeout=4), {"status": "ok"})
                self.assertGreaterEqual(time.monotonic() - started, least)
                self.assertLess(time.monotonic() - started, most + 1.5)
                self.assertEqual(lines("log"), ["shared " + how, "stop 77", "alone ok", "copy alone", "alone ok"])
                hung = [name for name in lines("began") if name not in lines("through") and lines("began").count(name) == 1]
                self.assertEqual(self.ended(lines, len(hung)), hung)  # what hangs there is ended, and nothing else
                self.assertEqual(len(hung), how == "hang")
                client.shared_connection()
                self.assertEqual(lines("log")[-1], "made")  # the next command gets a new one
        with self.files_as_pc(shared="full") as (root, options, lines):
            with unittest.mock.patch.object(client, "master", side_effect=[77, None, 78]):  # another command did it already
                client.host(options, "status", timeout=4)
            self.assertNotIn("stop 77", lines("log"))

    def test_a_pc_that_begins_nothing_is_given_up_after_seconds(self):
        for shared, alone, count in (("hang", "hang", 2), ("full", "full", 0)):
            with self.subTest(shared), self.files_as_pc(shared, alone, (0.5, 1)) as (root, options, lines):
                started = time.monotonic()
                with self.assertRaisesRegex(client.NotUsed, "began no script, over two connections"):
                    client.host(options, "status", timeout=30)
                self.assertLess(time.monotonic() - started, 4)
                self.assertEqual(sorted(self.ended(lines, count)), sorted(lines("began")))
                self.assertEqual(len(lines("began")), count)

    def test_what_begins_and_hangs_is_ended_on_the_pc_when_the_client_gives_up_or_is_ended(self):
        with self.files_as_pc() as (root, options, lines):
            client.host(options, "status", timeout=4)
            (root / "shared").write_text("stuck")
            with self.assertRaisesRegex(client.NotUsed, "did not answer in 1 s"):
                client.host(options, "status", timeout=1)
            self.assertEqual(self.ended(lines, 1), lines("began")[-1:])
            child = subprocess.Popen([str(HERE / "pc-run"), "--status"], env={**os.environ, "HOME": str(self.root)}, stdout=subprocess.DEVNULL)
            count = len(lines("began"))
            for _ in range(200):
                if len(lines("began")) > count:
                    break
                time.sleep(0.05)
            time.sleep(0.2)
            child.terminate()
            self.assertEqual(child.wait(10), 143)
            self.assertEqual(self.ended(lines, 2), lines("began")[-2:])

    def test_a_step_that_hangs_with_the_lock_is_ended_by_the_next_that_waits_for_it(self):
        """Nobody gives up on it, so nobody would look for what is older than 15 minutes."""
        self.assertIn("catch [IO.IOException] { $lock = $null }\n        if ($null -eq $lock) { $answer = @{ status = 'starting' } }", (HERE / "host.ps1").read_text())
        with self.files_as_pc() as (root, options, lines):
            client.host(options, "status", timeout=4)
            self.assertEqual(lines("asked"), [])
            (root / "shared").write_text("held")
            with self.assertRaisesRegex(client.NotUsed, "another command has been starting") as raised, unittest.mock.patch.object(client, "seed_facts", return_value={"layers": {}}):
                client.start_guest(options, "0" * 16)
            self.assertTrue(raised.exception.full)  # so it is worth to wait for
            for _ in range(100):
                if lines("asked"):
                    break
                time.sleep(0.05)
            self.assertEqual(len(lines("asked")), 1)
            self.assertNotIn(lines("asked")[0], lines("began"))  # its own scripts and those of others go on

    def test_whether_a_script_is_busy_is_asked_when_its_process_is_found(self):
        """Asked before the list, it could begin in between and be ended in the middle."""
        before, _, chosen = client.END.partition("Where-Object {")
        self.assertNotIn("busy-", before)
        self.assertIn("-like '*@NAME@*' -and ![IO.File]::Exists($d + '\\busy-@NAME@')", chosen.partition("ForEach-Object")[0])

    def test_a_file_made_to_keep_the_search_busy_does_not(self):
        """A pattern that reads the same text once for each place where it could begin needs hours for one file of 5 MB."""
        begun = time.monotonic()
        for text in (b"-eyJ", b"_eyJaaaaaaaaaaaaaaaaaaaa", b"-----BEGIN ", b"://a:", b"tskey-a ", b"\n", b" ", b"\0a"):
            for _, pattern in client.CONTENT:
                self.assertIsNone(pattern.search(text * (1_000_000 // len(text))), text)
        for text in (b"\n", b" \n", b"copy the file to the folder\n", b"copy the file from the folder ", b"COPY a FROM\n", b"COPY a FROM stdin ", b"INSERT ", b"insert a\n", b") ,", b")\n"):
            self.assertEqual(client.rows_in(text * (3_000_000 // len(text))), text == b"insert a\n", text)
        self.assertLess(time.monotonic() - begun, 30)
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        for text in (b"eyJ" + b"abcdefg1" * 500_000, b"-eyJ" * 1_000_000, b".eyJabcdefghijklmnopq" * 200_000):  # the first is as a source map in a line
            for _, pattern in client.CONTENT:
                self.assertIsNone(pattern.search(text))
        self.assertLess(tracemalloc.get_traced_memory()[1], 30 * 1024**2)  # the texts themselves have 4 MB each
        part = b"abcdefghijklmnop-qrs_tuv"
        for before in (b"", b"token-", b"x-eyJ-", b"-eyJ" * 3 + b"-"):  # and a token is still found, also after such a row
            self.assertTrue(any(pattern.search(before + b"eyJ" + part + b".eyJ" + part + b"." + part * 2) for _, pattern in client.CONTENT), before)

    def test_a_mode_that_must_not_stop_in_the_middle_is_left_alone_on_the_pc(self):
        """Between the making of the virtual machine and the note of its id, for example."""
        modes = set(re.findall(r"\$mode -ceq '([a-z]+)'", (HERE / "host.ps1").read_text()))
        self.assertEqual(modes - client.MAY_END, {"folder", "setup", "layer", "forget", "off", "remove"})
        with self.files_as_pc(begin=(20, 20)) as (root, options, lines):
            client.host(options, "status", timeout=4)
            (root / "shared").write_text("stuck")
            for mode in sorted(modes):
                with self.subTest(mode), self.assertRaisesRegex(client.NotUsed, "did not answer in 1 s" + (r" \(%s\)$" % mode if mode in client.MAY_END else ".*goes on there by itself")):
                    client.host(options, mode, timeout=1)
                name = lines("began")[-1]
                for _ in range(100):
                    if name in lines("asked"):
                        break
                    time.sleep(0.05)
                time.sleep(0.1)
                self.assertEqual(name in lines("ended"), mode in client.MAY_END, mode)

    def test_a_script_that_does_not_arrive_is_no_script_that_does_not_begin(self):
        with self.files_as_pc() as (root, options, lines):
            (root / "lost").touch()  # scp says yes, and the file lies somewhere else
            with self.assertRaisesRegex(client.NotUsed, "PowerShell began on the PC, but the script .* did not arrive in the folder .pc-run"):
                client.host(options, "status", timeout=4)
            self.assertRegex((root / "target").read_text(), r"^nowhere.invalid:C:/x/.pc-run/upload-pcr-[0-9a-f]{16}.ps1$")
            (root / "lost").unlink()
            for where in ("C:\\x y\\.pc-run", "C:\\x\u00e4\\.pc-run", ""):  # what a shell there could read as something else
                (root / "where").write_text(where)
                shutil.rmtree(root / "folder", ignore_errors=True)
                self.assertEqual(client.host(options, "status", timeout=4), {"status": "ok"})
                self.assertRegex((root / "target").read_text(), r"^nowhere.invalid:.pc-run/upload-")

    def test_a_slow_start_has_its_time(self):
        limits = []

        def host(options, mode, *_, timeout=90, **__):
            limits.append((mode, timeout))
            return {"status": "seed"} if len(limits) == 1 else {"status": "running", "started": True}
        with unittest.mock.patch.multiple(client, host=host, copy=lambda *_: None, say=lambda *_: None, seed_facts=lambda: {"layers": {}}):
            client.start_guest([], "v")
        self.assertEqual(limits, [("up", 150), ("up", 150)])

    def test_a_copy_that_the_shared_connection_refuses_goes_over_one_of_its_own(self):
        with self.files_as_pc(shared="full") as (root, options, lines):
            (root / "scp").write_text(self.SCP.split("[ \"$(cat")[0] + "[ \"$(cat $way)\" = ok ]\n")
            client.copy(options, HERE / "relay.cs", "relay.cs")
            self.assertEqual(lines("log"), ["copy shared", "copy alone"])
            (root / "alone").write_text("full")
            with self.assertRaisesRegex(client.NotUsed, "copying relay.cs to the PC failed"):
                client.copy(options, HERE / "relay.cs", "relay.cs")

    def test_a_command_for_the_pc_is_plain_and_short_enough(self):
        with self.files_as_pc() as (root, options, lines):
            for script, values, words in (("a\n\u00e4", {}, "not plain ASCII"), ("a\0", {}, "not plain ASCII"), ("a\r\nb", {}, "not plain ASCII"),
                                          ("a", {"X": "b'; exit"}, "X for the script"), ("a", {"X": "$b"}, "X for the script"), ("a", {"X": 'b"'}, "X for the script"), ("a", {"X": "b" * 20000}, "too long")):
                with self.assertRaisesRegex(client.Refused, words):
                    client.powershell(options, script, 4, values)
            self.assertEqual(lines("log"), [])
        self.assertNotIn('"', client.START + client.END)  # sshd changes them
        for text in (client.START, client.END):
            self.assertNotRegex(text, "(?i)encoded|base64|gzip|deflate|invoke-expression|iex")

    def test_clients_share_one_connection(self):
        with self.files_as_pc() as (root, options, lines):
            (root / "master").unlink()
            threads = [threading.Thread(target=client.shared_connection) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(20)
            self.assertEqual(lines("log"), ["made"])

    def test_who_had_a_place_in_the_queue_waits_twenty_minutes_for_the_guest_and_keeps_its_age(self):
        git(self.root, "init", "-q")
        shot = types.SimpleNamespace(left_out=set(), names=set(), new=[], unknown=[], no_way_back=lambda *_, **__: "", ignored_paths=list, tree="a", head="b", base="c")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        gone = client.NotUsed("the PC did not answer (up)")
        for had, wait, tried in ((False, None, 1), (True, None, 81), (True, 5, 21), (False, 5, 21)):  # every 15 s
            clock, ages = [1000.0], []

            def run_job(options, top, snapshot, job, tries):
                ages.append(job["waited"])
                if len(ages) == 1 and had:
                    tries["placed"] = 1
                    clock[0] += 900  # in the queue
                raise gone
            options = types.SimpleNamespace(env=[], pictures=None, get=[], minutes=15, old_deps=False, wait=wait, urgent="", first="", verbose=False)
            with self.subTest(had=had, wait=wait), \
                    unittest.mock.patch.multiple(client, run_job=run_job, quiet_warm=lambda: None, say=lambda *_: None, PAUSE=self.root / "none", snapshot_of=lambda *_: shot,
                                                 configuration=lambda top: {"environment": "web", "send": [], "ignored": False, "layer": None}), \
                    unittest.mock.patch.multiple(client.time, monotonic=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
                self.assertRaises(client.NotUsed, client.run, options, "true")
                self.assertEqual(len(ages), tried)
                self.assertEqual(ages[1:3], [915, 930] if had else [15, 30] if wait else [])

    def test_a_new_place_in_the_queue_starts_the_twenty_minutes_anew(self):
        guest = unittest.mock.Mock(outdated=False)
        news = json.dumps({"place": 3, "waiting": 4, "running": []}).encode()
        guest.receive.side_effect = [(b"N", b'{"have": []}'), (b"Q", news), (b"Q", news.replace(b"3", b"2")), client.Lost()]
        tries = {"started": 0}
        with unittest.mock.patch.multiple(client, connect=lambda *_: guest, seed_facts=dict, leave_queue_at_pause=lambda *_: None, say=lambda *_: None), self.assertRaises(client.Lost):
            client.run_job(types.SimpleNamespace(pictures=None), self.root, unittest.mock.Mock(pack=lambda *_: b""), {"environment": "web", "layer": None, "get": [], "clock": 0}, tries)
        self.assertEqual(tries["placed"], 1)
        git(self.root, "init", "-q")
        shot = types.SimpleNamespace(left_out=set(), names=set(), new=[], unknown=[], no_way_back=lambda *_, **__: "", ignored_paths=list, tree="a", head="b", base="c")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        clock, places = [1000.0], []

        def run_job(options, top, snapshot, job, tries):
            if len(places) < 7:  # each time 25 minutes in the queue, then the guest leaves
                tries["placed"] = len(places) + 1
                places.append(clock[0])
                clock[0] += 1500
                raise client.NotUsed("gone")
            return 0
        options = types.SimpleNamespace(env=[], pictures=None, get=[], minutes=15, old_deps=False, wait=None, urgent="", first="", verbose=False)
        with unittest.mock.patch.multiple(client, run_job=run_job, quiet_warm=lambda: None, say=lambda *_: None, PAUSE=self.root / "none", snapshot_of=lambda *_: shot,
                                          configuration=lambda top: {"environment": "web", "send": [], "ignored": False, "layer": None}), \
                unittest.mock.patch.multiple(client.time, monotonic=lambda: clock[0], sleep=lambda _: None):
            self.assertEqual(client.run(options, "true"), 0)

    def test_environments_and_help_fit(self):
        self.assertLessEqual(len(client.__doc__.strip().splitlines()), 30)
        for name in ("config", "environments"):
            shutil.copyfile(HERE / (name + ".example.json"), self.config / (name + ".json"))
        client.config.cache_clear()
        self.assertEqual(client.config()["vm"], "PC-Run")
        for name, item in client.environments().items():
            self.assertFalse(item.get("trust_main") or item.get("send"), name)
            if "layer" in item:
                self.assertTrue(layer.recipe_files(item["layer"]["recipe"] or name))

    def test_the_host_script_touches_only_its_own_guest_and_folder(self):
        script = (HERE / "host.ps1").read_text(encoding="ascii")
        # Of a neighbour it reads file names only.
        for line in script.splitlines():
            if "$neighbour" in line:
                self.assertNotRegex(line, "Remove-|Stop-|Start-|Move-|Copy-|Set-|New-|Open")
        for word in ("Restart-", "Set-Service", "Set-ItemProperty", "HKLM", "Invoke-WebRequest"):
            self.assertNotIn(word, script)

    def test_an_idle_guest_restarts_for_another_size_only_when_nothing_waits(self):
        queue, now = agent.Queue(2), [1000.0]
        with unittest.mock.patch.object(agent.time, "monotonic", lambda: now[0]):
            queue.idle_since = now[0]
            queue.other_size(True)
            now[0] += 29
            queue.other_size(True)  # the relay says it every three seconds; the first word counts
            self.assertEqual(queue.idle(None), 29)
            now[0] += 2
            self.assertEqual(queue.idle(None), float("inf"))
            queue.job(1)  # one that waits or runs
            self.assertIsNone(queue.idle(None))
            queue.job(-1)
            self.assertEqual(queue.idle(None), 0)
            now[0] += 100
            queue.other_size(False)
            self.assertEqual(queue.idle(None), 100)
            queue.other_size(True)
            self.assertEqual(queue.idle(None), 100)  # only for a moment, as when a neighbour starts

    def test_the_relays_word_on_the_size_reaches_the_queue(self):
        guest = agent.Guest({"version": "v", "slots": 1, "quick_slots": 0, "cpu_alone": [14, 4], "cpu_beside": [8, 1.5]})
        guest.ready.set()
        for word, other in ((bytes([0, 20, 1]), True), (bytes([0, 20, 0]), False), (bytes([0, 20]), False)):  # the last: a relay from before
            guest.queue.other_size(not other)
            peer = unittest.mock.Mock(receive=lambda: (b"B", word))
            with unittest.mock.patch.object(guest, "share"):
                guest.serve(peer, "relay")
            self.assertEqual(guest.queue.other_size_since is not None, other)

    def test_a_draining_guest_leaves_although_clients_keep_coming(self):
        queue = agent.Queue(2)
        queue.connection(1)
        queue.job(1)
        self.assertIsNone(queue.idle(None))
        queue.draining = time.monotonic()
        queue.running = queue.waiting = [{"owner": "a"}]
        self.assertNotEqual(queue.idle(None), float("inf"))
        queue.running = []
        self.assertEqual(queue.idle(None), float("inf"))  # who waits starts again in the next guest

    def test_the_relays_word_does_not_keep_the_guest_awake(self):
        queue = agent.Queue(2)
        queue.idle_since -= 500
        queue.connection(1)
        queue.connection(-1)
        self.assertGreater(queue.idle(None), 499)


class StoreTest(Case):
    def test_a_project_reads_only_its_own_objects_and_the_base(self):
        with unittest.mock.patch.object(agent, "as_user", lambda user, *argv: list(argv)):
            base = agent.Store(self.root / "base.git")
            base.add("b" * 40)
            one, two = agent.Store(self.root / "one.git", base), agent.Store(self.root / "two.git")
            shared = base.git("hash-object", "-w", "--stdin", data=b"main").decode().strip()
            own = one.git("hash-object", "-w", "--stdin", data=b"mine").decode().strip()
            one.add("a" * 40)
            self.assertEqual(one.git("cat-file", "blob", shared), b"main")
            self.assertEqual((one.recent(), two.recent()), (["b" * 40, "a" * 40], []))
            for item in (own, shared):
                self.assertRaises(subprocess.CalledProcessError, two.git, "cat-file", "blob", item)
            self.assertNotIn(one.path, two.paths())

    def test_a_checkout_reads_no_file_again_that_did_not_change(self):
        source, work = self.root / "source", self.root / "work"
        source.mkdir()
        work.mkdir()
        git(source, "init", "-q")
        for name in ("same.txt", "edited.txt", "removed.txt"):
            (source / name).write_text("one\n")
        git(source, "add", "-A")
        head = git(source, "write-tree").strip()
        (source / "edited.txt").write_text("two\n")
        (source / "removed.txt").unlink()
        (source / "new.txt").write_text("new\n")
        git(source, "add", "-A")
        script = agent.checkout_script(types.SimpleNamespace(path=source / ".git"), git(source, "write-tree").strip(), head, head)
        checkout = lambda: subprocess.run(["bash", "-c", script], cwd=work, check=True, capture_output=True)
        checkout()
        os.utime(work / "same.txt", (1e9, 1e9))  # git trusts nothing that is as young as its index
        subprocess.run(["git", "update-index", "--refresh"], cwd=work, capture_output=True)
        (work / "same.txt").chmod(0)  # whoever reads it fails now, but for root
        checkout()
        self.assertEqual([line.split() for line in git(work, "status", "--porcelain").splitlines()], [["M", "edited.txt"], ["D", "removed.txt"], ["??", "new.txt"]])
        self.assertEqual((work / "edited.txt").read_text(), "two\n")


class HereTest(Case):
    """What a script that queues heavy work is told."""

    def setUp(self):
        super().setUp()
        for name, origin in (("web-vitest-fix", "octo/web"), ("panel", "octo/panel")):
            git(self.root, "init", "-q", name)
            git(self.root / name, "remote", "add", "origin", "https://github.com/%s.git" % origin)
            (self.root / name / "apps/desktop/test/e2e").mkdir(parents=True)
        self.web, self.other = self.root / "web-vitest-fix", self.root / "panel"

    def test_heavy_work_of_the_base_and_by_command_not_by_path(self):
        judge = lambda folder, *words: client.belongs_on_pc(list(words), str(folder))
        for words in (("pnpm", "exec", "vitest", "run"), ("pnpm", "run", "build"), ("node", "apps/web/test/e2e/run.mjs"),
                      ("nice", "-n", "5", "pnpm", "--filter", "@octo/desktop", "typecheck"), ("npx", "turbo", "run", "x"),
                      ("bash", "-c", "cd apps/desktop && CI=1 pnpm exec vitest run"), ("node_modules/.bin/tsc", "-p", ".")):
            self.assertTrue(judge(self.web, *words), words)
            self.assertFalse(judge(self.other, *words), words)
        self.assertTrue(judge("/", "bash", "-lc", "cd %s/apps; pnpm test" % self.web))
        self.assertTrue(judge("/", "node", str(self.web / "apps/web/test/e2e/run.mjs")))
        self.assertTrue(judge("/", "pnpm", "-C", str(self.web), "build"))
        self.assertFalse(judge(self.web, "bash", "-c", "cd %s && pnpm build" % self.other))
        # The folder a command names itself wins over the one it starts in.
        for words in (("pnpm", "--dir", str(self.other), "build"), ("pnpm", "--dir=%s" % self.other, "run", "build"),
                      ("pnpm", "-C", "../panel", "test"), ("node", str(self.other / "apps/web/test/e2e/run.mjs"))):
            self.assertFalse(judge(self.web, *words), words)
        self.assertTrue(judge(self.other, "npm", "--prefix", "../web-vitest-fix", "test"))
        # A script in a worktree called like a tool.
        for words in (("/usr/bin/node", "%s/scripts/build-overlay.mjs" % self.web, str(self.web), "/tmp/overlay"),
                      ("sudo", "-n", "systemd-run", "/usr/bin/python3", "stand3.py"), ("python3", "x.py", "--note", "vitest-fix")):
            self.assertFalse(judge(self.web, *words), words)


class ConfigurationTest(Case):
    """Whatever stands in the two files reaches PowerShell, C#, ssh, systemd or git only when it looks as expected."""

    HOSTILE = ("", " ", "a b", "a'b", 'a"b', "a;b", "a|b", "a&b", "a`b", "$(x)", "$x", "a\nb", "a\n", "a\0b", "-oProxyCommand=x", "../x", "a/../b",
               "C:\\a'; x", "C:\\..\\Windows", "@MODE@", "%PATH%", "ä", "\ud800", "x" * 300, 5, True, None, [], {}, ["x"], 1.5, float("nan"))

    def wrong(self, key, value, **more):
        self.configure(**{key: value}, **more)
        with self.assertRaises(client.Refused, msg=(key, value)) as refused:
            client.config()
        self.assertIn('"%s"' % key, str(refused.exception))
        self.assertEqual(refused.exception.code, 78)

    def test_the_ssh_alias_is_enough(self):
        self.configure()
        (self.config / "config.json").write_text('{"ssh": "my-pc"}')
        found = client.config()
        self.assertEqual({key: value for key, value in found.items() if key != "ssh"}, {
            "vm": "PC-Run", "folder": "C:\\PC-Run\\run", "image": "C:\\PC-Run\\Ubuntu.vhdx", "account": "runner", "home": "/home/runner",
            "instance_id": "pc-run", "processors": 4, "memory_gb": 5, "memory_most_gb": 8, "memory_free_gb": 4, "commit_free_gb": 4, "disk_free_gb": 80, "processors_alone": [4, 2],
            "processors_beside": [3, 1], "relay_port": 47501, "guest_port": 5001, "pause_file": "pc-run-pause.json", "tray_port": 0, "layer_folder": "~/.cache/pc-run/layers", "here": [],
            "build_local": [], "build_proxy": "", "heavy": [], "neighbours": []})
        for key, (default, check, _) in client.CONFIG_KEYS.items():
            self.assertTrue(default is None or check(default) or key == "memory_most_gb", key)
        for least, most in ((8, 8), (12, 12), (4, 8)):
            self.configure(memory_gb=least)
            self.assertEqual(client.config()["memory_most_gb"], most)
        self.wrong("memory_most_gb", 11, memory_gb=12)

    def test_hostile_and_wrong_values_are_refused_by_name(self):
        for key in ("ssh", "vm", "folder", "image", "account", "home", "instance_id"):
            for value in self.HOSTILE:
                self.wrong(key, value)
        for key in ("processors", "memory_gb", "memory_most_gb", "memory_free_gb", "commit_free_gb", "disk_free_gb", "relay_port", "guest_port"):
            for value in (*self.HOSTILE[:20], "5", 0, -1, 5.0, True, None, 10**9, float("inf")):
                self.wrong(key, value)
        for key in ("processors_alone", "processors_beside"):
            for value in ([4], [1, 2], [4, 0], ["4", 1], [True, True], [float("nan"), 1], [float("inf"), 1], [4, float("nan")], 4, [4, 2, 1]):
                self.wrong(key, value)
        for key, values in (("folder", ("C:\\", "C:", "/tmp/x", "\\\\server\\share", "C:\\a.", "C:\\a\\")), ("image", ("C:\\x.vhd", "C:\\.vhdx")),
                            ("account", ("root", "nobody", "Runner")), ("home", ("/root", "/home", "/home/", "/home/..", "/home/a/b")),
                            ("layer_folder", ("x", "/", "~", "/a/../b", "/a/..", "~x/y", "/a\nb", 1)), ("here", ("x", ["queue"], [""], ["/a", "b\nc"], [1])),
                            ("heavy", ("x", ["/a"], ["../a"], [1])), ("vm", ("-a", "a-", "a_b", "1")),
                            ("pause_file", (*self.HOSTILE[1:], "pause", "pause.txt", "C:pause.json", "/tmp/pause.json", "a/pause.json", "\\\\server\\x\\p.json", "C:/a b/p.json", "C:/a/../p.json",
                                            "host:p.json", "-p.json;x", ".json")),
                            ("tray_port", (1, 1023, 65536, "0", False, 0.0, None, 47501))):
            for value in values:
                self.wrong(key, value)
        with self.assertRaises(client.Refused) as refused:
            self.configure(proces_sors=3)
            client.config()
        self.assertIn("proces_sors", str(refused.exception))

    def test_a_missing_or_broken_file_says_so(self):
        for text in ("", "[]", "{", '"x"', "{}", "\udcff"):
            (self.config / "config.json").write_bytes(text.encode("utf8", "surrogateescape"))
            client.config.cache_clear()
            self.assertRaises(client.Refused, client.config)
        (self.config / "config.json").unlink()
        with self.assertRaises(client.Refused) as refused:
            client.config()
        self.assertIn("config.example.json", str(refused.exception))

    def test_the_image_never_lies_where_remove_deletes(self):
        for folder, image in (("C:/pc", "C:/PC/Ubuntu.vhdx"), ("C:\\pc", "C:/pc/a/b.vhdx")):
            self.wrong("image", image, folder=folder)
        self.configure(folder="C:/pc", image="C:/pc-images/a.vhdx")
        self.assertEqual(client.config()["image"], "C:\\pc-images\\a.vhdx")
        self.wrong("pause_file", "c:\\PC\\pause.json", folder="C:/pc")
        for given, found in (("", ""), ("C:\\Tests\\pause.json", "C:/Tests/pause.json"), ("C:/pause.json", "C:/pause.json"), ("a.json", "a.json")):
            self.configure(folder="C:/pc", pause_file=given)
            self.assertEqual(client.config()["pause_file"], found)

    def test_neighbours(self):
        full = {"vm": "Big.1", "folder": "D:/Big", "files": "upload-*.iso", "memory_gb": 12}
        self.configure(neighbours=[{"vm": "Other"}, full])
        self.assertEqual(client.neighbour_list(), "Other|||0;Big.1|D:\\Big|upload-*.iso|12")
        self.configure()
        self.assertEqual(client.neighbour_list(), "")
        for change in ({"vm": "a|b"}, {"vm": "a'b"}, {"vm": "a;b"}, {"vm": ""}, {"folder": "Big"}, {"folder": "C:\\a|b"}, {"files": "*"}, {"files": "..\\*"},
                       {"files": "a..b"}, {"files": "a;b*"}, {"files": 'a"'}, {"memory_gb": 0}, {"memory_gb": "12"}, {"more": 1}):
            self.wrong("neighbours", [{**full, **change}])
        for value in ({}, [[]], ["x"], [{}], [{"folder": "C:\\a"}], [{"vm": "a", "folder": "C:\\a"}], [{"vm": "a"}] * 9, [{"vm": "pc-RUN"}]):
            self.wrong("neighbours", value)

    def test_the_least_share_fits_into_the_guest(self):
        self.wrong("processors_alone", [14, 6], processors=5)
        self.wrong("processors_beside", [14, 6], processors=5)
        self.configure(processors=6, processors_alone=[14, 6])  # the first number is the PC's, not the guest's
        self.assertEqual(client.config()["processors_alone"], [14, 6])

    def test_wrong_environments_are_refused_by_name(self):
        good = {"inputs": ["lock"]}
        for key, values in (
                ("repositories", ("x/y", ["x"], ["x/y/z"], ["x/y\n"], [1])), ("trust_main", ("true", 1, None)), ("base", ("yes", 1)),
                ("keep", ("x", [""], [1], ["a\nb"])), ("send", ("*", [None], ["\0"])), ("prepare", (["x"], "a\0b", "x" * 2001)), ("start", (1, "\x1b[2J")),
                ("pictures", (None,)), ("generators_ignore", ("x",)), ("env", ([], {"A=B": "x"}, {"A": 1}, {"A": "a\nb"}, {"": "x"}, {"A": "x" * 9000})),
                ("layer", ([], {}, {"inputs": []}, {"inputs": ["/etc/passwd"]}, {"inputs": ["../x"]}, {"inputs": ["-x"]}, {**good, "reads": [".git/config"]},
                           {**good, "more": 1}, *({**good, "recipe": name} for name in ("", "a/b", "../x", "X", 1, "pip")), *({**good, "mounts": [path]} for path in (
                               "/", "/opt", "/etc/x", "/srv/x", "/opt/../etc", "/opt/a:/etc", "/opt/a b", "opt/x", "/opt/x/", 1)))),
                ("unknown", (1,))):
            for value in values:
                self.configure({"app": {key: value}})
                with self.assertRaises(client.Refused, msg=(key, value)) as refused:
                    client.environments()
                self.assertIn("app", str(refused.exception))
                self.assertIn(key, str(refused.exception))
        base = {"base": True, "dependencies": {}}
        for environments in ([], {"App": {}}, {"a'b": {}}, {"": {}}, {"x" * 32: {}}, {"app": []}, {"one": base, "two": base}, {"app": {**base, "layer": good}},
                             {"app": {"dependencies": {}}}, {"app": {"base": True, "dependencies": {"pin": "x"}}},
                             {"app": {"base": True, "dependencies": {"names": ["a/b"]}}}, {"app": {"base": True, "dependencies": {"folders": ["a"]}}},
                             {"app": {"base": True, "dependencies": {"ignore": ["exports"]}}}, {"app": {"base": True, "dependencies": {"ignore": {"yarn.lock": ["x"]}}}}):
            self.configure(environments)
            self.assertRaises(client.Refused, client.environments)

    def test_an_environment_is_strict_unless_it_says_otherwise(self):
        repo = self.root / "repo"
        git(self.root, "init", "-q", "repo")
        git(repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        for more, strict in (({}, True), ({"base": True}, True), ({"trust_main": False}, True), ({"trust_main": True}, False)):
            self.configure({"web": {"repositories": ["octo/web"], **more}})
            self.assertEqual(client.configuration(repo)["strict"], strict)
        self.assertTrue(client.Snapshot(repo, tempfile.mkdtemp(dir=self.root)).strict)
        self.configure({})
        self.assertRaises(client.Refused, client.configuration, repo)

    def test_no_value_of_the_surroundings_replaces_a_checked_one(self):
        text = (HERE / "pc-run").read_text() + (HERE / "agent.py").read_text()
        self.assertEqual(set(re.findall(r"environ(?:\.get\(|\[)\"(\w+)", text)), {"XDG_CACHE_HOME", "XDG_RUNTIME_DIR"})

    def test_here_goes_through_the_command_of_the_installation(self):
        for here, first in (([], ["timeout"]), (["/usr/bin/env", "A=1", "~/queue"], ["/usr/bin/env", "A=1", os.path.expanduser("~/queue"), "timeout"])):
            self.configure(here=here)
            with unittest.mock.patch.object(client.os, "execvpe", side_effect=SystemExit) as started, \
                    unittest.mock.patch.object(client, "say"), self.assertRaises(SystemExit):
                client.main(["--here", "--minutes", "3", "--env", "B=2", "--", "echo", "a b"])
            (program, words, env), _ = started.call_args
            self.assertEqual((program, words), (first[0], [*first, "-k", "10", "3m", "bash", "-o", "pipefail", "-c", "echo 'a b'"]))
            self.assertEqual(env["B"], "2")


class HostTest(Case):
    """What reaches the PC."""

    def rendered(self, mode="up", **options):
        asked = []

        def powershell(way, script, timeout, values, may_end):
            for name, value in values.items():
                script = script.replace("@%s@" % name, str(value))
            asked.append((script, timeout))
            return b'PC-RUN-BEGIN\r\nPC-RUN {"status":"ok"}\r\n', 0

        with unittest.mock.patch.object(client, "powershell", powershell):
            self.assertEqual(client.host([], mode, **options), {"status": "ok"})
        return asked[0]

    def test_the_script_holds_the_configuration_and_no_open_name(self):
        self.configure(vm="My-VM", folder="D:/a/b", image="E:/i/u.vhdx", processors=6, memory_gb=7, memory_most_gb=11, memory_free_gb=8, commit_free_gb=2, disk_free_gb=90, relay_port=2000, tray_port=4000,
                       guest_port=3000, neighbours=[{"vm": "Big", "folder": "C:/Big", "files": "up-*", "memory_gb": 12}, {"vm": "Two"}])
        text, _ = self.rendered(seed="a" * 16, upload="u-1", layers=["app-" + "b" * 16], digest="c" * 64)
        self.assertNotRegex(text, "@[A-Z_]+@")
        for line in ("$name = 'My-VM'", "$root = 'D:\\a\\b'", "$image = 'E:\\i\\u.vhdx'", "$processors = [int]'6'", "$memorySmallest = [int64]'7' * 1GB",
                     "$memoryLargest = [int64]'11' * 1GB", "$commitLess = $memoryReserve - [int64]'2' * 1GB",
                     "$memoryReserve = [int64]'8' * 1GB", "$diskReserve = [int64]'90' * 1GB", "$relayPort = '2000'", "$guestPort = '3000'",
                     "$listPort = if ('4000' -cmatch '\\A\\d+\\z') { '4000' } else { '0' }  # a pc-run from before an update fills nothing in",
                     "$neighbourList = 'Big|C:\\Big|up-*|12;Two|||0'"):
            self.assertIn(line + "\n", text)
        self.assertIn("' 7 11 8 2 \"' + $neighbourList", text)
        names = set(re.findall("@([A-Z_]+)@", (HERE / "host.ps1").read_text()))
        self.assertEqual(names, {"MODE", "SEED", "UPLOAD", "RELAY", "PORT", "LAYERS", "DIGEST", "FORGET", "VM", "FOLDER", "IMAGE", "PROCESSORS", "MEMORY",
                                 "MEMORY_MOST", "MEMORY_FREE", "COMMIT_FREE", "DISK_FREE", "NEIGHBOURS", "WORK", "LIST"})

    def test_a_broken_upload_of_a_layer_does_not_stay_on_the_pc(self):
        asked = []
        for fault in (client.NotUsed("the connection broke"), KeyboardInterrupt()):
            with unittest.mock.patch.multiple(client, miss_builder=lambda: None, build_layer=lambda *_: ("image", {"name": "app-" + "1" * 16, "sha256": "2" * 64}),
                                              shared_connection=lambda: [], copy=unittest.mock.Mock(side_effect=fault),
                                              host=lambda options, mode, **more: asked.append((mode, more.get("digest", ""), more["upload"])) or {"status": "damaged"}), \
                    self.assertRaises(type(fault)):
                client.make_layer("app", None)
        self.assertEqual(asked, [("layer", "", "app-%d" % os.getpid())] * 2)

    def test_a_wrong_configuration_stops_before_the_pc_is_asked(self):
        self.configure(vm="x'; Remove-Item C:\\")
        with unittest.mock.patch.multiple(client.subprocess, run=unittest.mock.Mock(side_effect=AssertionError("asked")), Popen=unittest.mock.Mock(side_effect=AssertionError("asked"))), \
                self.assertRaises(client.Refused):
            client.host([], "status")

    def test_half_a_relay_does_not_count_as_a_new_one(self):
        """The start of the guest builds it too, and that can be ended in the middle."""
        script = (HERE / "host.ps1").read_text(encoding="ascii")
        build = script[script.index("function New-Relay"):script.index("function Stop-Guest")]
        order = [build.index(part) for part in ("Remove-Item -LiteralPath $file", "-OutputAssembly $new", "Move-Item -LiteralPath $new -Destination $relay")]
        self.assertEqual(order, sorted(order))
        self.assertNotIn("-OutputAssembly $relay", script)

    def test_the_folder_is_closed_to_other_accounts_before_anything_lies_in_it(self):
        steps, answers = [], {"folder": {"status": "ok"}, "setup": {"status": "created"}}
        with unittest.mock.patch.multiple(client, shared_connection=lambda: [], host=lambda options, mode: steps.append(mode) or answers[mode],
                                          copy=lambda options, source, name: steps.append(name)), unittest.mock.patch("builtins.print"):
            client.setup()
            self.assertEqual(steps, ["folder", "relay.cs", "setup"])
            steps.clear()
            answers["folder"] = {"status": "foreign"}
            self.assertRaises(client.NotUsed, client.setup)
        self.assertEqual(steps, ["folder"])
        script = (HERE / "host.ps1").read_text()
        body = re.search(r"function New-ClosedFolder\(.*?\) \{\n(.*?)\n\}", script, re.S).group(1)
        self.assertIn("SetAccessRuleProtection($true, $false)", body)
        self.assertEqual(set(re.findall(r"S-1-[0-9-]+", body)), {"S-1-5-18", "S-1-5-32-544"})  # and no machine of Hyper-V
        # What decides is in test_host.ps1. It comes before anything in the folder is used or locked.
        main = script[script.index("$lock = $null\ntry {"):]
        self.assertLess(main.index("Find-Open"), main.index("Open-StartLock"))
        with self.assertRaises(client.NotUsed) as refused, unittest.mock.patch.multiple(client, host=lambda *_, **__: {"status": "open", "path": "C:\\x"},
                                                                                       seed_facts=lambda: {"layers": {}}, say=lambda *_: None):
            client.start_guest([], "v")
        self.assertIn("C:\\x", str(refused.exception))

    def test_the_relay_gets_the_key_with_the_boot_cd_and_goes_by_its_path(self):
        copied, answers = [], [{"status": "seed"}, {"status": "running", "started": True}]
        with unittest.mock.patch.multiple(client, host=lambda *_, **__: answers.pop(0), copy=lambda options, source, name: copied.append((source.name, name.rsplit(".")[-1])),
                                          seed_facts=lambda: {"layers": {}}, say=lambda *_: None):
            client.start_guest([], "v")
        self.assertEqual(copied, [("key", "key"), ("seed.iso", "iso")])
        script = (HERE / "host.ps1").read_text()
        self.assertEqual(script.count("Get-Process"), 1)
        self.assertIn("$_.Path -eq $relay", script)

    def test_nothing_that_is_not_ours_is_stopped_or_removed(self):
        script = (HERE / "host.ps1").read_text()
        # Every function that changes the machine gets it from Get-Guest, which knows it by its id.
        self.assertIn("-NoVHD -Path $place", script)  # all machines may write into the folder that Hyper-V gets here: not ours with the relay
        for name in ("Start-Guest", "Stop-Guest", "New-Guest"):
            body = re.search(r"function %s \{\n(.*?)\n\}" % name, script, re.S).group(1)
            self.assertIn("@(Get-Guest)", body)
            self.assertNotIn("Where-Object Name -eq $name", body)
        self.assertIn("-cin @('folder', 'setup', 'remove') -and (Test-Foreign)", script)
        self.assertLess(script.index("(Test-Foreign)) {"), script.index("Remove-Guest\n"))
        self.assertNotIn("Where-Object Name", (HERE / "relay.cs").read_text())
        # What is removed is our folder: that others may change the image does not matter there.
        self.assertLess(script.index("if ($mode -cin @('remove', 'layers', 'forget')) { $checked = @($root) }"), script.index("$open = Find-Open $checked"))

    def test_the_relay_takes_only_silence_for_a_dead_guest(self):
        """The words only: no C# compiler is at hand where these tests run."""
        relay = (HERE / "relay.cs").read_text()
        tell = relay[relay.index("static Answer Tell("):relay.index("static void Watch()")]
        after = tell[tell.index("reached = true;"):]
        self.assertEqual(after.count("Answer.Silent"), 1)
        self.assertIn("reached && error.SocketErrorCode != SocketError.TimedOut ? Answer.Heard : Answer.Silent", after)
        # The strict share only beside a neighbour that runs, and never without one in the configuration.
        self.assertIn("Tell((byte)(leave ? 2 : BesideNeighbour() ? 1 : 0))", relay)
        self.assertIn("if (neighbours.Length == 0) return false;", relay)

    def test_the_port_for_the_list_takes_no_orders(self):
        """The words only, as above."""
        relay, script = ((HERE / name).read_text(encoding="ascii") for name in ("relay.cs", "host.ps1"))
        self.assertIn("' @MEMORY@ @MEMORY_MOST@ @MEMORY_FREE@ @COMMIT_FREE@ \"' + $neighbourList + '\" ' + $listPort\n", script)
        self.assertIn("listPort = args.Length > 7 ? int.Parse(args[7]) : 0;", relay)
        hand_out = relay[relay.index("static void HandOutList()"):relay.index("static string Hex(")]
        self.assertIn("new TcpListener(IPAddress.Loopback, listPort)", hand_out)
        self.assertNotIn("Receive", hand_out)
        self.assertNotIn("guest", hand_out)
        self.assertEqual(relay.count("if (listPort > 0) TakeList(guest);"), 1)
        self.assertIn("if (listPort > 0) {\n            Thread lists", relay)  # without the setting nobody listens
        self.assertIn("if (!running) Keep(null);", relay)

    def test_relay_and_host_script_count_the_guests_memory_alike(self):
        """The words only, as above."""
        relay, script = ((HERE / name).read_text(encoding="ascii") for name in ("relay.cs", "host.ps1"))
        self.assertIn("(long)memory.FreeCommit + less", relay)
        self.assertIn("could = FreeMemory(commitLess) + held - stays", relay)
        self.assertIn("could = Math.Min(could, FreeMemory(0) + held - forNeighbour)", relay)
        self.assertEqual(script.count("[Math]::Min($now.memory, $now.commit + $commitLess)"), 1)
        # A neighbour finds its memory whole, whatever we may use up of the commit limit.
        self.assertIn("long free = FreeMemory(0), weHold", relay[relay.index("static bool MustLeave"):])
        self.assertIn("function Get-FreeForNeighbour { $now = Get-MemoryNow; return [Math]::Min($now.memory, $now.commit) }", script)
        self.assertEqual(script.count("$free = Get-FreeForNeighbour\n"), 2)
        self.assertIn("[Math]::Min($Memory, $Commit) - $memoryNeighbour", script)
        self.assertIn('"guest-memory"', relay)
        self.assertIn("'guest-memory')", script)
        self.assertIn("|guest-memory|", script[script.index("function Test-Foreign"):])  # or remove would find a file of somebody else
        start = script[script.index("function Start-Guest"):script.index("function New-Guest")]
        order = [start.index(part) for part in ("Test-Guest $vm", "$memorySmallest + $memoryReserve", "Get-GuestSize $now.memory $now.commit",
                                                "Set-VMMemory -VM $vm -StartupBytes $size", "$sizeFile", "Start-VM")]
        self.assertEqual(order, sorted(order))

    def test_a_guest_is_known_before_anything_else_can_fail(self):
        script = (HERE / "host.ps1").read_text()
        self.assertRegex(script, r"\$vm = New-VM .*\n +\[IO\.File\]::WriteAllText\(\$vmid, ")
        self.assertEqual(script.count("WriteAllText($vmid"), 1)

    def test_the_images_script_checks_folders_as_the_host_script_does(self):
        """It goes to the PC alone, so it has a copy of these functions."""
        host, image = ((HERE / name).read_text() for name in ("host.ps1", "image/build-image.ps1"))
        for name in ("Test-Link", "Test-LinkedWay", "Get-Rights", "Test-Trusted", "Test-Open", "Find-Open", "New-ClosedFolder"):
            texts = [re.search(r"^function %s\(.*?^\}\n" % name, script, re.S | re.M).group(0) for script in (host, image)]
            self.assertEqual(*texts)
        for name in ("writing", "replacing"):
            line = re.search(r"^\$%s = .*\n" % name, host, re.M).group(0)
            self.assertIn(line, image)
        self.assertLess(image.index("$open = Find-Open $used"), image.index("Get-Download $ubuntu"))


class RefreshTest(RepositoryCase):
    """The boot CD."""

    def setUp(self):
        super().setUp()
        self.write("package.json", "{}")
        self.write("old.py", "x = '%s'\n" % ("gh" + "p_" + "a1" * 18))
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "main")
        git(self.repo, "remote", "add", "origin", "https://github.com/octo/web.git")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def refresh(self, environments, cwd=None, **changes):
        """The files of the CD, instead of the CD."""
        self.configure(environments, **changes)
        found = {}

        def create(seed, image, files):
            found.update({name: (seed / name).read_bytes() for name in files})
            image.write_bytes(b"iso")

        before = os.getcwd()
        os.chdir(cwd or self.repo)
        try:
            with unittest.mock.patch.multiple(client, SEED=self.root / "seed", LAYERS=self.root / "built", say=lambda *_: None), \
                    unittest.mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root / "cache")}), \
                    unittest.mock.patch.dict(client.sys.modules, {"seed_iso": types.SimpleNamespace(create_image=create, MAX_FILE=seed_iso.MAX_FILE)}):
                client.refresh()
        finally:
            os.chdir(before)
        return found, json.loads((self.root / "seed/seed.json").read_text())

    def test_without_a_base_it_needs_no_repository(self):
        found, facts = self.refresh({"plain": {}}, self.root, account="tester", home="/home/tester", processors_alone=[6, 3], guest_port=6000, vm="My-VM")
        self.assertEqual(set(found), {"agent.py", "launch.sh", "settings.json", "meta-data", "user-data"})
        settings = json.loads(found["settings.json"])
        self.assertEqual({key: settings[key] for key in ("account", "home", "cpu_alone", "cpu_beside", "port", "version")},
                         {"account": "tester", "home": "/home/tester", "cpu_alone": [6, 3], "cpu_beside": [3, 1], "port": 6000, "version": facts["version"]})
        self.assertEqual(found["meta-data"], b"instance-id: pc-run\nlocal-hostname: my-vm\n")
        # The key stays the same, comes to the guest and is nobody else's to read.
        key = (self.root / "seed/key").read_text()
        self.assertRegex(key, r"\A[0-9a-f]{64}\Z")
        self.assertEqual((settings["key"], settings["processors"]), (key, 4))
        self.assertEqual([(self.root / name).stat().st_mode & 0o077 for name in ("seed", "seed/key")], [0, 0])
        self.assertNotIn(key, json.dumps(facts))
        self.assertEqual(facts["work"], client.WORK_DISK)
        other = self.refresh({"plain": {}}, self.root, guest_port=6001)[1]
        self.assertEqual((self.root / "seed/key").read_text(), key)
        self.assertNotEqual(other["version"], facts["version"])
        guest = agent.Guest(settings)
        self.assertEqual(guest.queue.processors, 3)
        # Which repositories there are is not told to the guest, and one more of them needs no new boot CD.
        rules = {"plain": {"repositories": ["octo/hidden"], "keep": ["a"], "send": ["b"], "trust_main": True, "env": {"A": "1"}}}
        self.assertEqual(json.loads(self.refresh(rules, self.root)[0]["settings.json"])["environments"], {"plain": {"env": {"A": "1"}}})

    def held(self, found):
        store = Path(tempfile.mkdtemp(dir=self.root))
        git(store, "init", "-q", "--bare")
        subprocess.run(["git", "index-pack", "--stdin"], cwd=store, input=found["base.pack"], check=True, capture_output=True)
        return set(git(store, "ls-tree", "-r", "--name-only", json.loads(found["base.json"])["tree"]).split())

    def test_the_base_is_read_for_secrets_unless_its_main_is_trusted(self):
        base = {"repositories": ["Octo/Web"], "base": True, "prepare": "npm run prepare", "keep": ["gone.txt"]}
        found, facts = self.refresh({"web": base})
        self.assertEqual(self.held(found), {".gitignore", "kept.txt", "package.json"})
        self.assertEqual(json.loads(found["base.json"])["prepare"], "npm run prepare")
        self.assertIsNone(facts["image"])
        found, _ = self.refresh({"web": {**base, "trust_main": True}})
        self.assertEqual(self.held(found), {".env.example", ".gitignore", "kept.txt", "old.py", "package.json"})
        git(self.repo, "config", "remote.origin.url", "https://github.com/octo/another")
        self.assertRaises(client.Refused, self.refresh, {"web": base})

    def test_a_layer_of_another_repository_is_not_used(self):
        """An entry that names another repository now keeps its name, and the layer holds the files of the first."""
        (self.root / "built").mkdir()
        entry = {"web": {"repositories": ["octo/web"], "layer": {"inputs": ["package.json"]}}}
        for noted, used in (({}, True), ({"repository": "Octo/Web"}, True), ({"repository": "octo/other"}, False)):
            layer = {"name": "web-1", "tree": "t", "commit": "c", "inputs": {}, "rules": "r", **noted}
            (self.root / "built/web.json").write_text(json.dumps(layer))
            told = json.loads(self.refresh(entry)[0]["settings.json"])["layers"]
            self.assertEqual(told, {"web": {"name": "web-1", "tree": "t", "commit": "c", "inputs": {}}} if used else {})
            with unittest.mock.patch.multiple(client, SEED=self.root / "seed", LAYERS=self.root / "built", seed_facts=lambda: {"layers": {"web": layer}}):
                if used:
                    self.assertEqual(client.layer_for("web", None, False), "c")
                else:
                    with self.assertRaises(client.Refused) as refused:
                        client.layer_for("web", None, False)
                    self.assertIn("another repository", str(refused.exception))

    def test_a_base_may_come_from_master(self):
        git(self.repo, "update-ref", "refs/remotes/origin/master", "HEAD")
        git(self.repo, "update-ref", "-d", "refs/remotes/origin/main")
        web = {"repositories": ["octo/web"], "base": True}
        self.assertEqual(self.refresh({"web": web})[1]["commit"], git(self.repo, "rev-parse", "HEAD"))
        git(self.repo, "update-ref", "-d", "refs/remotes/origin/master")
        self.assertRaises(client.Refused, self.refresh, {"web": web})

    def test_a_base_too_large_for_the_boot_cd_says_so(self):
        with unittest.mock.patch.object(seed_iso, "MAX_FILE", 100), self.assertRaises(client.Refused) as refused:
            self.refresh({"web": {"repositories": ["octo/web"], "base": True}})
        self.assertIn("layer", str(refused.exception))

    def test_the_pin_of_the_image_belongs_to_the_files_of_main(self):
        pin = self.root / "pin"
        web = {"repositories": ["octo/web"], "base": True, "dependencies": {"names": ["package.json"], "folders": ["patches/"], "pin": str(pin)}}
        self.assertRaises(client.NotUsed, self.refresh, {"web": web})
        pin.write_text("0" * 64)
        with self.assertRaises(client.Refused) as refused:
            self.refresh({"web": web})
        digest = re.search("[0-9a-f]{64}", str(refused.exception)).group()
        pin.write_text(digest + "\n")
        facts = self.refresh({"web": web})[1]
        self.assertEqual(facts["image"], digest)
        with unittest.mock.patch.object(client, "seed_facts", lambda: facts):
            self.assertEqual(client.seed_version("web"), facts["version"])
            # A change that the guest does not know: named once, and an entry that it does not know at all is no job for it.
            client.say_once.cache_clear()
            for change, told in (({"repositories": ["octo/web", "octo/b"]}, 0), ({"keep": ["a"]}, 1), ({"send": ["a"]}, 1), ({"trust_main": True}, 1), ({"env": {"A": "1"}}, 1)):
                client.say_once.cache_clear()
                self.configure({"web": {**web, **change}, "new": {}})
                with unittest.mock.patch.object(client, "say") as said:
                    self.assertEqual([client.seed_version("web") for _ in range(3)], [facts["version"]] * 3)
                self.assertEqual(len([call for call in said.call_args_list if "pc-run --refresh brings the new one" in call.args[0]]), told)
            with self.assertRaises(client.NotUsed) as unknown:
                client.seed_version("new")
            self.assertTrue("does not know the environment new" in str(unknown.exception) and unknown.exception.lasting)
            pin.write_text("1" * 64)
            self.assertRaises(client.NotUsed, client.seed_version, "web")
        shot = client.Snapshot(self.repo, tempfile.mkdtemp(dir=self.root))
        number = lambda **wanted: client.dependencies(shot, "HEAD", {"paths": [], "names": ["package.json"], "folders": [], "ignore": {}, **wanted})
        self.assertEqual(number(), digest)
        self.assertEqual(number(paths=["package.json"]), digest)
        self.assertNotEqual(number(paths=["kept.txt"]), digest)
        self.assertNotEqual(number(names=["kept.txt"]), digest)
        (self.repo / "link").symlink_to("kept.txt")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "link")
        self.assertEqual(number(), digest)
        self.assertRaises(client.Refused, number, names=["link"])


class InstallTest(Case):
    def run_it(self, *words, code=0):
        done = subprocess.run(["bash", str(HERE / "install.sh"), *words], env={"PATH": os.environ["PATH"], "HOME": str(self.root)}, capture_output=True, text=True)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def test_it_installs_keeps_a_configuration_and_takes_only_its_own_files_away(self):
        program, link, mine = self.root / ".local/libexec/pc-run", self.root / ".local/bin/pc-run", '{"ssh": "mine"}'
        (self.config / "config.json").write_text(mine)
        (self.config / "environments.json").unlink()
        self.run_it()
        self.assertEqual((self.config / "config.json").read_text(), mine)
        self.assertEqual((self.config / "environments.json").read_bytes(), (HERE / "environments.example.json").read_bytes())
        for name in ("agent.py", "host.ps1", "relay.cs", "launch.sh", "layer.py", "door.py", "locks.py", "pc-run-renew.service", "pc-run-renew.timer", "seed_iso.py", "README.md", "SECURITY.md", *("docs/%s.md" % name for name in ("install", "connect-a-project", "in-your-checks", "troubleshooting", "reference", "state")), "layers/Dockerfile", "layers/common.sh", "layers/example.sh", *("layers/%s.sh" % name for name in client.RECIPES), "pc-run"):
            self.assertEqual((program / name).read_bytes(), (HERE / name).read_bytes())
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root)}
        self.assertIn("--pictures", subprocess.run([str(link), "--help"], env=env, capture_output=True, text=True, check=True).stdout)
        self.run_it()  # again, over itself
        for name in ("seed/seed.iso", "built/app.json"):
            (program / name).parent.mkdir()
            (program / name).write_text("x")
        (program / "notes.txt").write_text("mine")
        self.assertIn("notes.txt", self.run_it("--undo"))
        self.assertEqual([path.name for path in program.iterdir()], ["notes.txt"])
        self.assertFalse(link.is_symlink())
        self.assertEqual((self.config / "config.json").read_text(), mine)
        (program / "notes.txt").unlink()
        self.run_it("--undo")
        self.assertFalse(program.exists())
        self.run_it("--undo")

    def test_a_program_of_somebody_else_stays(self):
        link = self.root / ".local/bin/pc-run"
        link.parent.mkdir(parents=True)
        link.write_text("another tool")
        self.run_it(code=1)
        self.assertFalse((self.root / ".local/libexec/pc-run").exists())
        self.run_it("--undo")
        self.assertEqual(link.read_text(), "another tool")
        link.unlink()
        away = self.root / "away"
        (away / "seed").mkdir(parents=True)
        (self.root / ".local/libexec").mkdir()
        (self.root / ".local/libexec/pc-run").symlink_to(away)
        self.run_it(code=1)
        self.run_it("--undo", code=1)
        self.assertTrue((away / "seed").exists())
        (self.root / ".local/libexec/pc-run").unlink()
        self.run_it("--else", code=2)


class ReleaseTest(Case):
    """release.py in a repository of its own, whose history holds a name that its last commit no longer has."""

    def setUp(self):
        super().setUp()
        self.work, self.names, self.target = self.root / "work", self.root / "names.txt", self.root / "out/new"
        self.work.mkdir()
        self.target.parent.mkdir()
        self.names.write_text("acme[- ]corp\n\nmüller\n")
        for name in ("release.py", "pc-run"):
            shutil.copy(HERE / name, self.work / name)
        git(self.work, "init", "-q", "-b", "main")
        self.commit("a.txt", "for ACME corp")
        git(self.work, "remote", "add", "origin", "https://x.invalid/a/b")
        git(self.work, "tag", "old")
        self.commit("a.txt", "for all")

    def commit(self, name, text):
        (self.work / name).parent.mkdir(parents=True, exist_ok=True)
        (self.work / name).write_text(text)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", "work")

    def release(self, *words, code=0, author="Some One <me@example.org>"):
        done = subprocess.run([str(self.work / "release.py"), "--names", str(self.names), "--author", author, *words, str(self.target)], cwd=self.root, capture_output=True, text=True,
                              env={"PATH": os.environ["PATH"], "HOME": str(self.root), "GIT_DIR": str(self.work / ".git"), "TZ": "Somewhere-5"})
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        self.assertEqual((self.target.exists(), [path.name for path in self.target.parent.iterdir()]), (True, ["new"]) if not code else (False, []))
        return done.stdout + done.stderr

    def test_one_commit_without_history_or_remote(self):
        (self.work / "a.txt").write_text("not committed")
        (self.work / "new.txt").write_text("not committed")
        self.assertIn("3 files", self.release("--message", "first"))
        self.assertEqual(git(self.target, "log", "--all", "--format=%an %ae %cn %ce %s"), "Some One me@example.org Some One me@example.org first")
        self.assertRegex(git(self.target, "log", "--format=%ad %cd", "--date=raw"), r"^\d+ \+0000 \d+ \+0000$")
        self.assertEqual((git(self.target, "remote"), git(self.target, "tag"), git(self.target, "status", "--porcelain")), ("", "", ""))
        self.assertEqual((self.target / "a.txt").read_text(), "for all")
        self.assertTrue(os.access(self.target / "pc-run", os.X_OK))
        self.assertEqual(git(self.target, "rev-parse", "HEAD^{tree}"), git(self.work, "rev-parse", "HEAD^{tree}"))
        self.assertNotIn("for ACME", subprocess.run(["git", "cat-file", "--batch-all-objects", "--batch"], cwd=self.target, capture_output=True, check=True).stdout.decode(errors="replace"))

    def test_a_find_leaves_nothing(self):
        self.assertIn("'a.txt', line 1: a name", self.release("--from", "old", code=1))
        self.assertIn("the message, line 1: a name", self.release("--message", "by acme-corp", code=1))
        self.assertIn("the author, line 1: a name", self.release(code=1, author="Acme Corp <me@example.org>"))
        self.release(code=1, author="nobody")
        token = "gh" + "p_" + "e6" * 18
        for name, text, words in (("b.txt", "x\nMÜLLER", "'b.txt', line 2: a name"), ("c.txt", token, "'c.txt': a token"), (".env", "A=1", "'.env': its name looks secret"),
                                  ("Acme-Corp/x", "x", "the names of the files, line")):
            self.commit(name, text)
            seen = self.release(code=1)
            self.assertIn(words, seen)
            self.assertNotRegex(seen, "(?i)acme|müller|%s" % token)
            git(self.work, "rm", "-qrf", name)
            git(self.work, "commit", "-qm", "away")
        (self.work / "link").symlink_to("a.txt")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", "link")
        self.assertIn("is a link", self.release(code=1))
        self.names.write_text("\n")
        self.assertIn("names nothing", self.release(code=1))

    def test_nothing_that_is_there_is_touched(self):
        self.target.mkdir()
        done = lambda target: subprocess.run([str(self.work / "release.py"), "--names", str(self.names), "--author", "A <me@example.org>", str(target)], capture_output=True, text=True,
                                             env={"PATH": os.environ["PATH"], "HOME": str(self.root)})
        self.assertIn("is there already", done(self.target).stderr)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertIn("outside this repository", done(self.work / "x").stderr)


class DocumentTest(unittest.TestCase):
    def test_the_programs_of_the_linux_machine_need_no_newer_python_than_the_readme_says(self):
        """The grammar only: names that a later library brought are not found by this."""
        self.assertIn("Python 3.9 or later", (HERE / "README.md").read_text())
        for name in ("pc-run", "layer.py", "door.py", "locks.py", "seed_iso.py", "release.py"):
            ast.parse((HERE / name).read_text(), feature_version=(3, 9))

    def test_a_message_names_the_guide_where_it_lies(self):
        self.assertEqual(client.GUIDE, HERE / "docs/connect-a-project.md")
        self.assertTrue(client.GUIDE.exists())

    def test_every_link_between_the_guides_leads_somewhere(self):
        """Files and headings, in both languages."""
        def headings(page):
            text = re.sub(r"^```.*?^```", "", page.read_text(encoding="utf8"), flags=re.M | re.S)
            plain = (re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line) for line in re.findall(r"^#+ +(.+?) *$", text, re.M))
            return {re.sub(r"[^\w\- ]", "", line.lower()).replace(" ", "-") for line in plain}
        pages = [page for page in HERE.rglob("*.md") if not {".git", ".github"} & set(page.relative_to(HERE).parts)]
        self.assertGreater(len(pages), 5)
        for page in pages:
            text = re.sub(r"^```.*?^```", "", page.read_text(encoding="utf8"), flags=re.M | re.S)
            for link in re.findall(r"\]\(([^)\s]+)\)|(?:href|src|srcset)=\"([^\"]+)\"", text):
                link = "".join(link)
                if re.match(r"[a-z]+:", link):
                    continue
                name, _, heading = link.partition("#")
                target = (page.parent / name).resolve() if name else page
                self.assertTrue(target.exists(), "%s: %s" % (page, link))
                if heading:
                    self.assertIn(heading, headings(target), "%s: %s" % (page, link))


class TreeTest(unittest.TestCase):
    """Nothing of one installation in the repository: every path, address and account in it is one of the general ones."""

    KNOWN = {
        r"/home/([A-Za-z0-9_.-]+)": {"runner", "tester", "x", "a", "..", "me", "project", "layer.json"},
        r"/srv/([A-Za-z0-9_.-]+)": {"pc-run", "x"},
        r"\b[A-Z]:(?:\\\\|[\\/])([A-Za-z0-9_.-]+)": {"PC-Run", "a", "b", "x", "pc", "PC", "pc-images", "i", "Big", "..", "x.vhd", ".vhdx", "a.", "pc-run-image", "ProgramData", "Windows", "Tests", "Users", "pause.json"},
        r"github\.com[:/]([A-Za-z0-9_.-]+)/": {"octo", "OCTO", "OWNER", "example", "x", "actions", "gitlab.com", "pixelGQ", "microsoft", "rust-lang", "rust-cross", "tauri-apps", "archive"},
        r"\b([\w.+-]+@[\w-]+\.[a-z]{2,})\b": {"t@example.invalid", "me@example.org", "git@github.com", "git@gitlab.com", "git@git.example", "secret@example.sh", "hunter2@example.org", "pw@a.example"},
        r"\b((?:\d{1,3}\.){3}\d{1,3})\b": {"127.0.0.1", "10.0.0.4", "192.168.1.4", "0.0.1.0", "169.254.169.254", "168.63.129.16", "169.254.0.0", "10.0.0.0", "172.16.0.0", "192.168.0.0", "100.64.0.0"},
    }

    def test_every_name_in_the_tree_is_a_general_one(self):
        listed = subprocess.run(["git", "ls-files", "-z"], cwd=HERE, capture_output=True)
        names = listed.stdout.decode().split("\0")[:-1] if not listed.returncode else [path.name for path in HERE.iterdir() if path.is_file()]
        self.assertIn("pc-run", names)
        for name in names:
            if name.endswith((".png", ".ico")) or name == "app/ui/fluent/web-components.min.js":  # Microsoft's own file, unchanged
                continue
            # The numbers of a drawing look like addresses, and so does the version of a compiler.
            text = re.sub(r' d="[^"]*"', "", (HERE / name).read_text(encoding="utf8")).replace("14.44.17.14", "")
            for pattern, known in self.KNOWN.items():
                if name == "test_door.py" and "127.0.0.1" in known:  # it needs one of every kind
                    continue
                found = set(re.findall(pattern, text))
                self.assertLessEqual(found, known, "%s: %s" % (name, sorted(found - known)))


if __name__ == "__main__":
    unittest.main()
