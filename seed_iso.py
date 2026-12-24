"""Write a private NoCloud seed with the Ubuntu libarchive runtime."""
import ctypes as c
import os
from pathlib import Path
import stat
import tempfile

MAX_FILE = 128 * 1024**2


def bind(lib, name, result, *args):
    try:
        function = getattr(lib, "archive_" + name)
    except AttributeError as exc:
        raise OSError("Required libarchive function unavailable") from exc
    function.restype = result
    function.argtypes = args
    return function


def create_image(seed: Path, image: Path, files):
    if {path.name for path in seed.iterdir()} != set(files):
        raise ValueError("Unexpected seed contents")
    lib = c.CDLL("libarchive.so.13")
    ptr, text, integer = c.c_void_p, c.c_char_p, c.c_int
    new = bind(lib, "write_new", ptr)
    release = bind(lib, "write_free", integer, ptr)
    iso = bind(lib, "write_set_format_iso9660", integer, ptr)
    option = bind(lib, "write_set_format_option", integer, ptr, text, text, text)
    start = bind(lib, "write_open_fd", integer, ptr, integer)
    header = bind(lib, "write_header", integer, ptr, ptr)
    write = bind(lib, "write_data", c.c_ssize_t, ptr, text, c.c_size_t)
    finish = bind(lib, "write_finish_entry", integer, ptr)
    close = bind(lib, "write_close", integer, ptr)
    entry_new = bind(lib, "entry_new", ptr)
    pathname = bind(lib, "entry_set_pathname", None, ptr, text)
    mode = bind(lib, "entry_set_mode", None, ptr, c.c_uint)
    size = bind(lib, "entry_set_size", None, ptr, c.c_int64)
    entry_free = bind(lib, "entry_free", None, ptr)

    def check(code):
        if code != 0:
            raise OSError("Could not write the seed image")

    def add(archive, name):
        fd = os.open(seed / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size < MAX_FILE:
                raise ValueError("Invalid seed file")
            entry = entry_new()
            if not entry:
                raise OSError("Cannot allocate archive entry")
            try:
                pathname(entry, name.encode("ascii"))
                mode(entry, stat.S_IFREG | (0o555 if name == "launch.sh" else 0o444))
                size(entry, info.st_size)
                check(header(archive, entry))
                sent = 0
                while data := source.read(1024 * 1024):
                    if write(archive, data, len(data)) != len(data):
                        raise OSError("Short write to seed image")
                    sent += len(data)
                if sent != info.st_size:
                    raise OSError("Seed contents changed")
                check(finish(archive))
            finally:
                entry_free(entry)

    with tempfile.NamedTemporaryFile(dir=image.parent) as output:
        archive = new()
        if not archive:
            raise OSError("Cannot allocate archive")
        try:
            check(iso(archive))
            check(option(archive, b"iso9660", b"volume-id", b"cidata"))
            check(start(archive, output.fileno()))
            for name in files:
                add(archive, name)
            check(close(archive))
        finally:
            release(archive)
        os.link(output.name, image)
