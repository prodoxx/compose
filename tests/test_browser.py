import hermetic  # first: no test sees the real home
import contextlib, datetime, functools, importlib.machinery, importlib.util, io, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
# tests/test_modules.py fails a test file without the next line
os.environ["HERDR_ENV"] = ""
_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_browser, fc_config  # noqa: E402

NOW = datetime.datetime.now(datetime.timezone.utc)
iso = lambda days: (NOW - datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
STATUS = {
    "Self": {"HostName": "workmac", "DNSName": "workmac.tail1.ts.net.", "OS": "macOS", "Online": True},
    "Peer": {
        "k1": {"HostName": "reggies-macbook-air", "DNSName": "reggies-macbook-air.tail1.ts.net.", "OS": "macOS", "Online": True, "sshHostKeys": ["ssh-ed25519 AAAA"]},
        "k2": {"HostName": "estevans-macbook-pro", "DNSName": "estevans-macbook-pro.tail1.ts.net.", "OS": "macOS", "Online": False, "LastSeen": iso(3)},
        "k3": {"HostName": "iPhone", "DNSName": "iphone.tail1.ts.net.", "OS": "iOS", "Online": True},
        "k4": {"HostName": "funnel-1", "DNSName": "", "OS": "", "Online": True},
        "k5": {"HostName": "funnel-2", "OS": "macOS", "Online": True},
    },
}
LINK = "https://login.tailscale.com/a/abc123"
OK_TEXT = "host air\nuser reggie\ndesktop yes\nchromium chromium-1255\nport 9333 free\nok"


def ts(status, code=0):
    return mock.Mock(returncode=code, stdout=json.dumps(status) if status is not None else "", stderr="")


class Browser(unittest.TestCase):
    def setUp(self):
        self.cfg = Path(tempfile.mkdtemp()) / "config.json"
        for p in (mock.patch.object(fc_config, "CONFIG_PATH", self.cfg), mock.patch.object(fc_browser.fc_config, "CONFIG_PATH", self.cfg)):
            p.start(); self.addCleanup(p.stop)
        self.sh = mock.patch.object(fc_browser.fc_core, "sh", return_value=ts(STATUS)).start()
        self.addCleanup(mock.patch.stopall)

    def run_cmd(self, machine=None, install=False):
        out = io.StringIO()
        code = None
        with contextlib.redirect_stdout(out):
            try:
                fc_browser.cmd_browser(SimpleNamespace(machine=machine, install=install, mark=None, unmark=None))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def saved(self):
        return json.loads(self.cfg.read_text()).get("browser_host") if self.cfg.exists() else None

    def test_the_workspaces_browser_host_wins_and_off_never_touches_a_level_that_is_not_the_top(self):
        self.cfg.write_text(json.dumps({"browser_host": "air", "workspace": "work", "workspaces": {"work": {"browser_host": "studio"}}}))
        with mock.patch.object(fc_browser, "host_state", return_value=(0, "", OK_TEXT)) as hs:
            _, shown = self.run_cmd()
        hs.assert_called_once_with("studio")
        self.assertIn("browser host: studio (workspace work)", shown)
        _, out = self.run_cmd("off")
        self.assertIn("set by the workspace work, not at the top level", out)
        self.assertEqual(json.loads(self.cfg.read_text())["browser_host"], "air")  # nothing was removed
        self.cfg.write_text(json.dumps({"browser_host": "air", "workspace": "work", "workspaces": {"work": {}}}))
        _, out = self.run_cmd("off")
        self.assertIn("it was air", out)
        self.assertNotIn("browser_host", json.loads(self.cfg.read_text()))
        self.cfg.write_text(json.dumps({"workspace": "work", "workspaces": {"work": {"browser_host": "studio"}}}))
        self.assertEqual(fc_browser.doctor_line().split(" ok")[0].split(" ")[:3], ["browser", "host:", "studio"])

    def test_show_never_passes_on_a_stored_name_ssh_would_misread(self):
        for bad in ("-oX", "a b"):
            with self.subTest(bad):
                self.cfg.write_text(json.dumps({"browser_host": bad}))
                with mock.patch.object(fc_browser, "host_state") as hs:
                    code, out = self.run_cmd()
                self.assertIsNone(code)
                hs.assert_not_called()
                self.assertIn(repr(bad), out)
                self.assertIn("compose browser off", out)
                self.assertIn("compose browser <machine>", out)
                self.assertIn("MACHINE", out)  # the list still prints
                self.assertEqual(self.sh.call_args.args[0][1:], ["status", "--json"])

    def test_tailscale_is_found_when_the_path_lacks_it(self):
        """An app opened from Finder gives compose a PATH without Homebrew."""
        d = Path(tempfile.mkdtemp()); here = d / "tailscale"; here.write_text("")
        used = lambda: (fc_browser.tailscale_status(), self.sh.call_args.args[0][0])[1]
        with mock.patch.object(fc_browser, "TAILSCALE", (str(d / "none"), str(here), "/later")), mock.patch("shutil.which", return_value="/on/path/tailscale") as which:
            self.assertEqual(used(), "/on/path/tailscale")
            which.return_value = None
            self.assertEqual(used(), str(here))
            here.unlink()
            self.assertEqual(used(), "tailscale")  # nowhere: the call fails and says {}

    def test_list_still_answers_when_tailscale_is_missing_or_fails(self):
        bad_json = mock.Mock(returncode=0, stdout="{not json", stderr="")
        for effect in (FileNotFoundError("tailscale"), ts(None, 1), ts(None, 0), subprocess.TimeoutExpired("tailscale", 5), bad_json):
            with self.subTest(str(effect)[:30]):
                self.sh.side_effect = effect if isinstance(effect, BaseException) else None
                self.sh.return_value = effect
                code, out = self.run_cmd("list")
                self.assertIsNone(code)
                self.assertIn("tailscale", out.lower())
                self.assertIn("by any name ssh accepts", out)
                self.assertNotIn("MACHINE", out)

    def test_setting_a_machine_keeps_the_rest_of_the_config(self):
        self.cfg.write_text(json.dumps({"workspace": "x", "workspaces": {"x": {"a": 1}}, "compact": {"minimum": 3}}))
        with mock.patch.object(fc_browser, "host_state", return_value=(0, "", OK_TEXT)), mock.patch.object(fc_browser, "prove", return_value=(True, "")):
            self.run_cmd("me@air")
        self.assertEqual(json.loads(self.cfg.read_text()), {"workspace": "x", "workspaces": {"x": {"a": 1}}, "compact": {"minimum": 3}, "browser_host": "me@air"})

    def test_each_failing_step_prints_its_message_and_saves_nothing(self):
        cases = [((3, "approval", f"error: approval needed\n{LINK}"), True, (LINK, "run the command again")),
                 ((4, "unreachable", "error: air is not reachable"), True, ("tailscale set --ssh", "Remote Login", "run `ssh air` once in a terminal", "accept")),
                 ((4, "no-desktop", "error: nobody at the desktop\nuser reggie"), True, ("log in", "reggie")),
                 ((4, "no-chromium", "error: no chromium"), True, ("compose browser air --install",)),
                 ((0, "", OK_TEXT), False, ("window did not paint\nwake it and run again",))]
        for state, proved, texts in cases:
            with self.subTest(state[1] or "prove"):
                prove = (True, "") if proved else (False, "window did not paint\nwake it and run again")
                with mock.patch.object(fc_browser, "host_state", return_value=state) as hs, mock.patch.object(fc_browser, "prove", return_value=prove) as pr:
                    code, out = self.run_cmd("air")
                self.assertEqual(code, 1)
                self.assertIsNone(self.saved())
                self.assertFalse(self.cfg.exists())
                self.assertEqual(pr.called, state[0] == 0)
                for t in texts:
                    self.assertIn(t, out)
                self.assertNotIn("\u2014", out)  # no em dash

    def test_install_is_passed_on_only_when_asked(self):
        with mock.patch.object(fc_browser, "host_state", return_value=(0, "", OK_TEXT)) as hs, mock.patch.object(fc_browser, "prove", return_value=(True, "")):
            self.run_cmd("air")
            self.assertFalse(hs.call_args.kwargs.get("install"))
            self.run_cmd("air", install=True)
            self.assertIs(hs.call_args.kwargs.get("install"), True)

    def test_a_name_ssh_would_read_as_an_option_is_refused(self):
        for bad in ("-oProxyCommand=x", "-oX", "a b", "", "a\nb"):
            with self.subTest(bad), mock.patch.object(fc_browser, "host_state") as hs, mock.patch.object(fc_browser, "prove") as pr:
                code, _ = self.run_cmd(bad)
                if bad == "":
                    self.assertTrue(code)
                else:
                    self.assertIn(repr(bad), str(code))
                hs.assert_not_called(); pr.assert_not_called()
        self.assertFalse(self.cfg.exists())


    def test_a_bad_bp_ssh_timeout_is_no_traceback(self):
        self.sh.side_effect = lambda cmd, *a, **k: mock.Mock(returncode=4, stdout="", stderr="error: x\nreason: unreachable\n") if cmd[0] == "bp" else ts(STATUS)
        with mock.patch.dict(os.environ, {"BP_SSH_TIMEOUT": "soon"}):
            code, out = self.run_cmd("air")
            self.assertEqual(code, 1)
            self.assertIn("error: x", out)
            self.cfg.write_text(json.dumps({"browser_host": "air"}))
            self.assertIsNone(self.run_cmd()[0])


class Mark(unittest.TestCase):
    """bp's two calls: `--mark <host>` on the pane the command runs in, `--unmark <pane>` on the pane a session recorded."""
    def mark(self, mark=None, unmark=None, pane=None):
        out = io.StringIO()
        with mock.patch.object(fc_browser.fc_core, "session_id", return_value=pane), mock.patch.object(fc_browser.fc_hc, "show_browser") as hc, \
                mock.patch.object(fc_browser.fc_rex, "show_browser") as rex, mock.patch.object(fc_browser.fc_herdr, "herdr") as herdr, contextlib.redirect_stdout(out):
            fc_browser.cmd_browser(SimpleNamespace(machine=None, install=False, mark=mark, unmark=unmark))
        return out.getvalue(), hc.call_args_list, rex.call_args_list, herdr.call_args_list

    def test_the_mark_goes_on_this_pane_in_its_own_host_and_its_id_is_printed_for_bp_to_keep(self):
        self.assertEqual(self.mark(mark="air", pane="t1f"), ("t1f\n", [mock.call("t1f", "air")], [], []))
        self.assertEqual(self.mark(mark="air", pane="block:01a"), ("block:01a\n", [], [mock.call("block:01a", "air")], []))
        out, _, _, herdr = self.mark(mark="air", pane="w1:p2")
        self.assertEqual((out, herdr), ("w1:p2\n", [mock.call("pane", "report-metadata", "w1:p2", "--source", "compose-browser", "--token", "browser=air")]))
        self.assertEqual(self.mark(mark="air", pane=None), ("", [], [], []))  # outside a terminal host: nothing to mark, nothing printed

    def test_the_mark_comes_off_the_pane_bp_names_whichever_host_the_call_runs_in(self):
        self.assertEqual(self.mark(unmark="block:01a", pane="t1f"), ("", [], [mock.call("block:01a", None)], []))
        self.assertEqual(self.mark(unmark="t1f"), ("", [mock.call("t1f", None)], [], []))
        self.assertEqual(self.mark(unmark="w1:p2")[3], [mock.call("pane", "report-metadata", "w1:p2", "--source", "compose-browser", "--clear-token", "browser")])

    def test_a_host_or_a_pane_a_command_line_would_read_as_an_option_is_refused(self):
        for bad in ({"mark": "-oProxyCommand=x", "pane": "t1f"}, {"unmark": "--help"}, {"unmark": "t1 f"}):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.mark(**bad)


class Names(unittest.TestCase):
    def test_tailnet_macs_keeps_only_peer_macs_by_their_first_label(self):
        macs = fc_browser.tailnet_macs(STATUS)
        self.assertEqual({m["name"] for m in macs}, {"reggies-macbook-air", "estevans-macbook-pro"})
        by = {m["name"]: m for m in macs}
        self.assertEqual((by["reggies-macbook-air"]["online"], by["reggies-macbook-air"]["ssh"]), (True, True))
        self.assertEqual((by["estevans-macbook-pro"]["online"], by["estevans-macbook-pro"]["ssh"]), (False, False))
        self.assertEqual(by["estevans-macbook-pro"]["last_seen"], STATUS["Peer"]["k2"]["LastSeen"])
        self.assertEqual(fc_browser.tailnet_macs({}), [])


class DoctorLine(unittest.TestCase):
    def setUp(self):
        self.cfg = Path(tempfile.mkdtemp()) / "config.json"
        p = mock.patch.object(fc_browser.fc_config, "CONFIG_PATH", self.cfg); p.start(); self.addCleanup(p.stop)

    def test_doctor_line(self):
        with mock.patch.object(fc_browser, "host_state") as hs:
            self.assertEqual(fc_browser.doctor_line(), "browser host: none (optional)")
            hs.assert_not_called()
            self.cfg.write_text(json.dumps({"browser_host": "air"}))
            hs.return_value = (0, "", OK_TEXT)
            self.assertEqual(fc_browser.doctor_line(), "browser host: air ok")
            hs.return_value = (4, "unreachable", "error: x")
            self.assertEqual(fc_browser.doctor_line(), "browser host: air unreachable - optional")
            hs.return_value = (3, "approval", LINK)
            self.assertEqual(fc_browser.doctor_line(), "browser host: air approval - optional")
            hs.side_effect = OSError("boom")
            self.assertEqual(fc_browser.doctor_line(), "browser host: air error - optional")

    def test_the_doctor_gives_bp_host_5_seconds_at_most(self):
        self.cfg.write_text(json.dumps({"browser_host": "air"}))
        with mock.patch.object(fc_browser.fc_core, "sh", return_value=mock.Mock(returncode=0, stdout=OK_TEXT, stderr="")) as sh, \
                mock.patch.dict(os.environ, {"BP_HOST_TIMEOUT": "900000", "BP_SSH_TIMEOUT": "60000", "BP_APPROVAL_WAIT": "1800"}):
            self.assertEqual(fc_browser.doctor_line(), "browser host: air ok")
            self.assertEqual(os.environ["BP_SSH_TIMEOUT"], "60000")  # the doctor's knobs do not leak into this process
        self.assertEqual(sh.call_args.args[0], ["bp", "host"])
        self.assertEqual(sh.call_args.kwargs["timeout"], 5)  # a backstop above bp's own 4 s deadline
        env = sh.call_args.kwargs["env"]
        self.assertEqual((env["BP_HOST_TIMEOUT"], env["BP_SSH_TIMEOUT"], env["BP_APPROVAL_WAIT"]), ("4000", "4000", "0"))
        with mock.patch.object(fc_browser.fc_core, "sh", side_effect=subprocess.TimeoutExpired("bp", 5)):
            self.assertEqual(fc_browser.doctor_line(), "browser host: air unreachable - optional")

    def test_a_stored_name_ssh_would_misread_is_never_passed_on(self):
        for bad in ("-oX", "a b"):
            with self.subTest(bad):
                self.cfg.write_text(json.dumps({"browser_host": bad}))
                with mock.patch.object(fc_browser, "host_state") as hs, mock.patch.object(fc_browser.fc_core, "sh") as sh:
                    self.assertEqual(fc_browser.doctor_line(), f"browser host: {bad} invalid - optional")
                hs.assert_not_called(); sh.assert_not_called()


class Host(unittest.TestCase):
    """host_state and prove against a fake `bp` that records its calls."""
    def setUp(self):
        self.calls = []
        self.run = mock.patch.object(fc_browser.fc_core, "sh", side_effect=self.fake).start()
        server = fc_browser.http.server.ThreadingHTTPServer
        mock.patch.object(server, "serve_forever", functools.partialmethod(server.serve_forever, 0.01)).start()  # prove's shutdown waits one poll of the page server, 0.5 s by default
        self.addCleanup(mock.patch.stopall)
        self.answers = {}

    def fake(self, cmd, cwd, timeout=None, check=True, env=None):
        self.calls.append((cmd, env, timeout))
        r = self.answers.get(cmd[1], (0, "", ""))
        return mock.Mock(returncode=r[0], stdout=r[1], stderr=r[2])

    def test_host_state_runs_bp_host_for_the_machine_on_a_free_port(self):
        self.answers["host"] = (0, OK_TEXT + "\n", "")
        self.assertEqual(fc_browser.host_state("air"), (0, "", OK_TEXT))
        cmd, env, _ = self.calls[0]
        self.assertEqual(cmd, ["bp", "host"])
        self.assertEqual(env["BP_HOST"], "air")
        self.assertTrue(env["BP_PORT"].isdigit())
        fc_browser.host_state("air", install=True)
        self.assertEqual(self.calls[1][0], ["bp", "host", "--install"])

    def test_compose_browser_leaves_bp_its_own_deadline_with_a_backstop_above_it(self):
        self.answers["host"] = (0, OK_TEXT, "")
        with mock.patch.dict(os.environ, {"BP_HOST_TIMEOUT": "1000"}):
            fc_browser.host_state("air")
            self.assertEqual(self.calls[-1][2], 60)  # bp's default deadline is 45 s
            fc_browser.host_state("air", install=True)
            self.assertEqual(self.calls[-1][2], 900)  # and 870 s with --install
        for _, env, _ in self.calls:
            self.assertNotIn("BP_HOST_TIMEOUT", env)

    def test_the_bp_knobs_that_would_skew_a_check_or_a_proof_are_not_passed_on(self):
        knobs = {"BP_HEADLESS": "1", "BP_CHROME": "/x/chrome", "BP_PROFILE": "/x/p", "BP_EXT": "/x/ext"}
        self.answers = {"host": (0, OK_TEXT, ""), "launch": (0, "up on :1 pid 2 profile proof browser c host air\n", ""), "eval": (0, '"compose browser check"', "")}
        with mock.patch.dict(os.environ, knobs):
            fc_browser.host_state("air")
            fc_browser.prove("air")
        self.assertEqual([c[0][1] for c in self.calls], ["host", "launch", "eval", "shot", "kill"])
        for cmd, env, _ in self.calls:
            for k in knobs:
                self.assertNotIn(k, env, cmd)

    def test_host_state_splits_the_reason_from_the_errors(self):
        self.answers["host"] = (3, "host air\n", f"error: approval needed\n{LINK}\nreason: approval\n")
        code, reason, text = fc_browser.host_state("air")
        self.assertEqual((code, reason), (3, "approval"))
        self.assertIn(LINK, text); self.assertNotIn("reason:", text)
        self.answers["host"] = (1, "", "boom")
        self.assertEqual(fc_browser.host_state("air")[:2], (1, ""))

    def test_host_state_without_bp_or_past_its_time(self):
        self.run.side_effect = FileNotFoundError("bp")
        code, reason, text = fc_browser.host_state("air")
        self.assertEqual(code, 1); self.assertIn("bp", text)
        self.run.side_effect = subprocess.TimeoutExpired("bp", 20)
        code, reason, text = fc_browser.host_state("air")
        self.assertEqual((code, reason), (4, "unreachable"))

    def test_prove_runs_launch_eval_shot_and_always_kill(self):
        shot = {}

        def fake(cmd, cwd, timeout=None, check=True, env=None):
            self.calls.append((cmd, env, timeout))
            if cmd[1] == "launch":
                shot["url"] = cmd[2]
                import urllib.request
                shot["page"] = urllib.request.urlopen(cmd[2], timeout=5).read().decode()  # the page is really served while launch runs
                return mock.Mock(returncode=0, stdout="up on :9 pid 1 profile proof browser c host air\n", stderr="")
            if cmd[1] == "eval":
                return mock.Mock(returncode=0, stdout='"compose browser check"\n', stderr="")
            if cmd[1] == "shot":
                Path(cmd[3]).write_bytes(b"x" * 5000); shot["file"] = cmd[3]
            return mock.Mock(returncode=0, stdout="", stderr="")
        self.run.side_effect = fake
        ok, text = fc_browser.prove("air")
        self.assertTrue(ok, text)
        self.assertEqual([c[0][1] for c in self.calls], ["launch", "eval", "shot", "kill"])
        self.assertRegex(shot["url"], r"^http://localhost:\d+/$")
        self.assertEqual(self.calls[0][0][3:], ["--profile", "proof"])  # a relative profile lives in the session directory and goes with it
        self.assertIn("compose browser check", shot["page"])
        port = shot["url"].split(":")[-1].rstrip("/")
        self.assertEqual(self.calls[1][0][2:], [f"localhost:{port}", "document.title"])
        self.assertEqual({c[1]["BP_HOST"] for c in self.calls}, {"air"})
        self.assertEqual(len({c[1]["BP_PORT"] for c in self.calls}), 1)
        self.assertNotEqual(self.calls[0][1]["BP_PORT"], port)  # the debug port is not the page's port
        self.assertFalse(Path(shot["file"]).exists())

    def test_prove_fails_and_still_kills_when_a_step_fails(self):
        for failing in ("launch", "eval", "shot"):
            with self.subTest(failing):
                self.calls.clear()
                self.answers = {"launch": (0, "up host air", ""), "eval": (0, '"compose browser check"', ""), failing: (1, "", f"{failing} went wrong")}
                self.run.side_effect = self.fake
                ok, text = fc_browser.prove("air")
                self.assertFalse(ok)
                self.assertIn(f"{failing} went wrong", text)
                self.assertIn("locked screen or a closed lid", text)
                self.assertIn("compose browser air", text)
                self.assertEqual(self.calls[-1][0][1], "kill")

    def test_prove_fails_when_the_browser_did_not_open_on_the_host(self):
        for line in ("up on :9 pid 1 profile proof browser c", "up on :9 pid 1 profile proof browser c host other", "up host airplane"):
            with self.subTest(line):
                self.calls.clear()
                self.answers = {"launch": (0, line + "\n", ""), "eval": (0, '"compose browser check"', "")}
                self.run.side_effect = self.fake
                ok, text = fc_browser.prove("air")
                self.assertFalse(ok)
                self.assertIn("not on air", text)
                self.assertEqual(self.calls[-1][0][1], "kill")
        self.answers["launch"] = (0, "up on :9 pid 1 profile proof browser c host me@air\n", "")
        self.assertIn("not on air", fc_browser.prove("air")[1])

    def test_a_proof_whose_browser_could_not_be_closed_fails(self):
        def run(launch):
            self.calls.clear()
            self.answers = {"launch": launch, "eval": (0, '"compose browser check"', ""), "kill": (4, "", "error: air went away\nreason: lost\n")}
            def fake(cmd, cwd, timeout=None, check=True, env=None):
                if cmd[1] == "shot":
                    Path(cmd[3]).write_bytes(b"x" * 5000)
                return self.fake(cmd, cwd, timeout, check, env)
            self.run.side_effect = fake
            return fc_browser.prove("air")
        ok, text = run((0, "up host air", ""))
        self.assertFalse(ok)
        port = self.calls[0][1]["BP_PORT"]
        self.assertIn("could not close the browser on air", text)
        self.assertIn("air went away", text)
        self.assertIn(f"BP_HOST=air BP_PORT={port} bp kill", text)
        self.assertNotIn("reason:", text)
        ok, text = run((1, "", "launch went wrong"))  # both are said
        self.assertFalse(ok)
        self.assertIn("launch went wrong", text)
        self.assertIn("could not close the browser on air", text)

    def test_prove_wants_the_right_title_and_a_real_png(self):
        def run(title, size):
            self.calls.clear()
            def fake(cmd, cwd, timeout=None, check=True, env=None):
                self.calls.append(cmd)
                if cmd[1] == "shot":
                    Path(cmd[3]).write_bytes(b"x" * size)
                return mock.Mock(returncode=0, stdout=title if cmd[1] == "eval" else "up host air" if cmd[1] == "launch" else "", stderr="")
            self.run.side_effect = fake
            return fc_browser.prove("air")
        self.assertTrue(run("compose browser check\n", 1001)[0])
        self.assertFalse(run("Some other page\n", 5000)[0])
        self.assertFalse(run("compose browser check\n", 1000)[0])
        self.assertEqual(self.calls[-1][1], "kill")


class Implementers(unittest.TestCase):
    """Every implementer compose starts runs with a scratch COMPOSE_CONFIG, so compose hands it the browser host as BP_HOST: its headed
    `bp launch` then opens where the manager's would."""
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.cfg = self.root / "config.json"
        for p in (mock.patch.object(fc_config, "CONFIG_PATH", self.cfg), mock.patch.dict(os.environ)):
            p.start(); self.addCleanup(p.stop)
        os.environ.pop("BP_HOST", None)

    def envs(self):
        """The env of each implementer start: pi, OpenCode, pi in a herdr pane, a harness such as Codex, and Claude Code."""
        seen = []
        ok = lambda out: mock.Mock(return_value=mock.Mock(stdout=out, stderr="", returncode=0))
        pi_out, oc_out, claude_out = '{"type":"tool_execution_start"}', '{"type":"text","sessionID":"s","part":{"text":"ok"}}', '{"result": "ok"}'
        for name, out, call in (("pi", pi_out, lambda: fc.fc_models.pi_turn(str(self.root), "openrouter-fast/x/y", "hi")),
                                ("opencode", oc_out, lambda: fc.fc_models.opencode(str(self.root), "openrouter/x", "hi")),
                                ("harness", "", lambda: fc.fc_implement.implementer(str(self.root), "codex:gpt", "hi")),
                                ("claude", claude_out, lambda: fc.fc_implement.implementer(str(self.root), "claude:claude-sonnet-5-5", "hi"))):
            run = ok(out)
            with mock.patch.object(fc.fc_proc, "run", run), mock.patch.object(fc.fc_implement.fc_harness, "harness_of", lambda m: m.startswith("codex:")), \
                    mock.patch.object(fc.fc_implement.fc_harness, "once_command", return_value=["codex"]), mock.patch.object(fc.fc_implement.fc_harness, "once_result", return_value=(None, "", 0, {})):
                call()
            seen.append((name, run.call_args[1]["env"]))
        panes = []
        with mock.patch.object(fc.fc_herdr, "herdr", return_value=None), \
                mock.patch.object(fc.fc_herdr, "herdr_implementer_pane", lambda space, cwd, env, label: panes.append(env) or "p1"), \
                mock.patch.object(fc.fc_herdr, "herdr_agent_start", return_value={}), mock.patch.object(fc.fc_herdr, "herdr_error", return_value=(None, "timeout")):
            with self.assertRaises(subprocess.TimeoutExpired):
                fc.fc_implement.herdr_pi(str(self.root / "wt"), "openrouter-fast/x/y", "hi", None, {"meta": {"id": "001"}, "proj": self.root / "proj", "space": "s"}, timeout=1)
        return seen + [("herdr pi", panes[0])]

    def test_every_implementer_gets_the_browser_host(self):
        self.cfg.write_text(json.dumps({"browser_host": "me@air"}))
        for name, env in self.envs():
            with self.subTest(name):
                self.assertEqual(env.get("BP_HOST"), "me@air")
                self.assertNotEqual(Path(env["COMPOSE_CONFIG"]), self.cfg)  # still a scratch config

    def test_no_browser_host_adds_nothing_and_a_bad_one_is_not_passed_on(self):
        for stored in ({}, {"browser_host": "-oProxyCommand=x"}, {"browser_host": 5}):
            self.cfg.write_text(json.dumps(stored))
            for name, env in self.envs():
                with self.subTest(name, stored=stored):
                    self.assertNotIn("BP_HOST", env)

    def test_bp_host_in_the_environment_wins_as_it_does_for_bp(self):
        self.cfg.write_text(json.dumps({"browser_host": "air"}))
        for value in ("pro", ""):
            os.environ["BP_HOST"] = value
            for name, env in self.envs():
                with self.subTest(name, value=value):
                    self.assertEqual(env.get("BP_HOST"), value)

    def test_a_command_under_compose_timed_gets_the_browser_host(self):
        self.cfg.write_text(json.dumps({"browser_host": "air"}))
        timed = mock.Mock(return_value=subprocess.CompletedProcess("x", 0, "", ""))
        with mock.patch.object(fc.fc_implement, "timed", timed), self.assertRaises(SystemExit):
            fc.fc_implement.cmd_timed(["5", "--", "bp launch"])
        env = timed.call_args[1]["env"]
        self.assertEqual(env.get("BP_HOST"), "air")
        self.assertNotEqual(Path(env["COMPOSE_CONFIG"]), self.cfg)

    def test_a_claude_code_call_that_cannot_run_a_command_gets_no_browser_host(self):
        self.cfg.write_text(json.dumps({"browser_host": "air"}))
        run = mock.Mock(return_value=mock.Mock(stdout='{"result": "ok"}', stderr="", returncode=0))
        with mock.patch.object(fc.fc_proc, "run", run):
            fc.fc_claude.claude_once(str(self.root), "hi", tools="Read,Grep,Glob")
        self.assertNotIn("BP_HOST", run.call_args[1]["env"])


if __name__ == "__main__":
    unittest.main()
