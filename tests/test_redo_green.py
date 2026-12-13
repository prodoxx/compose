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
    """Raised where the implementer's first turn would start: the red-first check let the task through."""


class RedoGreenOnBase(unittest.TestCase):
    """`--redo` of a passed dependency task: the clone sits inside the project worktree, so a package the adopted install left in the
    worktree's node_modules is found from the clone too, and the red-first test passes on a base that lacks the dependency (#536)."""
    def sh(self, cmd, cwd=None, check=True, **k):  # a git that knows the branches and the refs compose keeps
        out = ""
        if cmd[:3] == ["git", "rev-parse", "--verify"]:
            out = self.branches.get(cmd[-1], "")
        elif cmd[:3] == ["git", "update-ref", "-d"]:
            self.refs.discard(cmd[3])
        elif cmd[:2] == ["git", "update-ref"]:
            self.refs.add(cmd[2])
        elif cmd[:3] == ["git", "branch", "-D"]:
            self.branches.pop(cmd[3], None)
        elif len(cmd) == 4 and cmd[:2] == ["git", "branch"]:
            self.branches[cmd[2]] = cmd[3]
        return subprocess.CompletedProcess(cmd, 0, out, "")

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {**ENV, "COMPOSE_REDO": "1"}); self.env.start(); self.addCleanup(self.env.stop)
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.proj = self.repo / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        self.branches, self.refs, self.tip = {"fast/p/001": "abc123"}, set(), "abc123"
        self.old = {"id": "001", "status": "passed", "branch": "fast/p/001"}
        (self.proj / "results" / "001.json").write_text(json.dumps(self.old))
        self.installs = ["node_modules"]  # what adopt_installs left in the project worktree
        for p in (mock.patch.object(fc.fc_core, "sh", self.sh), mock.patch.object(fc.fc_worktree, "task_prefix", return_value="fast/p/"),
                  mock.patch.object(fc.fc_worktree, "dep_dirs", lambda wt: self.installs), mock.patch.object(fc.fc_worktree, "ready_checkout"),
                  mock.patch.object(fc.fc_implement, "task_base", return_value=("HEAD", "def456")), mock.patch.object(fc.fc_implement.fc_pause, "clear_clone"),
                  mock.patch.object(fc.fc_implement.fc_pause, "carry_over", side_effect=Built), mock.patch.object(fc.fc_implement.fc_attempt, "fast_route", return_value=False),
                  mock.patch.object(fc.fc_core, "say"), mock.patch.object(fc.fc_implement, "run_test", return_value=subprocess.CompletedProcess("t", 0, "", ""))):  # the red-first run passes on the base
            p.start(); self.addCleanup(p.stop)
        self.task = {"id": "001", "title": "Dep", "files": ["package.json", "bun.lock"], "protected": ["pkg.test.js"], "model": "m", "body": "", "test": "t"}

    def run_task(self):
        return fc.fc_implement.run_task(self.repo, self.proj, self.task, 1)

    def test_a_lockfile_task_with_installs_above_its_clone_is_built_not_called_green(self):
        with self.assertRaises(Built):
            self.run_task()  # the base run found the package through the project worktree's node_modules: no proof
        self.assertEqual(self.branches, {})  # the old layer goes: the rebuild stands in for it
        self.installs, self.branches["fast/p/001"] = [], self.tip
        self.assertEqual(self.run_task()["status"], "passed")  # no installs above: the green is real, and a redo gives the layer back
        self.assertEqual(self.branches, {"fast/p/001": self.tip})

    def test_a_redo_that_builds_nothing_gives_the_branch_back_and_keeps_the_passed_result(self):
        self.task["files"] = ["pkg.js"]  # no lockfile: the base run is trusted, and it is green
        self.assertEqual(self.run_task()["status"], "passed")
        self.assertEqual(json.loads((self.proj / "results" / "001.json").read_text()), self.old)
        self.assertEqual(self.branches, {"fast/p/001": self.tip})
        self.assertEqual(self.refs, set())

    def test_a_stack_run_that_set_the_branch_aside_first_gets_it_back_too(self):
        self.task["files"] = ["pkg.js"]
        fc.fc_worktree.replace_branch(self.repo, self.proj, "fast/p/001")  # what run does before it linearizes the chain
        self.assertEqual(self.branches, {})
        with mock.patch.object(fc.fc_worktree, "replaced_tips", return_value=[("fast/p/001", self.tip)]):
            self.run_task()
        self.assertEqual(self.branches, {"fast/p/001": self.tip})

    def test_a_broken_base_redo_gives_the_branch_back(self):
        self.task["files"] = ["pkg.js"]
        with mock.patch.object(fc.fc_implement, "run_test", return_value=subprocess.CompletedProcess("t", 1, "", "")), \
             mock.patch.object(fc.fc_implement.fc_attempt, "fast_route", return_value=True), mock.patch.object(fc.fc_implement.fc_fast, "broken_base", return_value={"status": "broken_base"}):
            self.assertEqual(self.run_task()["status"], "broken_base")
        self.assertEqual(self.branches, {"fast/p/001": self.tip})

    def test_a_first_build_that_is_green_still_ends_already_green(self):
        self.branches.clear(); (self.proj / "results" / "001.json").unlink()
        self.task["files"] = ["pkg.js"]
        self.assertEqual(self.run_task()["status"], "already_green")
        self.assertEqual(self.branches, {})

    def test_a_check_only_task_whose_check_passes_on_head_still_gets_its_turn(self):
        self.branches.clear(); (self.proj / "results" / "001.json").unlink()
        self.task["files"], self.task["protected"] = ["pkg.js"], []
        for flow in ("check-only", None):  # a task with no cached route, or none pinned, is the default check-only too
            with mock.patch.object(fc.fc_implement.fc_fast, "workflow", return_value=flow), self.assertRaises(Built):  # #561: it ended already_green with 0 attempts
                self.run_task()
            self.branches.clear()

    def test_a_check_only_redo_is_built_and_a_protected_test_still_has_to_be_red_first(self):
        self.task["files"], self.task["protected"] = ["pkg.js"], []
        with self.assertRaises(Built):
            self.run_task()
        self.task["protected"] = ["pkg.test.js"]
        self.branches["fast/p/001"] = self.tip
        self.assertEqual(self.run_task()["status"], "passed")  # a protected test that passes on HEAD is vacuous: the redo builds nothing


if __name__ == "__main__":
    unittest.main()
