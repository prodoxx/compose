import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, stat, sys, tempfile, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
# tests/test_modules.py fails a test file without the next line
os.environ["HERDR_ENV"] = ""
_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_hostrun, fc_proc, fc_vhost, fc_where  # noqa: E402

# A stand-in for ssh: the "host" is this machine under another HOME, as bp's tests do. It takes ssh's own options, then the host, then the script, and
# runs the script with /bin/sh in that HOME, stdin passed on. FAKE_SSH_DOWN=<file> makes every call fail like an unreachable host while the file exists.
FAKE_SSH = """#!/bin/sh
while [ "$1" = "-o" ]; do shift 2; done
host=$1; shift
printf '%s\\t%s\\n' "$host" "$*" >> "$FAKE_SSH_LOG"
if [ -e "$FAKE_SSH_DOWN" ]; then echo "ssh: connect to host $host port 22: Operation timed out" >&2; exit 255; fi
cd "$HOME" && PATH="$FAKE_SSH_PATH:$PATH" exec /bin/sh -c "$*"
"""
FAKE_CAFFEINATE = """#!/bin/sh
printf 'caffeinate %s\\n' "$*" >> "$FAKE_SSH_LOG"
shift
exec "$@"
"""


def script(path, text):
    Path(path).write_text(text)
    Path(path).chmod(Path(path).stat().st_mode | stat.S_IXUSR)


