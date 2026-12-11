"""bin/show-me: try it, install it, remove it. launchctl and tailscale are stubs; home, port and state are its own."""
import os
import plistlib
import pty
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills/serve-html-tailnet/scripts"))
import test_htmlserve_ensure as installer  # noqa: E402

SHOW_ME = ROOT / "bin/show-me"
TAILSCALE = '''case "$*" in
  *"ip -4") echo 100.64.0.9 ;;
  "status --json") echo '{"Self":{"DNSName":"box.example.ts.net."}}' ;;
  "serve status --json") echo '{}' ;;
esac
'''


def get(url, **headers):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url, headers=headers), timeout=5) as page:
        return page.read().decode()


class Base(installer.Installer):
    def setUp(self):
        super().setUp()
        # Apple's Python keeps its bytecode in the home folder, which the tests look through.
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.home, self.root = self.tmp / "home", self.tmp / "root"
        self.skills = [self.home / agent / "skills" / name for agent in (".claude", ".agents") for name in ("show-me", "serve-html-tailnet")]

    def show_me(self, *args, answer=None):
        """Runs bin/show-me, in a terminal when there is an answer to type. Returns exit code and everything it said."""
        argv = [sys.executable, str(SHOW_ME), *args]
        if answer is None:
            done = subprocess.run(argv, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90)
            return done.returncode, done.stdout + done.stderr
        ours, theirs = pty.openpty()
        try:
            os.write(ours, answer.encode())
            done = subprocess.run(argv, env=self.env, stdin=theirs, capture_output=True, text=True, timeout=90)
        finally:
            os.close(ours)
            os.close(theirs)
        return done.returncode, done.stdout + done.stderr

    def tailscale(self):
        log = self.tmp / "tailscale.log"
        self.stub(self.bin / "tailscale", f'echo "$*" >> "{log}"\n{TAILSCALE}')
        return lambda: log.read_text() if log.exists() else ""

    def live(self):
        try:
            return get(f"http://127.0.0.1:{self.port}/html/api/pages")
        except OSError:
            return None


