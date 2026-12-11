"""show-me as a Claude Code plugin, run from the per-version folder Claude Code keeps it in. Stubs as in test_show_me."""
import json
import plistlib
import re
import shutil
import subprocess
import sys
import unittest

from test_show_me import ROOT, Base


class ManifestTest(unittest.TestCase):
    def test_the_marketplace_offers_this_folder(self):
        plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
        self.assertEqual([(p["name"], p["source"]) for p in market["plugins"]], [(plugin["name"], "./")])
        # htmlserve.sh knows a plugin's folder by this name, and compares versions as numbers.
        self.assertEqual(plugin["name"], "show-me")
        self.assertRegex(plugin["version"], r"^\d+\.\d+\.\d+$")


class PluginTest(Base):
    def setUp(self):
        super().setUp()
        self.app = self.home / ".local/share/show-me/app"
        self.plist = self.home / "Library/LaunchAgents/local.served-html.plist"
        page = self.root / "hello"
        page.mkdir()
        (page / "index.html").write_text("<title>Hello</title>Hi")

    def plugin(self, version="0.1.0"):
        at = self.home / ".claude/plugins/cache/show-me/show-me" / version
        for part in ("bin", "skills", "scripts", "examples", ".claude-plugin"):
            shutil.copytree(ROOT / part, at / part, ignore=shutil.ignore_patterns("__pycache__"))
        manifest = at / ".claude-plugin/plugin.json"
        manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "version": version}))
        return at

    def run_in(self, at, *args):
        return self.ensure(*args[1:], cmd=args[0], script=at / "skills/serve-html-tailnet/scripts/htmlserve.sh")

    def server(self):
        """The server's pid and the script it runs."""
        pid = subprocess.run(["lsof", "-nP", f"-iTCP:{self.port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True).stdout.split()
        self.assertEqual(len(pid), 1)
        command = subprocess.run(["ps", "-ww", "-o", "command=", "-p", pid[0]], capture_output=True, text=True).stdout
        return pid[0], re.search(r"\S+/served_html_server\.py", command).group()

    def version(self):
        return (self.app / "version").read_text().strip()

    def test_the_server_outlives_the_plugin_folder_it_came_from(self):
        at = self.plugin()
        rc, out = self.run_in(at, "ensure", "hello")
        self.assertEqual(rc, 0, out)
        self.assertIn("VERSION=1\n", out)
        self.assertNotIn("UPDATE_READY", out)
        self.assertEqual(self.server()[1], str(self.app / "served_html_server.py"))
        args = plistlib.loads(self.plist.read_bytes())["ProgramArguments"]
        self.assertEqual(args[1], str(self.app / "served_html_server.py"))
        shutil.rmtree(at)
        # The copy can do it all: serve what it reads from its own folder, start again, and remove itself.
        self.assertIn("hello", self.live())
        self.assertEqual(self.ensure(cmd="install", script=self.app / "htmlserve.sh")[0], 0)
        self.assertIn("hello", self.live())
        self.assertEqual(self.version(), "0.1.0")
        self.assertEqual(self.ensure(cmd="uninstall", script=self.app / "htmlserve.sh")[0], 0)
        self.assertIsNone(self.live())
        self.assertFalse(self.app.parent.exists())
        self.assertFalse(self.plist.exists())
        self.assertTrue((self.root / "hello/index.html").exists())

    def test_an_update_waits_for_a_restart(self):
        self.run_in(self.plugin("0.9.0"), "ensure")
        pid = self.server()[0]
        new = self.plugin("0.10.0")
        rc, out = self.run_in(new, "ensure")
        self.assertEqual(rc, 0, out)
        self.assertIn("UPDATE_READY=", out)
        self.assertEqual((self.server()[0], self.version()), (pid, "0.9.0"))
        self.assertEqual(self.run_in(new, "install")[0], 0)
        self.assertEqual(self.version(), "0.10.0")
        self.assertNotEqual(self.server()[0], pid)
        self.assertNotIn("UPDATE_READY", self.run_in(new, "ensure")[1])
        self.assertFalse((self.app.parent / "app.new").exists())

    def test_an_old_session_does_not_bring_the_old_version_back(self):
        old, new = self.plugin("0.1.0"), self.plugin("0.2.0")
        self.run_in(new, "ensure")
        self.assertNotIn("UPDATE_READY", self.run_in(old, "ensure")[1])
        self.assertEqual(self.run_in(old, "install")[0], 0)
        self.assertEqual(self.version(), "0.2.0")
        self.assertEqual(self.server()[1], str(self.app / "served_html_server.py"))

    def test_a_server_from_a_checkout_stays_one(self):
        self.ensure("hello")
        before = self.server()
        rc, out = self.run_in(self.plugin(), "ensure")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.server(), before)
        self.assertFalse(self.app.exists())
        # Nor is a copy left over from a plugin that has been replaced by the checkout worth an update.
        self.app.mkdir(parents=True)
        (self.app / "version").write_text("0.0.1\n")
        new = self.plugin("0.2.0")
        self.assertNotIn("UPDATE_READY", self.run_in(new, "ensure")[1])
        # Started again by the plugin, it is still the checkout's, until someone installs the plugin's.
        for cmd in (("ensure",), ("tailnet", "off")):
            self.run_in(new, "stop")
            self.assertIsNone(self.live())
            self.assertEqual(self.run_in(new, *cmd)[0], 0)
            self.assertEqual(self.server()[1], before[1])
            self.assertEqual(plistlib.loads(self.plist.read_bytes())["ProgramArguments"][1], before[1])
        self.assertEqual(self.version(), "0.0.1")
        # Linux has no service file to go by.
        service = self.plist.read_bytes()
        self.plist.unlink()
        self.assertNotIn("UPDATE_READY", self.run_in(new, "ensure")[1])
        self.plist.write_bytes(service)
        self.assertEqual(self.run_in(new, "install")[0], 0)
        self.assertEqual((self.server()[1], self.version()), (str(self.app / "served_html_server.py"), "0.2.0"))

    def test_a_checkout_that_is_gone_is_not_waited_for(self):
        self.plist.parent.mkdir(parents=True)
        self.plist.write_bytes(plistlib.dumps({"Label": "local.served-html", "ProgramArguments": ["python3", "/gone/served_html_server.py"],
                                                  "EnvironmentVariables": {"SERVED_HTML_TAILSCALE": "off"}}))
        self.assertEqual(self.run_in(self.plugin(), "ensure")[0], 0)
        self.assertEqual(self.server()[1], str(self.app / "served_html_server.py"))

    def test_a_copy_that_fails_changes_nothing(self):
        at = self.plugin("0.1.0")
        self.run_in(at, "ensure")
        pid = self.server()[0]
        new = self.plugin("0.2.0")
        shutil.rmtree(new / "skills/serve-html-tailnet/scripts/assets")
        rc, out = self.run_in(new, "install")
        self.assertEqual(rc, 2, out)
        self.assertIn("ERROR=cannot copy the server to", out)
        self.assertEqual((self.server()[0], self.version()), (pid, "0.1.0"))

    def test_show_me_in_the_plugin_leaves_the_skills_to_it(self):
        at = self.plugin()
        def show_me(*args):
            done = subprocess.run([sys.executable, str(at / "bin/show-me"), *args], env=self.env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=90)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return done.stdout
        show_me("install")
        self.assertEqual(self.server()[1], str(self.app / "served_html_server.py"))
        self.assertFalse(any(s.is_symlink() for s in self.skills))
        self.assertIn("claude plugin uninstall show-me", show_me("uninstall"))
        self.assertFalse(self.app.exists())


if __name__ == "__main__":
    unittest.main()
