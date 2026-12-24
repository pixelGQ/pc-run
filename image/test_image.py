"""Offline tests of the image's recipe, on Linux: python3 -IB image/test_image.py

The PowerShell part needs `pwsh` and is skipped without it. With Docker, and nothing installed:
  docker run --rm --network none --memory 700m -v "$PWD/image:/image:ro" --entrypoint pwsh mcr.microsoft.com/powershell \\
      -NoProfile -File /image/test_build.ps1
Hyper-V is played by stand-ins there; what only a real guest shows, build-image.ps1 itself checks in its second boot."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
GUEST = ("check.sh", "meta-data", "pc-run.service", "pc-run.target", "provision.sh", "user-data")


def read(name):
    return (HERE / name).read_bytes().decode("ascii")  # Windows PowerShell 5.1 reads a script without a mark as ANSI


class Recipe(unittest.TestCase):
    def test_files_are_plain_text(self):
        for name in (*GUEST, "build-image.ps1", "test_build.ps1"):
            self.assertNotIn("\r", read(name), name)

    def test_shell_syntax(self):
        for name in ("check.sh", "provision.sh"):
            subprocess.run(["bash", "-n", str(HERE / name)], check=True)

    def test_downloads_are_pinned(self):
        script = read("build-image.ps1")
        pins = re.findall(r"Uri    = '(https://[^']+)'\s+Sha256 = '([0-9a-f]{64})'", script)
        self.assertEqual(len(pins), 2)
        self.assertRegex(pins[0][0], r"^https://cloud-images\.ubuntu\.com/releases/noble/release-\d{8}(\.\d+)?/"
                                     r"ubuntu-24\.04-server-cloudimg-amd64-azure\.vhd\.tar\.gz$")
        self.assertRegex(pins[1][0], r"^https://nodejs\.org/dist/(v\d+\.\d+\.\d+)/node-\1-linux-x64\.tar\.xz$")
        example = HERE.parent / "layers/example.sh"  # it says that its Node is the image's
        if example.exists():
            version = re.search(r"/dist/v([\d.]+)/", pins[1][0]).group(1)
            self.assertIn("fetch_node %s /tmp/node %s " % (version, pins[1][1]), example.read_text())
            self.assertIn('fetch_node %s "$1" %s\n' % (version, pins[1][1]), (HERE.parent / "layers/common.sh").read_text())
        self.assertNotRegex(script, r"SwitchName|Connect-VMNetworkAdapter|Add-VMNetworkAdapter")

    def test_every_guest_file_goes_onto_a_cd(self):
        script = read("build-image.ps1")
        for name in GUEST:
            self.assertIn("$PSScriptRoot, '%s')" % name, script)

    def test_user_data(self):
        self.assertTrue(read("user-data").startswith("#cloud-config\n"))  # cloud-init looks at exactly this line
        self.assertIn("\nusers: []\n", read("user-data"))

    @unittest.skipUnless(shutil.which("systemd-analyze"), "no systemd-analyze")
    def test_units(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("pc-run.service", "pc-run.target"):
                shutil.copyfile(HERE / name, Path(folder) / name)
            done = subprocess.run(["systemd-analyze", "verify", "--man=no", "--recursive-errors=no",
                                   folder + "/pc-run.service", folder + "/pc-run.target"], capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stderr), (0, ""))

    @unittest.skipUnless(shutil.which("pwsh"), "no pwsh; see the top of this file")
    def test_build_script(self):
        subprocess.run(["pwsh", "-NoProfile", "-File", str(HERE / "test_build.ps1")], check=True)


if __name__ == "__main__":
    unittest.main()
