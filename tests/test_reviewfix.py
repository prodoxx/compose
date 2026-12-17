import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, subprocess, tempfile, unittest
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
                  mock.patch.object(fc.fc_implement.fc_attempt, "fast_route", return_value=False), mock.patch.object(fc.fc_libapi, "section", section),
                  mock.patch.object(fc.fc_core, "say"), mock.patch.object(fc.fc_implement, "run_test", return_value=subprocess.CompletedProcess("t", 0, "", ""))):
            p.start(); self.addCleanup(p.stop)
        self.task = {"id": "004", "title": "T", "files": ["a.js"], "protected": ["a.test.js"], "model": "m", "body": "Do the thing.", "test": "t"}

    def run_task(self):
        return fc.fc_implement.run_task(self.repo, self.proj, dict(self.task), 1)

    def test_a_pending_review_fix_keeps_the_branch_and_adds_the_comments_to_the_brief(self):
        (self.proj / "results" / "004.review.md").write_text("rename x to y")
        with mock.patch.object(fc.fc_worktree, "replace_branch", side_effect=AssertionError("the branch was replaced")), self.assertRaises(Built):
            self.run_task()  # finished and green on the tip, and still given its turn
        self.assertTrue(self.words[0].startswith("Do the thing.\n\n## Review comments to fix\nrename x to y"))
        self.assertIn(["git", "checkout", "-q", "-b", "fast/p/004", "tip004"], self.cmds)  # from the branch tip, not its lower layer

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
            fc.fc_implement.fc_reviewfix.hand(self.repo, self.proj, "004")
        cmd, kw = popen.call_args.args[0], popen.call_args.kwargs
        self.assertEqual(cmd[1:2] and cmd[-8:], ["run", "--repo", str(self.repo), "--project", "p", "--only", "004", "--redo"])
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
