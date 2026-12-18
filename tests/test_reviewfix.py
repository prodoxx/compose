import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, json, os, subprocess, tempfile, unittest
from pathlib import Path
from unittest import mock
import sys
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)

ENV = {"HERDR_ENV": "", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


class Built(Exception):
    """Raised where the implementer's prompt is built: the attempt got through its start."""


class ReviewFix(unittest.TestCase):
    def sh(self, cmd, cwd=None, check=True, **k):
        self.cmds.append(cmd)
        out = self.branches.get(cmd[-1], "") if cmd[:3] == ["git", "rev-parse", "--verify"] else ""
        if cmd[:3] == ["git", "branch", "-D"]:
            self.branches.pop(cmd[3], None)
        return subprocess.CompletedProcess(cmd, 0, out, "")

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {**ENV}); self.env.start(); self.addCleanup(self.env.stop)
        os.environ.pop("COMPOSE_REDO", None)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.proj = self.repo / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        self.cmds, self.words, self.branches = [], [], {"fast/p/004": "tip004"}
        (self.proj / "results" / "004.json").write_text(json.dumps({"id": "004", "status": "passed", "branch": "fast/p/004"}))
        def section(wt, files, words):
            self.words.append(words)
            raise Built
        for p in (mock.patch.object(fc.fc_core, "sh", self.sh), mock.patch.object(fc.fc_worktree, "task_prefix", return_value="fast/p/"),
                  mock.patch.object(fc.fc_worktree, "ready_checkout"), mock.patch.object(fc.fc_implement, "task_base", return_value=("HEAD", "base1")),
                  mock.patch.object(fc.fc_implement.fc_pause, "clear_clone"), mock.patch.object(fc.fc_implement.fc_pause, "carry_over", return_value=[]),
                  mock.patch.object(fc.fc_libapi, "section", section),
                  mock.patch.object(fc.fc_core, "say"), mock.patch.object(fc.fc_implement, "run_test", return_value=subprocess.CompletedProcess("t", 0, "", ""))):
            p.start(); self.addCleanup(p.stop)
        self.task = {"id": "004", "title": "T", "files": ["a.js"], "protected": ["a.test.js"], "model": "m", "body": "Do the thing.", "test": "t"}

    def run_task(self):
        return fc.fc_implement.run_task(self.repo, self.proj, dict(self.task), 1)

    def test_a_pending_review_fix_keeps_the_branch_and_adds_the_comments_to_the_brief(self):
        (self.proj / "results" / "004.review.md").write_text("rename x to y")
        with mock.patch.object(fc.fc_worktree, "replace_branch", side_effect=AssertionError("the branch was replaced")), self.assertRaises(Built):
            self.run_task()  # finished and green on the tip, and still given its turn: a review fix is never ended already_green
        self.assertTrue(self.words[0].startswith("Do the thing.\n\n## Review comments to fix\nrename x to y"))
        self.assertIn(["git", "checkout", "-q", "-b", "fast/p/004", "tip004"], self.cmds)  # from the branch tip, not its lower layer

    def test_a_review_fix_proves_itself_as_a_fix_then_regression_test_and_a_done_task_is_not_reopened(self):
        fast = fc.fc_implement.fc_fast.workflow
        self.assertIsNone(fast(self.proj, self.task))
        (self.proj / "results" / "004.review.md").write_text("fix")
        self.assertEqual(fast(self.proj, self.task), "fix-then-regression-test")  # the regression test must fail on the tip and pass after the fix
        self.assertTrue(fc.fc_implement.fc_attempt.fast_route("", False, lambda: fast(self.proj, self.task)))
        with mock.patch.object(fc.fc_worktree, "replace_branch", side_effect=AssertionError("replaced")):  # Done on Linear still stops it: the stored result comes back, no attempt
            self.assertEqual(fc.fc_implement.run_task(self.repo, self.proj, {**self.task, "linear_state": "Done"}, 1)["status"], "passed")
        self.assertEqual(self.words, [])

    def test_a_review_fix_whose_turn_changed_nothing_ends_failed_and_keeps_the_comments(self):
        (self.proj / "results" / "004.review.md").write_text("rename x")
        result = self.quiet_run()
        self.assertEqual(result["status"], "failed")
        self.assertIn({"error": "the review fix changed nothing"}, result["log"])
        self.assertEqual(fc.fc_implement.fc_reviewfix.pending(self.proj, "004"), "rename x")

    def quiet_run(self):
        """run_task through a whole attempt whose implementer turn passes, everything around it quiet."""
        impl = fc.fc_implement
        self.task["files"] = ["a.js"]
        quiet = [(impl.fc_libapi, "section", ""), (impl.fc_trailpack, "trail_pack", ""), (impl.fc_reads, "resolve", ([], [])), (impl.fc_reads, "grounding", ([], "")),
                 (impl.fc_readguard, "installers", []), (impl.fc_readguard, "refused", 0), (impl.fc_figma, "code_nodes", []), (impl.fc_core, "digests", {}),
                 (impl.fc_green, "tree_of", "sha"), (impl.fc_green, "taken", ""), (impl.fc_gate, "branch_budget", (0, [], [])), (impl.fc_gate, "after_checks", []),
                 (impl.fc_worktree, "dirty_paths", []), (impl.fc_worktree, "names_lockfile", False), (impl.fc_retro, "record", {}), (impl.fc_proc, "task_paused", False),
                 (impl.fc_pause, "ends_paused", False), (impl.fc_tasks, "load_tasks", []), (impl, "implementer", ("s", "done", 1, {"cost": 0.0, "tokens_in": 0, "tokens_out": 0}))]
        with contextlib.ExitStack() as stack:
            for mod, name, value in quiet:
                stack.enter_context(mock.patch.object(mod, name, return_value=value))
            for mod, name in ((impl.fc_readguard, "write_guard"), (impl.fc_green, "record"), (impl.fc_linear, "linear_event"), (impl.fc_fleet, "label")):
                stack.enter_context(mock.patch.object(mod, name))
            return self.run_task()

    def test_a_review_fix_whose_branch_moved_under_it_lands_on_the_new_tip_or_ends_failed(self):
        rf, calls, rc = fc.fc_implement.fc_reviewfix, [], {"rebase": 1}
        def sh(cmd, cwd=None, check=True, **k):
            calls.append(cmd)
            out = {"rev-parse": "tip2\n"}.get(cmd[1], "")
            return subprocess.CompletedProcess(cmd, rc.get(cmd[1], 0) if cmd[1:3] != ["rebase", "--abort"] else 0, out, "")
        with mock.patch.object(fc.fc_core, "sh", sh):
            self.assertIsNone(rf.onto_tip("repo", "wt", "fast/p/004", "tip2"))  # the tip it started from: nothing to move
            self.assertEqual([c[1] for c in calls], ["rev-parse"])
            self.assertIn("moved under it", rf.onto_tip("repo", "wt", "fast/p/004", "tip1"))  # a lower fix rebased it and the fix conflicts
            self.assertIn(["git", "rebase", "-q", "--onto", "tip2", "tip1"], calls)
            self.assertEqual(calls[-1], ["git", "rebase", "--abort"])
            rc["rebase"] = 0
            self.assertIsNone(rf.onto_tip("repo", "wt", "fast/p/004", "tip1"))  # its commits now sit on the new tip: the fetch fast-forwards
        (self.proj / "results" / "004.review.md").write_text("rename x")
        with mock.patch.object(rf, "changed_nothing", return_value=False), mock.patch.object(rf, "onto_tip", return_value="the fix does not apply on fast/p/004's tip, which moved under it"):
            result = self.quiet_run()
        self.assertEqual(result["status"], "failed")
        self.assertIn({"error": "the fix does not apply on fast/p/004's tip, which moved under it"}, result["log"])
        self.assertFalse([c for c in self.cmds if c[:2] == ["git", "fetch"]])  # the moved branch is left as it is

    def test_a_review_fix_waits_on_a_side_ref_and_never_touches_the_task_branch_before_its_proof(self):
        (self.proj / "results" / "004.review.md").write_text("rename x")
        rf = fc.fc_implement.fc_reviewfix
        with mock.patch.object(rf, "changed_nothing", return_value=False), mock.patch.object(rf, "onto_tip", return_value=None):
            result = self.quiet_run()
        ref = "refs/compose/p/review/004"
        self.assertEqual((result["status"], result["land"]), ("unproven", ref))
        fetches = [c for c in self.cmds if c[:2] == ["git", "fetch"]]
        self.assertEqual([c[-1] for c in fetches], [f"+fast/p/004:{ref}"])  # fc_regproof.prove moves it onto fast/p/004 once the test is proven

    def test_abandon_restores_the_result_before_it_archives_the_comments_so_a_kill_in_between_loses_nothing(self):
        rf, r = fc.fc_implement.fc_reviewfix, self.proj / "results"
        rf.add(self.proj, "004", "fix")
        (r / "004.json").write_text(json.dumps({"id": "004", "status": "failed"}))
        with mock.patch.object(Path, "rename", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            rf.abandon(self.proj, "004")  # killed at the last step
        self.assertEqual(fc.fc_tasks.result_status(self.proj, "004"), "passed")
        self.assertEqual(rf.pending(self.proj, "004"), "fix")
        rf.abandon(self.proj, "004")  # the watcher's next poll runs it again
        self.assertEqual((fc.fc_tasks.result_status(self.proj, "004"), rf.pending(self.proj, "004")), ("passed", ""))
        self.assertEqual(len(list(r.glob("004.review.*.escalated.md"))), 1)

    def test_a_fix_that_changed_nothing_is_told_so(self):
        out = {("git", "diff"): "", ("git", "ls-files"): ""}
        sh = lambda cmd, cwd=None, check=True, **k: subprocess.CompletedProcess(cmd, 0, out.get(tuple(cmd[:2]), ""), "")
        with mock.patch.object(fc.fc_core, "sh", sh):
            self.assertTrue(fc.fc_implement.fc_reviewfix.changed_nothing("wt", "tip"))
            out[("git", "ls-files")] = "tests/new.test.js\n"  # an added test is a change
            self.assertFalse(fc.fc_implement.fc_reviewfix.changed_nothing("wt", "tip"))
            out[("git", "ls-files")], out[("git", "diff")] = "", "a.js\n"
            self.assertFalse(fc.fc_implement.fc_reviewfix.changed_nothing("wt", "tip"))

    def test_without_a_review_fix_a_redo_replaces_the_branch_as_before(self):
        os.environ["COMPOSE_REDO"] = "1"
        with mock.patch.object(fc.fc_worktree, "replace_branch", return_value="") as rb, mock.patch.object(fc.fc_implement, "run_test", return_value=subprocess.CompletedProcess("t", 1, "", "")), self.assertRaises(Built):
            self.run_task()
        rb.assert_called_once()
        self.assertNotIn("Review comments", self.words[0])
        self.assertIn(["git", "checkout", "-q", "-b", "fast/p/004", "base1"], self.cmds)

    def test_a_stack_run_keeps_the_branch_of_a_task_with_a_review_fix(self):
        (self.proj / "results" / "004.json").write_text(json.dumps({"id": "004", "status": "failed"}))
        (self.proj / "results" / "004.review.md").write_text("fix")
        replaced = []
        tasks = [{"id": t, "title": t, "after": "", "files": [], "protected": [], "test": "true", "model": "m", "body": ""} for t in ("004", "005")]
        with mock.patch.object(fc.fc_worktree, "replace_branch", side_effect=lambda r, p, b: replaced.append(b) or ""), \
             mock.patch.object(fc.fc_worktree, "task_branch", lambda r, p, t: f"fast/p/{t}"), mock.patch.object(fc.fc_worktree, "stack_order", return_value=["x"]), \
             mock.patch.object(fc.fc_worktree, "stack_worktree"), mock.patch.object(fc.fc_core, "current_branch", return_value="trunk"), \
             mock.patch.object(fc.fc_run, "preflight", lambda m: None), mock.patch.object(fc.fc_run, "move_behind_stack"), \
             mock.patch.object(fc.fc_blockers, "released", return_value=({}, {})), mock.patch.object(fc.fc_run.fc_earlypush, "Pusher"), \
             mock.patch.object(fc.fc_run.fc_layers, "linearize", side_effect=Built), self.assertRaises(Built):
            fc.fc_run.run_tasks(self.repo, self.proj, tasks, mock.Mock(trunk="trunk", attempts=1, parallel=1, no_stack=False))
        self.assertEqual(replaced, ["fast/p/005"])  # 004 would have been replaced too: its last result did not pass

    def test_a_fix_is_started_detached_with_its_log_and_a_live_run_takes_it_from_that_command(self):
        with mock.patch.object(fc.fc_implement.fc_reviewfix.subprocess, "Popen") as popen, mock.patch.object(fc.fc_core, "say"):
            fc.fc_implement.fc_reviewfix.hand(self.repo, self.proj, ["004"])
            fc.fc_implement.fc_reviewfix.hand(self.repo, self.proj, ["004", "005"])
        self.assertEqual(popen.call_count, 2)
        self.assertEqual(popen.call_args_list[1].args[0][-2:], ["004,005", "--redo"])
        popen.call_args = popen.call_args_list[0]
        cmd, kw = popen.call_args.args[0], popen.call_args.kwargs
        self.assertEqual(cmd[-8:], ["run", "--repo", str(self.repo), "--project", "p", "--only", "004", "--redo"])
        self.assertTrue(cmd[1].endswith("compose.py"))
        self.assertTrue(kw["start_new_session"] and kw["stdin"] == subprocess.DEVNULL and kw["stderr"] == subprocess.STDOUT)
        self.assertEqual(Path(kw["stdout"].name), self.proj / "results" / "reviewfix-004.log")

    def test_a_review_fix_is_queued_on_a_live_run_even_though_the_task_passed_there(self):
        (self.proj / "results" / "run.json").write_text(json.dumps({"pid": os.getpid() + 1, "closed": False, "reads_queue": True, "open": [], "tasks": ["004"]}))
        (self.proj / "results" / "004.review.md").write_text("fix")
        m = {**self.task, "id": "004"}
        with mock.patch.object(fc.fc_tasks, "pid_alive", return_value=True), mock.patch.object(fc.fc_run, "preflight"), mock.patch.object(fc.fc_core, "say"):
            fc.fc_run.queue_tasks(self.proj, [m])
        self.assertTrue((self.proj / "results" / "run-queue" / "004.json").exists())

    def regress(self, proven):
        res = {"id": "004", "title": "t", "status": "unproven", "attempts": 1, "seconds": 0.0, "cost": 0.0, "branch": "fast/p/004", "log": []}
        (self.proj / "results" / "004.review.md").write_text("fix")
        import fc_regress, fc_regproof, fc_regwriter
        proof = {"commit": "abc1234", "command": "true", "paths": ["t.js"], "proven": proven, "base": ("fail_expected", True), "tip_exit": 0 if proven else 1, "base_output": ""}
        with mock.patch.object(fc_regwriter, "start_writer"), mock.patch.object(fc_regwriter, "wait_ready", return_value=("abc1234", "true")), mock.patch.object(fc_regproof, "prove", return_value=proof), \
             mock.patch.object(fc_regproof, "record_proof", return_value=True), mock.patch.object(fc_regress, "pin_test"), mock.patch.object(fc_regress, "end_writer"), mock.patch.object(fc.fc_linear, "linear_event"):
            return fc_regress.regress(self.repo, self.proj, {"id": "004", "title": "t", "body": ""}, res)

    def test_the_comments_are_archived_when_the_fixs_regression_test_is_proven_and_stay_when_it_is_not(self):
        self.assertEqual(self.regress(False)["status"], "unproven")
        self.assertEqual(fc.fc_implement.fc_reviewfix.pending(self.proj, "004"), "fix")
        self.assertEqual(self.regress(True)["status"], "passed")
        self.assertEqual(fc.fc_implement.fc_reviewfix.pending(self.proj, "004"), "")

    def test_a_task_that_passed_in_the_live_run_is_adopted_again_while_its_review_file_exists(self):
        import fc_ledger, fc_costevent
        started, proj = [], self.proj
        def run_task(repo, proj, task, attempts):
            started.append(task["id"])
            if len(started) == 1:  # the watcher writes the comments and `run --only 004 --redo` hands the task over while the run goes on
                (proj / "results" / "004.review.md").write_text("fix")
                (proj / "results" / "run-queue").mkdir(exist_ok=True)
                fc.fc_core.atomic_write(proj / "results" / "run-queue" / "004.json", json.dumps({**task, "id": "004"}))
            else:
                fc.fc_implement.fc_reviewfix.done(proj, "004")
            return {"id": "004", "title": "t", "status": "passed", "attempts": 1, "seconds": 0.0, "cost": 0.0, "branch": "b", "log": []}
        tasks = [{**self.task, "id": "004", "after": ""}]
        with mock.patch.object(fc.fc_core, "say"), mock.patch.object(fc.fc_run, "preflight", lambda m: None), mock.patch.object(fc.fc_run, "move_behind_stack"), mock.patch.object(fc.fc_herdr, "herdr_space", lambda p: None), \
             mock.patch.object(fc.fc_run, "triage", lambda *x: None), mock.patch.object(fc.fc_run, "reflect_task"), mock.patch.object(fc.fc_linear, "linear_reconcile"), mock.patch.object(fc.fc_implement, "run_task", run_task), \
             mock.patch.object(fc.fc_implement.fc_fast, "run_events", return_value=[]), mock.patch.object(fc_costevent, "run_event", return_value=None), mock.patch.object(fc_ledger, "record_task"), mock.patch.object(fc.fc_run, "QUEUE_POLL", 0.05), \
             mock.patch("builtins.print"), self.assertRaises(SystemExit):
            fc.fc_run.run_tasks(self.repo, self.proj, tasks, mock.Mock(trunk="trunk", attempts=1, parallel=1, no_stack=True, redo=False))
        self.assertEqual(started, ["004", "004"])

    def test_a_submitted_task_keeps_its_layer_while_its_review_fix_is_in_flight_and_after_it_failed(self):
        rf, stack = fc.fc_implement.fc_reviewfix, fc.fc_stack
        for t in ("004", "005"):
            (self.proj / "results" / f"{t}.json").write_text(json.dumps({"id": t, "status": "passed", "branch": f"fast/p/{t}"}))
            rf.add(self.proj, t, "fix")  # the watcher hands both
        (self.proj / "results" / "004.json").write_text(json.dumps({"id": "004", "status": "unproven"}))  # in flight: the proof runs
        (self.proj / "results" / "005.json").write_text(json.dumps({"id": "005", "status": "failed"}))  # ended without passing
        statuses = {t: stack.submit_status(self.proj, t) for t in ("004", "005")}
        self.assertEqual(stack.held_tasks(["004", "005"], statuses, set()), [])
        self.assertEqual(rf.abandon(self.proj, "005"), None)  # the watcher escalates the failed fix
        self.assertEqual(stack.submit_status(self.proj, "005"), "passed")  # its last passed result is back
        self.assertEqual(fc.fc_tasks.result_status(self.proj, "005"), "passed")
        self.assertEqual(json.loads((self.proj / "results" / "005.review-result.json").read_text())["status"], "failed")
        self.assertEqual(rf.pending(self.proj, "005"), "")
        self.assertEqual(len(list((self.proj / "results").glob("005.review.*.escalated.md"))), 1)

    def test_an_abandoned_fix_that_passed_keeps_its_result(self):
        rf = fc.fc_implement.fc_reviewfix
        rf.add(self.proj, "004", "fix")
        (self.proj / "results" / "004.json").write_text(json.dumps({"id": "004", "status": "passed", "branch": "new"}))
        rf.abandon(self.proj, "004")
        self.assertEqual(json.loads((self.proj / "results" / "004.json").read_text())["branch"], "new")
        self.assertFalse((self.proj / "results" / "004.passed.json").exists())

    def test_the_comments_are_archived_once_the_fix_passes(self):
        f = self.proj / "results" / "004.review.md"
        f.write_text("fix")
        self.assertEqual(fc.fc_implement.fc_reviewfix.pending(self.proj, "004"), "fix")
        fc.fc_implement.fc_reviewfix.done(self.proj, "004")
        self.assertEqual(fc.fc_implement.fc_reviewfix.pending(self.proj, "004"), "")
        self.assertEqual(len(list((self.proj / "results").glob("004.review.*.md"))), 1)
        fc.fc_implement.fc_reviewfix.done(self.proj, "004")  # nothing pending: nothing to move


if __name__ == "__main__":
    unittest.main()
