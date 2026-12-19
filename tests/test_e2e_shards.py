import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, os, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_e2e, fc_fanout, fc_review, fc_sidetrees, fc_vhost, fc_where  # noqa: E402

PASS = {"exit": 0, "stdout": "", "stderr": ""}
FAIL = {"exit": 3, "stdout": "the list is empty", "stderr": ""}
WHERE = {"browser_host": None, "verify_host": None, "verify_e2e_on": "local", "local_runs": "allow"}
TOOL = {"exit": 1, "stdout": "", "stderr": "JEV_GAVE_UP: jev ended blocked after 0 steps\n"}


class Dealing(unittest.TestCase):
    def test_cases_are_dealt_round_robin_with_their_index_and_each_shard_keeps_its_order(self):
        self.assertEqual(fc_e2e.deal(list("abcde"), 2), [[(0, "a"), (2, "c"), (4, "e")], [(1, "b"), (3, "d")]])
        self.assertEqual(fc_e2e.deal(list("ab"), 1), [[(0, "a"), (1, "b")]])

    def test_the_shard_count_is_e2e_parallel_else_the_width_up_to_4_and_never_more_than_the_cases(self):
        with mock.patch.object(fc_fanout, "WIDTH", 6):
            self.assertEqual(fc_e2e.shard_count({}, 9), 4)
            self.assertEqual(fc_e2e.shard_count({}, 2), 2)
            self.assertEqual(fc_e2e.shard_count({"e2e_parallel": 8}, 9), 8)
            self.assertEqual(fc_e2e.shard_count({"e2e_parallel": 1}, 9), 1)
        with mock.patch.object(fc_fanout, "WIDTH", 1):
            self.assertEqual(fc_e2e.shard_count({}, 9), 1)
        for bad in (0, "2", True):
            with self.subTest(bad), self.assertRaises(SystemExit):
                fc_e2e.shard_count({"e2e_parallel": bad}, 3)

    def test_two_stages_never_get_the_same_fresh_port(self):
        with mock.patch.object(fc.fc_core, "free_port", side_effect=[5001, 5001, 5001, 5002]), mock.patch.object(fc_e2e, "PORTS", set()):
            self.assertEqual([fc_e2e.fresh_port(), fc_e2e.fresh_port()], [5001, 5002])


