import hermetic  # first: no test sees the real home
import json, os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""
from layers_kit import fc
from drift_kit import Git
D = fc.fc_stack.fc_drift
REPO = Path("/repo")


def graph(own=False):
    """origin/main moved two commits past the project branch; task 002 was rebuilt on it, task 001 was cut on the project branch."""
    return Git({"A": {}, "M1": {"parents": ["A"]}, "M2": {"parents": ["M1"]}, "G": {"parents": ["A"]}, "T1": {"parents": ["G" if own else "A"]},
                "T2": {"parents": ["M2"]}},
               {"origin/main": "M2", "main": "A", "compose/p": "G" if own else "A", "compose/p-001": "T1", "compose/p-002": "T2"}, on="compose/p")


class OneBase(unittest.TestCase):
    """#537: the chain rebases onto the project branch and the layers are cut on origin/main, so a task rebuilt on origin/main would have
    its commits copied as its own and then conflict in the layers."""
    ORDER = ["compose/p-001", "compose/p-002"]

    def setUp(self):
        self.said = []
        for p in (mock.patch.object(fc.fc_core, "say", self.said.append),):
            p.start(); self.addCleanup(p.stop)

    def test_a_task_on_a_newer_base_moves_a_project_branch_that_is_only_behind_it(self):
        git = graph().patched(self, fc.fc_core)
        self.assertEqual(D.on_newer_base(REPO, "compose/p", "origin/main", self.ORDER), ["compose/p-002"])
        self.assertEqual(D.one_base(REPO, "compose/p", "origin/main", self.ORDER), "")
        self.assertEqual(git.refs["compose/p"], "M2")
        self.assertIn(["reset", "-q", "--keep", "origin/main"], git.calls)
        self.assertEqual(D.on_newer_base(REPO, "compose/p", "origin/main", self.ORDER), [])
        self.assertTrue(self.said[0].startswith("stack  moved  compose/p onto origin/main"), self.said)

    def test_a_project_branch_with_commits_of_its_own_stops_with_the_rebase_command_and_nothing_moves(self):
        git = graph(own=True).patched(self, fc.fc_core)
        why = D.one_base(REPO, "compose/p", "origin/main", self.ORDER)
        self.assertIn("compose/p-002 stand on origin/main, which compose/p lacks, and compose/p has commits of its own", why)
        self.assertIn("nothing was changed. Rebase compose/p onto origin/main (`git -C /repo rebase origin/main`)", why)
        self.assertEqual((git.refs["compose/p"], [c for c in git.calls if c[0] in ("reset", "update-ref") or c[:2] == ["branch", "-f"]]), ("G", []))

    def test_a_branch_git_will_not_move_stops_with_the_command(self):
        git = graph().patched(self, fc.fc_core)
        git.refuse.add("reset")
        why = D.one_base(REPO, "compose/p", "origin/main", self.ORDER)
        self.assertIn("cannot move onto it (git said no)", why)
        self.assertIn("git -C /repo reset --keep origin/main", why)

    def test_tasks_cut_on_the_project_branch_leave_everything_as_it_is(self):
        git = graph().patched(self, fc.fc_core)
        self.assertEqual(D.one_base(REPO, "compose/p", "origin/main", ["compose/p-001"]), "")
        self.assertEqual(([c for c in git.calls if c[0] in ("reset", "update-ref") or c[:2] == ["branch", "-f"]], self.said), ([], []))

    def test_a_project_branch_not_checked_out_is_moved_as_a_branch(self):
        git = graph().patched(self, fc.fc_core)
        git.on = "elsewhere"
        self.assertEqual(D.one_base(REPO, "compose/p", "origin/main", self.ORDER), "")
        self.assertEqual((git.refs["compose/p"], ["branch", "-f", "compose/p", "origin/main"] in git.calls), ("M2", True))

    def test_branches_put_back_are_the_ones_that_moved(self):
        git = Git({"A": {}, "B": {"parents": ["A"]}, "C": {"parents": ["A"]}}, {"x": "C", "y": "B"}).patched(self, fc.fc_core)
        self.assertEqual(D.put_back(REPO, {"x": "B", "y": "B"}), ["x"])
        self.assertEqual(git.refs, {"x": "B", "y": "B"})
        self.assertEqual(D.tips(REPO, ["x", "gone"]), {"x": "B"})


