"""Builds the read-only layer of one project: its packages and its main, as one squashfs inside a fixed VHD.

pc-run --layer calls it from a clone of the project. The packages come from a throwaway container that sees the
project's lock files and the recipe: no folder of this machine, no secret, no Docker socket, an account of its own.
Nothing it wrote is unpacked or run here; its files go as one stream into the image."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tarfile
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
# The shared parts, some recipes and the example come with pc-run, the recipes of an installation lie beside its
# configuration. Of two files with the same name the installation's own counts.
RECIPES = [HERE / "layers", Path.home() / ".config/pc-run/layers"]
MEMORY = os.environ.get("PC_RUN_LAYER_MEMORY", "700m")
LIMIT = 4 * 1024**3  # of one packed layer: the PC's disk has other uses too
BUILD_SECONDS = 3600  # of one recipe
BUILD_DISK = 16 * 1024**3  # what it may write here
BUILD_LOG = 16 * 1024**2  # what is kept of its output
PACK_SECONDS = 1800  # of one step of packing
LOOK_SECONDS = 10
COUNT_SECONDS = 2  # until Docker is asked again how much a build wrote


class Failed(Exception):
    pass


# What git may start and take for a repository, as in pc-run.
GIT = ["git", "-c", "safe.bareRepository=explicit", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]


def docker(*args, **options):
    done = subprocess.run(["docker", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
    if done.returncode:
        raise Failed("docker %s failed: %s" % (args[0], done.stderr.decode("utf8", "replace").strip()[-1500:]))
    return done.stdout.decode().strip()


def recipe_files(recipe):
    """The shared parts, the recipe and the files named after it. A change of one makes another layer. recipe: the "recipe"
    of the environment's layer, else the environment's own name."""
    found = {path.name: path for folder in RECIPES if folder.is_dir() for path in folder.iterdir()
             if path.name in ("Dockerfile", "common.sh") or path.name.startswith((recipe + ".", recipe + "-"))}
    if recipe + ".sh" not in found:
        raise Failed("there is no recipe %s.sh in %s. Some come with pc-run, by \"recipe\" in the layer of the environment: %s" % (
            recipe, RECIPES[-1], ", ".join(sorted(path.stem for path in RECIPES[0].glob("*.sh") if path.stem not in ("common", "example")))))
    return [found[name] for name in sorted(found)]


def build_image(recipe, home):
    """The build container's image, made anew when its file changes. Its account has the home that a job has."""
    text = next(path for path in recipe_files(recipe) if path.name == "Dockerfile").read_bytes()
    name = "pc-run-layer:" + hashlib.sha256(text + home.encode()).hexdigest()[:12]
    if subprocess.run(["docker", "image", "inspect", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        docker("build", "-q", "-t", name, "--build-arg", "GUEST_HOME=" + home, "-", input=text)
    return name


def keep_log(source, path):
    """Writes the output to a file, and starts the file anew with its last part when it gets too long."""
    with open(path, "w+b") as log:
        while block := source.read1(65536):
            if log.tell() + len(block) > BUILD_LOG:
                log.seek(-min(log.tell(), BUILD_LOG // 16), os.SEEK_END)
                last = log.read()
                log.seek(0)
                log.truncate()
                log.write(b"[the output before this is not kept]\n" + last)
            log.write(block)


def end_of(path, most=1500):
    with open(path, "rb") as log:
        log.seek(-min(os.fstat(log.fileno()).st_size, most), os.SEEK_END)
        return log.read().decode("utf8", "replace")


def written(container, tries=5):
    """The bytes that the container wrote. Docker gives up counting when a file goes in the middle of it, so it is asked more than once; when
    it never answers the build ends, as nothing else keeps it from filling the disk."""
    for left in reversed(range(tries)):
        try:
            return int(docker("inspect", "--size", "-f", "{{.SizeRw}}", container))
        except Failed:
            if not left:
                raise
            time.sleep(COUNT_SECONDS)


def watched(container, log):
    """Runs the container to its end, or stops it when it takes too long or writes too much. Returns its exit code."""
    child, clock = subprocess.Popen(["docker", "start", "-a", container], stdout=subprocess.PIPE, stderr=subprocess.STDOUT), time.monotonic()
    keeper = threading.Thread(target=keep_log, args=(child.stdout, log), daemon=True)
    keeper.start()
    try:
        code = None
        while code is None:
            try:
                code = child.wait(LOOK_SECONDS)
            except subprocess.TimeoutExpired:
                pass
            # The recipe's own clock, the first process of the container, may have been faster, and it runs also when nobody watches.
            if time.monotonic() - clock > BUILD_SECONDS and code in (None, 124, 137):
                raise Failed("the recipe was stopped after %d min" % (BUILD_SECONDS // 60))
            if written(container) > BUILD_DISK:  # also after its end: it is packed next
                raise Failed("the recipe was stopped: it wrote more than %d GB" % (BUILD_DISK // 1024**3))
        return code
    finally:
        child.kill()  # only the one that watches; the caller removes the container
        child.wait()
        keeper.join(LOOK_SECONDS)


def packages(environment, recipe, inputs, log, home):
    """Runs the recipe and returns the stopped container; its /out holds the result. inputs is a tar of /in. The
    container is alone in a network of its own: it reaches the internet, but no other container here."""
    container = "pc-run-layer-%s-%d" % (environment, os.getpid())
    image = build_image(recipe, home)
    docker("network", "create", container)
    try:
        create(container, image, recipe, inputs)
        code = watched(container, log)
        if code:
            killed = docker("inspect", "-f", "{{.State.OOMKilled}}", container) == "true"
            raise Failed("the recipe failed (exit %d%s):\n%s" % (code, ", out of memory" if killed else "", end_of(log)))
    except BaseException:
        drop(container)
        raise
    return container


def create(container, image, recipe, inputs):
    # No log of Docker's own: it would keep the output a second time, with no limit.
    docker("create", "--name", container, "--network", container, "--log-driver", "none", "--user", "61000:61000", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
           "--memory", MEMORY, "--memory-swap", MEMORY, "--pids-limit", "600", "--cpus", "2", "--env", "RECIPE_JOBS=1",
           image, "timeout", "-k", "10", str(BUILD_SECONDS), "bash", "/in/recipe/%s.sh" % recipe)
    with open(inputs, "rb") as source:
        docker("cp", "-", container + ":/in", stdin=source)


def drop(container):
    for command in (["rm", "-f"], ["network", "rm"]):
        subprocess.run(["docker", *command, container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def write_inputs(target, recipe, files, named=()):
    """/in of the container: the recipe, and the project's files the layer is made from. files: (path, mode, bytes). named: those of
    them that the entry names one by one, and not only by their folder."""
    with tarfile.open(target, "w") as tar:
        def add(name, data, mode):
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode, entry.uid, entry.gid = len(data), mode, 61000, 61000
            tar.addfile(entry, io.BytesIO(data))
        for path in recipe_files(recipe):
            add("recipe/" + path.name, path.read_bytes(), 0o644)
        for name, mode, data in files:
            add("project/" + name, data, 0o755 if mode == "100755" else 0o644)
        add("named", b"".join(name.encode("utf8", "surrogateescape") + b"\0" for name in named), 0o644)


def squash(container, own, target):
    """The container's /out and our own folder as one squashfs, all of it owned by the guest's job account. A file with holes takes no
    room in the container and any time here, so each step has a limit."""
    try:
        squash_steps(container, own, target)
    except subprocess.TimeoutExpired:
        raise Failed("the packages could not be packed within %d min" % (PACK_SECONDS // 60)) from None


def squash_steps(container, own, target):
    reader = subprocess.Popen(["docker", "cp", container + ":/out/.", "-"], stdout=subprocess.PIPE)
    writer = subprocess.Popen(
        ["nice", "-n", "15", "mksquashfs", "-", str(target), "-tar", "-quiet", "-no-progress", "-comp", "zstd", "-Xcompression-level", "12",
         "-b", "256K", "-processors", "2", "-mem", "256M", "-force-uid", "1000", "-force-gid", "1000", "-no-xattrs"],
        stdin=reader.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    reader.stdout.close()
    try:
        error = writer.communicate(timeout=PACK_SECONDS)[1]
        reader.wait(60)  # it has nobody to write to any more
    finally:
        for child in (writer, reader):
            child.kill()
            child.wait()
    if reader.returncode or writer.returncode:
        raise Failed("the packages could not be packed: " + error.decode("utf8", "replace")[-500:])
    # A base.git or layer.json that a package put there would win over ours, which come now.
    listed = subprocess.run(["unsquashfs", "-l", "-max-depth", "1", str(target)], check=True, stdout=subprocess.PIPE, timeout=PACK_SECONDS).stdout
    if other := set(listed.splitlines()) - {b"", b"squashfs-root", b"squashfs-root/home", b"squashfs-root/root"}:
        raise Failed("the recipe left more than home and root in /out: %s" % ascii(sorted(other)[:4]))
    subprocess.run(["mksquashfs", str(own), str(target), "-quiet", "-no-progress", "-processors", "2", "-mem", "256M",
                    "-force-uid", "1000", "-force-gid", "1000", "-no-xattrs"], check=True, stdout=subprocess.DEVNULL, timeout=PACK_SECONDS)


def add_footer(path):
    """Makes the file a fixed VHD: whole megabytes, then the 512 bytes that Hyper-V reads."""
    size = -(-path.stat().st_size // 1024**2) * 1024**2
    sectors = min(size // 512, 65535 * 16 * 255)
    per_track, heads = 17, max(4, -(-(sectors // 17) // 1024))
    if sectors // 17 >= heads * 1024 or heads > 16:
        per_track, heads = 31, 16
    if sectors // per_track >= heads * 1024:
        per_track, heads = 63, 16
    if sectors // per_track >= heads * 65536:
        per_track, heads = 255, 16
    cylinders = sectors // per_track // heads
    footer = bytearray(struct.pack(">8sIIQI4sI4sQQHBBII16sB427x", b"conectix", 2, 0x10000, 0xFFFFFFFFFFFFFFFF,
                                   int(time.time()) - 946684800, b"pcrn", 0x10000, b"Wi2k", size, size,
                                   cylinders, heads, per_track, 2, 0, uuid.uuid4().bytes, 0))
    footer[64:68] = struct.pack(">I", ~sum(footer) & 0xFFFFFFFF)
    with open(path, "r+b") as image:
        image.truncate(size)
        image.seek(size)
        image.write(footer)


def digest_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as image:
        while block := image.read(1024**2):
            digest.update(block)
    return digest.hexdigest()


def fingerprint(recipe, inputs):
    """What the layer was made from: the recipe's files and the project's input files by their git ids."""
    digest = hashlib.sha256(json.dumps(sorted(inputs.items())).encode())
    for path in recipe_files(recipe):
        digest.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:16]


def build(environment, recipe, work, tree, commit, pack, inputs, files, home, named=()):
    """Returns the finished image and what is known of it. pack: the clean tree of the project's main."""
    work.mkdir(parents=True, exist_ok=True)
    work.chmod(0o700)  # main lies here while it is packed, and the finished image stays
    target = work / (environment + ".vhd")
    target.unlink(missing_ok=True)
    write_inputs(work / "inputs.tar", recipe, files, named)
    container = packages(environment, recipe, work / "inputs.tar", work / "build.log", home)
    own = work / "own"
    try:
        shutil.rmtree(own, ignore_errors=True)
        store = own / "base.git"
        environ = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
        subprocess.run([*GIT, "init", "-q", "--bare", str(store)], check=True, env=environ)
        subprocess.run([*GIT, "--git-dir", str(store), "index-pack", "--stdin"], input=pack, check=True, env=environ,
                       stdout=subprocess.DEVNULL)
        known = {"environment": environment, "fingerprint": fingerprint(recipe, inputs), "inputs": inputs, "tree": tree,
                 "commit": commit, "built": int(time.time())}
        (own / "layer.json").write_text(json.dumps(known))
        squash(container, own, target)
    finally:
        shutil.rmtree(own, ignore_errors=True)  # it holds main, also when the packing failed
        drop(container)
    add_footer(target)
    if target.stat().st_size > LIMIT:
        raise Failed("the layer is larger than %d MB" % (LIMIT // 1024**2))
    digest = digest_of(target)
    return target, {**known, "name": "%s-%s" % (environment, digest[:16]), "sha256": digest, "size": target.stat().st_size}
