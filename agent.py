"""The agent inside the guest of pc-run: takes jobs over the Hyper-V socket and runs each in its own sandbox.

Root in a disposable, offline guest. A job is code written by an agent: it runs as an unprivileged user
over a throwaway layer of the file system and talks to nobody. The guest turns itself off when idle."""
from collections import Counter, deque
import fnmatch
import hmac
import json
import math
import operator
import os
from pathlib import Path
import re
import secrets
import select
import shlex
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tarfile
import threading
import time

SEED = Path(__file__).resolve().parent  # the boot CD, wherever the image mounts it
DISK = Path("/srv/pc-run")  # the work disk, new at every boot
STORES = DISK / "stores"  # one repository per project with the objects received since the boot; its jobs read it
BASE_STORE = STORES / "base.git"  # the main from the seed; every store of the environment with the base builds on it
BASE = DISK / "base"  # the prepared layer of that environment
HOME = Path("/home/runner")  # both from the settings, see main
USER = "runner"
STORE_USER = "nobody"
HOST_CID = 2
MAX_FRAME = 1024 * 1024
MAX_PACK = 256 * 1024**2
MAX_JOB = 256 * 1024
MAX_QUEUE = 40
JOB_DISK = 6 * 1024**3  # what one job may write: half of the work disk, so that no job alone fills it for the others
MAX_DEPTH = 60  # of folders in the results; os.fwalk keeps a file open for each, and the agent has 1024 for all jobs
UNPROVEN = 32  # connections that have not shown the key yet: so many at once, and so many seconds each
UNPROVEN_SECONDS = 10
SILENCE = 300  # seconds after which a client that still has to say something is gone; nothing is read while its job waits or runs
NONCE = re.compile("[0-9a-f]{64}")
CHUNK = 64 * 1024
SLICE = "pcrun.slice"
TREE = re.compile("[0-9a-f]{40}")
PROJECT = re.compile("[0-9a-f]{16}")
SAFE_ENV = re.compile("[A-Za-z_][A-Za-z0-9_]{0,63}")
GIT = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
       "GIT_AUTHOR_NAME": "pc-run", "GIT_AUTHOR_EMAIL": "pc-run@localhost", "GIT_COMMITTER_NAME": "pc-run",
       "GIT_COMMITTER_EMAIL": "pc-run@localhost", "GIT_AUTHOR_DATE": "@0 +0000", "GIT_COMMITTER_DATE": "@0 +0000"}
MAX_PACKAGE = 256 * 1024


def package_content(data, leave_out):
    """A JSON file without the top-level keys that decide no installed package (exports in a package.json), or None
    when it is not plain enough to compare by content. The same function is in pc-run."""
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("a key twice")
        return dict(pairs)

    def refuse(number):
        raise ValueError("two spellings could read as the same number")

    try:
        package = json.loads(data.decode("utf8"), object_pairs_hook=unique, parse_float=refuse, parse_constant=refuse)
        if len(data) > MAX_PACKAGE or not isinstance(package, dict):
            return None
        return json.dumps({key: value for key, value in package.items() if key not in leave_out}, sort_keys=True).encode("ascii")
    except (ValueError, RecursionError):
        return None


class Refused(Exception):
    """The job cannot run here; the text goes to the client with the exit code."""

    def __init__(self, text, code=78, again=False):
        super().__init__(text)
        self.code, self.again = code, again  # again: the client may start anew at once


class Crowded(Refused):
    """The guest had no memory left for all its jobs, and this one had to go. That says nothing about its command."""

    def __init__(self, peak):
        super().__init__("the guest had no memory left for all its jobs, so this one starts again. Its command did nothing wrong", 75, True)
        self.memory_mb = peak // 1024**2


class DiskFull(Refused):
    """The work disk that all jobs share was full while a job ran that ended red. That says nothing about its command."""

    def __init__(self, text):
        super().__init__(text, 75)


class Gone(Exception):
    """The client closed the connection."""


def log(*parts):
    print("pc-run:", *parts, file=sys.stderr, flush=True)


def proof(key, role, *said):
    """Shows that this side has the key without sending it. The role keeps one side's proof from being sent back as the
    other's. The same function is in pc-run and in relay.cs."""
    return hmac.new(key.encode(), "\0".join(("pc-run " + role, *said)).encode(), "sha256").hexdigest()


def remove(path):
    """A job can leave folders deeper than Python follows; rm goes down any depth."""
    subprocess.run(["rm", "-rf", "--one-file-system", "--", str(path)], check=False, stderr=subprocess.DEVNULL)


def as_user(user, *argv):
    return ["setpriv", "--reuid", user, "--regid", "nogroup" if user == STORE_USER else user, "--clear-groups",
            "--no-new-privs", "--bounding-set=-all", "--inh-caps=-all", *argv]


class Store:
    """The objects of one project, and the snapshots it holds completely. No job reads another project's."""

    def __init__(self, path, below=None):
        self.path, self.below = path, below
        self.known = {}
        self.lock = threading.Lock()
        subprocess.run(as_user(STORE_USER, "git", "init", "-q", "--bare", str(path)), env=GIT, check=True,
                       stdout=subprocess.DEVNULL)
        if below:
            subprocess.run(as_user(STORE_USER, "tee", str(path / "objects/info/alternates")), check=True,
                           input=("%s\n" % (below.path / "objects")).encode(), stdout=subprocess.DEVNULL)

    def git(self, *args, data=None, stdin=None):
        options = {"input": data} if stdin is None else {"stdin": stdin}
        return subprocess.run(as_user(STORE_USER, "git", "--git-dir", str(self.path), *args), env=GIT, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, **options).stdout

    def paths(self):
        """What a job of this project may read."""
        return [self.path] + ([self.below.path] if self.below else [])

    def add(self, *trees):
        with self.lock:
            for tree in trees:
                self.known[tree] = time.time()

    def recent(self):
        with self.lock:
            own = sorted(self.known, key=self.known.get)[-60:]
        return (self.below.recent() if self.below else []) + own


class LayerStore:
    """The project's main inside its layer: read-only, complete, the base of that project's store."""
    below = None

    def __init__(self, path, tree):
        self.path, self.tree = path, tree

    def paths(self):
        return [self.path]

    def recent(self):
        return [self.tree]


class Peer:
    """Frames over one connection: a type letter, the length, the bytes."""

    def __init__(self, sock):
        self.sock = sock
        self.lock = threading.Lock()

    def send(self, kind, data=b""):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        view = memoryview(kind + struct.pack(">I", len(data)) + data)
        with self.lock:
            while view:
                try:
                    view = view[self.sock.send(view, socket.MSG_DONTWAIT):]
                except BlockingIOError:
                    # A client that stops reading loses its job after a minute, not the slot for everybody.
                    if not select.select([], [self.sock], [], 60)[1]:
                        raise Gone from None
                except OSError as error:
                    raise Gone from error

    def exactly(self, count):
        data = bytearray()
        while len(data) < count:
            if not select.select([self.sock], [], [], SILENCE)[0]:  # it would keep an idle guest awake, with its memory
                raise Gone
            try:
                part = self.sock.recv(min(count - len(data), CHUNK))
            except OSError as error:
                raise Gone from error
            if not part:
                raise Gone
            data += part
        return bytes(data)

    def receive(self, limit=MAX_FRAME):
        head = self.exactly(5)
        size = struct.unpack(">I", head[1:])[0]
        if size > limit:
            raise Refused("frame too large")
        return head[:1], self.exactly(size)


# The numbers of the queue. What they do in each case stands in queue-cases.json.
LATE = 600  # seconds after which a waiting job counts as late: every second start is for the oldest of them
SHARE_SECONDS = 3600  # what a project and a chat used of the PC in this time decides who is next
CHAT_PLACES = 2  # so many long jobs of one chat run at a time while others wait, and so many quick ones; so many may be first
TRIALS = 2  # so many new commands may hold a quick place at a time, also those that turned out to be long
PASS_SECONDS, PASSES = 120, 2  # see Queue.passes
# The restart for a newer version holds nobody back until it is near: when all that runs is known to end within DRAIN_SOON
# seconds, only quick jobs start beside it, for DRAIN_SECONDS at most and again DRAIN_PAUSE later.
DRAIN_SOON, DRAIN_SECONDS, DRAIN_PAUSE = 120, 180, 300
PRESSING = 600  # seconds after which a client that this guest is too old for may start that too
UNKNOWN_CPU = 1.0  # processors for a command that never ran, and the MB: about the average of a thousand of them
UNKNOWN_MB = 700  # the same number is in pc-run
LOW_MB = 300  # when less is free in the guest, one job has to start again, before all of them stand still
KEPT_MB = 500  # of the guest's memory that the queue never promises to a job
PAUSE_SECONDS = 30  # without a job, before the guest restarts for another size: work often comes in a row, and a start takes longer
STEADY = 20  # seconds over which is averaged what the jobs and the rest of the PC use: both swing between nothing and everything


def named(job):
    way = "urgent (%s): " % job["urgent"] if job["urgent"] else "first (%s): " % job["first"] if job["first"] else ""
    return "%s: %s%s" % (job["owner"], way, job["title"])


