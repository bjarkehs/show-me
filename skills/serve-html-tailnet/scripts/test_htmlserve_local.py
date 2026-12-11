"""htmlserve.sh where pages stay on this computer, and on a tailnet that does not work. Runs on macOS and Linux;
tailscale and launchctl are stubs."""
import os
import plistlib
import shutil
import subprocess
import sys
import time
import unittest
import urllib.request

import test_htmlserve_ensure as installer

LSOF = shutil.which("lsof") or "/usr/sbin/lsof"
APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
CONNECTED = '''case "$*" in
  *"ip -4") echo 100.64.0.9; exit ;;
  *"status --json") [ "$1" = serve ] || { echo '{"Self":{"DNSName":"box.example.ts.net."}}'; exit; } ;;
esac
'''


class Local(installer.Installer):
    def setUp(self):
        super().setUp()
        page = self.tmp / "root/hello"
        page.mkdir()
        (page / "index.html").write_text("<title>Hello</title><body>Hi</body>")
        self.local = f"http://127.0.0.1:{self.port}/html"
        self.choice = self.tmp / "tailnet"
        self.plist = self.tmp / "home/Library/LaunchAgents/local.served-html.plist"
        self.ts_calls = self.tmp / "tailscale.log"

    def tailscale(self, body):
        self.stub(self.bin / "tailscale", f'echo "$*" >> "{self.ts_calls}"\n{body}')

    def assert_live_here(self, out):
        self.assertRegex(out, r"(?m)^VERSION=1\b")
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"{self.local}/files/hello/", timeout=5) as page:
            self.assertIn(b"Hi", page.read())


