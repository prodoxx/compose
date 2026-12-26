import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_ledger  # noqa: E402


class AcceptanceGate(unittest.TestCase):
    def test_a_confirmed_not_met_fails_verify_by_default(self):
        repo, proj = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        row = {"task": "031", "criterion": "alpha", "choice": "NOT_MET", "p_met": 0.1, "p_not_met": 0.9, "confirmed": True, "evidence": "x"}
        acc = {"pass": False, "criteria": [row], "failed": [row], "unclear": [], "suspects": [row]}
        a = type("A", (), {"skip_e2e": True, "skip_review": False})()
        doubt = {"pass": False, "criteria": [{**row, "choice": "UNCLEAR", "confirmed": False}], "failed": [], "unclear": [{**row, "choice": "UNCLEAR", "confirmed": False}]}
        for cfg, found, ok, tells in (({}, acc, False, True), ({"acceptance_gate": False}, acc, True, False), ({}, doubt, True, False), ({}, RuntimeError("down"), True, False)):
            with mock.patch.object(fc.fc_accept, "jev_acceptance", side_effect=[found]), mock.patch.object(fc.fc_accept, "story_acceptance", return_value={"pass": True, "criteria": []}), \
                    mock.patch.object(fc.fc_worktree, "project_diff", return_value=""), mock.patch.object(fc.fc_verify.fc_designjudge, "stage", return_value=True), \
                    mock.patch.object(fc.fc_core, "say"), contextlib.redirect_stdout(io.StringIO()):
                got, _, findings = fc.fc_verify.run_stages(repo, proj, {"review": False, **cfg}, a)
            self.assertEqual((bool(got), bool(findings)), (ok, tells), (cfg, found))

    def test_a_confirmed_story_not_met_fails_verify_on_an_auto_criterion_and_not_on_a_hand_one(self):
        repo, proj = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        (proj / "results").mkdir()
        story = "## Acceptance criteria\n* AC1: it shows\n* AC2: it stores\n"
        issues = {"JOB-1": {"description": story + "\n## Proof\n* AC1: hand\n* AC2: auto\n"}, "JOB-2": {"description": story}}
        (proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": [], "issues": issues}))
        a = type("A", (), {"skip_e2e": True, "skip_review": False})()
        for sid, text, cfg, ok in (("JOB-1", "AC2: it stores", {}, False), ("JOB-1", "AC1: it shows", {}, True), ("JOB-2", "AC1: it shows", {}, False),  # a story with no labels has no hand test to wait for
                                   ("JOB-1", "AC2: it stores", {"acceptance_gate": False}, True)):
            row = {"task": f"story-{sid}", "criterion": text, "choice": "NOT_MET", "p_met": 0.1, "p_not_met": 0.9, "confirmed": True, "evidence": "x", "id": "ab12cd34"}
            with mock.patch.object(fc.fc_accept, "jev_acceptance", return_value={"pass": True, "criteria": [], "failed": []}), \
                    mock.patch.object(fc.fc_accept, "story_acceptance", return_value={"pass": False, "criteria": [row], "failed": [row], "unclear": []}), \
                    mock.patch.object(fc.fc_worktree, "project_diff", return_value=""), mock.patch.object(fc.fc_verify.fc_designjudge, "stage", return_value=True), \
                    mock.patch.object(fc.fc_core, "say"), contextlib.redirect_stdout(io.StringIO()):
                got, report, findings = fc.fc_verify.run_stages(repo, proj, {"review": False, **cfg}, a)
            self.assertEqual((bool(got), [f.kind for f in findings.parts]), (ok, [] if ok else ["acceptance"]), (sid, text, cfg))
            self.assertEqual(report["acceptance_gate"], cfg.get("acceptance_gate", True), "the round keeps the gate it was judged by, for the app")


class LayerPassVerify(unittest.TestCase):
    """#456: verify checked only the stack top, so a layer that failed on its own tree was found by `compose stack --submit`, one layer per submit."""
    REFUSALS = ["layer 1 of 3 (compose/p-layer-01) fails `lint` on its own tree. A layer must pass without the layers above it: fix it, then run `compose verify` again",
                "layer 2 of 3 (compose/p-layer-02) fails `lint` on its own tree. A layer must pass without the layers above it: fix it, then run `compose verify` again"]

    def run_verify(self, ok=True, cfg=None, refusals=(), **kw):
        """verify_rounds on a stack (cfg has `main_repo`) with the stages faked and layer_pass answering `refusals`; (exit code, printed, verify.json, layer_pass mock, said)."""
        proj = Path(tempfile.mkdtemp()) / "feat"; proj.mkdir()
        out, said = io.StringIO(), []
        args = {"fix": 0, "skip_review": True, **kw}
        with mock.patch.object(fc.fc_verify, "run_stages", return_value=(ok, {"checks": []}, "" if ok else "finding")), mock.patch.object(fc_ledger, "verify_record"), \
                mock.patch.object(fc.fc_verify, "verify_failed") as failed, mock.patch.object(fc.fc_linear, "linear_reconcile"), mock.patch.object(fc.fc_core, "say", said.append), \
                mock.patch.object(fc.fc_worktree, "review_base", return_value="main"), mock.patch.object(fc.fc_worktree, "dirty_paths", return_value=set()), mock.patch.object(fc.fc_worktree, "ready_checkout"), \
                mock.patch.object(fc.fc_verify.fc_reroute, "after_round", return_value=([], {})), mock.patch.object(fc.fc_layergate, "layer_pass", return_value=list(refusals)) as layers, \
                mock.patch.object(fc.fc_core, "sh", return_value=subprocess.CompletedProcess([], 0, "headsha\n", "")), contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            fc.fc_verify.verify_rounds(Path(tempfile.mkdtemp()), proj, {"main_repo": "/main", **(cfg or {})}, type("A", (), args)(), [], time.time(), kw.get("left_out", ()))
        return cm.exception.code, out.getvalue(), json.loads((proj / "results" / "verify.json").read_text()) if (proj / "results" / "verify.json").exists() else None, layers, said, failed

    def test_a_pass_with_layers_that_fail_on_their_own_tree_fails_names_every_one_and_records_them(self):
        code, out, final, layers, said, failed = self.run_verify(refusals=self.REFUSALS)
        self.assertEqual((code, final["passed"], final["layers"], final["head"]), (1, False, self.REFUSALS, "headsha"))
        for r in self.REFUSALS:
            self.assertIn(r, out)
        self.assertTrue(any(l.startswith("verify FAIL  wall") for l in said), said)
        self.assertNotIn("Unresolved after the fix budget", out)  # nothing a fix round can change: the layers are named, with what to do
        failed.assert_not_called()

    def test_layers_that_pass_leave_the_verdict_alone_and_the_gate_gets_the_main_checkout_and_the_fresh_flag(self):
        code, out, final, layers, *_ = self.run_verify(fresh=True)
        self.assertEqual((code, final["passed"], "layers" in final), (0, True, False))
        self.assertEqual([c.args[0] for c in layers.call_args_list], ["/main"])
        self.assertTrue(layers.call_args.args[2].fresh)

    def test_the_layers_are_not_checked_after_a_failed_round_in_a_partial_run_without_a_stack_or_when_verify_json_turns_them_off(self):
        for name, kw in (("a failed round", {"ok": False}), ("a smoke run", {"left_out": ("e2e",)}), ("review only", {"review_only": True}),
                         ("off", {"cfg": {"layer_checks": False}}), ("no stack", {"cfg": {"main_repo": None}})):
            with self.subTest(name):
                *_, layers, said, failed = self.run_verify(refusals=self.REFUSALS, **kw)
                layers.assert_not_called()

    def test_layer_pass_stands_the_layers_check_only_with_verifys_gate_and_returns_what_it_refused(self):
        def stand(repo, proj, trunk, **kw):
            self.assertEqual((repo, trunk, kw["check_only"]), ("/main", "main", True))
            kw["gate"](repo, proj, ["l1", "l2"], trunk, "/wt")
            return [["l1", "l2"]]
        a = type("A", (), {"fresh": True})()
        with mock.patch.object(fc.fc_core, "current_branch", return_value="main"), mock.patch.object(fc.fc_stack, "register_stack", side_effect=stand), \
                mock.patch.object(fc.fc_layergate, "layer_refusals", return_value=["r1", "r2"]) as refusals:
            self.assertEqual(fc.fc_layergate.layer_pass("/main", Path("/p"), a), ["r1", "r2"])
        self.assertEqual(refusals.call_args.args[1:], (Path("/p"), ["l1", "l2"], "main", "/wt", True))
        self.assertEqual(refusals.call_args.kwargs, {"again": "compose verify"})

    def layer_pass_risk(self, refused, review=True):
        """layer_pass on two standing layers whose gate refuses `refused`, in a project with its review on or off; the fc_prrisk.assess mock."""
        proj = Path(tempfile.mkdtemp()) / "feat"; proj.mkdir()
        (proj / "verify.json").write_text(json.dumps({"review": review}))
        layers = [{"branch": "compose/p-layer-01", "tasks": ["001"]}, {"branch": "compose/p-layer-02", "tasks": ["002"]}]
        def stand(repo, proj, trunk, **kw):
            kw["gate"](repo, proj, layers, trunk, "/wt")
            return [layers]
        with mock.patch.object(fc.fc_core, "current_branch", return_value="main"), mock.patch.object(fc.fc_stack, "register_stack", side_effect=stand), \
                mock.patch.object(fc.fc_layergate, "layer_refusals", return_value=refused), \
                mock.patch.object(fc.fc_tasks, "load_tasks", return_value=[{"id": "001", "kind": "code"}]), mock.patch.object(fc.fc_tasks, "code_tasks", side_effect=lambda ts: ts), \
                mock.patch.object(fc.fc_layergate.fc_prrisk, "assess") as assess:
            self.assertEqual(fc.fc_layergate.layer_pass("/main", proj, type("A", (), {"fresh": True})(), [{"file": "a.py"}]), refused)
        return proj, layers, assess

    def test_layer_pass_has_each_layers_risk_judged_once_every_layer_passes(self):
        proj, layers, assess = self.layer_pass_risk([])
        assess.assert_called_once_with("/main", proj, layers, ["001", "002"], [{"id": "001", "kind": "code"}], [{"file": "a.py"}], True)

    def test_layer_pass_judges_no_risk_for_layers_that_fail_or_a_project_with_its_review_off(self):
        self.layer_pass_risk(["r1"])[2].assert_not_called()
        self.layer_pass_risk([], review=False)[2].assert_not_called()

    def test_a_passing_verify_hands_the_last_rounds_confirmed_findings_to_the_layer_pass(self):
        found = [{"file": "a.py", "severity": "medium", "note": "n"}]
        proj = Path(tempfile.mkdtemp()) / "feat"; proj.mkdir()
        with mock.patch.object(fc.fc_verify, "run_stages", return_value=(True, {"checks": [], "review": {"confirmed": found}}, "")), mock.patch.object(fc_ledger, "verify_record"), \
                mock.patch.object(fc.fc_verify, "verify_failed"), mock.patch.object(fc.fc_linear, "linear_reconcile"), mock.patch.object(fc.fc_core, "say"), \
                mock.patch.object(fc.fc_worktree, "review_base", return_value="main"), mock.patch.object(fc.fc_worktree, "dirty_paths", return_value=set()), mock.patch.object(fc.fc_worktree, "ready_checkout"), \
                mock.patch.object(fc.fc_verify.fc_reroute, "after_round", return_value=([], {})), mock.patch.object(fc.fc_layergate, "layer_pass", return_value=[]) as layers, \
                mock.patch.object(fc.fc_core, "sh", return_value=subprocess.CompletedProcess([], 0, "headsha\n", "")), contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            fc.fc_verify.verify_rounds(Path(tempfile.mkdtemp()), proj, {"main_repo": "/main"}, type("A", (), {"fix": 0, "skip_review": True})(), [], time.time(), ())
        self.assertEqual(layers.call_args.args[3], found)

    def test_layer_pass_says_when_the_layers_did_not_stand_and_fails_nothing(self):
        said = []
        with mock.patch.object(fc.fc_core, "current_branch", return_value="main"), mock.patch.object(fc.fc_stack, "register_stack", return_value=[]), mock.patch.object(fc.fc_core, "say", said.append):
            self.assertEqual(fc.fc_layergate.layer_pass("/main", Path("/p"), type("A", (), {})()), [])
        self.assertEqual(said, ["layers not checked: the layers did not stand (see the line above); a submit stops there too"])


class FixRoundRules(unittest.TestCase):
    """The decisions a verify round makes about the checkout and about the files of its fix, from plain facts."""
    def test_the_checkout_moved_when_the_branch_is_not_the_one_the_stages_started_on(self):
        moved = fc.fc_fixround.checkout_moved
        self.assertFalse(moved("compose/p", "compose/p"))  # a fix commit stays on its branch
        self.assertTrue(moved("compose/p", "main"))
        self.assertTrue(moved("compose/p", ""))  # detached now
        self.assertTrue(moved("", "compose/p"))  # detached when it started
        self.assertFalse(moved("", ""))

    def test_verify_ends_void_with_exit_1_and_records_nothing_when_the_checkout_moved(self):
        proj, said, branches = Path(tempfile.mkdtemp()) / "feat", [], iter(["compose/p", "main", "main"])
        proj.mkdir()
        sh = lambda cmd, cwd, **kw: subprocess.CompletedProcess([], 0, next(branches) + "\n" if cmd[:3] == ["git", "branch", "--show-current"] else "", "")
        with mock.patch.object(fc.fc_verify, "run_stages", return_value=(True, {}, "")), mock.patch.object(fc_ledger, "verify_record") as record, \
                mock.patch.object(fc.fc_core, "say", said.append), mock.patch.object(fc.fc_worktree, "review_base", return_value="main"), \
                mock.patch.object(fc.fc_worktree, "dirty_paths", return_value=set()), mock.patch.object(fc.fc_core, "sh", sh), self.assertRaises(SystemExit) as cm:
            fc.fc_verify.verify_rounds(Path(tempfile.mkdtemp()), proj, {}, type("A", (), {"fix": 1, "skip_review": True})(), [], time.time())
        self.assertEqual(cm.exception.code, 1)
        self.assertEqual([l.split("  ")[0] for l in said], ["verify VOID"])
        record.assert_not_called()
        self.assertFalse((proj / "results" / "verify.json").exists())

    def test_the_agent_wiring_and_blank_entries_are_never_part_of_a_fix(self):
        wiring = fc.fc_worktree.WIRING
        self.assertEqual(fc.fc_fixround.unwired(["b.py", "", "a.py", *wiring, "b.py"]), ["a.py", "b.py"])
        self.assertEqual(fc.fc_fixround.unwired(list(wiring)), [])
        self.assertEqual(fc.fc_fixround.unwired(["sub/.claude/settings.json"]), ["sub/.claude/settings.json"])  # only the repo's own wiring files

    def test_a_rejected_round_restores_what_head_has_and_deletes_what_the_fix_added(self):
        plan = fc.fc_fixround.revert_plan
        self.assertEqual(plan(["b.py", "new.py", "a.py"], {"new.py"}), (["a.py", "b.py"], ["new.py"]))
        self.assertEqual(plan(["a.py"], set()), (["a.py"], []))
        self.assertEqual(plan(["new.py"], {"new.py"}), ([], ["new.py"]))
        self.assertEqual(plan(["a.py"], {"other-untracked.py"}), (["a.py"], []))  # an untracked file the fix did not touch stays
        self.assertEqual(plan([], {"new.py"}), ([], []))


class AdditiveFixVerdict(unittest.TestCase):
    """A fix that only adds code answers a finding when its own tests fail without it and pass with it."""
    state = lambda self, failing=(), unknown=False: {"exit": 1 if failing else 0, "failing": list(failing), "unknown": unknown}

    def test_it_proves_when_a_test_that_failed_without_the_fix_passes_with_it(self):
        proves = fc.fc_gate.fails_without_passes_with
        self.assertTrue(proves({"c": ["t1"]}, {"c": self.state()}, ["c"]))
        self.assertTrue(proves({"c": ["t1", "t2"]}, {"c": self.state(["t2"])}, ["c"]))  # one of them is enough

    def test_it_does_not_prove_when_the_test_still_fails_or_never_failed(self):
        proves = fc.fc_gate.fails_without_passes_with
        self.assertFalse(proves({"c": ["t1"]}, {"c": self.state(["t1"])}, ["c"]))
        self.assertFalse(proves({"c": []}, {"c": self.state()}, ["c"]))  # it passed without the fix too: the test proves nothing

    def test_a_run_with_the_fix_whose_ids_are_unknown_proves_nothing(self):
        self.assertFalse(fc.fc_gate.fails_without_passes_with({"c": ["t1"]}, {"c": self.state(unknown=True)}, ["c"]))

    def test_any_one_check_is_enough(self):
        within = {"a": self.state(["t1"]), "b": self.state()}
        self.assertTrue(fc.fc_gate.fails_without_passes_with({"a": ["t1"], "b": ["t9"]}, within, ["a", "b"]))
        self.assertFalse(fc.fc_gate.fails_without_passes_with({"a": ["t1"], "b": []}, within, ["a", "b"]))

    def test_a_fix_with_no_test_file_or_only_test_files_is_never_proven(self):
        run = mock.Mock()
        for fixed in (["a.py"], ["tests/test_a.py"], []):
            self.assertFalse(fc.fc_gate.new_tests_prove(run, Path("/x"), fixed, ["cmd"]), fixed)
        self.assertFalse(fc.fc_gate.new_tests_prove(run, Path("/x"), ["a.py", "tests/test_a.py"], []))  # no check prints ids
        run.assert_not_called()


import fc_load  # noqa: E402

SUITE, SCOPED, E2E = "python3 -m unittest discover -s tests", "python3 -m unittest tests/test_a.py", [{"name": "x"}]


class VerifyLoadWait(unittest.TestCase):
    def stages(self, cfg, force=None, **flags):
        log, runs, say = [], [], mock.Mock()

        @contextlib.contextmanager
        def slot(say, quick=False):
            log.append(("slot", quick)); yield "7"; log.append(("free",))

        def run(cmd, cwd=None, env=None, timeout=None):
            runs.append(cmd); log.append(("run", cmd[-1], env.get("COMPOSE_TEST_SLOT")))
            bad = cmd[-1] == "make bad" and len(runs) == 1  # the first run fails with a tool error: one retry
            return mock.Mock(returncode=int(bad), stdout="command not found" if bad else "", stderr="")
        a = type("A", (), {"skip_e2e": False, "skip_review": True, **flags, **({} if force is None else {"force": force})})()
        with mock.patch.object(fc_load, "wait", side_effect=lambda say, force=False: log.append(("wait", say, force))), \
                mock.patch.object(fc.fc_proc, "slot", slot), mock.patch.object(fc.fc_proc, "run_limited", run), \
                mock.patch.object(fc.fc_verify, "e2e_stage", side_effect=lambda *x, **k: log.append(("e2e",)) or True), \
                mock.patch.object(fc.fc_herdr, "herdr_verify_panes"), mock.patch.object(fc.fc_herdr, "herdr_stage"), \
                mock.patch.object(fc.fc_herdr, "herdr_space"), mock.patch.object(fc.fc_core, "say", say), mock.patch.object(fc.fc_green, "tree_of", return_value=""), \
                contextlib.redirect_stdout(io.StringIO()):
            fc.fc_verify.run_stages(Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()), cfg, a)
        return log, say

    def test_checks_wait_then_each_check_runs_in_its_own_slot_with_it_in_the_env(self):
        log, say = self.stages({"checks": [SUITE, SCOPED]})
        self.assertEqual(log, [("wait", say, False), ("slot", False), ("run", SUITE, "7"), ("free",), ("slot", True), ("run", SCOPED, "7"), ("free",)])

    def test_the_retry_runs_in_the_same_slot_with_it_in_the_env(self):
        log, say = self.stages({"checks": ["make bad"]})
        self.assertEqual(log, [("wait", say, False), ("slot", True), ("run", "make bad", "7"), ("run", "make bad", "7"), ("free",)])

    def test_e2e_waits_before_it_is_submitted_and_after_the_checks_stage(self):
        self.assertEqual([e[0] for e in self.stages({"checks": [SCOPED], "e2e": E2E})[0]], ["wait", "slot", "run", "free", "wait", "e2e"])
        self.assertEqual([e[0] for e in self.stages({"e2e": E2E})[0]], ["wait", "e2e"])