class TryTest(Base):
    def start(self):
        (self.tmp / "t").mkdir(exist_ok=True)
        self.env["TMPDIR"] = str(self.tmp / "t")
        p = subprocess.Popen([sys.executable, str(SHOW_ME), "try"], env=self.env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.procs.append(p)
        said = ""
        while "Ctrl-C" not in said:
            line = p.stdout.readline()
            self.assertTrue(line, said)
            said += line
        return p, said

    def test_a_trial_shows_a_page_takes_a_comment_and_leaves_nothing(self):
        before = {p for p in self.home.rglob("*")}
        p, said = self.start()
        url = re.search(r"http://127\.0\.0\.1:\d+/html/files/hello/", said)[0]
        self.assertIn("<h1", get(url))
        origin = url.split("/html")[0]
        code = re.search(r"enter (\S+)", said)[1]
        pair = urllib.request.Request(origin + "/html/api/pair", data=b'{"code":"%s","label":"Mac"}' % code.encode(), headers={
            "Origin": origin, "X-Served-Html": "1", "Content-Type": "application/json"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(pair, timeout=5) as done:
            self.assertEqual(done.status, 200)
        os.kill(p.pid, signal.SIGINT)
        self.assertIn("Nothing was installed", p.communicate(timeout=10)[0])
        self.assertEqual(p.returncode, 0)
        self.assertEqual(list((self.tmp / "t").iterdir()), [])
        self.assertEqual({p for p in self.home.rglob("*")}, before)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.launchctl_calls(), "")
        with self.assertRaises(OSError):
            get(url)

    def test_a_closed_terminal_ends_the_trial_too(self):
        for sig in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(sig=sig):
                p, said = self.start()
                os.kill(p.pid, sig)
                p.communicate(timeout=10)
                self.assertEqual(list((self.tmp / "t").iterdir()), [])
                with self.assertRaises(OSError):
                    get(re.search(r"http://\S+", said)[0])

    def test_a_trial_never_asks_tailscale(self):
        asked = self.tailscale()
        p, _ = self.start()
        time.sleep(1)
        os.kill(p.pid, signal.SIGINT)
        p.communicate(timeout=10)
        self.assertEqual(asked(), "")


class InstallTest(Base):
    def test_install_gives_a_first_page_and_the_skills(self):
        rc, out = self.show_me("install")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"Your pages: http://127.0.0.1:{self.port}/html/", out)
        self.assertIn('"hello"', self.live())
        for skill in self.skills:
            self.assertEqual(skill.resolve(), ROOT / "skills" / skill.name)

    def test_install_keeps_pages_and_skills_that_are_there(self):
        (self.root / "mine").mkdir()
        (self.root / "mine/index.html").write_text("<title>Mine</title>")
        self.skills[0].mkdir(parents=True)
        (self.skills[0] / "SKILL.md").write_text("someone else's")
        rc, out = self.show_me("install")
        self.assertEqual(rc, 0, out)
        self.assertIn("The skills were not added", out)
        self.assertIn(str(self.skills[0]), out)
        self.assertEqual((self.skills[0] / "SKILL.md").read_text(), "someone else's")
        self.assertFalse((self.root / "hello").exists())
        self.assertIn('"mine"', self.live())

    def test_install_without_the_skills(self):
        rc, out = self.show_me("install", "--no-skills")
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.home / ".claude").exists())

    def test_nothing_goes_on_the_tailnet_without_a_yes(self):
        asked = self.tailscale()
        for args, answer in ((["install"], None), (["install"], "\n"), (["install"], "n\n"), (["install"], "what?\n"),
                             (["install", "--this-computer"], "y\n")):
            with self.subTest(args=args, answer=answer):
                rc, out = self.show_me(*args, answer=answer)
                self.assertEqual(rc, 0, out)
                self.assertIn(f"http://127.0.0.1:{self.port}/html/", out)
                self.assertEqual("over Tailscale?" in out, answer is not None and args == ["install"], out)
                self.assertEqual(asked(), "")

    def test_a_yes_puts_it_on_the_tailnet(self):
        for args, answer in ((["install"], "y\n"), (["install", "--tailnet"], None)):
            with self.subTest(args=args):
                asked = self.tailscale()
                rc, out = self.show_me(*args, answer=answer)
                self.assertEqual(rc, 0, out)
                self.assertIn("colleagues" if answer else "", out)
                self.assertIn("Your pages: https://box.example.ts.net/html/", out)
                self.assertIn("--set-path /html", asked())
                # Asked once: a later install keeps the answer.
                rc, out = self.show_me("install", answer="\n")
                self.assertNotIn("over Tailscale?", out)
                self.assertIn("https://box.example.ts.net/html/", out)
                self.assertEqual(self.show_me("uninstall")[0], 0)

    def test_without_tailscale_it_does_not_ask(self):
        if shutil.which("tailscale", path=self.env["PATH"]) or os.path.exists("/Applications/Tailscale.app"):
            self.skipTest("Tailscale is installed")
        self.assertNotIn("over Tailscale?", self.show_me("install", answer="y\n")[1])

    def test_a_failed_install_says_why(self):
        self.serve(sys.executable, "-m", "http.server", "--bind", "127.0.0.1", str(self.port), "--directory", str(self.root))
        rc, out = self.show_me("install")
        self.assertEqual(rc, 2, out)
        self.assertIn("held by another process", out)
        self.assertNotIn("show-me is installed", out)

    def test_other_commands_go_to_the_server(self):
        self.show_me("install")
        rc, out = self.show_me("ensure", "hello")
        self.assertEqual(rc, 0, out)
        self.assertIn("VERSION=1\n", out)

    def test_help(self):
        for args in ([], ["help"], ["--help"]):
            rc, out = self.show_me(*args)
            self.assertEqual(rc, 0)
            self.assertIn("show-me uninstall", out)
            self.assertEqual("archive" in out, bool(args), "help by name lists every command")

    def test_install_says_which_tool_is_missing(self):
        self.env["PATH"] = str(self.bin)
        rc, out = self.show_me("install")
        self.assertEqual(rc, 1)
        self.assertIn("show-me needs curl and lsof", out)


