"""htmlserve.sh ensure decides from a health check, not lsof: it never restarts a server that is there, even from a
sandbox that can see neither the port's owner nor the port. launchctl and `tailscale serve` are stubs, so the live
service is never touched; each test uses its own port, root, state and HOME."""
import json
import os
import plistlib
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "htmlserve.sh"
PY = sys.executable
TAILSCALE = shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
# What an agent's sandbox does to ensure: no connections to localhost, no view of other processes' sockets.
SANDBOX = '(version 1)(allow default)(deny network-outbound (remote ip "localhost:*"))(deny process-info* (target others))'


def tailnet_ip():
    try:
        out = subprocess.run([TAILSCALE, "ip", "-4"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return next((l for l in out.split() if l.startswith("100.")), None)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Installer(unittest.TestCase):
    """Runs htmlserve.sh against a port, a home and stubs of its own. Holds no tests."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="htmlserve-ensure-"))
        self.port = free_port()
        (self.tmp / "root").mkdir()
        (self.tmp / "home").mkdir()
        bin_ = self.tmp / "bin"
        bin_.mkdir()
        self.calls = self.tmp / "launchctl.log"
        # launchctl only records; bootstrap fails, so a start falls back to nohup on the test port. print reports the
        # service running while the test says so.
        self.running = self.tmp / "launchd-running"
        self.stub(bin_ / "launchctl", f'echo "$*" >> "{self.calls}"\ncase "$1" in bootstrap) exit 1 ;;\n'
                  f'  print) [ -e "{self.running}" ] || exit 1; echo "state = running" ;; esac\nexit 0')
        self.bin = bin_
        self.lsof_blind = bin_ / "blind"
        self.lsof_blind.mkdir()
        self.stub(self.lsof_blind / "lsof", "exit 1")
        # On a Mac that folder would bring the real tailscale along.
        python = "" if sys.platform == "darwin" else ":" + os.path.dirname(PY)
        self.env = {**os.environ, "HOME": str(self.tmp / "home"), "PATH": f"{bin_}:/usr/bin:/bin:/usr/sbin:/sbin{python}",
                    "SERVED_HTML_PORT": str(self.port), "SERVED_HTML_ROOT": str(self.tmp / "root"),
                    "SERVED_HTML_STATE": str(self.tmp / "state.db")}
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            p.kill()
            p.wait()
        # A server ensure started through nohup is not our child; find it by its test port.
        out = subprocess.run(["lsof", "-nP", f"-iTCP:{self.port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True).stdout
        for pid in set(out.split()):
            os.kill(int(pid), signal.SIGTERM)
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def stub(path, body):
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def serve(self, *cmd, wait_for="127.0.0.1"):
        p = subprocess.Popen(cmd, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        for _ in range(100):
            try:
                socket.create_connection((wait_for, self.port), timeout=0.2).close()
                return p
            except OSError:
                time.sleep(0.1)
        self.fail("test server did not listen")

    def served_html(self):
        return self.serve(PY, str(HERE / "served_html_server.py"), "--bind", "127.0.0.1", "--port", str(self.port),
                          "--root", str(self.tmp / "root"))

    def ensure(self, *args, cmd="ensure", sandbox=False, lsof_blind=False, script=SCRIPT):
        env = dict(self.env)
        if lsof_blind:
            env["PATH"] = f"{self.lsof_blind}:{env['PATH']}"
        argv = ["bash", str(script), cmd, *args]
        if sandbox:
            argv = ["sandbox-exec", "-p", SANDBOX, *argv]
        r = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout

    def launchctl_calls(self):
        return self.calls.read_text() if self.calls.exists() else ""


@unittest.skipUnless(sys.platform == "darwin" and os.path.exists(TAILSCALE) and tailnet_ip(), "needs macOS and Tailscale up")
class EnsureTest(Installer):
    def setUp(self):
        super().setUp()
        (self.tmp / "tailnet").write_text("on")
        # The real tailscale answers ip and status; serve is faked so the live HTTPS config is never changed.
        name = json.loads(subprocess.run([TAILSCALE, "status", "--json"], capture_output=True, text=True).stdout)["Self"]["DNSName"]
        route = json.dumps({"Web": {name.rstrip(".") + ":443": {"Handlers": {"/html": {"Proxy": f"http://127.0.0.1:{self.port}/html"}}}}})
        self.stub(self.bin / "tailscale", f"case \"$1\" in serve) [ \"$2\" = status ] && echo '{route}'; exit 0 ;; esac\nexec \"{TAILSCALE}\" \"$@\"")

    def test_answering_server_is_left_alone(self):
        p = self.served_html()
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertIn(f"RUNNING={p.pid}\n", out)
        self.assertIn("HTTPS=enabled", out)
        self.assertNotIn("bootout", self.launchctl_calls())

    def test_lsof_blind_shell_trusts_the_health_check(self):
        self.served_html()
        rc, out = self.ensure(lsof_blind=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("RUNNING=yes\n", out)
        self.assertNotIn("bootout", self.launchctl_calls())

    def test_sandbox_that_cannot_reach_the_port_never_restarts(self):
        p = self.served_html()
        for cmd in ("ensure", "status"):
            rc, out = self.ensure(cmd=cmd, sandbox=True)
            self.assertEqual(rc, 2, out)
            self.assertIn(f"ERROR=cannot reach port {self.port} from here", out)
        self.assertEqual(self.launchctl_calls(), "")
        self.assertIsNone(p.poll(), "server still running")

    def test_free_port_starts_the_server(self):
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertIn("STARTED=nohup", out)
        self.assertIn("bootstrap", self.launchctl_calls())
        rc, out = self.ensure(cmd="status")
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, r"RUNNING=\d+\n")

    def test_listener_that_does_not_answer_is_left_running(self):
        # Accepts connections into its backlog and never answers, like a server stuck under load.
        p = self.serve(PY, "-c", f"import socket,time;s=socket.socket();s.bind(('127.0.0.1',{self.port}));s.listen();time.sleep(600)")
        rc, out = self.ensure()
        self.assertEqual(rc, 2, out)
        self.assertIn(f"held by another process (pid {p.pid})", out)
        rc, out = self.ensure(lsof_blind=True)
        self.assertEqual(rc, 1, out)
        self.assertIn("did not pass the health check (HTTP 000). It was left running", out)
        self.assertNotIn("bootout", self.launchctl_calls())

    def test_proxy_settings_do_not_hide_a_running_server(self):
        self.served_html()
        dead = "http://127.0.0.1:9"
        self.env.update(http_proxy=dead, HTTP_PROXY=dead, ALL_PROXY=dead, all_proxy=dead)
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertIn("RUNNING=", out)
        self.assertNotIn("bootout", self.launchctl_calls())

    def test_stuck_server_is_left_running_and_status_says_up(self):
        p = self.served_html()
        os.kill(p.pid, signal.SIGSTOP)  # holds the port, answers nothing
        try:
            rc, out = self.ensure()
            self.assertEqual(rc, 1, out)
            self.assertIn(f"(pid {p.pid}) did not pass the health check (HTTP 000). It was left running", out)
            rc, out = self.ensure(cmd="status")
            self.assertEqual(rc, 0, out)
            self.assertIn(f"RUNNING={p.pid}\nHEALTH=failed (HTTP 000)", out)
        finally:
            os.kill(p.pid, signal.SIGCONT)
        self.assertNotIn("bootout", self.launchctl_calls())

    def test_listener_only_on_the_tailnet_address_is_not_started_over(self):
        ip = tailnet_ip()
        p = self.serve(PY, "-c", f"import socket,time;s=socket.socket();s.bind(('{ip}',{self.port}));s.listen();time.sleep(600)",
                       wait_for=ip)
        rc, out = self.ensure()
        self.assertEqual(rc, 2, out)
        self.assertIn(f"held by another process (pid {p.pid})", out)
        self.assertEqual(self.launchctl_calls(), "")

    def served_html_later(self, delay):
        self.procs.append(subprocess.Popen(["sh", "-c", f'sleep {delay}; exec "{PY}" "{HERE / "served_html_server.py"}" '
                                            f'--bind 127.0.0.1 --port {self.port} --root "{self.tmp / "root"}"'],
                                           env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    def test_slow_launchd_start_is_waited_for_not_booted_out(self):
        self.running.touch()
        self.served_html_later(15)
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertIn("RUNNING=", out)
        self.assertNotIn("STARTED=", out)
        self.assertNotIn("bootout", self.launchctl_calls())

    def test_launchd_start_that_never_answers_is_reported_not_restarted(self):
        self.running.touch()
        rc, out = self.ensure()
        self.assertEqual(rc, 1, out)
        self.assertIn("launchd says the server is running, but nothing answered", out)
        self.assertNotIn("bootout", self.launchctl_calls())

    def hold_start_lock(self):
        """Holds the start lock the way a running ensure does, until the test ends."""
        lock = self.tmp / "home/.cache/served-html.start.flock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        p = subprocess.Popen([PY, "-c", "import fcntl,sys,time;f=open(sys.argv[1],'a');fcntl.flock(f,fcntl.LOCK_EX);"
                              "print('held',flush=True);time.sleep(600)", str(lock)], stdout=subprocess.PIPE, text=True)
        self.procs.append(p)
        self.assertEqual(p.stdout.readline().strip(), "held")

    def test_start_under_way_in_another_ensure_is_waited_for(self):
        self.hold_start_lock()
        self.served_html_later(3)
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertIn("RUNNING=", out)
        self.assertNotIn("bootout", self.launchctl_calls())

    def test_start_under_way_that_never_answers_is_reported_not_restarted(self):
        self.hold_start_lock()
        rc, out = self.ensure()
        self.assertEqual(rc, 1, out)
        self.assertIn("another ensure is starting the server", out)
        self.assertNotRegex(self.launchctl_calls(), "bootout|bootstrap")

    def test_server_started_by_another_ensure_before_the_lock_is_not_started_again(self):
        # Plays the race: this ensure found the port free, then another ensure started the server and released the
        # lock before this one took it. A mkdir stub starts the server as the lock's folder is made, just before
        # the lock is taken.
        race = self.tmp / "race"
        race.mkdir()
        server = f'"{PY}" "{HERE / "served_html_server.py"}" --bind 127.0.0.1 --port {self.port} --root "{self.tmp / "root"}"'
        self.stub(race / "mkdir", f'if [ "$*" = "-p {self.tmp / "home/.cache"}" ]; then {server} >/dev/null 2>&1 9>&- &\n'
                  f'  for i in $(seq 100); do curl -sq --noproxy "*" -o /dev/null "http://127.0.0.1:{self.port}/html/api/me" && break; sleep 0.1; done; fi\n'
                  'exec /bin/mkdir "$@"')
        self.env["PATH"] = f"{race}:{self.env['PATH']}"
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertIn("RUNNING=", out)
        self.assertNotIn("STARTED=", out)
        self.assertNotRegex(self.launchctl_calls(), "bootout|bootstrap")

    def test_two_ensures_at_once_start_the_server_once(self):
        argv = ["bash", str(SCRIPT), "ensure"]
        runs = [subprocess.Popen(argv, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                for _ in range(2)]
        outs = [r.communicate(timeout=90)[0] for r in runs]
        self.assertEqual([r.returncode for r in runs], [0, 0], outs)
        self.assertEqual(sum(o.count("STARTED=") for o in outs), 1, outs)
        self.assertEqual(self.launchctl_calls().count("bootstrap"), 1)

    def test_our_server_listening_only_on_the_tailnet_gets_a_clear_answer(self):
        ip = tailnet_ip()
        p = self.serve(PY, str(HERE / "served_html_server.py"), "--bind", ip, "--port", str(self.port),
                       "--root", str(self.tmp / "root"), wait_for=ip)
        rc, out = self.ensure()
        self.assertEqual(rc, 1, out)
        self.assertIn(f"(pid {p.pid}) listens only on {ip}, so HTTPS cannot reach it. It was left running", out)
        self.assertEqual(self.launchctl_calls(), "")

    def test_lock_of_a_start_that_died_does_not_block(self):
        # The kernel drops a flock when its holder dies, so a killed start leaves nothing to clear.
        self.hold_start_lock()
        holder = self.procs.pop()
        holder.kill()
        holder.wait()
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertIn("STARTED=nohup", out)
        # The server it started must not have inherited the lock.
        self.assertEqual(subprocess.run([PY, "-c", "import fcntl,sys;f=open(sys.argv[1],'a');fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)",
                                         str(self.tmp / "home/.cache/served-html.start.flock")]).returncode, 0, "lock free after the start")

    def test_start_lock_that_cannot_be_opened_is_an_error_not_a_wait(self):
        (self.tmp / "home/.cache/served-html.start.flock").mkdir(parents=True)
        rc, out = self.ensure()
        self.assertEqual(rc, 2, out)
        self.assertIn("ERROR=cannot open the start lock", out)
        self.assertNotRegex(self.launchctl_calls(), "bootout|bootstrap")

    def test_other_server_answering_200_is_not_taken_for_this_one(self):
        (self.tmp / "root/html/api").mkdir(parents=True)
        (self.tmp / "root/html/api/me").write_text("ok")
        p = self.serve(PY, "-m", "http.server", "--bind", "127.0.0.1", str(self.port), "--directory", str(self.tmp / "root"))
        rc, out = self.ensure()
        self.assertEqual(rc, 2, out)
        self.assertIn(f"held by another process (pid {p.pid})", out)
        self.assertEqual(self.launchctl_calls(), "")

    def emulate_launchd(self, before="", after_bootout="", on_print="", script=HERE / "served_html_server.py"):
        """launchctl that runs the server the way launchd would: bootstrap starts it, print names its pid while it
        lives, bootout stops it. `before` runs just before bootstrap starts it, `after_bootout` once a bootout has
        stopped it, `on_print` at each print, and `script` is the server file launchd runs. Returns the file
        holding the pid."""
        pidfile = self.tmp / "launchd.pid"
        server = f'"{PY}" "{script}" --bind 127.0.0.1 --port {self.port} --root "{self.tmp / "root"}"'
        self.stub(self.tmp / "bin/launchctl", f'echo "$*" >> "{self.calls}"\ncase "$1" in\n'
                  f'  bootstrap) {before}\n  {server} >/dev/null 2>&1 9>&- & echo $! > "{pidfile}" ;;\n'
                  f'  print) {on_print}\n    [ -s "{pidfile}" ] || exit 1; echo "state = running"\n'
                  f'    kill -0 "$(cat "{pidfile}")" 2>/dev/null && echo "pid = $(cat "{pidfile}")" ;;\n'
                  f'  bootout) [ -s "{pidfile}" ] && kill "$(cat "{pidfile}")"; : > "{pidfile}"\n  {after_bootout} ;;\nesac\nexit 0')
        return pidfile

    def spaced(self):
        """The scripts folder, reached through a path with a space in it."""
        link = self.tmp / "with space"
        link.symlink_to(HERE, target_is_directory=True)
        return link

    def listener(self):
        out = subprocess.run(["lsof", "-nP", f"-iTCP:{self.port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True).stdout
        return out.split()

    def test_install_replaces_a_server_launchd_does_not_own(self):
        # A server left from a nohup start would keep the port: launchd's could not bind, and the health check
        # would pass on the old one.
        pidfile = self.emulate_launchd()
        stray = self.served_html()
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"STOPPED=pid {stray.pid}\n", out)
        self.assertIn("STARTED=launchd\n", out)
        self.assertIsNotNone(stray.poll(), "the old server stopped")
        self.assertEqual(self.listener(), [pidfile.read_text().strip()], "launchd's server holds the port")

    def test_install_replaces_launchds_own_server_whatever_its_path(self):
        # launchd still runs it from where the folder used to be, and that path has a space: launchd's word that
        # the process is its own is enough.
        pidfile = self.emulate_launchd(script=self.spaced() / "served_html_server.py")
        self.assertEqual(self.ensure(cmd="install")[0], 0)
        first = pidfile.read_text().strip()
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("STOPPED=", out)
        self.assertNotEqual(pidfile.read_text().strip(), first)
        self.assertEqual(self.listener(), [pidfile.read_text().strip()])

    def test_install_stops_a_server_that_ignores_term(self):
        # A stuck server is the usual reason to reinstall.
        pidfile = self.emulate_launchd()
        stray = self.served_html()
        os.kill(stray.pid, signal.SIGSTOP)
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"STOPPED=pid {stray.pid}\n", out)
        self.assertEqual(self.listener(), [pidfile.read_text().strip()])

    def test_install_reports_a_server_that_took_the_port_from_launchds(self):
        # Started by hand just before launchd's: launchd's cannot bind and exits, and the health check passes on
        # the other one.
        hand = self.tmp / "by-hand.pid"
        server = f'"{PY}" "{HERE / "served_html_server.py"}" --bind 127.0.0.1 --port {self.port} --root "{self.tmp / "root"}"'
        self.emulate_launchd(before=f'{server} >/dev/null 2>&1 9>&- & echo $! > "{hand}"\n'
                             f'  for i in $(seq 100); do curl -sq --noproxy "*" -o /dev/null "http://127.0.0.1:{self.port}/html/api/me" && break; sleep 0.1; done')
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR=pid {hand.read_text().strip()} answers on port {self.port}, not launchd's server", out)

    def test_install_knows_its_own_server_under_a_path_with_a_space(self):
        # Installed from a folder with a space in its name. bootstrap fails here, as over SSH, so each install
        # starts a nohup server: the second must know the first as this server and replace it.
        script = self.spaced() / "htmlserve.sh"
        rc, out = self.ensure(cmd="install", script=script)
        self.assertEqual(rc, 0, out)
        self.assertIn("STARTED=nohup\n", out)
        first, = self.listener()
        rc, out = self.ensure(cmd="install", script=script)
        self.assertEqual(rc, 0, out)
        self.assertIn(f"STOPPED=pid {first}\n", out)
        self.assertIn("STARTED=nohup\n", out)
        second, = self.listener()
        self.assertNotEqual(second, first)

    def test_install_that_cannot_see_who_holds_the_port_changes_nothing(self):
        p = self.served_html()
        rc, out = self.ensure(cmd="install", lsof_blind=True)
        self.assertEqual(rc, 2, out)
        self.assertIn(f"ERROR=port {self.port} is in use or did not answer, but this shell cannot see a process", out)
        self.assertEqual(self.launchctl_calls(), "")
        self.assertIsNone(p.poll(), "still running")

    def test_install_that_cannot_see_the_listener_does_not_say_launchd_answers(self):
        self.emulate_launchd()
        rc, out = self.ensure(cmd="install", lsof_blind=True)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR=this shell cannot see which process listens on port {self.port}", out)
        self.assertNotIn("HTTPS=enabled", out)

    def test_install_stops_when_another_program_takes_the_port_meanwhile(self):
        # It appears once the old server has gone. install never signals it, and says what it left behind.
        other = f'"{PY}" -m http.server --bind 127.0.0.1 {self.port} --directory "{self.tmp / "root"}"'
        self.emulate_launchd(after_bootout=f'{other} >/dev/null 2>&1 9>&- &\n'
                             f'  for i in $(seq 100); do curl -sq --noproxy "*" -o /dev/null "http://127.0.0.1:{self.port}/" && break; sleep 0.1; done')
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 2, out)
        pid, = self.listener()
        self.assertIn(f"ERROR=port {self.port} taken by another process (pid {pid}) during the install. "
                      "launchd's agent is unloaded and nothing was started", out)
        self.assertNotIn("bootstrap", self.launchctl_calls())

    def test_install_holds_the_start_lock_until_launchds_server_is_checked(self):
        # So neither an ensure nor another install can start a server between install freeing the port and its
        # last look at who answers. The lock is probed as install reads launchd's pid (before the bootout and at
        # the last check) and as launchd starts the server.
        probe = self.tmp / "probe.py"
        probe.write_text("import fcntl, sys\nf = open(sys.argv[1], 'a')\n"
                         "try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); print('free')\n"
                         "except BlockingIOError: print('held')\n")
        seen = self.tmp / "lock-seen"
        look = f'"{PY}" "{probe}" "{self.tmp / "home/.cache/served-html.start.flock"}" >> "{seen}"'
        self.emulate_launchd(before=look, on_print=look)
        self.served_html()
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 0, out)
        looks = seen.read_text().split()
        self.assertGreaterEqual(len(looks), 3)
        self.assertEqual(set(looks), {"held"})

    def test_install_leaves_alone_a_port_shared_with_another_program(self):
        # Ours on one address and another program on the same port number of another: stopping ours would leave
        # a port install then refuses to start on.
        ours = self.served_html()
        other = self.serve(PY, "-c", f"import socket,time;s=socket.socket(socket.AF_INET6);s.bind(('::1',{self.port}));s.listen();time.sleep(600)",
                           wait_for="::1")
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 2, out)
        self.assertIn(f"ERROR=port {self.port} held by another process (pid {other.pid})", out)
        self.assertNotRegex(self.launchctl_calls(), "bootout|bootstrap")
        self.assertIsNone(ours.poll(), "our server still running")
        self.assertIsNone(other.poll(), "the other program still running")

    def test_install_waits_for_a_start_under_way(self):
        # An ensure that is starting the server holds the lock: install waits instead of starting beside it.
        pidfile = self.emulate_launchd()
        self.hold_start_lock()
        run = subprocess.Popen(["bash", str(SCRIPT), "install"], env=self.env, stdout=subprocess.PIPE, text=True)
        # First in line at tearDown: killed before the lock's holder, so a failed assertion cannot let it run on.
        self.procs.insert(0, run)
        time.sleep(2)
        self.assertIsNone(run.poll(), "install waits for the lock")
        self.assertEqual(self.launchctl_calls(), "")
        holder = self.procs.pop()
        holder.kill()
        holder.wait()
        out = run.communicate(timeout=60)[0]
        self.assertEqual(run.returncode, 0, out)
        self.assertEqual(self.listener(), [pidfile.read_text().strip()])

    def test_install_leaves_another_programs_port_alone(self):
        self.emulate_launchd()
        # Even ones whose command lines look like the server's.
        (self.tmp / "served_html_server.py").mkdir()
        other = self.tmp / "unrelated_served_html_server.py"
        other.write_text(f"import socket,time\ns=socket.socket();s.bind(('127.0.0.1',{self.port}));s.listen();time.sleep(600)\n")
        for cmd in ([PY, "-m", "http.server", "--bind", "127.0.0.1", str(self.port), "--directory", str(self.tmp / "served_html_server.py")],
                    [PY, str(other)]):
            p = self.serve(*cmd)
            rc, out = self.ensure(cmd="install")
            self.assertEqual(rc, 2, out)
            self.assertIn(f"ERROR=port {self.port} held by another process (pid {p.pid})", out)
            self.assertNotRegex(self.launchctl_calls(), "bootout|bootstrap")
            self.assertIsNone(p.poll(), "still running")
            p.kill()
            p.wait()

    OLD = "com.example.served-html"

    def agents(self):
        return sorted(p.name for p in (self.tmp / "home/Library/LaunchAgents").glob("*.plist"))

    def old_agent(self, label=OLD, port=None, script=HERE / "served_html_server.py"):
        """The plist an earlier version left behind under another name."""
        path = self.tmp / f"home/Library/LaunchAgents/{label}.plist"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(plistlib.dumps({"Label": label, "KeepAlive": True, "ProgramArguments": [
            PY, str(script), "--bind", "auto", "--loopback", "--port", str(port or self.port), "--root", str(self.tmp / "root")]}))

    def emulate_two_agents(self, unload=True):
        """launchctl with an old agent running the server; like launchd's KeepAlive, a print after the server died
        starts it again until its agent is booted out."""
        server = f'"{PY}" "{HERE / "served_html_server.py"}" --bind 127.0.0.1 --port {self.port} --root "{self.tmp / "root"}"'
        self.stub(self.tmp / "bin/launchctl", f'''echo "$*" >> "{self.calls}"
run() {{ {server} >/dev/null 2>&1 9>&- & echo $! > "$1"; }}
case "$1" in
  bootstrap) label=$(basename "$3" .plist); run "{self.tmp}/$label.pid" ;;
  print) f="{self.tmp}/$(basename "$2").pid"; [ -s "$f" ] || exit 1
    kill -0 "$(cat "$f")" 2>/dev/null || run "$f"
    echo "state = running"; echo "pid = $(cat "$f")" ;;
  bootout) f="{self.tmp}/$(basename "$2").pid"; [ -s "$f" ] || exit 3
    {"" if unload else f'case "$2" in */{self.OLD}) exit 36 ;; esac'}
    kill "$(cat "$f")"; rm "$f" ;;
esac
exit 0''')
        old = self.served_html()
        (self.tmp / f"{self.OLD}.pid").write_text(str(old.pid))
        return old

    def test_install_takes_over_from_an_agent_with_an_old_name(self):
        old = self.emulate_two_agents()
        self.old_agent()
        self.old_agent("com.example.other-port", port=1)
        self.old_agent("com.example.other-program", script="/opt/unrelated.py")
        (self.tmp / "home/Library/LaunchAgents/broken.plist").write_text("not a plist")
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"RENAMED={self.OLD} -> local.served-html\n", out)
        self.assertIn("STARTED=launchd\n", out)
        self.assertIsNotNone(old.poll(), "the old agent's server stopped")
        self.assertEqual(self.agents(), ["broken.plist", "com.example.other-port.plist", "com.example.other-program.plist",
                                         "local.served-html.plist"])
        self.assertFalse((self.tmp / f"{self.OLD}.pid").exists(), "the old agent is unloaded")
        self.assertEqual(self.listener(), [(self.tmp / "local.served-html.pid").read_text().strip()], "one server, the new agent's")
        self.assertNotRegex(self.launchctl_calls(), "other-port|other-program")
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("RENAMED=", out)

    def test_ensure_leaves_an_old_named_agents_running_server_alone(self):
        old = self.emulate_two_agents()
        self.old_agent()
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertIn(f"RUNNING={old.pid}\n", out)
        self.assertIn("LAUNCHD=loaded", self.ensure(cmd="status")[1])
        self.assertEqual(self.agents(), [f"{self.OLD}.plist"])
        self.assertNotRegex(self.launchctl_calls(), "bootout|bootstrap")

    def test_ensure_waits_for_an_old_named_agent_that_is_starting(self):
        self.old_agent()
        self.stub(self.tmp / "bin/launchctl", f'echo "$*" >> "{self.calls}"\ncase "$1 $2" in "print "*/{self.OLD}) echo "state = running" ;; *) exit 1 ;; esac')
        self.served_html_later(5)
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertNotRegex(self.launchctl_calls(), "bootout|bootstrap")
        self.assertEqual(self.agents(), [f"{self.OLD}.plist"])

    def test_ensure_that_starts_the_server_takes_over_from_an_old_name(self):
        # After a stop: the old agent's file would start a second server at the next login.
        self.old_agent()
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertIn("RENAMED=", out)
        self.assertEqual(self.agents(), ["local.served-html.plist"])

    def test_install_starts_nothing_while_an_old_named_agent_stays_loaded(self):
        # launchd refuses the bootout, so its server comes back each time it is stopped.
        self.emulate_two_agents(unload=False)
        self.old_agent()
        rc, out = self.ensure(cmd="install")
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR=launchd did not unload the server's agent within 10 s; nothing was started", out)
        self.assertEqual(self.agents(), [f"{self.OLD}.plist"])
        self.assertNotIn("bootstrap", self.launchctl_calls())

    def test_old_agents_file_stays_when_the_new_one_cannot_be_written(self):
        self.old_agent()
        folder = self.tmp / "home/Library/LaunchAgents"
        (folder / "local.served-html.plist").mkdir()
        rc, out = self.ensure()
        self.assertEqual(rc, 0, out)
        self.assertIn("WARNING=could not write", out)
        self.assertTrue((folder / f"{self.OLD}.plist").exists())

    def test_stop_unloads_an_old_named_agent(self):
        old = self.emulate_two_agents()
        self.old_agent()
        rc, out = self.ensure(cmd="stop")
        self.assertEqual(rc, 0, out)
        self.assertIn("STOPPED=launchd", out)
        self.assertIsNotNone(old.wait(timeout=5))
        self.assertFalse((self.tmp / f"{self.OLD}.pid").exists())

    def test_install_from_a_sandbox_changes_nothing(self):
        p = self.served_html()
        rc, out = self.ensure(cmd="install", sandbox=True)
        self.assertEqual(rc, 2, out)
        self.assertIn(f"ERROR=cannot reach port {self.port} from here", out)
        self.assertEqual(self.launchctl_calls(), "")
        self.assertIsNone(p.poll(), "still running")

    def test_other_http_server_on_the_port_is_reported(self):
        p = self.serve(PY, "-m", "http.server", "--bind", "127.0.0.1", str(self.port), "--directory", str(self.tmp / "root"))
        rc, out = self.ensure()
        self.assertEqual(rc, 2, out)
        self.assertIn(f"ERROR=port {self.port} held by another process (pid {p.pid})", out)
        self.assertIn("HOLDER=", out)
        self.assertNotIn("bootout", self.launchctl_calls())


if __name__ == "__main__":
    unittest.main()