class ThisComputerOnlyTest(Local):
    """A new install: nothing goes on a tailnet, which may be a workplace's, until the person says so."""

    def assert_local(self, rc, out):
        self.assertEqual(rc, 0, out)
        self.assertIn(f"\nURL={self.local}/files/hello/\n", "\n" + out)
        self.assertIn(f"URL_INDEX={self.local}/\n", out)
        self.assertIn("THIS_COMPUTER_ONLY=show-me is set up for this computer only\n", out)
        self.assertNotRegex(out, "(?m)^ERROR=|HTTPS=enabled|100[.]64|https://")

    def test_a_tailnet_is_never_used_unasked(self):
        self.tailscale(CONNECTED)
        for cmd in ("ensure", "url", "install"):
            with self.subTest(cmd=cmd):
                rc, out = self.ensure("hello", cmd=cmd)
                if cmd == "install":
                    self.assertEqual(rc, 0, out)
                    self.assertIn(f"URL={self.local}/\n", out)
                else:
                    self.assert_local(rc, out)
        self.assertEqual(self.ensure(cmd="status")[0], 0)
        self.assertEqual(self.ensure(cmd="stop")[0], 0)
        # The server was up meanwhile, and looks for a tailnet as it starts when it may.
        self.assertFalse(self.ts_calls.exists(), "Tailscale was never asked")
        self.assertEqual(self.choice.read_text(), "off\n")
        if sys.platform == "darwin":
            env = plistlib.loads(self.plist.read_bytes())["EnvironmentVariables"]
            self.assertEqual(env["SERVED_HTML_TAILSCALE"], "off")

    def test_the_page_is_live_on_this_computer(self):
        rc, out = self.ensure("hello")
        self.assert_local(rc, out)
        self.assert_live_here(out)

    @unittest.skipUnless(sys.platform == "darwin", "launchd is a Mac's")
    def test_the_choice_survives_the_loss_of_its_file(self):
        self.tailscale(CONNECTED)
        self.ensure("hello")
        self.choice.unlink()
        self.assert_local(*self.ensure("hello"))
        self.assertFalse(self.ts_calls.exists())

    def test_a_choice_that_cannot_be_kept_starts_nothing(self):
        self.choice.mkdir()
        rc, out = self.ensure("hello")
        self.assertEqual(rc, 2, out)
        self.assertIn("ERROR=cannot write", out)
        self.assertEqual(self.listener(), [])

    def listener(self):
        return subprocess.run(["lsof", "-nP", f"-iTCP:{self.port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True).stdout.split()

    @unittest.skipIf(sys.platform == "darwin", "its launchctl would reach the real service")
    def test_a_machine_without_launchd(self):
        (self.bin / "launchctl").unlink()
        rc, out = self.ensure("hello")
        self.assert_local(rc, out)
        self.assertIn("STARTED=nohup\n", out)
        self.assertNotIn("WARNING=", out)
        self.assertFalse((self.tmp / "home/Library").exists())


class ChoiceTest(Local):
    """Who can open pages: tailnet on, tailnet off, and installs from before there was a choice."""

    SERVES = CONNECTED + '''case "$2 $3" in
  "status --json") cat "%s" 2>/dev/null || echo "{}" ;;
  *) case "$*" in *" off") echo "{}" > "%s" ;; *) echo '{"Web":{"box.example.ts.net:443":{"Handlers":{"/html":{"Proxy":"%s"}}}}}' > "%s" ;; esac ;;
esac'''

    def serves(self):
        route = self.tmp / "route.json"
        self.tailscale(self.SERVES % (route, route, self.local, route))
        return lambda: route.exists() and "/html" in route.read_text()

    def test_on_and_off(self):
        routed = self.serves()
        self.ensure("hello")
        self.assertEqual(self.ensure(cmd="tailnet"), (0, "TAILNET=off\n"))
        rc, out = self.ensure("on", cmd="tailnet")
        self.assertEqual(rc, 0, out)
        self.assertIn("URL=https://box.example.ts.net/html/\n", out)
        self.assertTrue(routed())
        self.assertEqual(self.ensure(cmd="tailnet"), (0, "TAILNET=on\n"))
        self.assertIn("URL=https://box.example.ts.net/html/files/hello/\n", self.ensure("hello")[1])
        if sys.platform == "darwin":
            self.assertNotIn(b"SERVED_HTML_TAILSCALE", self.plist.read_bytes())
        rc, out = self.ensure("off", cmd="tailnet")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"URL={self.local}/\n", out)
        self.assertFalse(routed(), "the address is off the tailnet")
        self.assertEqual(self.ensure(cmd="tailnet"), (0, "TAILNET=off\n"))
        self.assertIn(f"URL={self.local}/files/hello/\n", self.ensure("hello")[1])

    def test_off_restarts_the_server_so_that_it_leaves_the_tailnet_too(self):
        self.serves()
        self.choice.write_text("on")
        first = self.ensure("hello")[1]
        self.assertIn("STARTED=", first)
        out = self.ensure("off", cmd="tailnet")[1]
        self.assertRegex(out, r"STOPPED=pid \d+")
        self.assertIn("STARTED=", out)

    def test_off_while_tailscale_is_down_says_what_is_left(self):
        self.choice.write_text("on")
        self.tailscale("exit 1")
        rc, out = self.ensure("off", cmd="tailnet")
        self.assertEqual(rc, 0, out)
        self.assertIn("WARNING=Tailscale may still have", out)
        self.assertEqual(self.ensure(cmd="tailnet"), (0, "TAILNET=off\n"))

    def test_off_again_finishes_what_tailscale_left(self):
        routed = self.serves()
        self.ensure("on", cmd="tailnet")
        self.tailscale("exit 1")
        self.assertIn("WARNING=Tailscale may still have", self.ensure("off", cmd="tailnet")[1])
        self.assertTrue(routed())
        self.serves()
        out = self.ensure("off", cmd="tailnet")[1]
        self.assertFalse(routed())
        self.assertNotIn("WARNING=", out)

    def test_a_choice_made_meanwhile_stands(self):
        for was, now in (("on", "off"), ("off", "on")):
            with self.subTest(was=was):
                self.tailscale(CONNECTED)
                self.choice.write_text(was)
                # The other command's choice lands as this one unloads launchd's agent, before it starts the server.
                self.stub(self.bin / "lsof", f'echo {now} > "{self.choice}"\nexec {LSOF} "$@"')
                rc, out = self.ensure(cmd="install")
                self.assertEqual(rc, 2, out)
                self.assertIn("ERROR=the tailnet setting was changed while this ran", out)
                self.assertEqual(self.choice.read_text().strip(), now)

    def test_a_route_is_not_set_again_once_off(self):
        routed = self.serves()
        self.choice.write_text("on")
        self.ensure("hello")
        self.assertTrue(routed())
        (self.tmp / "route.json").unlink()
        self.stub(self.bin / "lsof", f'echo off > "{self.choice}"\nexec {LSOF} "$@"')
        rc, out = self.ensure("hello")  # names the running server's pid, just before it looks at the route
        self.assertEqual(rc, 2, out)
        self.assertFalse(routed())

    def test_an_old_named_install_that_said_no_stays_off(self):
        self.tailscale(CONNECTED)
        self.plist.parent.mkdir(parents=True)
        for label in ("com.example.served-html", "com.example.two"):
            (self.plist.parent / f"{label}.plist").write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": [
                "python3", "/x/served_html_server.py", "--port", str(self.port)],
                "EnvironmentVariables": {"SERVED_HTML_TAILSCALE": "off"}}))
        self.assertEqual(self.ensure(cmd="tailnet"), (0, "TAILNET=off\n"))
        # One of them said yes: the install was on the tailnet.
        (self.plist.parent / "com.example.two.plist").write_bytes(plistlib.dumps({"Label": "com.example.two",
            "ProgramArguments": ["python3", "/x/served_html_server.py", "--port", str(self.port)]}))
        self.assertEqual(self.ensure(cmd="tailnet"), (0, "TAILNET=on\n"))

    def test_a_word_it_does_not_know_changes_nothing(self):
        rc, out = self.ensure("maybe", cmd="tailnet")
        self.assertEqual((rc, out), (2, "ERROR=tailnet takes on or off\n"))
        self.assertFalse(self.choice.exists())

    def test_an_install_from_before_the_choice_stays_on_the_tailnet(self):
        routed = self.serves()
        for label in ("local.served-html", "com.example.served-html"):
            with self.subTest(label=label):
                self.choice.unlink(missing_ok=True)
                self.plist.parent.mkdir(parents=True, exist_ok=True)
                (self.plist.parent / f"{label}.plist").write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": [
                    "python3", "/x/served_html_server.py", "--bind", "auto", "--loopback", "--port", str(self.port)],
                    "EnvironmentVariables": {"PATH": "/usr/bin"}}))
                self.assertEqual(self.ensure(cmd="tailnet"), (0, "TAILNET=on\n"))
                rc, out = self.ensure("hello")
                self.assertEqual(rc, 0, out)
                self.assertIn("URL=https://box.example.ts.net/html/files/hello/\n", out)
                self.assertTrue(routed())
                rc, out = self.ensure(cmd="install")
                self.assertIn("URL=https://box.example.ts.net/html/\n", out)
                self.assertEqual(self.choice.read_text().strip(), "on")
                self.plist.unlink(missing_ok=True)