class Queue:
    """Next is an urgent job, one per clone, then one sent with --first, two per chat; then the job whose project used least of
    the PC in the last hour, of those the one whose chat did, then the oldest. Between two of all these goes the oldest one that
    has waited long or through a pause, but before an urgent one only when the last such start was urgent too. While another chat
    waits, a chat gets no third long place, no third quick one and no fifth in all, however many worktrees it works in. When the
    next one finds no room, others that do go on; for one that has waited long that ends after PASS_SECONDS, and then only quick
    ones pass until it has its room.
    It starts only when there is enough for it beside the others, so that what runs ends at full speed: 1 processor for a quick
    or an urgent one, for a long one what its command used last time, and the memory its command took last time. The first urgent
    one waits for no processor: somebody stands still until it ends, and the others lose little. What runs counts for what it
    really uses. The slots are the upper limit, the last ones are not for long jobs unless they are urgent.
    Quick is a command that took under a minute last time; one of them may always run beside the long ones. Most commands are new
    and half of those take under a minute too: they may try a quick place, and count as long after a minute."""

    def __init__(self, slots, quick_slots=0):
        self.slots, self.quick_slots = slots, quick_slots
        self.processors = 4  # those that a new job may count on, see Guest.share
        self.memory_mb = 4000  # the same for memory; measured when the guest is ready
        self.looked = float("-inf")  # when the queue last saw what the running jobs hold
        self.changed = threading.Condition()
        self.running = []
        self.waiting = []
        self.ended = deque(maxlen=20)  # (when, what the greeting says of it) of the last ones that had begun
        self.used = []  # what ended jobs used of the PC: [(when it ended, processor seconds, project, chat)]
        self.connections = self.jobs = 0
        self.idle_since = time.monotonic()
        self.other_size_since = None  # a start now would bring clearly more or less memory
        self.newer = False  # a newer version waits for this guest to end
        self.pressed = float("-inf")  # when a client last said that it has waited long for that
        self.draining = None  # since when only quick jobs start, so that this guest can end
        self.rests_until = 0  # after a try that took too long
        self.owes = ""  # whether jobs started before the oldest one that has waited long, see owed
        self.last_order = float("-inf"), "", [], [], []  # see order
        self.stuck = None, 0  # the number of the next job, and since when it finds no room

    @staticmethod
    def is_quick(job):
        """A promise for a minute: one that runs longer counts as a long one."""
        return (job["quick"] or job.get("trial", False)) and time.time() - job["started"] < 60

    @staticmethod
    def is_late(job):
        return job.get("held", 0) > 0 or time.time() - job["queued"] > LATE

    def takes(self, job, seconds):
        """What so many seconds of a job use of the PC, in processor seconds. It holds a place too, so one processor is the least."""
        return max(0, seconds) * max(1, self.uses(job))  # a clock can jump back

    def shares(self):
        """What each project and each chat used of the PC lately."""
        now, projects, chats = time.time(), Counter(), Counter()
        self.used = [item for item in self.used if item[0] > now - SHARE_SECONDS]
        for _, taken, project, chat in [*self.used, *((now, self.takes(job, now - job["started"]), job["environment"], job["chat"]) for job in self.running)]:
            projects[project] += taken
            chats[chat] += taken
        return projects, chats

    @staticmethod
    def place(job):
        """Whose place it takes, and whether only a quick one. A new command takes a long one, also on trial: half of them turn out to be long."""
        return job["chat"], job["quick"] and time.time() - job.get("started", float("inf")) < 60

    def places(self):
        return Counter(map(self.place, self.running))

    def free(self, waiting, places):
        """Those of the waiting jobs that the limits of their chat let start: so many places of a kind, and twice as many in all, for a quick
        one that runs on counts as a long one. Everybody when only one chat waits, or when each of them has its places."""
        def has_its_places(job):
            chat, quick = self.place(job)
            return places[chat, quick] >= CHAT_PLACES or places[chat, True] + places[chat, False] >= 2 * CHAT_PLACES
        if len({job["chat"] for job in waiting}) < 2:
            return waiting
        return [job for job in waiting if job["urgent"] or job["first"] or not has_its_places(job)] or waiting

    def may_try(self, job):
        """Whether a new command may have a quick place. It needs a processor that is free, so beside a neighbour all stay in their share."""
        quick = sum(map(self.is_quick, self.running))
        used = sum(self.uses(item) for item in self.running if not self.is_quick(item))
        return job["seconds"] is None and sum(item.get("trial", False) for item in self.running) < TRIALS and used + quick + 1 <= self.processors

    def uses(self, job):
        """What a running job counts for: at first what is expected of it, after some seconds what was measured, but never
        more than expected. A hungry one takes all that is there, and gives it up when others start."""
        return max(0.5, min(job["processors"], job.get("uses", job["processors"])))

    def meter(self, seconds, weight):
        """The relay's word came: so many seconds passed since the last one, and count so much of the average."""
        with self.changed:
            for job in self.running:
                spent = cpu_seconds("pcjob-%d.service" % job["number"])
                if job.get("spent"):  # it runs, and is no longer checked out or prepared
                    job["uses"] += ((spent - job["spent"]) / seconds - job["uses"]) * weight
                else:
                    job["uses"] = job["processors"]
                job["spent"] = spent

    def fits(self, job):
        """Quick jobs do not count for a long one, or a stream of them would keep it waiting for ever."""
        long = [item for item in self.running if not self.is_quick(item)]
        quick, used = len(self.running) - len(long), sum(map(self.uses, long))
        if job["urgent"] and (used + 1 <= self.processors or not any(item["urgent"] for item in self.running)):
            return True
        if job["quick"]:
            return not quick or used + quick + 1 <= self.processors
        return not long or (len(long) < self.slots - self.quick_slots and used + job["processors"] <= self.processors)

    def look(self):
        """What each running job holds, once a second at most: all who wait ask for it."""
        if time.monotonic() - self.looked < 1:
            return
        self.looked = time.monotonic()
        for job in self.running:
            try:
                job["held_mb"] = held("pcjob-%d" % job["number"]) // 1024**2
            except (OSError, ValueError, KeyError):  # its command did not begin yet
                job["held_mb"] = None

    @staticmethod
    def claims(job):
        """What a running job counts for: what is expected of it, or what it holds when that is more."""
        return max(job["memory_mb"], job.get("held_mb") or 0)

    def room(self, job):
        """Memory for the job. The guest has no swap, so what the others may still take stays theirs."""
        return job["memory_mb"] <= self.left()

    def left(self):
        """The MB that the running jobs neither hold nor may still take."""
        claimed = sum(map(self.claims, self.running))
        held_now = sum(item.get("held_mb") or 0 for item in self.running)
        return min(self.memory_mb - claimed, available_mb() - KEPT_MB - claimed + held_now)

    def relieve(self):
        """The guest is nearly out of memory, as jobs took more than was expected of them: the job that has to start again, or
        None. Of those whose memory helps it is the one furthest above what was expected of it, then the last one to start; an urgent or
        first one only when there is no other."""
        with self.changed:
            if available_mb() >= LOW_MB or len(self.running) < 2 or any(job.get("leaves") for job in self.running):
                return None
            self.looked = float("-inf")
            self.look()
            large = [job for job in self.running if (job["held_mb"] or 0) >= LOW_MB]
            job = max(large, key=lambda job: (not (job["urgent"] or job["first"]), max(0, job["held_mb"] - job["memory_mb"]), job["started"]), default=None)
            if job:
                job["leaves"] = True
                log("only %d MB are free, this one starts again: %s, %d MB" % (available_mb(), named(job), job["held_mb"]))
            return job

    def next(self):
        """The job that may start now, or None."""
        return self.pick()[0]

    def pick(self):
        """That job, and whether it only tries a quick place, see may_try."""
        self.look()
        free = set(map(id, self.free(self.waiting, self.places())))
        order = [job for job in self.order() if id(job) in free]
        if self.draining is not None:
            # They use the time until the long one ends, but do not put it off.
            order = [job for job in order if job["quick"] or job["urgent"]] if self.holder() else []
        if not order or not self.running:
            return (order[0] if order and not self.arriving() else None), False
        if len(self.running) >= self.slots:
            return None, False
        if short_of(disk_room(DISK), ROOM):
            return None, False
        first = order[0]
        if self.fits(first) and self.room(first):
            return first, False
        if job := self.passes(first, order):
            return job, False
        # One that waits for memory only lets one quick one pass at a time, or it would never get it. When it has waited long, the next one
        # passes only after the end of the last, also of one that took longer than promised: a row of these would hold the memory for good.
        # One from before that moment keeps nobody waiting, it is through some time.
        lacks, since = first["memory_mb"] > self.left(), first["queued"] + first.get("held", 0) + LATE
        late = time.time() > since
        row = any((job["quick"] or job.get("trial")) and job["started"] > since for job in self.running)
        if lacks and (self.fits(first) and any(map(self.is_quick, self.running)) or row):
            return None, False
        if job := next((job for job in order if job["quick"] and self.fits(job) and self.room(job)), None):
            return job, False
        if first["urgent"] or first["first"]:  # what these wait for goes to nobody else
            return (first, True) if self.may_try(first) and self.room(first) else (None, False)
        # What one that has waited long lacks is not given away for long: memory not at all, processors after PASS_SECONDS no more. A pause
        # does not count here: after it everybody is late, and each large one would keep its room at once.
        if late and (lacks or time.monotonic() - self.stuck[1] >= PASS_SECONDS):
            return None, False
        others = [job for job in order if not (late and job["chat"] == first["chat"])]  # a second place would only keep it waiting
        if job := next((job for job in others if self.may_try(job) and self.room(job)), None):
            return job, True
        return (None if late else next((job for job in order if self.fits(job) and self.room(job)), None)), False

    def why(self):
        """What the next job waits for, in words, by the same rules as next; nothing when none waits or it is about to start."""
        with self.changed:
            if not self.waiting:
                return ""
            job = self.order()[0]
            if self.draining is not None and not (self.holder() and (job["quick"] or job["urgent"])):
                return "the guest restarts first, for a newer version"
            if not self.running or self.pick()[0] is job:
                return ""
            if len(self.running) >= self.slots:
                return "a place: all %d are taken" % self.slots
            if short := short_of(disk_room(DISK), ROOM):
                return "room on the work disk that all jobs share: at the moment %s, and another job starts beside these only with %d GB" % (short, ROOM[0] // 1024)
            self.look()
            if not self.fits(job):
                return self.why_no_processors(job)
            return "" if self.room(job) else self.why_no_memory(job)

    def why_no_processors(self, job):
        long = [item for item in self.running if not self.is_quick(item)]
        small = job["quick"] or job["urgent"]
        if not small and len(long) >= self.slots - self.quick_slots:
            return "a place: all %d for long jobs are taken" % (self.slots - self.quick_slots)
        used = sum(map(self.uses, long)) + (len(self.running) - len(long) if job["quick"] and not job["urgent"] else 0)
        return "processors: it needs %.1f, the running jobs use %.1f of the %.1f that all may use now" % (1 if small else job["processors"], used, self.processors)

    def why_no_memory(self, job):
        return "memory: it needs %d MB, %d of the guest's %d MB for jobs are left" % (job["memory_mb"], max(0, self.left()), self.memory_mb)

    def passes(self, head, order):
        """The urgent or first job that goes before the next one, a job that comes now for its long wait and finds no room for
        PASS_SECONDS: twice at most, and each time after such a wait, so that it gets its room in the end."""
        if self.stuck[0] != head["number"]:
            self.stuck = head["number"], time.monotonic()
        if head["urgent"] or head.get("passed", 0) >= PASSES or time.monotonic() - self.stuck[1] < PASS_SECONDS:
            return None
        return next((job for job in order[1:] if (job["urgent"] or job["first"] and not head["first"]) and self.fits(job) and self.room(job)), None)

    def arriving(self):
        """After a start all who waited for it come at once: the oldest shall be first, not the fastest upload."""
        return self.jobs > len(self.waiting) and time.monotonic() - min(job["entered"] for job in self.waiting) < 5

    def holder(self):
        """The long job that a renewal waits for."""
        return next((job for job in self.running if not self.is_quick(job)), None)

    def renewal(self):
        """That job in words, or nothing."""
        holder = self.holder() if self.draining is not None else None
        return self.titles([holder])[0] if holder else ""

    def oldest_late(self, jobs):
        return min((job for job in jobs if self.is_late(job) and not job["urgent"]), key=lambda job: (job["queued"], job["number"]), default=None)

    @staticmethod
    def owed(owes, job, oldest):
        """What the queue owes to the oldest late job after this start: nothing when it was that one, else a start before the
        next ordinary or first one, and before the next urgent one only after an urgent one."""
        return "" if job is oldest else "urgent" if job["urgent"] or owes == "urgent" else "any"

    def order(self):
        """The waiting jobs in the order they will start, as far as known now. All who wait ask for it, and for many it takes long, so half a
        second the last answer counts, as long as the same jobs run and wait."""
        now, running, waiting = time.time(), list(self.running), list(self.waiting)
        at, *known, order = self.last_order
        same = lambda these, those: len(these) == len(those) and all(map(operator.is_, these, those))
        if not (0 <= now - at < 0.5 and known[0] == self.owes and same(known[1], running) and same(known[2], waiting)):
            order = self.new_order()
            self.last_order = now, self.owes, running, waiting, order
        return list(order)

    def new_order(self):
        projects, chats = self.shares()
        places = self.places()
        left, order, owes = list(self.waiting), [], self.owes
        while left:
            may = self.free(left, places)
            job = min(may, key=lambda item: (not item["urgent"], not item["first"], *(
                () if item["urgent"] or item["first"] else (projects[item["environment"]], chats[item["chat"]])),
                item["queued"], item["number"]))
            oldest = self.oldest_late(may)
            if oldest and (owes == "urgent" or owes and not job["urgent"]):
                job = oldest
            owes = self.owed(owes, job, oldest)
            left.remove(job)
            places[self.place(job)] += 1
            taken = self.takes(job, job["seconds"] or 60)
            projects[job["environment"]] += taken
            chats[job["chat"]] += taken
            order.append(job)
        return order

    def enter(self, job, peer):
        with self.changed:
            if len(self.waiting) >= MAX_QUEUE:
                raise Refused("the queue is full (%d jobs)" % MAX_QUEUE, 75)
            job["queued"], job["entered"] = time.time() - job["waited"], time.monotonic()
            second = ""
            for way, whose, most in ("urgent", "project", 1), ("first", "chat", CHAT_PLACES):  # with more, everybody would come that way
                same = [item for item in [*self.running, *self.waiting] if item[way] and item[whose] == job[whose]]
                if job[way] and len(same) >= most:
                    job[way], second = "", ", ".join(map(named, same))
            self.waiting.append(job)
            self.changed.notify_all()
        told = None
        try:
            while True:
                with self.changed:
                    next_one, trial = self.pick()
                    if next_one is job:
                        head = self.order()[0]
                        if head is not job and (job["urgent"] or job["first"]) and self.draining is None:
                            head["passed"], self.stuck = head.get("passed", 0) + 1, (None, 0)
                        self.owes = self.owed(self.owes, job, self.oldest_late(self.free(self.waiting, self.places())))
                        job["trial"] = trial
                        self.waiting.remove(job)
                        job["started"] = time.time()
                        self.running.append(job)
                        self.changed.notify_all()
                        return
                    order = self.order()
                    holder = self.holder() if self.draining is not None else None
                    news = (order.index(job) + 1, tuple(item["number"] for item in self.running), holder and holder["number"])
                    if news == told:
                        self.changed.wait(1)
                    line = {"place": news[0], "waiting": len(order), "running": self.titles(), "renewal": self.renewal(),
                            "urgent": [named(item) for item in order if (item["urgent"] or item["first"]) and item is not job], "second": second}
                # Outside the lock: a client that reads slowly must not hold up the queue.
                if news != told:
                    told = news
                    peer.send(b"Q", line)
                if gone(peer.sock):
                    raise Gone
        except BaseException:
            with self.changed:
                if job in self.waiting:
                    self.waiting.remove(job)
                self.changed.notify_all()
            raise

    def leave(self, job):
        with self.changed:
            if job in self.running:
                self.running.remove(job)
                if job.get("end"):
                    now = time.time()
                    self.ended.append((now, {**self.who(job), "waited_s": self.waited(job, job["started"]), "ran_s": round(max(0, now - job["started"])),
                                             "end": job["end"][0], "why": job["end"][1]}))
                self.used.append((time.time(), self.takes(job, time.time() - job["started"]), job["environment"], job["chat"]))
            self.changed.notify_all()

    def titles(self, jobs=None):
        return ["%s, %d s" % (named(job), time.time() - job["started"]) for job in (self.running if jobs is None else jobs)]

    def queued(self):
        with self.changed:
            return ["%s, waiting %d s%s" % (named(job), time.time() - job["queued"] - job.get("held", 0),
                                            " and %d s of a pause" % job["held"] if job.get("held") else "") for job in self.order()]

    @staticmethod
    def who(job):
        return {"n": job["number"], "owner": job["owner"], "title": job["title"]}

    @staticmethod
    def waited(job, until):
        """Without the time of a pause."""
        return round(max(0, until - job["queued"] - job.get("held", 0)))

    def entries(self):
        """The same for a program: each running and waiting job with what it needs, and how the last ones ended."""
        with self.changed:
            now = time.time()
            jobs = [{**self.who(job), "state": state, "age_s": self.waited(job, now) if state == "waiting" else round(max(0, now - job["started"])),
                     "waited_s": self.waited(job, now if state == "waiting" else job["started"]), "pause_s": round(job.get("held", 0)),
                     "usual_s": job["seconds"], "mb": job["memory_mb"], "processors": round(job["processors"], 1),
                     "way": "urgent" if job["urgent"] else "first" if job["first"] else "", "reason": job["urgent"] or job["first"]}
                    for state, those in (("running", self.running), ("waiting", self.order())) for job in those]
            return {"jobs": jobs, "ended": [{**said, "ago_s": round(max(0, now - at))} for at, said in self.ended]}

    def connection(self, change):
        with self.changed:
            self.connections += change

    def job(self, change):
        """Only jobs keep the guest awake, not the relay's word every few seconds."""
        with self.changed:
            self.jobs += change
            self.idle_since = time.monotonic()

    def idle(self, fault):
        """Seconds without a job, or None while there is one."""
        with self.changed:
            # A newer version waits for this. Who waits here starts again in the next guest.
            if self.draining is not None and not self.running:
                return float("inf")
            if fault:  # a guest that did not get ready starts anew for the next job, once the clients know
                return None if self.connections else float("inf")
            if self.jobs:
                return None
            now = time.monotonic()
            if self.other_size_since is not None and now - max(self.idle_since, self.other_size_since) > PAUSE_SECONDS:
                return float("inf")
            return now - self.idle_since

    def other_size(self, other):
        with self.changed:
            self.other_size_since = (self.other_size_since or time.monotonic()) if other else None

    def wish(self):
        """Why the guest wants to restart, or nothing."""
        return "version" if self.newer else ""

    def renew(self):
        """Begins to drain or gives it up; every few seconds, with the relay's word."""
        with self.changed:
            now = time.monotonic()
            if self.draining is not None:
                if self.running and now - self.draining >= DRAIN_SECONDS:
                    log("no restart yet, everything goes on")
                    self.draining, self.rests_until = None, now + DRAIN_PAUSE
                    self.changed.notify_all()
            elif self.wish() and (not self.running or now >= self.rests_until and self.worth_draining()):
                log("only quick jobs until the restart; %d wait" % len(self.waiting))
                self.draining = now
                self.changed.notify_all()

    def worth_draining(self):
        """Whether the guest will be through soon, or somebody has waited long for the next one. That nobody waits here is
        no reason: whoever comes would have to, and without anybody the restart comes when the last job ends."""
        # A job far over the time it took last has none that is known.
        left = [job["started"] + job["seconds"] - time.time() if job["seconds"] else None for job in self.running]
        left = [None if item is None or item < -DRAIN_SOON else item for item in left]
        if any(item is not None and item > DRAIN_SECONDS for item in left):
            return False
        return time.monotonic() - self.pressed < 60 or all(item is not None and item <= DRAIN_SOON for item in left)


def cpu_seconds(job=""):
    """What all jobs have used since the guest started, or one of them."""
    try:
        text = Path("/sys/fs/cgroup", SLICE, job, "cpu.stat").read_text()
        return int(re.search(r"usage_usec (\d+)", text).group(1)) / 1e6
    except (OSError, AttributeError):
        return 0.0


def group(unit):
    """Where the kernel keeps its numbers of one job; readable in the job too."""
    return Path("/sys/fs/cgroup/%s/%s.service" % (SLICE, unit))


def held(unit):
    """The bytes a job holds, without the file cache, which the kernel takes back when somebody needs the memory."""
    used = dict(line.split() for line in (group(unit) / "memory.stat").read_text().splitlines())
    return int(used["anon"]) + int(used["shmem"])


def stopped_for_memory(place):
    """How often the kernel stopped a program of these jobs for memory, and how often a job was at its own limit. Of all jobs
    together it also counts those that are gone."""
    events = dict(line.split() for line in (place / "memory.events").read_text().splitlines())
    return int(events["oom_kill"]), int(events["oom"])


def meminfo_mb(name):
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith(name + ":"):
            return int(line.split()[1]) // 1024
    return 0


def available_mb():
    return meminfo_mb("MemAvailable")


def gone(sock):
    """Whether the client closed its end; after the job was sent it writes nothing more."""
    try:
        return sock.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b""
    except BlockingIOError:
        return False
    except OSError:
        return True


def text(value, limit, name):
    if not isinstance(value, str) or not 0 < len(value) <= limit or "\0" in value:
        raise Refused("invalid %s" % name)
    return value


WORD = r"""(?:"(?:\\(?:[\s\S]|\Z)|[^"\\])*(?:"|\Z)|'[^']*(?:'|\Z)|\\[\s\S]|[^\s;&|<>()"'\\])+"""  # as the shell reads it, also when its end is cut off
SECRET_WORD = r"[\w-]{0,40}(?:token|passw|passphrase|pwd|secret|credential|(?:api|access|private)[-_]?key|auth|bearer|cookie)[\w-]{0,40}"
HIDDEN_IN_TEXT = (
    (re.compile(r"(://)[^\s/@]*@"), r"\1...@"),
    (re.compile(r"([A-Za-z_][\w-]*\+?=)" + WORD), r"\1..."),  # assignments, --name=value, and the parts of an address
    (re.compile(r"(\s(?:-[A-Za-z]*u|--user|--proxy-user)\s*)(?=[\"']?[^\s:\"']*:)" + WORD), r"\1..."),  # name:password
    (re.compile(r"(\bsshpass\s+-p\s*|\s--pass\s+)" + WORD), r"\1..."),
    # Programs with a short option for it. mysql takes it without a space; behind one stands the name of a database.
    (re.compile(r"(\b(?:mysql|mariadb)[\w-]*\s(?:[^\n;|&]*?\s)?-p(?=\S)|\b(?:login|mongo[a-z]*)\s(?:[^\n;|&]*?\s)?-p\s*|\b(?:redis|valkey)-cli\s(?:[^\n;|&]*?\s)?-a\s*)" + WORD), r"\1..."),
    (re.compile(r"\b(?=[\w+=-]*\d)(?=[\w+=-]*[A-Z])(?=[\w+=-]*[a-z])[\w+=-]{20,}|\b[0-9a-f]{32,}\b"), "..."),  # looks like a key or packed data
)
HIDDEN = (  # in a command. A reason is a sentence, in which these would hide "reset" after "password"
    (re.compile(r"""(\b%s\\?["']?\s*:\s*)(?:\\?["'](?:\\[^"']|[^"'\\])*|[^"'\n]+)""" % SECRET_WORD, re.I), r"\1..."),  # a header, JSON
    (re.compile(r"(\b%s\s+(?:=\s*)?)(?![-.=])%s" % (SECRET_WORD, WORD), re.I), r"\1..."),
    *HIDDEN_IN_TEXT,
)


def shown(value, length, hidden=HIDDEN):
    """A command or a reason as others may read it, without values that can be secret: every client gets it, and with tray_port every program on the PC.
    Too much hidden does no harm here, and a secret that stands there as a plain word is not found."""
    value = value[:600]  # the patterns take long for a long text that is made for it
    for pattern, instead in hidden:
        value = pattern.sub(instead, value)
    return value[:length]


def relative(value, name):
    path = Path(text(value, 400, name))
    if path.is_absolute() or ".." in path.parts or ".git" in path.parts:
        raise Refused("%s must stay inside the repository" % name)
    return str(path)


def expected(last):
    """What the client remembers of this command: [seconds, MB, processors in use on average]. It only moves the job in the
    queue. A quarter more than the average, as a job uses more at its busiest."""
    known = isinstance(last, list) and len(last) in (2, 3) and all(type(value) in (int, float) and value >= 0 for value in last)
    return {"quick": known and last[0] < 60, "seconds": last[0] if known else None, "memory_mb": min(max(last[1], 200), 2300) if known else UNKNOWN_MB,
            "processors": min(max(last[2] * 1.25, 0.5), 4) if known and len(last) == 3 else UNKNOWN_CPU}


def parse_job(data, environments):
    try:
        job = json.loads(data)
        if not isinstance(job, dict):
            raise ValueError
    except ValueError as error:
        raise Refused("invalid job") from error
    name = job.get("environment")
    if name not in environments:
        raise Refused("unknown environment; known: " + ", ".join(sorted(environments)))
    env = job.get("env", {})
    if not isinstance(env, dict) or not all(
            SAFE_ENV.fullmatch(key) and isinstance(value, str) and len(value) < 8192 for key, value in env.items()):
        raise Refused("invalid env")
    for key in ("head", "base", "tree"):
        if not TREE.fullmatch(str(job.get(key))):
            raise Refused("invalid %s" % key)
    if not PROJECT.fullmatch(str(job.get("project"))):
        raise Refused("invalid project")
    gets = job.get("get", [])
    if not isinstance(gets, list) or len(gets) > 20:
        raise Refused("invalid get")
    least = job.get("least_mb", 0)  # what it held when the guest had no memory left for it
    if type(least) is not int or not 0 <= least <= 999999:
        raise Refused("invalid memory")
    guess = expected(job.get("last"))
    guess["memory_mb"] = max(guess["memory_mb"], min(least, 2300))
    waited = job.get("waited", 0)
    if type(waited) is not int or not 0 <= waited <= 86400:
        raise Refused("invalid waiting time")
    held = job.get("held", 0)  # so much of it in a pause
    if type(held) is not int or not 0 <= held <= waited:
        raise Refused("invalid time of a pause")
    minutes = job.get("minutes", 15)
    if type(minutes) is not int or not 1 <= minutes <= 60:
        raise Refused("invalid time limit")
    guess["quick"] = guess["quick"] or minutes == 1  # it is stopped then, so nobody has to know the command
    if "chat" in job and not PROJECT.fullmatch(str(job["chat"])):
        raise Refused("invalid chat")
    owner = re.sub(r"[^A-Za-z0-9._/@-]", "_", text(job.get("owner"), 100, "owner"))
    return {
        "environment": name, "command": text(job.get("command"), 100_000, "command"),
        "owner": owner, "chat": job.get("chat", owner),  # a worktree that no chat speaks for is one by itself
        "title": "".join(char if " " <= char <= "~" else " " for char in shown(text(job.get("command"), 100_000, "command"), 60)),
        "folder": relative(job.get("folder", "."), "folder"), "get": [relative(item, "get") for item in gets],
        "prepare": text(job["prepare"], 2000, "prepare") if job.get("prepare") else "",
        **{way: "".join(char if char.isprintable() else " " for char in shown(text(job[way], 80, way), 80, HIDDEN_IN_TEXT)) if job.get(way) else "" for way in ("urgent", "first")},
        "pictures": bool(job.get("pictures")), "old_dependencies": bool(job.get("old_dependencies")),
        "project": job["project"], "env": env, "minutes": minutes, "waited": waited, "held": held, **guess, "head": job["head"], "base": job["base"], "tree": job["tree"],
    }


def take_pack(peer, folder, store):
    """The objects the store lacks, straight from the client into git index-pack, which checks each hash."""
    target = folder / "in.pack"
    size = 0
    with open(target, "wb") as out:
        while True:
            kind, data = peer.receive()
            if kind == b"G":
                break
            size += len(data)
            if kind != b"P" or size > MAX_PACK:
                raise Refused("the snapshot is larger than %d MB" % (MAX_PACK // 1024**2))
            out.write(data)
    if size:
        with open(target, "rb") as pack:
            try:
                store.git("index-pack", "--stdin", stdin=pack)
            except subprocess.CalledProcessError as error:
                raise Refused("the snapshot did not arrive whole: " + error.stderr.decode("utf8", "replace")[-300:],
                              75) from error
    target.unlink()
    return size


def end_without_result(error):
    """The end and why, for the greeting, of a job that this error cut off; nothing for a fault that has no word there."""
    why = "client" if isinstance(error, Gone) else "disk" if isinstance(error, DiskFull) else "memory" if isinstance(error, Crowded) else ""
    return ("none", why) if why else None


def turn_off():
    """At once: nothing in this guest outlives it anyway, and the clients send their jobs again."""
    log("a neighbour needs the memory, turning off")
    Path("/proc/sysrq-trigger").write_text("o")
    time.sleep(3)
    subprocess.run(["systemctl", "poweroff", "--force", "--force"], check=False)


def mount(*args):
    subprocess.run(["mount", *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def find_layers(expected):
    """Mounts the disks with projects' packages, read-only, and returns {environment: folder}. Each says itself what it
    is; one that this version of the settings does not name stays unused."""
    found = {}
    for block in sorted(Path("/sys/block").glob("sd*")):
        device = "/dev/" + block.name
        try:
            with open(device, "rb") as disk:
                if disk.read(4) != b"hsqs":
                    continue
            folder = DISK / "layers" / block.name
            folder.mkdir(parents=True, mode=0o700)
            mount("-t", "squashfs", "-o", "ro,nodev,nosuid", device, str(folder))
            known = json.loads((folder / "layer.json").read_text())
            wanted = expected.get(known["environment"], {})
            if all(known[key] == wanted.get(key) for key in ("fingerprint", "tree", "built")):
                found[known["environment"]] = folder
            else:
                log("a layer of another version:", known["environment"])
        except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
            log("a layer could not be read:", device, type(error).__name__)
    log("layers:", ", ".join(found) or "none")
    return found


def package_folders(packages, environment):
    """The home and the mounts of a layer, for the sandbox. This is root, and a package may have left a link there: one
    that leads to another project's files or to the settings must not become a mount."""
    mounts = [(packages / ("root" + path), path) for path in environment["layer"]["mounts"]]
    for path in (packages / "home", *(source for source, _ in mounts)):
        if path.resolve() != path:
            raise Refused("%s in the project's layer is a link" % path.name, 75)
    return [packages / "home"], ["%s:%s" % pair for pair in mounts]


class Layer:
    """A writable copy of the user's home over the image (and over the prepared base). With a limit it lies in a file
    system of its own, one sparse file: when that is full only this job notices, and it goes away whole."""

    def __init__(self, folder, lower, limit=0):
        self.folder, self.home, self.disk = folder, folder / "home", folder.with_name(folder.name + ".disk")
        try:
            if limit:
                self.own_disk(limit)
            self.build(folder, lower)
        except BaseException:
            self.drop()
            raise

    def own_disk(self, limit):
        self.folder.mkdir(parents=True)
        with open(self.disk, "wb") as out:
            out.truncate(limit)
        # With a journal and without barriers, as in launch.sh.
        subprocess.run(["mkfs.ext4", "-q", "-m", "0", "-i", "4096", "-E", "lazy_itable_init=1,lazy_journal_init=1,nodiscard",
                        str(self.disk)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        mount("-o", "loop,noatime,nodev,nosuid,noinit_itable,barrier=0,data=writeback", str(self.disk), str(self.folder))

    def build(self, folder, lower):
        for name in ("upper", "overlay", "home", "tmp", "results"):
            (folder / name).mkdir(parents=True)
        shutil.copystat(HOME, folder / "upper")
        os.chown(folder / "upper", HOME.stat().st_uid, HOME.stat().st_gid)
        os.chown(folder / "results", HOME.stat().st_uid, HOME.stat().st_gid)
        os.chmod(folder / "tmp", 0o1777)
        mount("-t", "overlay", "overlay", "-o", "lowerdir=%s,upperdir=%s,workdir=%s,volatile" % (
            ":".join(map(str, lower)), folder / "upper", folder / "overlay"), str(self.home))

    def unmount(self):
        subprocess.run(["umount", "-l", str(self.home)], check=False, stderr=subprocess.DEVNULL)

    def drop(self):
        self.unmount()
        if self.disk.exists():
            subprocess.run(["umount", "-l", str(self.folder)], check=False, stderr=subprocess.DEVNULL)
            self.disk.unlink()
        remove(self.folder)


def sandbox(layer, unit, command, env, folder, minutes, memory, store, work="work", binds=()):
    """The argv that runs one command as the unprivileged user in its own namespaces and limits. binds: folders of
    the project's packages, as source:target."""
    values = {"HOME": str(HOME), "USER": USER, "LOGNAME": USER, "LANG": "C.UTF-8", "TMPDIR": "/tmp", **env}
    properties = {
        "ProtectSystem": "strict", "NoNewPrivileges": "true", "PrivateNetwork": "true", "PrivateIPC": "true",
        "ProtectKernelTunables": "true", "ProtectKernelModules": "true", "ProtectKernelLogs": "true",
        "ProtectControlGroups": "true", "ProtectClock": "true", "ProtectHostname": "true", "PrivateDevices": "true",
        # AF_VSOCK is the channel to the PC and knows no network namespaces: closed to jobs. The filter sees
        # only 64-bit socket calls, so 32-bit ones and io_uring, which opens sockets by itself, are closed too.
        "RestrictAddressFamilies": "AF_UNIX AF_INET AF_INET6 AF_NETLINK", "SystemCallArchitectures": "native",
        # The kernel's keys belong to the account, so to every job at once.
        "SystemCallFilter": "~io_uring_setup io_uring_enter io_uring_register @keyring", "SystemCallErrorNumber": "EPERM",
        # The seed is an empty folder and not a closed one: a test may look there and take "nothing" for an answer.
        "TemporaryFileSystem": "/srv %s:ro /dev/shm:mode=1777,size=1G" % SEED,
        # The units of all running jobs lie in transient, with their commands and variables, for everybody to read;
        # behind the sockets are programs of root.
        "InaccessiblePaths": "-/run/dbus -/run/systemd/private -/run/systemd/journal -/run/systemd/transient "
                             "-/run/snapd.socket -/run/snapd-snap.socket",
        "ReadOnlyPaths": "/run",  # some folders there are open to everybody, and all jobs share them
        "BindReadOnlyPaths": " ".join([*map(str, store.paths()), *binds]),
        "BindPaths": "%s:%s %s:/tmp %s:/var/tmp %s:/results" % (layer.home, HOME, layer.folder / "tmp",
                                                              layer.folder / "tmp", layer.folder / "results"),
        "MemoryMax": memory, "MemorySwapMax": "0", "TasksMax": "3000", "LimitNOFILE": "524288", "LimitCORE": "0",
        "CPUWeight": "100",  # the same share for each job, however many threads it has
        "RuntimeMaxSec": str(minutes * 60), "OOMPolicy": "continue", "TimeoutStopSec": "2", "KillMode": "control-group",
        "ReadWritePaths": "%s /tmp /var/tmp /results" % HOME, "WorkingDirectory": "/",
        "IgnoreSIGPIPE": "false",  # as in a terminal: a program whose reader left ends with 141, not with an error of its own
    }
    argv = ["systemd-run", "--quiet", "--pipe", "--wait", "--collect", "--expand-environment=no",
            "--slice=" + SLICE, "--unit=" + unit, "--description=pc-run job"]  # else it is the command, also in the log
    argv += ["--property=%s=%s" % pair for pair in properties.items()]
    # PID 1 of the job's process namespace is this root shell; when it ends, everything of the job ends. Until setpriv
    # nothing here may depend on the job: its variables (a PATH or LD_PRELOAD would choose what runs here as root) and
    # its folder come after it, through env. The terminals are new ones, all jobs are the same account.
    inner = '/usr/bin/mount -t devpts -o newinstance,ptmxmode=0666,mode=0620,gid=5 devpts /dev/pts && ' \
            '/usr/bin/setpriv --reuid %s --regid %s --init-groups --bounding-set=-all --inh-caps=-all ' \
            '--no-new-privs -- /usr/bin/env "$@"; exit $?' % (USER, USER)
    return argv + ["/usr/bin/unshare", "--pid", "--fork", "--kill-child", "--mount-proc",
                   "/bin/sh", "-c", inner, "job", "-C", str(HOME / work / folder),
                   *("%s=%s" % pair for pair in values.items()), "bash", "--noprofile", "--norc", "-o", "pipefail", "-c", command]


# A disk is full at two ends: of bytes, and of files, whose number is fixed when it is formatted. So room on it is a pair of (MB, files).
FULL = 200, 10_000  # with less at any moment a job may have failed for that
ROOM = 4096, 50_000  # with less on the work disk no further job starts beside others


def disk_room(folder):
    try:
        disk = os.statvfs(folder)
    except OSError:  # it is not there, or not any more
        return float("inf"), float("inf")
    return disk.f_bavail * disk.f_frsize // 1024**2, disk.f_favail


def short_of(room, least=FULL):
    """In words at which end there was too little, or nothing."""
    return "%d MB were free" % room[0] if room[0] < least[0] else "it had room for %d more files" % room[1] if room[1] < least[1] else ""


def limit(*texts):
    """Limits for all jobs together."""
    subprocess.run(["systemctl", "set-property", "--runtime", SLICE, *texts], check=False)


def share_of_all(share, processors):
    """So much for all jobs together, on as many of the guest's processors. With the quota alone a job with many threads uses it up
    in the first part of each period, and then all stand still, also a job with one thread."""
    places = "0-%d" % (math.ceil(share) - 1) if share < processors else ""  # empty: all of them
    limit("AllowedCPUs=" + places, "CPUQuota=%d%%" % (share * 100))


class Meter(threading.Thread):
    """The job's highest memory, whether the kernel stopped something for memory, how long the job stood still for want of a
    processor, and the least room on the job's own disk (own) and on the work disk behind all of them (room)."""

    def __init__(self, unit, folder=None):
        super().__init__(daemon=True)
        self.folder = folder
        self.own, self.room = disk_room(folder) if folder else (float("inf"), float("inf")), disk_room(DISK)
        self.unit, self.group = unit, group(unit)
        self.peak = self.killed = self.full = self.cpu = self.short = 0
        self.done = threading.Event()
        self.before = 0, 0  # no job has run in this guest yet
        self.before = self.all_jobs()  # at the last look at which the job was still there

    def all_jobs(self):
        try:
            return stopped_for_memory(self.group.parent)
        except (OSError, ValueError, KeyError):
            return self.before

    def crowded(self, ended=False):
        """Whether the kernel stopped a program of this job although the job was below its own limit: the guest was full. The
        numbers of a job go with it, often before the last look at them, and its exit code says nothing: a script can end with any.
        Those of all jobs together stay. More stops than jobs at their limit since the last look: then it may have been this
        one, and it is better to run it again than to call it red."""
        if self.killed or not ended:
            return bool(self.killed and not self.full)
        (killed, full), before = self.all_jobs(), self.before
        return killed - before[0] > full - before[1]

    def run(self):
        while not self.done.wait(0.25):
            self.own = tuple(map(min, self.own, disk_room(self.folder))) if self.folder else self.own
            self.room = tuple(map(min, self.room, disk_room(DISK)))
            try:
                all_jobs = self.all_jobs()  # before the job's own: what comes between is in both
                killed, self.full = stopped_for_memory(self.group)
                self.killed, self.before = killed, all_jobs
                self.peak = max(self.peak, held(self.unit))
                cpu = dict(line.split() for line in (self.group / "cpu.stat").read_text().splitlines())
                self.cpu = max(self.cpu, int(cpu["usage_usec"]))
                # "full": the job had work and none of it ran, as the limit of all jobs or another job held the processor.
                self.short = max(self.short, int((self.group / "cpu.pressure").read_text().rsplit("=", 1)[1]))
            except (OSError, ValueError, KeyError, IndexError):
                pass


def stream(argv, unit, minutes, peer=None, limit=0, folder=None, job=None):
    """Run argv; output to the client as it comes. Returns (exit code, meter, note). When the guest is out of memory and that
    is not this job's fault, or Queue.relieve chose it, it ends with Crowded and no result."""
    meter = Meter(unit, folder)  # its first look at the numbers of all jobs comes before the job can change them
    child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True)
    meter.start()
    sent, lost, tail = [0], threading.Event(), []

    def pump(source, kind):
        while part := os.read(source.fileno(), CHUNK):
            if peer is None:
                tail[:] = [(b"".join(tail) + part)[-4000:]]
                continue
            if sent[0] > limit:
                continue
            sent[0] += len(part)
            try:
                peer.send(kind, part)
                if sent[0] > limit:
                    peer.send(b"E", b"\npc-run: output cut at %d MB\n" % (limit // 1024**2))
            except Gone:
                lost.set()

    pumps = [threading.Thread(target=pump, args=pair, daemon=True) for pair in ((child.stdout, b"O"), (child.stderr, b"E"))]
    for thread in pumps:
        thread.start()
    started = time.monotonic()
    note = ""
    while child.poll() is None:
        if lost.is_set() or (peer and gone(peer.sock)):
            stop(unit, child)
            raise Gone
        if meter.crowded() or job and job.get("leaves"):
            stop(unit, child)
            meter.done.set()
            raise Crowded(meter.peak)
        if time.monotonic() - started > minutes * 60 + 5:
            stop(unit, child)
        time.sleep(0.05)
    for thread in pumps:
        thread.join(5)
    meter.done.set()
    meter.join(2)
    code = child.returncode
    if time.monotonic() - started >= minutes * 60 - 1:
        note, code = "stopped after %d min (--minutes)" % minutes, 124
    elif meter.crowded(ended=True):
        raise Crowded(meter.peak)
    elif meter.killed:
        note = "a process was stopped: the job used all of its memory"
        code = code or 137
    if code and not note and short_of(meter.own):
        note = "the job's own disk of %d GB was full: at one moment %s" % (JOB_DISK // 1024**3, short_of(meter.own))
    return code if code >= 0 else 128 - code, meter, note, b"".join(tail)


def stop(unit, child):
    # Again and again: a unit that systemd is only just starting cannot be killed yet, and would run on for nobody.
    for _ in range(50):
        subprocess.run(["systemctl", "kill", "--signal=KILL", unit + ".service"], check=False, stderr=subprocess.DEVNULL)
        try:
            child.wait(0.2)
            return
        except subprocess.TimeoutExpired:
            pass
    os.killpg(child.pid, signal.SIGKILL)
    child.wait()


class Results:
    """A tar of the named result files with caps; only plain files, opened without following links."""

    def __init__(self, peer, max_bytes, max_files):
        self.peer, self.left, self.files, self.skipped = peer, max_bytes, max_files, []
        self.tar = tarfile.open(fileobj=self, mode="w|", format=tarfile.PAX_FORMAT)
        self.count = 0

    def write(self, data):
        for start in range(0, len(data), CHUNK):
            self.peer.send(b"R", bytes(data[start:start + CHUNK]))
        return len(data)

    def add(self, root, path, name):
        """One file or folder below root, as name in the archive; what cannot come is listed as skipped."""
        found = False
        for folder, folders, files, handle in walk(root, path):
            found = True
            inside = os.path.normpath(os.path.join(name, folder))
            if folder.count("/") >= MAX_DEPTH:
                self.skipped.append(inside[-200:])
                folders[:] = []
                continue
            # os.fwalk lists a link to a folder here and passes it over in silence.
            left = [item for item in folders if item in (".git", "node_modules")
                    or stat.S_ISLNK(os.stat(item, dir_fd=handle, follow_symlinks=False).st_mode)]
            self.skipped += [os.path.normpath(os.path.join(inside, item)) for item in left]
            folders[:] = sorted(set(folders) - set(left))
            for file in sorted(files):
                self.file(handle, file, os.path.normpath(os.path.join(inside, file)))
        if not found:
            self.skipped.append(name)

    def file(self, handle, file, name):
        try:
            fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=handle)
        except OSError:
            self.skipped.append(name)
            return
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > self.left or self.count >= self.files:
                self.skipped.append(name)
                return
            entry = tarfile.TarInfo(name)
            entry.size, entry.mtime = info.st_size, int(info.st_mtime)
            self.tar.addfile(entry, source)
            self.left -= info.st_size
            self.count += 1


def walk(root, path):
    """os.fwalk below root without following a link on the way; a single file yields itself."""
    handle = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = Path(path).parts
        for index, part in enumerate(parts):
            info = os.stat(part, dir_fd=handle, follow_symlinks=False)
            if stat.S_ISREG(info.st_mode) and index == len(parts) - 1:
                yield "..", [], [part], handle
                return
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=handle)
            os.close(handle)
            handle = following
        yield from os.fwalk(".", dir_fd=handle, follow_symlinks=False)
    except OSError:
        return
    finally:
        os.close(handle)


def checkout_script(store, tree, head, base):
    """Runs as the job's user: a repository of two commits (the base, then HEAD) with the snapshot as files. The second read-tree needs --reset
    too: without it git forgets what it knows of the files and reads all of them again, 1.4 s for 13000 files before every command."""
    quoted = {"store": shlex.quote(str(store.path / "objects")), "tree": tree, "head": head, "base": base}
    return """set -e
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
export GIT_AUTHOR_NAME=pc-run GIT_AUTHOR_EMAIL=pc-run@localhost GIT_COMMITTER_NAME=pc-run GIT_COMMITTER_EMAIL=pc-run@localhost
export GIT_AUTHOR_DATE='@0 +0000' GIT_COMMITTER_DATE='@0 +0000'
[ -d .git ] || git init -q -b work
git config core.checkStat minimal; git config core.trustctime false
mkdir -p .git/objects/info; echo {store} > .git/objects/info/alternates
base=$(git commit-tree -m 'pc-run: base' {base}); head=$(git commit-tree -m 'pc-run: HEAD' -p $base {head})
git update-ref refs/heads/main $base; git update-ref refs/remotes/origin/main $base; git update-ref HEAD $head
git read-tree -u --reset {tree}
git read-tree --reset {head}
git update-index -q --refresh || true
""".format(**quoted)


class Guest:
    def __init__(self, settings):
        self.settings = settings
        self.queue = Queue(settings["slots"], settings["quick_slots"])
        self.queue.processors = settings["cpu_alone"][1]
        self.stores = {}
        self.layers = {}
        self.ready = threading.Event()
        self.base = {"tree": None, "prepare": ""}
        self.fault = None
        self.number = self.unproven = 0
        self.boot = secrets.token_hex(8)  # another one after each start: the numbers of the jobs begin anew
        self.lock = threading.Lock()
        self.share_of = None  # processors the jobs may use together
        self.limiting = threading.Lock()
        self.cpu_seen = (time.monotonic(), 0.0)
        self.others = None  # processors that are in use beside our jobs, on average

    def prepare_base(self):
        """Once per boot: the base commit checked out and generated, as the lower layer of every job of its environment."""
        started = time.monotonic()
        self.layers = find_layers(self.settings.get("layers", {}))
        self.base_store = Store(BASE_STORE)
        if (SEED / "base.pack").exists():
            info = json.loads((SEED / "base.json").read_text())
            with open(SEED / "base.pack", "rb") as pack:
                self.base_store.git("index-pack", "--stdin", stdin=pack)
            self.base_store.add(info["tree"])
            layer = Layer(BASE, [HOME])
            self.work_folder(layer, "work")
            env = next(item for item in self.settings["environments"].values() if item.get("base")).get("env", {})
            script = checkout_script(self.base_store, info["tree"], info["tree"], info["tree"]) + info["prepare"] + "\n"
            code, _, _, output = stream(sandbox(layer, "pcbase", script, env, ".", 3, "4G", self.base_store), "pcbase", 3)
            layer.unmount()
            if code:
                raise RuntimeError("base not prepared: " + output.decode("utf8", "replace")[-600:])
            self.base = info
        log("ready after %.1f s, %.1f s since the kernel started" % (
            time.monotonic() - started, float(Path("/proc/uptime").read_text().split()[0])))

    def prepare(self):
        """Whatever goes wrong, the clients hear it: one that waits for a guest that never gets ready waits for ever."""
        try:
            self.prepare_base()
            self.queue.memory_mb = max(available_mb() - KEPT_MB, 2300)
        except Exception as error:
            detail = getattr(error, "stderr", None) or b""
            self.fault = "the guest did not get ready: %s %s %s" % (type(error).__name__, str(error)[-700:], detail[-300:])
            log(self.fault)
        self.ready.set()

    def store(self, job):
        """The project's store. In the environment with the base it builds on that main, in one with a layer on the main in it."""
        environment, below, name = self.settings["environments"][job["environment"]], None, job["project"]
        if environment.get("base"):
            below, name = self.base_store, name + "-" + job["environment"]
        elif environment.get("layer"):
            if job["environment"] not in self.layers:
                raise Refused("the packages of %s are not on the PC (pc-run --layer %s, then --refresh)" % (
                    job["environment"], job["environment"]), 75)
            tree = self.settings["layers"][job["environment"]]["tree"]
            below = LayerStore(self.layers[job["environment"]] / "base.git", tree)
            name += "-" + job["environment"]
        with self.lock:
            if name not in self.stores:
                self.stores[name] = Store(STORES / (name + ".git"), below)
            return self.stores[name]

    def hello(self):
        return {"version": self.settings["version"], "slots": self.queue.slots,
                "running": self.queue.titles(), "waiting": len(self.queue.waiting),
                "queued": self.queue.queued(), "why": self.queue.why(), "processors": self.share_of or self.queue.processors, "for_new": self.queue.processors,
                "renewal": self.queue.renewal(), "wish": self.queue.wish(), "ids": self.settings.get("ids", {})}

    def open_list(self):
        """What a program on the PC may show, which has no key: the relay asks for it when tray_port is set, and hands it on. No random
        value, no path and no id of an environment."""
        return {"boot": self.boot, "slots": self.queue.slots, "processors": self.share_of or self.queue.processors, "for_new": self.queue.processors,
                "why": self.queue.why(), "memory_for_jobs_mb": self.queue.memory_mb, "memory_mb": meminfo_mb("MemTotal"), **self.queue.entries()}

    def prove(self, peer):
        """Every program on the PC can come here through the relay. Both sides show that they have the key, over a new
        random value of each and the version; until then the other one learns the version and nothing else. Returns the
        role: the client, or the relay, which may only tell about the PC."""
        kind, theirs = peer.receive(200)
        theirs, ours, version = theirs.decode("ascii", "replace"), secrets.token_hex(32), self.settings["version"]
        if kind != b"C" or not NONCE.fullmatch(theirs):
            raise Gone
        said, key = (theirs, ours, version), self.settings["key"]
        peer.send(b"H", {"version": version, "nonce": ours, "proof": proof(key, "agent", *said)})
        kind, shown = peer.receive(200)
        for role in ("client", "relay"):
            if kind == b"A" and hmac.compare_digest(shown, proof(key, role, *said).encode()):
                return role
        raise Gone

    def role(self, peer):
        """prove() with a limit on how many try at once and for how long."""
        def cut():
            try:
                peer.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(UNPROVEN_SECONDS, cut)
        timer.daemon = True
        with self.lock:
            self.unproven += 1
            many = self.unproven > UNPROVEN
        try:
            if many:
                raise Gone
            timer.start()
            return self.prove(peer)
        except Refused as error:
            raise Gone from error
        finally:
            timer.cancel()
            with self.lock:
                self.unproven -= 1

    def serve(self, peer, role):
        kind, data = peer.receive()
        if role == "relay":
            if kind == b"B" and data:
                # 1 a neighbour's guest runs on the PC, 0 none, 2 one needs the memory; and how much of the PC's
                # processors is in use, in tenths of one. A relay that does not say so counts as "all". Then whether the
                # guest would get another size now.
                if data[0] == 2:
                    turn_off()
                self.queue.other_size(len(data) > 2 and data[2] == 1)
                self.queue.renew()
                self.share(data[0] == 1, data[1] / 10 if len(data) > 1 else 25.5)
                if len(data) > 3 and data[3] == 1:  # it wants the list too
                    peer.send(b"L", self.open_list())
            return
        if kind == b"D":  # a newer version waits; and for how long, from a client that this guest is too old for
            with self.queue.changed:
                self.queue.newer = True
                if len(data) < 8 and data.isdigit() and int(data) >= PRESSING:
                    self.queue.pressed = time.monotonic()
            self.queue.renew()
            peer.send(b"L", self.hello())
            return
        if kind == b"L" and not self.fault:
            peer.send(b"L", self.hello())
            return
        while not self.ready.wait(0.5):
            if gone(peer.sock):
                raise Gone
        if self.fault:
            raise Refused(self.fault, 75)
        if kind != b"J" or len(data) > MAX_JOB:
            return
        with self.lock:
            self.number += 1
            number = self.number
        self.queue.job(1)
        try:
            self.take(peer, data, number)
        finally:
            self.queue.job(-1)

    def take(self, peer, data, number):
        job = {**parse_job(data, self.settings["environments"]), "number": number}
        store = self.store(job)
        peer.send(b"N", {"have": store.recent()})
        folder = DISK / "jobs" / str(number)
        folder.mkdir(parents=True, mode=0o711)
        try:
            clock = time.monotonic()
            size = take_pack(peer, folder, store)
            store.add(job["tree"], job["head"], job["base"])
            times = {"receive": time.monotonic() - clock, "bytes": size}
            clock = time.monotonic()
            self.queue.enter(job, peer)
            times["queue"] = time.monotonic() - clock
            try:
                self.run(job, store, folder, peer, times)
            except BaseException as error:
                job.setdefault("end", end_without_result(error))  # unless its result was known already
                raise
            finally:
                self.queue.leave(job)
        finally:
            remove(folder)

    def share(self, beside, in_use):
        """The jobs together get what the PC leaves idle: beside a neighbour's guest up to a lower total than alone, and never less
        than a floor. New jobs start by the average of that when it is less: a neighbour that waits for a moment is no room for a
        job of minutes, one that begins takes it at once."""
        used = cpu_seconds()
        with self.lock:
            now = time.monotonic()
            (before, had), self.cpu_seen = self.cpu_seen, (now, used)
            if now - before < 1:
                return
            others = max(0.0, in_use - (used - had) / (now - before))
            weight = min(1, (now - before) / STEADY)
            self.queue.meter(now - before, weight)
            total, floor = self.settings["cpu_beside"] if beside else self.settings["cpu_alone"]
            # The first word is one moment only: as if the others used all but the least.
            self.others = total - floor if self.others is None else self.others + (others - self.others) * weight
            share, steady = (min(self.settings["processors"], round(max(floor, total - busy) * 2) / 2) for busy in (others, self.others))
            self.queue.processors = min(share, steady)
            if share == self.share_of:
                return
            self.share_of = share
        with self.limiting:  # systemctl can hang, and then the newest share must be the last one that is set
            share_of_all(self.share_of, self.settings["processors"])
        log("processors for the jobs: %.1f, for new ones %.1f, others use %.1f, beside a neighbour: %s" % (share, self.queue.processors, others, beside))

    def doubt(self):
        """A share is only as good as the relay's last word: without a new one the jobs go back to the least."""
        if self.ready.is_set() and time.monotonic() - self.cpu_seen[0] > 15:
            self.share(True, 25.5)

    @staticmethod
    def work_folder(layer, name):
        """The folder of the checkout. The image can hold the packages of the base in ~/work; without them it is empty."""
        (layer.home / name).mkdir(exist_ok=True)
        # Never through a link that a package left there: this is root.
        os.chown(layer.home / name, HOME.stat().st_uid, HOME.stat().st_gid, follow_symlinks=False)

    def same_packages(self, store, name, tree, ignore):
        """Whether a changed file differs only in the keys that the environment ignores in files of this name."""
        leave_out = ignore.get(name.rsplit("/", 1)[-1])
        if not leave_out:
            return False
        found = []
        for side in (self.base["tree"], tree):
            entry = store.git("ls-tree", "-z", "--long", side, "--", name).split()
            if not entry or entry[1] != b"blob" or int(entry[3]) > MAX_PACKAGE:
                return False
            found.append((entry[0], package_content(store.git("cat-file", "blob", entry[2].decode()), leave_out)))
        return found[0] == found[1] and found[0][1] is not None

    def check_dependencies(self, job, store):
        """The offline guest cannot install: a job with other dependencies than the image is refused."""
        changed = store.git("diff-tree", "-r", "-z", "--name-only", "--no-renames", self.base["tree"],
                            job["tree"]).decode("utf8", "replace").split("\0")
        wanted = self.settings["environments"][job["environment"]]["dependencies"]
        other = [name for name in changed if name and (name.rsplit("/", 1)[-1] in wanted["names"]
                                                       or name.startswith(tuple(wanted["folders"])))]
        other = [name for name in other if not self.same_packages(store, name, job["tree"], wanted["ignore"])]
        if other and not job["old_dependencies"]:
            raise Refused("dependencies differ from the guest's: %s. It is offline and cannot install. "
                          "--old-deps runs with the old ones anyway." % ", ".join(other[:4]))
        return [name for name in changed if name]

    def run(self, job, store, folder, peer, times):
        environment = self.settings["environments"][job["environment"]]
        clock = time.monotonic()
        lower, prepare = [HOME], job["prepare"] or environment.get("prepare", "")
        if environment.get("base"):
            if not self.base["tree"]:
                raise Refused("this guest has no base for the environment", 75)
            lower = [BASE / "upper", HOME]
            changed = self.check_dependencies(job, store)
            # The base is generated already; again only when the job changed something a generator may read.
            ignored = environment.get("generators_ignore", [])
            if prepare == self.base["prepare"] and all(
                    any(fnmatch.fnmatchcase(name, pattern) for pattern in ignored) for name in changed):
                prepare = ""
        binds = []
        if environment.get("layer"):
            # Only this project's packages: some lie in the job's home, the others at the paths the environment names.
            packages = self.layers[job["environment"]]
            lower, binds = package_folders(packages, environment)
        layer = Layer(folder / "layer", lower, JOB_DISK)
        unit = "pcjob-%d" % job["number"]
        work = "work" if environment.get("base") else "project"
        env = {**environment.get("env", {}), **job["env"], "PC_RUN": "1", "PC_RUN_RESULTS": "/results"}
        memory = self.settings["memory"]
        try:
            if work != "work":
                self.work_folder(layer, work)
            script = checkout_script(store, job["tree"], job["head"], job["base"])
            code, meter, _, output = stream(sandbox(layer, unit + "-checkout", script, {}, ".", 2, memory, store, work),
                                            unit + "-checkout", 2, job=job)
            self.blame_disk(code, meter)
            if code:
                raise Refused("checkout failed: " + output.decode("utf8", "replace")[-600:], 75)
            times["checkout"] = time.monotonic() - clock
            clock = time.monotonic()
            if prepare:
                code, meter, note, output = stream(sandbox(layer, unit + "-prepare", prepare, env, ".", 10, memory, store, work, binds),
                                                   unit + "-prepare", 10, folder=layer.folder, job=job)
                self.blame_disk(code, meter)
                if code:
                    job["end"] = "failed", ""
                    peer.send(b"E", output + b"\npc-run: the prepare step failed\n")
                    peer.send(b"X", {"code": code, "note": "prepare failed" + (", " + note if note else ""), "times": times})
                    return
            times["prepare"] = time.monotonic() - clock
            peer.send(b"S", {"times": times})
            command = job["command"]
            if job["pictures"] and environment.get("pictures"):
                command = environment["pictures"] + "\n" + command
            if environment.get("start"):  # what must run beside the command, as a database: it ends with the job
                env["PC_RUN_COMMAND"] = job["command"][:4000]
                command = environment["start"] + "\n" + command
            env["PC_RUN_CPU_PRESSURE"] = str(group(unit) / "cpu.pressure")
            clock = time.monotonic()
            code, meter, note, _ = stream(sandbox(layer, unit, command, env, job["folder"], job["minutes"], memory, store,
                                                  work, binds),
                                          unit, job["minutes"], peer, self.settings["max_output"], layer.folder, job)
            self.blame_disk(code, meter, begun=True)
            job["end"] = ("none", "time") if note.startswith("stopped after") else ("failed" if code else "passed", "")
            times["command"] = time.monotonic() - clock
            clock = time.monotonic()
            peer.send(b"C", {"code": code})  # known from here on, whatever becomes of the files
            results = Results(peer, self.settings["max_results"], self.settings["max_files"])
            if job["pictures"]:
                results.add(layer.folder, "results", "results")
            for path in job["get"]:
                results.add(layer.home / work, path, "get/" + path)
            results.tar.close()
            times["results"] = time.monotonic() - clock
            peer.send(b"X", {"code": code, "note": note, "times": times, "files": results.count,
                             "skipped": results.skipped[:20], "skipped_count": len(results.skipped),
                             "skipped_get": sum(name.startswith("get/") for name in results.skipped),
                             "memory_mb": meter.peak // 1024**2, "cpu_s": round(meter.cpu / 1e6, 1),
                             "short_s": round(meter.short / 1e6, 1)})
        finally:
            layer.drop()

    @staticmethod
    def blame_disk(code, meter, begun=False):
        """A red end while the disk of all jobs was full gets no verdict: others may have filled it. Before the command has begun it is as
        with any guest that has no room now: the client may try again."""
        if code and short_of(meter.room):
            if not begun:
                raise Refused("the work disk that all jobs share was full before this command could begin (at one moment %s)" % short_of(meter.room), 75)
            raise DiskFull("the work disk that all jobs share was full while this command ran (at one moment %s), so its red end, exit %d, says "
                           "nothing about it. Run it again" % (short_of(meter.room), code))

    def handle(self, sock):
        peer = Peer(sock)
        try:
            role = self.role(peer)
        except Gone:
            sock.close()
            return
        self.queue.connection(1)
        try:
            self.serve(peer, role)
        except Refused as error:
            try:
                peer.send(b"X", {"code": error.code, "refused": str(error)[:2000], **({"disk": True} if isinstance(error, DiskFull) else {}),
                                 **({"again": True} if error.again else {}), **({"crowded": True, "memory_mb": error.memory_mb} if isinstance(error, Crowded) else {})})
            except Gone:
                pass
        except Gone:
            pass
        except Exception as error:  # one job's trouble must not end the agent; the client learns the type
            log("job failed:", type(error).__name__, error)
            try:
                peer.send(b"X", {"code": 75, "refused": "guest error: %s %s" % (type(error).__name__, str(error)[:300])})
            except Gone:
                pass
        finally:
            self.queue.connection(-1)
            sock.close()


def again_and_again(look, seconds):
    """One look that fails must not be the last one."""
    failed = ""
    while True:
        time.sleep(seconds)
        try:
            look()
            failed = ""
        except Exception as error:
            if failed != type(error).__name__:
                failed = type(error).__name__
                log("a look at the guest's memory failed:", failed, error)


def main():
    global HOME, USER
    settings = json.loads((SEED / "settings.json").read_text())
    HOME, USER = Path(settings["home"]), settings["account"]
    guest = Guest(settings)
    listener = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
    listener.bind((socket.VMADDR_CID_ANY, settings["port"]))
    listener.listen(64)
    listener.settimeout(2)

    # Until the relay's first word nobody knows what is idle.
    share_of_all(settings["cpu_alone"][1], settings["processors"])
    # The kernel hands the processors out per period. With its usual 100 ms the jobs burn a small share in the first 12 and
    # all stand still for the other 88, so every timer is late. By itself: the limit above must hold also without it.
    limit("CPUQuotaPeriodSec=%dms" % settings["cpu_period_ms"])
    threading.Thread(target=guest.prepare, daemon=True).start()
    threading.Thread(target=again_and_again, args=(guest.queue.relieve, 0.5), daemon=True).start()
    while True:
        guest.doubt()
        idle = guest.queue.idle(guest.fault) if guest.ready.is_set() else None
        if idle is not None and idle > settings["idle_seconds"]:
            log("idle, outdated or of another size, turning off")
            return
        try:
            sock, address = listener.accept()
        except TimeoutError:
            continue
        if address[0] != HOST_CID:
            sock.close()
            continue
        sock.settimeout(None)
        threading.Thread(target=guest.handle, args=(sock,), daemon=True).start()


if __name__ == "__main__":
    main()