class TopBranchHeldElsewhere(unittest.TestCase):
    """#524: the stack top checked out in another worktree made verify and prove end in git's `already used by worktree` traceback."""
    HELD = "branch compose/p-002 is checked out at /scratch/a b; free it (git -C '/scratch/a b' checkout --detach, or git worktree remove '/scratch/a b')"

    def stand(self, root, *a):
        said, calls = [], []
        def sh(cmd, *x, **k):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(fc.fc_worktree, "stack_order", return_value=["compose/p-001", "compose/p-002"]), mock.patch.object(fc.fc_worktree, "stack_worktree", return_value=Path("/stackroot")), \
             mock.patch.object(fc.fc_worktree, "task_prefix", return_value="compose/p-"), mock.patch.object(fc.fc_worktree, "branch_holder", return_value="/scratch/a b") as holder, \
             mock.patch.object(fc.fc_layers, "linearize", return_value=["compose/p-001", "compose/p-002"]), mock.patch.object(fc.fc_layers, "STACK_STOP", ""), \
             mock.patch.object(fc.fc_verify.fc_stackhold, "stack_hold"), mock.patch.object(fc.fc_core, "current_branch", return_value="main"), mock.patch.object(fc.fc_core, "sh", sh), \
             mock.patch.object(fc.fc_core, "say", said.append), mock.patch.object(fc.fc_worktree, "ready_checkout") as ready, self.assertRaises(SystemExit) as cm:
            root(*a)
        self.assertEqual(holder.call_args.args, (Path("/repo"), "compose/p-002", Path("/stackroot")))
        self.assertNotIn(["git", "checkout", "-q", "compose/p-002"], calls)  # never tried, so never a traceback
        self.assertFalse(any("--detach" in c or "remove" in c for c in calls))  # the other worktree is left as it is
        ready.assert_not_called()
        return cm.exception.code, said

    def test_verify_stops_before_any_stage_naming_the_branch_and_the_worktree_that_holds_it(self):
        code, said = self.stand(fc.fc_verify.verify_root, Path("/repo"), Path("/repo/.compose/p"), {})
        self.assertEqual((code, said), (1, [f"verify FAIL  nothing verified or recorded: {self.HELD} and run verify again"]))

    def test_prove_below_a_task_stops_the_same_way(self):
        with mock.patch.object(fc.fc_prove.fc_tasks, "load_tasks", return_value=[{"id": "001"}, {"id": "002"}, {"id": "003"}]), \
             mock.patch.object(fc.fc_prove.fc_tasks, "code_tasks", side_effect=lambda t: t), mock.patch.object(fc.fc_worktree, "layer_order", return_value=["001", "002", "003"]):
            code, _ = self.stand(fc.fc_prove.prove_root, Path("/repo"), Path("/repo/.compose/p"), {}, "003")
        self.assertEqual(code, f"prove FAIL  nothing proved or recorded: {self.HELD} and run prove again")