class UninstallTest(Base):
    def test_uninstall_removes_what_install_added_and_keeps_the_rest(self):
        self.show_me("install")
        self.show_me("ensure", "hello")
        mine = self.home / ".claude/skills/mine"
        mine.mkdir()
        moved = self.home / ".agents/skills/show-me"
        moved.unlink()
        moved.symlink_to(self.tmp)
        rc, out = self.show_me("uninstall")
        self.assertEqual(rc, 0, out)
        self.assertIsNone(self.live())
        left = sorted(str(p.relative_to(self.tmp)) for p in [*self.home.rglob("*"), self.tmp / "tailnet"] if p.is_symlink() or p.is_file())
        self.assertEqual(left, ["home/.agents/skills/show-me"], "only the link that leads elsewhere")
        self.assertTrue(mine.exists())
        self.assertTrue((self.root / "hello/index.html").exists())
        self.assertTrue((self.tmp / "state.db").exists())
        for kept in (self.root, self.tmp, ROOT):
            self.assertIn(str(kept), out)

    def test_uninstall_takes_the_tailnet_address_away(self):
        log = self.tmp / "tailscale.log"
        self.stub(self.bin / "tailscale", f'echo "$*" >> "{log}"\n' + TAILSCALE.replace("echo '{}'", "echo '" + (
            '{"Web":{"box.example.ts.net:443":{"Handlers":{"/html":{"Proxy":"http://127.0.0.1:%d/html"}}}}}' % self.port) + "'"))
        self.show_me("install", "--tailnet")
        self.assertEqual(self.show_me("uninstall")[0], 0)
        self.assertIn("--set-path /html off", log.read_text())

    def test_uninstall_takes_away_what_an_earlier_off_had_to_leave(self):
        route = self.tmp / "route.json"
        log = self.tmp / "tailscale.log"
        works = f'echo "$*" >> "{log}"\n' + TAILSCALE.replace("echo '{}'", f'cat "{route}"')
        route.write_text('{"Web":{"box.example.ts.net:443":{"Handlers":{"/html":{"Proxy":"http://127.0.0.1:%d/html"}}}}}' % self.port)
        self.stub(self.bin / "tailscale", works)
        self.show_me("install", "--tailnet")
        self.stub(self.bin / "tailscale", "exit 1")
        self.assertIn("WARNING=", self.show_me("tailnet", "off")[1])
        self.assertIn("TAILNET=off", self.show_me("tailnet")[1])
        self.show_me("install", "--this-computer", "--no-skills")
        self.assertNotIn("/html off", log.read_text())
        self.stub(self.bin / "tailscale", works)
        self.assertEqual(self.show_me("uninstall")[0], 0)
        self.assertIn("--set-path /html off", log.read_text())

    def test_uninstall_that_cannot_stop_the_server_says_so(self):
        self.show_me("install")
        blind = self.tmp / "blind"
        blind.mkdir()
        self.stub(blind / "lsof", "exit 1")
        seeing, self.env["PATH"] = self.env["PATH"], f"{blind}:{self.env['PATH']}"
        rc, out = self.show_me("uninstall")
        self.assertEqual(rc, 1, out)
        self.assertIn("still answers", out)
        self.assertNotIn("is uninstalled", out)
        self.assertTrue(self.skills[0].is_symlink())
        self.env["PATH"] = seeing

    def test_uninstall_removes_a_service_with_an_old_name(self):
        agents = self.home / "Library/LaunchAgents"
        agents.mkdir(parents=True)
        for name, port in (("com.example.old", self.port), ("com.example.other", 1)):
            (agents / f"{name}.plist").write_bytes(plistlib.dumps({"Label": name, "ProgramArguments": [
                "python3", "/x/served_html_server.py", "--port", str(port)]}))
        self.assertEqual(self.show_me("uninstall")[0], 0)
        self.assertEqual([p.name for p in agents.iterdir()], ["com.example.other.plist"])

    def test_uninstall_twice_and_before_any_install(self):
        for _ in range(2):
            rc, out = self.show_me("uninstall")
            self.assertEqual(rc, 0, out)

    def test_uninstall_leaves_another_programs_port_alone(self):
        p = self.serve(sys.executable, "-m", "http.server", "--bind", "127.0.0.1", str(self.port), "--directory", str(self.root))
        for cmd in ("stop", "uninstall"):
            self.assertEqual(self.show_me(cmd)[0], 0)
            self.assertIsNone(p.poll(), f"still running after {cmd}")


if __name__ == "__main__":
    unittest.main()