class TailnetTest(Local):
    """An install on the tailnet: when Tailscale does not work the page is live here all the same, but there is no
    link to hand over, since the user opens pages elsewhere."""

    def setUp(self):
        super().setUp()
        self.choice.write_text("on")

    def assert_loud(self, rc, out, why):
        self.assertEqual(rc, 2, out)
        self.assertRegex(out, f"(?m)^ERROR=there is no link to hand over, only {self.local}/files/hello/ on this computer itself[.] Why: .*{why}")
        self.assertNotRegex(out, "(?m)^URL|^HTTPS=")
        self.assert_live_here(out)

    @unittest.skipIf(os.path.exists(APP), "the Tailscale app is installed")
    def test_tailscale_that_was_removed(self):
        self.assert_loud(*self.ensure("hello"), "Tailscale is not installed")

    def test_tailscale_that_is_not_connected(self):
        self.tailscale('echo "no current Tailscale IPs; state: Stopped" >&2; exit 1')
        self.assert_loud(*self.ensure("hello"), "Tailscale is not connected")

    def test_tailscale_that_hangs_holds_nothing_up_for_long(self):
        self.tailscale("exec sleep 60")
        began = time.monotonic()
        self.assert_loud(*self.ensure("hello"), "Tailscale is not connected")
        self.assertLess(time.monotonic() - began, 30)

    def test_tailscale_without_a_name_for_this_machine(self):
        for answer in ('{"Self":{"DNSName":""}}', '{"Self":null}', "not json"):
            with self.subTest(answer=answer):
                self.tailscale(f'case "$1" in ip) echo 100.64.0.9 ;; status) echo \'{answer}\' ;; esac')
                rc, out = self.ensure("hello")
                self.assertEqual(rc, 2, out)
                self.assertRegex(out, "(?m)^ERROR=.*MagicDNS")

    def test_html_address_that_belongs_to_another_program_is_left_alone(self):
        self.tailscale(CONNECTED + 'case "$*" in "serve status --json") echo \'{"Web":{"box.example.ts.net:443":{"Handlers":'
                       '{"/html":{"Proxy":"http://127.0.0.1:3000"}}}}}\' ;; esac')
        self.assert_loud(*self.ensure("hello"), "already belongs to http://127.0.0.1:3000")
        self.assertNotIn("--set-path", self.ts_calls.read_text())

    def test_a_name_that_funnel_made_public_is_not_used(self):
        funnel = '"AllowFunnel":{"box.example.ts.net:443":true}'
        ours = f'"Web":{{"box.example.ts.net:443":{{"Handlers":{{"/html":{{"Proxy":"{self.local}"}}}}}}}}'
        for config in (f"{{{funnel}}}", f"{{{ours},{funnel}}}", f'{{{ours},"Foreground":{{"a1":{{{funnel}}}}}}}'):
            with self.subTest(config=config):
                self.tailscale(CONNECTED + f'case "$*" in "serve status --json") echo \'{config}\' ;; esac')
                self.assert_loud(*self.ensure("hello"), "Funnel puts https://box.example.ts.net on the open internet")
                self.assertEqual(self.ensure("hello", cmd="url")[0], 2)
                self.assertNotIn("--set-path", self.ts_calls.read_text())
        # Turning the tailnet off still takes this server's own address away.
        self.tailscale(CONNECTED + f'case "$*" in "serve status --json") echo \'{{{ours},{funnel}}}\' ;; esac')
        self.assertEqual(self.ensure("off", cmd="tailnet")[0], 0)
        self.assertIn("--set-path /html off", self.ts_calls.read_text())

    def test_funnel_on_another_port_or_switched_off_is_no_matter(self):
        for key, on in (("box.example.ts.net:8443", "true"), ("box.example.ts.net:443", "false")):
            with self.subTest(key=key):
                self.tailscale(CONNECTED + f'case "$*" in "serve status --json") echo \'{{"AllowFunnel":{{"{key}":{on}}}}}\' ;; esac')
                self.assertEqual(self.ensure("hello")[0], 0)

    def test_serve_that_cannot_be_read(self):
        self.tailscale(CONNECTED + "exit 1")
        self.assert_loud(*self.ensure("hello"), "Tailscale Serve")
        self.assertNotIn("--set-path", self.ts_calls.read_text())

    def test_serve_that_refuses_passes_on_why(self):
        self.tailscale(CONNECTED + 'case "$2" in status) echo "{}" ;; *) echo "Serve is off here." >&2; exit 1 ;; esac')
        self.assert_loud(*self.ensure("hello"), "Serve is off here.")

    def test_serve_that_waits_for_an_approval_passes_on_the_link(self):
        self.tailscale(CONNECTED + 'case "$2" in status) echo "{}" ;; *) printf "Serve is not enabled.\\nTo enable, visit:\\n\\n'
                       '   https://login.example/approve\\n"; exec sleep 60 ;; esac')
        self.assert_loud(*self.ensure("hello"), "https://login.example/approve")

    def test_connected_tailscale_gives_the_tailnet_link(self):
        self.tailscale(CONNECTED + 'case "$2" in status) echo "{}" ;; esac')
        rc, out = self.ensure("hello")
        self.assertEqual(rc, 0, out)
        self.assertIn("\nURL=https://box.example.ts.net/html/files/hello/\n", out)
        self.assertIn(f"\nURL_LOCAL={self.local}/files/hello/\n", out)
        self.assertIn("HTTPS=enabled\n", out)
        self.assertNotIn("THIS_COMPUTER_ONLY", out)
        self.assertIn(f"serve --bg --https=443 --set-path /html http://127.0.0.1:{self.port}/html", self.ts_calls.read_text())

    @unittest.skipUnless(os.path.exists("/var/run/tailscaled.socket"), "needs a Tailscale service")
    def test_command_that_looks_in_the_wrong_place_is_shown_the_socket(self):
        self.tailscale('[ "$1" = --socket ] || { echo "404 Not Found" >&2; exit 1; }\nshift 2\n' + CONNECTED
                       + 'case "$2" in status) echo "{}" ;; esac')
        rc, out = self.ensure("hello")
        self.assertEqual(rc, 0, out)
        self.assertIn("\nURL=https://box.example.ts.net/html/files/hello/\n", out)

    def test_url_and_status_are_loud_too(self):
        self.tailscale("exit 1")
        self.ensure("hello")
        for cmd in ("url", "status"):
            rc, out = self.ensure("hello", cmd=cmd)
            self.assertEqual(rc, 2, out)
            self.assertRegex(out, "(?m)^ERROR=.* Why: Tailscale is not connected")
            self.assertNotRegex(out, "(?m)^URL")
        self.assertRegex(out, "RUNNING=.+\\n")
        self.assertIn("LAUNCHD=", out)

    def test_install_is_loud_but_installs(self):
        self.tailscale("exit 1")
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 2, out)
        self.assertIn("STARTED=", out)
        self.assertEqual(self.choice.read_text().strip(), "on")

    def test_url_and_status_say_when_the_tailnet_link_does_not_lead_here(self):
        for serve in ('{}', '{"Web":{"box.example.ts.net:443":{"Handlers":{"/html":{"Proxy":"http://127.0.0.1:3000"}}}}}'):
            self.tailscale(CONNECTED + f'case "$2" in status) echo \'{serve}\' ;; *) exit 1 ;; esac')
            self.ensure("hello")
            for cmd in ("url", "status"):
                with self.subTest(serve=serve, cmd=cmd):
                    self.ts_calls.write_text("")
                    rc, out = self.ensure("hello", cmd=cmd)
                    self.assertNotIn("--set-path", self.ts_calls.read_text(), "only looks")
                    self.assertEqual(rc, 2, out)
                    self.assertRegex(out, "(?m)^ERROR=.* Why: Tailscale")
        self.tailscale(CONNECTED + f'echo \'{{"Web":{{"box.example.ts.net:443":{{"Handlers":{{"/html":{{"Proxy":"{self.local}"}}}}}}}}}}\'')
        for cmd in ("url", "status"):
            self.assertIn("URL=https://box.example.ts.net/html/", self.ensure("hello", cmd=cmd)[1])

    def test_stop_stops_the_server_whatever_tailscale_says(self):
        for body, warns in (("exit 1", True), ("exec sleep 60", True), (CONNECTED + "exit 1", True),
                            (CONNECTED + f'case "$2" in status) echo \'{{"Web":{{"box.example.ts.net:443":{{"Handlers":{{"/html":'
                             f'{{"Proxy":"{self.local}"}}}}}}}}}}\' ;; *) exit 1 ;; esac', True),
                            (CONNECTED + "echo '{}'", False)):
            with self.subTest(body=body):
                self.tailscale("exit 1")
                self.assertIn("STARTED=", self.ensure()[1])
                self.tailscale(body)
                rc, out = self.ensure(cmd="stop")
                self.assertEqual(rc, 0, out)
                self.assertIn("STOPPED=pid", out)
                self.assertEqual("WARNING=" in out, warns, out)
                self.tailscale("exit 1")
                end = time.monotonic() + 5
                while self.ensure(cmd="status")[0] != 1 and time.monotonic() < end:
                    time.sleep(0.1)
                self.assertEqual(self.ensure(cmd="status")[0], 1)


if __name__ == "__main__":
    unittest.main()