class Shards(unittest.TestCase):
    """e2e_stage with a project: the cases run in shards side by side, each a stage of its own in a place of its own."""
    def setUp(self):
        self.root, self.main, self.proj = (Path(tempfile.mkdtemp()) for _ in range(3))
        self.sides = [Path(tempfile.mkdtemp()) for _ in range(3)]
        for side in self.sides:  # the project's e2e scripts, mirrored into each worktree as stack_worktree does: at_root moves a `.compose` path only to a file that is there
            (side / ".compose" / "p" / "e2e").mkdir(parents=True)
            for n in "abcde":
                (side / ".compose" / "p" / "e2e" / f"{n}.py").write_text("")
        self.lock = threading.Lock()
        self.outcome = {}  # (case name, "beside" | "alone") -> record, PASS when absent; "alone" is the run after a FAIL beside
        self.leased, self.dirty = self.sides, []

    def case(self, n):
        return {"name": n, "url": f"http://localhost:$E2E_PORT/{n}", "goal": "g", "assert": f"python {self.root}/.compose/p/e2e/{n}.py"}

    def stage(self, names, cfg=None, proj=True, width=6, gate=None, where=None):
        cases = [self.case(n) for n in names]
        cfg = {"e2e": cases, "e2e_setup": f"cd {self.root} && serve $E2E_PORT", "e2e_browser": False, "main_repo": self.main, "install": "bun i", **(cfg or {})}
        self.calls, self.setups, self.reaped, self.leases, self.stood, self.ready, self.shells = [], [], [], [], [], [], []
        self.case_envs, self.setup_envs = [], []

        def jev(case, repo):
            with self.lock:
                before = [c for c in self.calls if c[0] == case["name"]]
                self.calls.append((case["name"], repo, case["env"]["E2E_PORT"], case["env"]["BU_NAME"], case["url"], case["assert"], case.get("record_dir")))
                self.case_envs.append(case["env"])
            if gate:
                gate(repo)
            kind = "alone" if before and self.outcome.get((case["name"], "beside"), PASS) is FAIL else "beside"
            return dict(self.outcome.get((case["name"], kind), PASS))

        def popen(cmd, **k):
            with self.lock:
                self.setups.append((str(k["cwd"]), cmd))
                self.setup_envs.append(k["env"])
            return mock.Mock(pid=0)
        report, findings, out = {"e2e": []}, [], io.StringIO()
        with mock.patch.object(fc.fc_jev, "jev_e2e", jev), mock.patch.object(fc.fc_jev, "reap_orphans", side_effect=lambda: self.reaped.append(1) or []), \
                mock.patch.object(fc_e2e.subprocess, "Popen", popen), mock.patch.object(fc.fc_jev, "await_setup"), mock.patch.object(fc.fc_jev, "stop_group"), \
                mock.patch.object(fc.fc_jev, "kill_listeners"), mock.patch.object(fc.fc_jev, "harness_daemons", return_value=set()), mock.patch.object(fc.fc_jev, "end_new_daemons"), \
                mock.patch.object(fc_sidetrees, "lease", side_effect=lambda repo, proj, at, n: self.leases.append((repo, proj, at, n)) or self.leased[:n]), \
                mock.patch.object(fc_sidetrees, "at", side_effect=lambda wt, rev: self.stood.append((wt, rev)) or wt), \
                mock.patch.object(fc.fc_worktree, "ready_checkout", side_effect=lambda repo, wt, **k: self.ready.append((repo, wt, k))), \
                mock.patch.object(fc.fc_worktree, "dirty_paths", side_effect=lambda repo: self.dirty), \
                mock.patch.object(fc.fc_core, "sh", side_effect=lambda cmd, cwd, **k: self.shells.append((cmd, k.get("env"))) or mock.Mock(stdout="abc123\n", returncode=0)), \
                mock.patch.object(fc.fc_fleet, "stage"), mock.patch.object(fc_fanout, "WIDTH", width), contextlib.redirect_stdout(out), \
                mock.patch.object(fc_where, "resolve", return_value=fc_where.Where({**WHERE, **(where or {})}, dict.fromkeys(WHERE, "test"))):
            ok = fc_e2e.e2e_stage(self.root, cfg, {}, report, findings, self.proj / "results", proj=self.proj if proj else None)
        return ok, report, findings, out.getvalue()

    def test_cases_run_in_shards_at_the_same_time_each_in_its_own_place_with_its_own_ports_name_and_setup(self):
        together, first = threading.Barrier(3, timeout=10), set()

        def gate(repo):
            with self.lock:
                new = repo not in first
                first.add(repo)
            if new:
                together.wait()  # three shards hold a case each at the same moment, or this times out and the test fails
        ok, report, findings, out = self.stage(list("abcde"), cfg={"e2e_parallel": 3}, gate=gate)
        self.assertTrue(ok); self.assertEqual(findings, [])
        by_place = {}
        for name, repo, port, bu, url, check, _ in self.calls:
            by_place.setdefault(repo, []).append((name, port, bu, url, check))
        self.assertEqual({p: [c[0] for c in v] for p, v in by_place.items()}, {self.root: ["a", "d"], self.sides[0]: ["b", "e"], self.sides[1]: ["c"]})
        self.assertEqual(len({v[0][1] for v in by_place.values()}), 3)  # a port of its own
        self.assertEqual(len({v[0][2] for v in by_place.values()}), 3)  # a BU_NAME of its own
        for place, v in by_place.items():
            self.assertEqual({c[1] for c in v}, {v[0][1]})  # one stage: one port for all its cases
            for name, port, _, url, check in v:
                self.assertEqual(url, f"http://localhost:{port}/{name}")
                self.assertEqual(check, f"python {place}/.compose/p/e2e/{name}.py")  # a path that names the root names the shard's own worktree
        self.assertEqual(sorted(self.setups), sorted((str(p), f"cd {p} && serve $E2E_PORT") for p in by_place))
        self.assertEqual(self.leases, [(self.main, self.proj, "abc123", 2)])
        self.assertEqual(self.stood, [(self.sides[0], "abc123"), (self.sides[1], "abc123")])
        self.assertEqual(sorted(self.ready, key=str), sorted([(self.main, s, {"install": "bun i", "generate": None}) for s in self.sides[:2]], key=str))
        self.assertEqual(len(self.reaped), 1)
        self.assertIn("5 case(s) in 3 shard(s) side by side", out)

    def test_the_stage_browser_stays_on_this_mac_unless_verify_e2e_on_says_otherwise(self):
        for headed in (False, True):
            with self.subTest(e2e_headed=headed), mock.patch.dict(os.environ, {"BP_HOST": "air", "COMPOSE_E2E_HEADLESS": ""}), mock.patch.object(fc.fc_proc, "keep_awake"):
                ok, _, _, _ = self.stage(list("ab"), cfg={"e2e_browser": True, "e2e_headed": headed, "browser_host": "air"})
                self.assertTrue(ok)
                launches = [(cmd, env) for cmd, env in self.shells if cmd[:2] == ["bp", "launch"]]
                self.assertEqual(len(launches), 2)  # one browser per shard, each local
                for cmd, env in launches:
                    self.assertEqual(env["BP_HOST"], "")  # empty means no browser host, over the machine's BP_HOST and the config key
                    self.assertEqual("--headless" in cmd, not headed)

    def test_verify_e2e_on_browser_host_opens_a_headed_browser_there_and_hands_every_case_the_host(self):
        # the issue's reproduction: BP_HOST in the environment, in e2e_env and in a case's env, and a driver still saw it empty
        owned = self.case("c") | {"env": {"BP_HOST": "pro"}}
        with mock.patch.dict(os.environ, {"BP_HOST": "pro", "COMPOSE_E2E_HEADLESS": ""}), mock.patch.object(fc.fc_proc, "keep_awake") as awake, \
                mock.patch.object(self, "case", lambda n: owned if n == "c" else {**owned, "name": n, "env": {}}):
            ok, _, _, _ = self.stage(list("abc"), cfg={"e2e_browser": True, "e2e_headed": False, "e2e_env": {"BP_HOST": "pro"}},
                                     where={"verify_e2e_on": "browser_host", "browser_host": "air"})
        self.assertTrue(ok)
        launches = [(cmd, env) for cmd, env in self.shells if cmd[:2] == ["bp", "launch"]]
        self.assertEqual(len(launches), 3)
        for cmd, env in launches:
            self.assertEqual(env["BP_HOST"], "air")
            self.assertNotIn("--headless", cmd)  # headed on the host, where it can be watched, whatever e2e_headed says
        awake.assert_not_called()  # this Mac's display plays no part
        for env in self.case_envs + self.setup_envs:
            self.assertEqual(env["BP_HOST"], "air")

    def test_the_stage_opens_no_ssh_to_itself_when_the_browser_host_is_the_verify_host(self):
        with mock.patch.object(fc_vhost, "e2e", return_value=[{**PASS}, {**PASS}]) as remote:
            ok, report, findings, _ = self.stage(list("ab"), where={"verify_e2e_on": "browser_host", "browser_host": "mini", "verify_host": "mini"})
        self.assertEqual(remote.call_args.args[0], "mini")
        self.assertEqual(remote.call_args.args[7], "")  # the verify host is the browser host: its own browser, no ssh from it to itself

    def test_verify_e2e_on_verify_host_runs_the_stage_there_and_brings_its_records_and_findings_back(self):
        records = [{**PASS, "id": "1"}, {**FAIL, "id": "2"}, {**TOOL, "tool_error": True}, {**FAIL, "dismissed": "false failure"}]
        with mock.patch.object(fc_vhost, "e2e", return_value=records) as remote:
            ok, report, findings, _ = self.stage(list("abcd"), cfg={"e2e_parallel": 3}, where={"verify_e2e_on": "verify_host", "verify_host": "mini"})
        self.assertFalse(ok)
        args = remote.call_args.args
        self.assertEqual((args[0], args[1]), ("mini", self.root))
        self.assertEqual([c["name"] for c in args[2]["e2e"]], list("abcd"))
        self.assertEqual(args[7], "")
        self.assertEqual(report["e2e"], records)
        self.assertEqual([f.splitlines()[0] for f in findings], ["E2E failed: b"])  # a tool error and a dismissed failure are no finding
        self.assertEqual(self.calls, [])  # no case ran here
        self.assertEqual(self.setups, [])
        self.assertEqual(self.shells, [])  # no browser launched here

    def test_a_stage_that_would_still_run_here_under_deny_stops_naming_why(self):
        for where, said in (({"local_runs": "deny"}, "no verify_host"), ({"local_runs": "deny", "verify_host": "mini", "verify_e2e_on": "local"}, "verify_e2e_on is local"),
                            ({"verify_e2e_on": "verify_host"}, "no verify_host is set")):
            with self.subTest(where), self.assertRaises(SystemExit) as c:
                self.stage(list("ab"), where=where)
            self.assertIn(said, str(c.exception))
        self.assertEqual((self.calls, self.setups, self.shells), ([], [], []))

    def test_no_part_of_the_stage_uses_the_browser_host(self):
        # the stage's shared env carries BP_HOST="", so its setup, every case, and every driver and assert a case runs (fc_jev builds their
        # env from the case's) reach a local browser, over the machine's BP_HOST, e2e_env, a case's own env and the config key
        with mock.patch.dict(os.environ, {"BP_HOST": "air"}):
            cases = {"cfg": {"e2e_env": {"BP_HOST": "air"}, "browser_host": "air"}}
            ok, _, _, _ = self.stage(list("abc"), **cases)
            self.assertTrue(ok)
            self.assertEqual(len(self.case_envs), 3)
            self.assertEqual(len(self.setup_envs), 3)  # one setup per shard
            for env in self.case_envs + self.setup_envs:
                self.assertEqual(env["BP_HOST"], "")
            owned = self.case("d") | {"env": {"BP_HOST": "pro"}}
            with mock.patch.object(self, "case", lambda n: owned):
                self.stage(["d"])
            self.assertEqual(self.case_envs[-1]["BP_HOST"], "")

    def test_a_driver_gets_the_case_env_so_it_inherits_the_stage_bp_host(self):
        with mock.patch.dict(os.environ, {"BP_HOST": "air"}), mock.patch.object(fc.fc_jev.fc_proc, "run_limited", return_value=mock.Mock(stdout="", stderr="", returncode=0)) as run:
            fc.fc_jev.driver_e2e({"name": "d", "driver": "bp text x", "env": {"BP_HOST": ""}}, self.root)
        self.assertEqual(run.call_args.kwargs["env"]["BP_HOST"], "")

    def test_the_report_keeps_the_cases_order_and_screenshots_are_numbered_by_the_whole_list(self):
        self.outcome = {(n, "beside"): {**PASS, "stdout": n} for n in "abcde"}
        _, report, _, _ = self.stage(list("abcde"), cfg={"e2e_parallel": 2})
        self.assertEqual([r["stdout"] for r in report["e2e"]], list("abcde"))
        self.assertEqual(sorted(Path(c[6]).name for c in self.calls), ["01-a", "02-b", "03-c", "04-d", "05-e"])
        self.assertTrue(all("seconds" in r and "again" not in r for r in report["e2e"]))

    def test_a_case_that_fails_in_a_shard_and_passes_alone_passes(self):
        self.outcome = {("b", "beside"): FAIL}
        ok, report, findings, out = self.stage(list("abc"), cfg={"e2e_parallel": 3})
        self.assertTrue(ok); self.assertEqual(findings, [])
        self.assertEqual([c[:2] for c in self.calls if c[0] == "b"], [("b", self.sides[0]), ("b", self.root)])
        self.assertEqual([(r["exit"], r.get("again_alone", False)) for r in report["e2e"]], [(0, False), (0, True), (0, False)])
        self.assertIn("b  did not pass beside the other shards; it runs again alone", out)
        self.assertIn("b (run again alone)", out)
        self.assertNotIn("FAIL", out)

    def test_a_case_that_fails_alone_too_fails_and_is_a_finding_once(self):
        self.outcome = {("b", "beside"): FAIL, ("b", "alone"): FAIL}
        ok, report, findings, out = self.stage(list("abc"), cfg={"e2e_parallel": 3})
        self.assertFalse(ok)
        self.assertEqual(findings, ["E2E failed: b\nthe list is empty\n"])
        self.assertEqual([r["exit"] for r in report["e2e"]], [0, 3, 0])
        self.assertEqual(sum("FAIL" in l for l in out.splitlines()), 1)

    def dismiss(self, n, reason="the Figma text node is misread"):
        return fc_review.keep_dismissal(self.proj, fc_review.e2e_finding(n, fc_review.e2e_case_text(self.case(n))), reason)

    def test_a_failed_case_prints_a_stable_id_that_review_dismiss_takes_and_a_changed_case_gets_another(self):
        self.outcome = {("b", "beside"): FAIL, ("b", "alone"): FAIL}
        for kw in ({"cfg": {"e2e_parallel": 3}}, {"cfg": {"e2e_parallel": 1}}):  # shards and one stage: the same id, whatever root the assert names
            with self.subTest(kw):
                ok, report, findings, out = self.stage(list("abc"), **kw)
                fid = fc_review.e2e_id(self.case("b"))
                self.assertRegex(fid, r"^[0-9a-f]{8}$")
                self.assertEqual([r["id"] for r in report["e2e"]], [fc_review.e2e_id(self.case(n)) for n in "abc"])
                self.assertIn(f"id {fid}", out)
                self.assertIn(f"compose review --project {self.proj.name} --dismiss {fid} --reason", out)
                self.assertEqual((ok, len(findings)), (False, 1))
        self.assertNotEqual(fid, fc_review.e2e_id({**self.case("b"), "assert": "false"}))
        self.assertNotEqual(fid, fc_review.e2e_id({**self.case("b"), "name": "b2"}))
        self.assertNotEqual(fid, fc_review.e2e_id({**self.case("b"), "driver": "python drive.py"}))
        self.assertEqual(fid, fc_review.e2e_id({**self.case("b"), "env": {"X": "1"}, "setup": "s"}))

    def test_a_dismissed_case_still_runs_is_shown_with_its_reason_and_fails_nothing_and_goes_to_no_fixer(self):
        self.outcome = {("b", "beside"): FAIL, ("b", "alone"): FAIL}
        self.dismiss("b")
        for kw in ({"cfg": {"e2e_parallel": 3}}, {"cfg": {"e2e_parallel": 1}}):
            with self.subTest(kw):
                ok, report, findings, out = self.stage(list("abc"), **kw)
                self.assertEqual((ok, findings), (True, []))
                self.assertIn("b", [c[0] for c in self.calls])  # it ran
                self.assertEqual((report["e2e"][1]["exit"], report["e2e"][1]["dismissed"]), (3, "the Figma text node is misread"))
                self.assertRegex(out, r"e2e    dismissed .* b")
                self.assertIn("dismissed by the team lead: the Figma text node is misread", out)
                self.assertNotIn("FAIL", out)
                self.assertNotIn("--dismiss", out)

    def test_a_dismissal_of_a_case_that_changed_does_not_apply_and_one_case_does_not_clear_another(self):
        self.outcome = {(n, k): FAIL for n in "bc" for k in ("beside", "alone")}
        self.dismiss("b")
        fc_review.keep_dismissal(self.proj, fc_review.e2e_finding("c", "assert: python an/older/check.py"), "an older assert")
        ok, report, findings, out = self.stage(list("abc"))
        self.assertFalse(ok)
        self.assertEqual([f.splitlines()[0] for f in findings], ["E2E failed: c"])
        self.assertEqual([bool(r.get("dismissed")) for r in report["e2e"]], [False, True, False])

    def test_a_tool_error_is_never_dismissed(self):
        self.outcome = {("b", "beside"): TOOL}
        self.dismiss("b")
        ok, report, _, out = self.stage(list("abc"))
        self.assertFalse(ok); self.assertNotIn("dismissed", report["e2e"][1]); self.assertIn("TOOL ERROR", out)

    def test_a_case_that_passes_has_an_id_and_prints_no_dismiss_hint(self):
        ok, report, _, out = self.stage(list("ab"))
        self.assertTrue(ok); self.assertEqual([r["id"] for r in report["e2e"]], [fc_review.e2e_id(self.case(n)) for n in "ab"])
        self.assertNotIn("--dismiss", out)

    def test_a_tool_error_is_retried_in_its_shard_and_never_run_again_alone(self):
        self.outcome = {("b", "beside"): TOOL}
        ok, report, findings, out = self.stage(list("abc"), cfg={"e2e_parallel": 3})
        self.assertFalse(ok); self.assertEqual(findings, [])
        self.assertEqual([c[1] for c in self.calls if c[0] == "b"], [self.sides[0], self.sides[0]])
        self.assertTrue(report["e2e"][1]["tool_error"]); self.assertIn("TOOL ERROR", out); self.assertNotIn("alone)", out)

    def test_a_shard_that_cannot_stand_leaves_its_cases_to_a_run_alone(self):
        with mock.patch.object(fc.fc_layergate, "at_root", side_effect=RuntimeError("no install")):
            ok, report, _, out = self.stage(list("abcd"), cfg={"e2e_parallel": 2})
        self.assertTrue(ok); self.assertEqual(len(report["e2e"]), 4)
        self.assertEqual([c[:2] for c in self.calls], [("a", self.root), ("c", self.root), ("b", self.root), ("d", self.root)])
        self.assertIn("shard 2 of 2 stopped (no install); its cases run alone", out)

    def one_stage(self, out, n):
        self.assertEqual([c[1] for c in self.calls], [self.root] * n)
        self.assertEqual(len({c[2] for c in self.calls}), 1)
        self.assertNotIn("shard", out); self.assertEqual(len(self.setups), 1)

    def test_one_shard_is_one_stage_in_the_root_as_before(self):
        for why, kw in (("e2e_parallel 1", {"cfg": {"e2e_parallel": 1}}), ("a width of 1", {"width": 1}), ("no project (prove)", {"proj": False}),
                        ("no CLI worktree", {"cfg": {"main_repo": None}})):
            with self.subTest(why):
                ok, report, _, out = self.stage(list("abc"), **kw)
                self.assertTrue(ok); self.one_stage(out, 3); self.assertEqual(self.leases, []); self.assertEqual(len(report["e2e"]), 3)

    def test_what_a_check_left_in_the_clis_worktree_does_not_cost_the_shards(self):
        self.dirty = ["app.py"]
        _, _, _, out = self.stage(list("abc"))
        self.assertIn("3 case(s) in 3 shard(s) side by side", out); self.assertEqual(len(self.leases), 1)

    def test_fewer_leased_worktrees_mean_fewer_shards_and_none_means_one_stage(self):
        self.leased = self.sides[:1]
        _, report, _, out = self.stage(list("abcde"), cfg={"e2e_parallel": 4})
        self.assertEqual({c[1] for c in self.calls}, {self.root, self.sides[0]}); self.assertIn("5 case(s) in 2 shard(s)", out)
        self.assertEqual(self.leases[0][3], 3); self.assertEqual(len(report["e2e"]), 5)
        self.leased = []
        _, _, _, out = self.stage(list("abc"))
        self.one_stage(out, 3)

    def test_one_stage_fails_a_case_at_once_with_its_finding(self):
        self.outcome = {("b", "beside"): FAIL}
        ok, report, findings, out = self.stage(list("abc"), cfg={"e2e_parallel": 1})
        self.assertFalse(ok); self.assertEqual(len(findings), 1); self.assertEqual([c[0] for c in self.calls], list("abc"))
        self.assertNotIn("alone", out)


if __name__ == "__main__":
    unittest.main()
