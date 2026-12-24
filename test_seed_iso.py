"""Check the real seed ISO with a reader and blkid. No mount or VM is needed."""
import ctypes as c
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from seed_iso import bind, create_image


def read_iso(path):
    lib = c.CDLL("libarchive.so.13")
    ptr, text, integer = c.c_void_p, c.c_char_p, c.c_int
    reader = bind(lib, "read_new", ptr)()
    if not reader:
        raise OSError("Cannot allocate archive reader")
    try:
        if bind(lib, "read_support_format_iso9660", integer, ptr)(reader):
            raise OSError("No ISO support")
        if bind(lib, "read_open_filename", integer, ptr, text, c.c_size_t)(reader, os.fsencode(path), 8192):
            raise OSError("Cannot open image")
        header = bind(lib, "read_next_header", integer, ptr, c.POINTER(ptr))
        name = bind(lib, "entry_pathname", text, ptr)
        mode = bind(lib, "entry_mode", c.c_uint, ptr)
        read = bind(lib, "read_data", c.c_ssize_t, ptr, ptr, c.c_size_t)
        entry = ptr()
        files = {}
        while (status := header(reader, c.byref(entry))) == 0:
            key = name(entry).decode("ascii")
            if key in files:
                raise ValueError("Duplicate ISO entry")
            data = bytearray()
            block = c.create_string_buffer(8192)
            while (count := read(reader, block, len(block))) > 0:
                data.extend(block.raw[:count])
            if count < 0:
                raise OSError("Unreadable ISO entry")
            files[key] = (mode(entry), bytes(data))
        if status != 1:
            raise OSError("Unexpected end of image")
        return files
    finally:
        bind(lib, "read_free", integer, ptr)(reader)


@unittest.skipUnless(sys.platform == "linux", "pc-run runs on Linux")
class SeedISOTest(unittest.TestCase):
    def setUp(self):
        try:
            c.CDLL("libarchive.so.13")
        except OSError:
            self.skipTest("libarchive unavailable")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.image = Path(tmp.name) / "job.iso"
        self.seed = Path(tmp.name) / "seed"
        self.seed.mkdir()
        self.contents = {
            "base.pack": bytes(range(256)) * 8193,
            "base.json": b"cd" * 20 + b"\n",
            "agent.py": b"pass\n",
            "launch.sh": b"#!/bin/bash\nexit 0\n",
            "settings.json": b"ab" * 20 + b"\n",
            "meta-data": b"instance-id: test\n",
            "user-data": b"#cloud-config\n",
        }
        for name, data in self.contents.items():
            (self.seed / name).write_bytes(data)
            (self.seed / name).chmod(0o600)

    def test_reads_every_file_as_guest(self):
        create_image(self.seed, self.image, tuple(self.contents))
        self.assertEqual(self.image.stat().st_mode & 0o077, 0)
        files = read_iso(self.image)
        mode, _ = files.pop(".")
        self.assertTrue(stat.S_ISDIR(mode))
        self.assertEqual(mode & 0o005, 0o005)
        self.assertEqual(set(files), set(self.contents))
        for name, (mode, data) in files.items():
            with self.subTest(name=name):
                self.assertTrue(stat.S_ISREG(mode))
                self.assertEqual(mode & 0o777, 0o555 if name == "launch.sh" else 0o444)
                self.assertEqual(data, self.contents[name])

    def test_label_and_type(self):
        blkid = shutil.which("blkid", path="/usr/sbin:/sbin:/usr/bin:/bin")
        if not blkid:
            self.skipTest("blkid unavailable")
        create_image(self.seed, self.image, tuple(self.contents))
        output = subprocess.check_output([blkid, "-p", "-o", "export", self.image], text=True, timeout=5)
        self.assertIn("LABEL=cidata", output.splitlines())
        self.assertIn("TYPE=iso9660", output.splitlines())

    def test_never_overwrites_a_previous_image(self):
        self.image.write_bytes(b"prior job")
        with self.assertRaises(FileExistsError):
            create_image(self.seed, self.image, tuple(self.contents))
        self.assertEqual(self.image.read_bytes(), b"prior job")

    def test_refuses_unexpected_missing_or_linked_files(self):
        (self.seed / "extra").write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            create_image(self.seed, self.image, tuple(self.contents))
        (self.seed / "extra").unlink()
        (self.seed / "agent.py").unlink()
        with self.assertRaises(ValueError):
            create_image(self.seed, self.image, tuple(self.contents))
        (self.seed / "agent.py").symlink_to(self.seed / "settings.json")
        with self.assertRaises(OSError):
            create_image(self.seed, self.image, tuple(self.contents))
        self.assertEqual(list(self.image.parent.iterdir()), [self.seed])


if __name__ == "__main__":
    unittest.main()