class Host(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.host_home, self.repo, self.bin = self.dir / "host", self.dir / "repo", self.dir / "bin"
        for d in (self.host_home, self.repo, self.bin):
            d.mkdir()
        script(self.bin / "ssh", FAKE_SSH)
        script(self.bin / "caffeinate", FAKE_CAFFEINATE)
        self.log, self.down = self.dir / "ssh.log", self.dir / "down"
        env = {"COMPOSE_SSH": str(self.bin / "ssh"), "FAKE_SSH_LOG": str(self.log), "FAKE_SSH_DOWN": str(self.down), "FAKE_SSH_PATH": str(self.bin),
               "HOME": str(self.host_home), "COMPOSE_HOST_POLL": "0.01", "COMPOSE_HOST_WAIT": "0.3"}
        p = mock.patch.dict(os.environ, env)
        p.start(); self.addCleanup(p.stop)
        self.addCleanup(fc_vhost.end_all)
        self.said = []
        self.say = self.said.append
        self.files = ["a.txt", "sub/b.sh", "package-lock.json"]
        for n in self.files:
            (self.repo / n).parent.mkdir(exist_ok=True)
            (self.repo / n).write_text(f"{n}\n")
        t = mock.patch.object(fc_vhost, "tracked", side_effect=lambda repo: list(self.files))
        t.start(); self.addCleanup(t.stop)

    def copy(self):
        return next((self.host_home / ".compose" / "verify").iterdir())

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_a_host_that_is_offline_is_waited_for_with_a_line_and_never_replaced_by_this_mac(self):
        self.down.write_text("")
        with self.assertRaises(SystemExit) as c:
            fc_vhost.wait_for("air", self.say)
        self.assertIn("waiting on air", str(c.exception))
        self.assertIn("nothing runs on this Mac in its place", str(c.exception))
        self.assertTrue(self.said and all(s == "waiting on air" for s in self.said))

    def test_a_host_that_comes_back_says_so_and_the_work_goes_on(self):
        answers = iter([False, False, True])
        with mock.patch.object(fc_vhost, "reachable", side_effect=lambda h: next(answers)):
            fc_vhost.wait_for("air", self.say)
        self.assertEqual(self.said, ["waiting on air", "waiting on air", "air answers again"])

    def test_a_host_without_compose_stops_the_verify_naming_what_to_install(self):
        with mock.patch.object(fc_proc, "run_limited", return_value=mock.Mock(returncode=1, stdout="compose\n", stderr="")), self.assertRaises(SystemExit) as c:
            fc_vhost.preflight("air", compose=True)
        self.assertIn("verify host air cannot run the work: compose is missing there", str(c.exception))
        self.assertIn("Install compose", str(c.exception))
        fc_vhost.preflight("air", compose=False)  # checks alone need only tar and a shell, which the fake host has

    def test_the_host_is_kept_awake_while_the_verify_lasts_and_let_go_after(self):
        r = fc_vhost.at("air", compose=False, say=self.say)
        self.assertIs(fc_vhost.at("air", compose=False, say=self.say), r)
        self.assertIsNotNone(r.holder)
        self.assertIsNone(r.holder.poll())  # caffeinate (the fake one) holds `cat`, which waits on this connection
        for _ in range(100):  # the holder's ssh starts on its own
            if any(c.startswith("caffeinate -dims cat") for c in self.calls()):
                break
            time.sleep(0.05)
        self.assertTrue(any(c.startswith("caffeinate -dims cat") for c in self.calls()))
        self.assertTrue(any("kept awake" in s for s in self.said))
        fc_vhost.end_all()
        self.assertEqual(r.holder.wait(10), 0)
        self.assertEqual(fc_vhost.REMOTES, {})

    def test_the_files_are_copied_stale_ones_removed_and_install_runs_only_when_a_lockfile_changed(self):
        r = fc_vhost.Remote("air")
        fc_vhost.sync(r, self.repo, install="echo ran >> installs.log", generate="echo gen >> generated.log", say=self.say)
        d = self.copy()
        self.assertEqual((d / "sub" / "b.sh").read_text(), "sub/b.sh\n")
        self.assertEqual((d / "installs.log").read_text(), "ran\n")
        self.assertEqual((d / "generated.log").read_text(), "gen\n")
        (d / "node_modules").mkdir(); (d / "node_modules" / "x").write_text("keep")  # what the host installed is not in the file list: never removed
        self.files.remove("sub/b.sh")
        fc_vhost.sync(r, self.repo, install="echo ran >> installs.log", generate="echo gen >> generated.log", say=self.say)
        self.assertFalse((d / "sub" / "b.sh").exists())
        self.assertTrue((d / "node_modules" / "x").exists())
        self.assertEqual((d / "installs.log").read_text(), "ran\n")  # same lockfile: no second install
        self.assertEqual((d / "generated.log").read_text(), "gen\ngen\n")  # generate runs every time
        (self.repo / "package-lock.json").write_text("changed\n")
        fc_vhost.sync(r, self.repo, install="echo ran >> installs.log", say=self.say)
        self.assertEqual((d / "installs.log").read_text(), "ran\nran\n")

    def test_a_failed_install_stops_the_verify_instead_of_checking_a_half_made_copy(self):
        with self.assertRaises(SystemExit) as c:
            fc_vhost.sync(fc_vhost.Remote("air"), self.repo, install="echo no network >&2; exit 3", say=self.say)
        self.assertIn("install or generate failed there (exit 3)", str(c.exception))
        self.assertIn("no network", str(c.exception))

    def test_a_check_runs_on_the_host_in_its_copy_with_its_env_and_gives_the_output_and_exit_code_back(self):
        proj = self.dir / "wt" / ".compose" / "p"
        (proj / "e2e").mkdir(parents=True); (proj / "e2e" / "a.sh").write_text("echo driver\n"); (proj / "verify.json").write_text("{}")
        cmd = f"echo \"in $(basename $PWD) port $TASK_PORT\"; cat a.txt; sh {proj}/e2e/a.sh; echo oops >&2; exit 3"
        p = fc_vhost.run("air", self.repo, cmd, {"TASK_PORT": "4321", "COMPOSE_CHECK": "1"}, 60, say=self.say, proj=proj)
        self.assertEqual(p.returncode, 3)
        self.assertEqual(p.stdout.splitlines()[0], f"in {self.copy().name} port 4321")
        self.assertIn("a.txt", p.stdout)
        self.assertIn("driver", p.stdout)  # the project's own e2e folder is copied, and a path that names it reaches the copy
        self.assertEqual(p.stderr.strip(), "oops")
        self.assertFalse((self.repo / ".compose-files").exists())  # nothing was written here

    def test_a_check_past_its_limit_ends_with_exit_124_and_the_timeout_line(self):
        with mock.patch.object(fc_proc, "settle"):  # what the host's check left behind is the host's perl's to end; no test signals a process
            p = fc_vhost.run("air", self.repo, "sleep 20", {}, 1, say=self.say)
        self.assertEqual(p.returncode, 124)
        self.assertIn("TIMEOUT: did not finish within 1s", p.stderr)

    def test_a_connection_lost_during_a_check_waits_for_the_host_and_runs_the_check_again(self):
        down = subprocess_result = [mock.Mock(returncode=255, stdout="", stderr="ssh: lost"), mock.Mock(returncode=0, stdout="ok", stderr="")]
        waits = []
        with mock.patch.object(fc_vhost, "at", return_value=fc_vhost.Remote("air")), mock.patch.object(fc_vhost, "sync"), \
                mock.patch.object(fc_vhost.Remote, "root", return_value="/h/x"), mock.patch.object(fc_proc, "run_limited", side_effect=down), \
                mock.patch.object(fc_vhost, "reachable", return_value=False), mock.patch.object(fc_vhost, "wait_for", side_effect=lambda h, say: waits.append(h)):
            p = fc_vhost.run("air", self.repo, "true", {}, 60, say=self.say)
        self.assertEqual((p.stdout, waits), ("ok", ["air"]))
        self.assertTrue(any("connection to air was lost" in s for s in self.said))

    def test_a_check_that_exits_255_on_its_own_is_not_taken_for_a_lost_connection(self):
        with mock.patch.object(fc_vhost, "at", return_value=fc_vhost.Remote("air")), mock.patch.object(fc_vhost, "sync"), mock.patch.object(fc_vhost.Remote, "root", return_value="/h/x"), \
                mock.patch.object(fc_proc, "run_limited", return_value=mock.Mock(returncode=255, stdout="", stderr="")), mock.patch.object(fc_vhost, "reachable", return_value=True), \
                mock.patch.object(fc_vhost, "wait_for") as wait:
            self.assertEqual(fc_vhost.run("air", self.repo, "exit 255", {}, 60, say=self.say).returncode, 255)
        wait.assert_not_called()

    def test_paths_that_name_the_verify_root_or_the_project_move_to_the_copy_whole_paths_only(self):
        out = fc_vhost.moved({"a": f"cd {self.repo} && sh {self.repo}/x; ls {self.repo}-2/y", "b": [f"{self.repo}"]}, (self.repo, None), "/h/c")
        self.assertEqual(out, {"a": f"cd /h/c && sh /h/c/x; ls {self.repo}-2/y", "b": ["/h/c"]})


class E2E(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.shots = Path(tempfile.mkdtemp()) / "e2e"
        self.remote = fc_vhost.Remote("air")
        self.records = [{"exit": 0, "stdout": "", "stderr": "", "record_dir": "/host/x/.compose-host/e2e/01-a"}]
        self.sent = []
        def stream(argv, text):
            self.sent.append((argv, json.loads(text)))
            return 0
        for p in (mock.patch.object(fc_vhost, "at", return_value=self.remote), mock.patch.object(fc_vhost, "sync"), mock.patch.object(fc_vhost.Remote, "root", return_value="/host/x"),
                  mock.patch.object(fc_vhost, "stream", side_effect=stream), mock.patch.object(fc_vhost, "fetch")):
            p.start(); self.addCleanup(p.stop)

    def test_the_stage_is_sent_as_one_request_and_its_records_come_back_with_their_screenshots_here(self):
        cfg = {"e2e": [{"name": "a", "driver": f"sh {self.repo}/d.sh"}], "e2e_setup": "serve", "main_repo": self.repo, "install": "i", "ignored": 1}
        done = mock.Mock(returncode=0, stdout=json.dumps({"records": self.records}), stderr="")
        with mock.patch.object(fc_vhost.subprocess, "run", return_value=done):
            out = fc_vhost.e2e("air", self.repo, cfg, {"marks": {0: {"id": "i"}}, "dismissed": {}, "project": None}, self.shots, True, False, "")
        argv, req = self.sent[0]
        self.assertIn("compose hostrun e2e", argv[-1])
        self.assertEqual(set(req["cfg"]), {"e2e", "e2e_setup", "install"})  # only what the stage reads: no Path, no main_repo
        self.assertEqual(req["cfg"]["e2e"][0]["driver"], "sh /host/x/d.sh")
        self.assertEqual((req["browser"], req["retry"], req["known"]["marks"]), ("", True, {"0": {"id": "i"}}))
        self.assertEqual(out[0]["record_dir"], str(self.shots / "01-a"))

    def test_a_stage_that_left_no_result_stops_the_verify_instead_of_passing_it(self):
        with mock.patch.object(fc_vhost.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="", stderr="no such file")), self.assertRaises(SystemExit) as c:
            fc_vhost.e2e("air", self.repo, {"e2e": []}, {}, None, True, False, "")
        self.assertIn("left no result", str(c.exception))

    def test_the_host_runs_the_stage_here_whatever_its_own_config_says_and_writes_the_result(self):
        cwd = Path(tempfile.mkdtemp())
        (cwd / ".compose-host").mkdir()
        req = {"cfg": {"e2e": [{"name": "a"}]}, "known": {"marks": {"0": {"id": "i"}}, "dismissed": {}, "project": None}, "retry": True, "keep": False, "browser": "air"}
        (cwd / ".compose-host" / "r.json").write_text(json.dumps(req))
        def stage(repo, cfg, panes, report, findings, results, **k):
            report["e2e"].append({"exit": 0, "k": k})
        old = os.getcwd()
        os.chdir(cwd)
        try:
            with mock.patch.object(fc_hostrun.fc_e2e, "e2e_stage", side_effect=stage) as run, mock.patch.object(fc_hostrun.fc_config, "apply_config"):
                fc_hostrun.cmd_hostrun(["e2e", ".compose-host/r.json"])
        finally:
            os.chdir(old)
        placed = run.call_args.kwargs["placed"]
        self.assertEqual((placed["browser"], placed["known"]["marks"]), ("air", {0: {"id": "i"}}))
        self.assertEqual(json.loads((cwd / ".compose-host" / "e2e-result.json").read_text())["records"][0]["exit"], 0)
        with self.assertRaises(SystemExit):
            fc_hostrun.cmd_hostrun(["nope"])


class Verify(unittest.TestCase):
    """verify with a verify_host: the checks go to the host, nothing of them starts here, and the rules of local_runs hold."""
    def setUp(self):
        root = Path(tempfile.mkdtemp()).resolve()
        self.repo, self.proj = root / "repo", root / "proj"
        self.repo.mkdir(); self.proj.mkdir()
        self.where = lambda **kw: fc_where.Where({"browser_host": "air", "verify_host": "mini", "verify_e2e_on": "verify_host", "local_runs": "deny", **kw}, dict.fromkeys(("browser_host", "verify_host", "verify_e2e_on", "local_runs"), "test"))
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(fc.fc_green, "tree_of", return_value="a" * 40).start()
        mock.patch.object(fc.fc_herdr, "herdr_verify_panes", return_value={}).start()
        mock.patch.object(fc.fc_core, "say", lambda s: print(s)).start()

    def stages(self, checks, where, **kw):
        out = io.StringIO()
        with mock.patch.object(fc_where, "resolve", return_value=where), contextlib.redirect_stdout(out):
            ok, report, findings = fc.fc_verify.run_stages(self.repo, self.proj, {"checks": checks, "install": "npm ci"}, SimpleNamespace(skip_e2e=True, skip_review=True, **kw))
        return ok, report, findings, out.getvalue()

    def test_a_check_runs_on_the_verify_host_with_its_own_ports_and_no_slot_or_load_wait_of_this_mac(self):
        ran = mock.Mock(returncode=0, stdout="fine", stderr="")
        with mock.patch.object(fc_vhost, "run", return_value=ran) as run, mock.patch.object(fc.fc_proc, "run_limited") as local, mock.patch.object(fc.fc_proc, "slot") as slot, \
                mock.patch.object(fc.fc_verify.fc_load, "wait") as load:
            ok, report, _, _ = self.stages(["make test"], self.where())
        self.assertTrue(ok)
        run.assert_called_once()
        host, repo, cmd, env, limit = run.call_args.args[:5]
        self.assertEqual((host, repo, cmd, limit), ("mini", self.repo, "make test", fc.fc_verify.CHECK_TIMEOUT))
        self.assertEqual(set(env), {"COMPOSE_CHECK", "TASK_PORT", "TASK_CLIENT_PORT", "TASK_DB_PORT"})  # only what the check adds to the host's own environment
        self.assertEqual(len({env["TASK_PORT"], env["TASK_CLIENT_PORT"], env["TASK_DB_PORT"]}), 3)
        self.assertEqual(run.call_args.kwargs, {"proj": self.proj})
        self.assertEqual(run.call_args.args[5:], ("npm ci", None))
        for never in (local, slot, load):
            never.assert_not_called()  # no test runner started here, and this Mac's load never held a check that runs elsewhere
        self.assertEqual(report["checks"][0]["output"], "fine")

    def test_without_a_verify_host_a_check_runs_here_as_before_with_ports_of_its_own(self):
        ran = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(fc_vhost, "run") as remote, mock.patch.object(fc.fc_proc, "run_limited", return_value=ran) as local, mock.patch.object(fc.fc_verify.fc_load, "wait"):
            self.stages(["make test"], self.where(verify_host=None, verify_e2e_on="local", local_runs="allow"))
        remote.assert_not_called()
        env = local.call_args.kwargs["env"]
        self.assertTrue(all(env[k].isdigit() for k in ("TASK_PORT", "TASK_CLIENT_PORT", "TASK_DB_PORT")))

    def test_two_checks_never_get_the_same_port(self):
        seen = []
        for _ in range(5):
            seen += list(fc.fc_core.run_ports().values())
        self.assertEqual(len(seen), len(set(seen)))

    def test_cmd_verify_under_deny_without_a_verify_host_stops_before_anything_starts(self):
        a = SimpleNamespace(repo=str(self.repo), project="p", skip_review=True, skip_e2e=False, fix=0, force=False, review_only=False)
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_update, "refuse_while_building"), mock.patch.object(fc.fc_init, "start_checks"), \
                mock.patch.object(fc.fc_proc, "keep_awake"), mock.patch.object(fc_where, "resolve", return_value=self.where(verify_host=None)), \
                mock.patch.object(fc.fc_linear, "refresh_tasks") as linear, self.assertRaises(SystemExit) as c:
            fc.fc_verify.cmd_verify(a)
        self.assertIn("local_runs is deny and no verify_host is set", str(c.exception))
        linear.assert_not_called()

    def test_cmd_verify_waits_for_the_host_first_and_lets_it_go_at_the_end(self):
        a = SimpleNamespace(repo=str(self.repo), project="p", skip_review=True, skip_e2e=True, fix=0, force=False, review_only=False)
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_update, "refuse_while_building"), mock.patch.object(fc.fc_init, "start_checks"), \
                mock.patch.object(fc.fc_proc, "keep_awake"), mock.patch.object(fc_where, "resolve", return_value=self.where()), mock.patch.object(fc_vhost, "at") as at, \
                mock.patch.object(fc_vhost, "end_all") as end, mock.patch.object(fc.fc_linear, "refresh_tasks", side_effect=RuntimeError("stop here")), self.assertRaises(RuntimeError):
            fc.fc_verify.cmd_verify(a)
        at.assert_called_once_with("mini", compose=False)  # no e2e cases to run: compose is not asked for there
        end.assert_not_called()  # the failure came before the try that ends it; the connection ends with the process


if __name__ == "__main__":
    unittest.main()
