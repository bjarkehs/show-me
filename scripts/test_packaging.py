"""What a colleague does with the zip: unpack it, link the skills, and find both skills there and working."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(*cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60, **kw)


@unittest.skipUnless((ROOT / ".git").exists(), "needs a git checkout")
class ZipTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="show-me-zip-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.env = {**os.environ, "HOME": str(self.tmp / "home")}

    def make_zip(self):
        # A relative path counts from where the command was run.
        done = run(str(ROOT / "scripts/make-zip.sh"), "out/show-me.zip", "HEAD", cwd=self.tmp, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return self.tmp / "out/show-me.zip"

    def unpack(self):
        self.assertEqual(run("unzip", "-q", str(self.make_zip()), "-d", str(self.tmp / "code")).returncode, 0)
        return self.tmp / "code/show-me"

    def test_zip_holds_exactly_the_committed_files(self):
        names = [n for n in zipfile.ZipFile(self.make_zip()).namelist() if not n.endswith("/")]
        tracked = run("git", "-C", str(ROOT), "ls-tree", "-r", "--name-only", "HEAD").stdout.split("\n")[:-1]
        self.assertEqual(sorted(names), sorted("show-me/" + t for t in tracked))

    def test_skills_install_from_the_unpacked_zip(self):
        code = self.unpack()
        self.assertTrue(os.access(code / "bin/htmlserve", os.X_OK))
        done = run(sys.executable, str(code / "scripts/link-skills.py"), env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        for agent in (".claude", ".agents"):
            for name in ("show-me", "serve-html-tailnet"):
                skill = self.tmp / "home" / agent / "skills" / name
                self.assertEqual(skill.resolve(), (code / "skills" / name).resolve())
                self.assertIn(f"name: {name}\n", (skill / "SKILL.md").read_text())

    def test_an_unpacked_zip_inside_another_repository_is_not_zipped(self):
        code = self.unpack()
        shutil.copy(ROOT / "scripts/make-zip.sh", code / "scripts")  # this checkout's, committed or not
        run("git", "init", "-q", str(self.tmp))
        done = run(str(code / "scripts/make-zip.sh"), str(self.tmp / "again.zip"), env=self.env)
        self.assertEqual(done.returncode, 1)
        self.assertIn("is not a git checkout of show-me", done.stderr)
        self.assertFalse((self.tmp / "again.zip").exists())


if __name__ == "__main__":
    unittest.main()