class RegisterOneBase(unittest.TestCase):
    """register_stack asks the one-base question before it changes a branch, and puts the task branches back when the layers do not build."""
    ORDER = ["compose/p-001", "compose/p-002"]

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "verify.json").write_text("{}")
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": [{"id": t, "protected": []} for t in ("001", "002")]}))
        self.said, self.linearized, self.rewrote = [], [], {}
        self.addCleanup(setattr, fc.fc_layers, "STACK_STOP", "")
        fc.fc_layers.STACK_STOP = ""
        self.git = graph()
        for target, name, fake in ((fc.fc_stack, "head_problem", lambda *a: ""), (fc.fc_worktree, "rename_legacy_branches", lambda *a: {}), (fc.fc_worktree, "stack_order", lambda *a: self.ORDER),
                                   (fc.fc_worktree, "task_prefix", lambda *a: "compose/p-"), (fc.fc_stack, "layer_base", lambda *a: "main"), (fc.fc_core, "sh", self.sh),
                                   (fc.fc_core, "say", self.said.append), (fc.fc_worktree, "stack_worktree", lambda *a: self.proj), (fc.fc_layers, "linearize", self.linearize),
                                   (fc.fc_layers, "build_layers", lambda *a, **kw: None), (fc.fc_config, "read_config", lambda: {})):
            patch = mock.patch.object(target, name, fake)
            patch.start(); self.addCleanup(patch.stop)
        patch = mock.patch("subprocess.run", side_effect=AssertionError("gh stack was touched")); patch.start(); self.addCleanup(patch.stop)

    def sh(self, cmd, cwd=None, **kw):
        if cmd[1:3] == ["rev-parse", "--abbrev-ref"]:
            return SimpleNamespace(stdout="origin/main\n", stderr="", returncode=0)
        if cmd[1] == "fetch":
            return SimpleNamespace(stdout="", stderr="", returncode=0)
        if cmd[1] == "rev-list" and cmd[-1] == "origin/main..main":
            return SimpleNamespace(stdout="0\n", stderr="", returncode=0)
        if cmd[1] == "rev-list" and cmd[-1] == "main..origin/main":
            return SimpleNamespace(stdout="2\n", stderr="", returncode=0)
        return self.git.sh(cmd, cwd, **kw)

    def linearize(self, repo, proj, trunk, wt, through=()):
        self.linearized.append(trunk)
        for b in self.ORDER:  # what the chain rebase does: every task branch is rewritten
            self.git.refs[b] += "'"
            self.git.commits[self.git.refs[b]] = {"parents": ["A"]}
        return self.ORDER

    def register(self, **kw):
        return fc.fc_stack.register_stack(self.proj.parent.parent, self.proj, "compose/p", **kw)

    def test_a_stack_step_whose_trunk_cannot_stand_on_the_base_stops_before_it_rewrites_a_branch(self):
        self.git = graph(own=True)
        self.assertEqual(self.register(), [])
        self.assertEqual((self.linearized, self.git.refs["compose/p-002"]), ([], "T2"))
        self.assertIn("compose/p has commits of its own", fc.fc_layers.STACK_STOP)
        self.assertEqual(self.said[-1], f"stack  STOP  {fc.fc_layers.STACK_STOP}")

    def test_layers_that_do_not_build_leave_the_task_branches_the_chain_rebase_rewrote_as_they_were(self):
        self.assertEqual(self.register(), [])
        self.assertEqual(self.linearized, ["compose/p"])
        self.assertEqual((self.git.refs["compose/p"], self.git.refs["compose/p-001"], self.git.refs["compose/p-002"]), ("M2", "T1", "T2"))  # the trunk moved on purpose, the tasks are back
        self.assertIn("stack  kept  compose/p-001, compose/p-002 back at the tips they had before this stack step", self.said)


if __name__ == "__main__":
    unittest.main()
