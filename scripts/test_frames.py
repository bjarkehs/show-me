"""How show-me's screenshot script starts Chrome, seen by a stand-in for Chrome."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

FRAMES = Path(__file__).resolve().parent.parent / "skills/show-me/scripts/frames.mjs"


class FramesTest(unittest.TestCase):
    def test_chrome_makes_no_copy_of_itself(self):
        # On macOS Chrome clones its whole app at start for code signing, and one that gets killed leaves the clone behind.
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            (tmp / "spec.json").write_text('{"frames": []}')
            chrome = tmp / "chrome"
            chrome.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{tmp}/args.part"; mv "{tmp}/args.part" "{tmp}/args"\n')
            chrome.chmod(0o755)
            run = subprocess.Popen(["node", str(FRAMES), str(tmp / "spec.json"), str(tmp / "out")],
                                   env={**os.environ, "CHROME": str(chrome)}, stderr=subprocess.DEVNULL)
            try:
                end = time.time() + 20
                while not (tmp / "args").exists() and time.time() < end:
                    time.sleep(0.05)
                args = (tmp / "args").read_text().split("\n")
            finally:
                run.terminate()
                run.wait(timeout=20)
        self.assertIn("--headless=new", args)
        self.assertIn("--disable-features=MacAppCodeSignClone", args)


if __name__ == "__main__":
    unittest.main()
