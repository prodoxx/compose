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

    def test_a_layer_changed_outside_compose_stops_the_stack_step_before_anything_is_rebuilt(self):
        with mock.patch.object(D, "layer_edits", return_value="layer 1 (x) holds 1 commit compose did not build"):
            self.assertEqual(self.register(), [])
        self.assertEqual((self.linearized, fc.fc_layers.STACK_STOP), ([], "layer 1 (x) holds 1 commit compose did not build"))

    def test_layers_that_built_are_recorded_with_the_tips_compose_made(self):
        layers = [{"branch": "compose/p-layer-01", "tasks": ["001"]}]
        for t in ("001", "002"):
            (self.proj / "results" / f"{t}.json").write_text(json.dumps({"status": "passed"}))
        with mock.patch.object(fc.fc_layers, "build_layers", return_value=layers), mock.patch.object(D, "record_built") as rec:
            self.register(check_only=True)
        rec.assert_called_once_with(mock.ANY, self.proj, layers)

    def test_layers_that_do_not_build_leave_the_task_branches_the_chain_rebase_rewrote_as_they_were(self):
        self.assertEqual(self.register(), [])
        self.assertEqual(self.linearized, ["compose/p"])
        self.assertEqual((self.git.refs["compose/p"], self.git.refs["compose/p-001"], self.git.refs["compose/p-002"]), ("M2", "T1", "T2"))  # the trunk moved on purpose, the tasks are back
        self.assertIn("stack  kept  compose/p-001, compose/p-002 back at the tips they had before this stack step", self.said)


class LayerEdits(unittest.TestCase):
    """#548: a commit made on a layer branch is deleted by the next rebuild, which moves every layer with `git branch -f`."""
    LAYER = "compose/p-layer-01"

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / "p"
        self.proj.mkdir()
        # the layer was built at L1 (the task's copy); somebody then committed FIX on it
        self.git = Git({"A": {}, "L1": {"parents": ["A"], "patch": "task"}, "FIX": {"parents": ["L1"], "subject": "fix: small fix"},
                        "T1": {"parents": ["A"], "patch": "task"}, "T1F": {"parents": ["T1"], "patch": "FIX", "subject": "fix: small fix"}},
                       {"compose/p-layer-01": "FIX", "compose/p-001": "T1", "compose/p": "A"}, on="compose/p").patched(self, fc.fc_core)
        for target, name, fake in ((fc.fc_layers, "layer_branches", lambda *a: [self.LAYER]), (fc.fc_worktree, "task_prefix", lambda *a: "compose/p-"),
                                   (fc.fc_core, "project_branch", lambda p: "compose/p")):
            p = mock.patch.object(target, name, fake)
            p.start(); self.addCleanup(p.stop)
        D.write(self.proj, {self.LAYER: {"built": "L1", "tasks": ["001"]}})

    def test_a_commit_made_on_a_layer_stops_the_rebuild_and_names_the_task_branch_to_put_it_on(self):
        why = D.layer_edits(REPO, self.proj)
        self.assertIn("layer 1 (compose/p-layer-01) holds 1 commit compose did not build (FIX fix: small fix)", why)
        self.assertIn("Nothing was changed. Put it on the task branch it comes from: `git switch compose/p-001 && git cherry-pick FIX`", why)
        self.assertIn("`git branch -f compose/p-layer-01 L1` drops it", why)

    def test_a_commit_the_task_branch_holds_already_is_accounted_for(self):
        self.git.refs["compose/p-001"] = "T1F"  # cherry-picked there, as the stop said: the rebuild brings it back
        self.assertEqual(D.layer_edits(REPO, self.proj), "")

    def test_a_layer_at_the_tip_compose_built_or_with_no_record_is_left_alone(self):
        self.git.refs[self.LAYER] = "L1"
        self.assertEqual(D.layer_edits(REPO, self.proj), "")
        D.write(self.proj, {})
        self.git.refs[self.LAYER] = "FIX"
        self.assertEqual(D.layer_edits(REPO, self.proj), "")

    def test_a_layer_of_groundwork_only_names_the_project_branch(self):
        D.write(self.proj, {self.LAYER: {"built": "L1", "tasks": []}})
        self.assertIn("`git switch compose/p && git cherry-pick FIX`", D.layer_edits(REPO, self.proj))

    def test_a_layer_rewritten_by_hand_stops(self):
        self.git.refs[self.LAYER] = "T1"  # does not contain L1
        why = D.layer_edits(REPO, self.proj)
        self.assertIn("layer 1 (compose/p-layer-01) was rewritten since compose built it at L1 (it holds T1", why)
        self.assertIn("put the built tip back with `git branch -f compose/p-layer-01 L1`", why)

    def test_what_a_build_records_is_each_layers_tip_and_tasks_and_the_head_last_pushed_stays(self):
        D.write(self.proj, {self.LAYER: {"built": "L1", "tasks": ["001"], "pushed": "OLD"}})
        D.record_built(REPO, self.proj, [{"branch": self.LAYER, "tasks": ["groundwork", "002"]}, {"branch": "gone", "tasks": []}])
        self.assertEqual(D.recorded(self.proj), {self.LAYER: {"built": "FIX", "tasks": ["002"], "pushed": "OLD"}})
        D.accept(REPO, self.proj, [self.LAYER])  # a land moved it
        self.assertEqual(D.recorded(self.proj)[self.LAYER]["built"], "FIX")


class ListingBase(unittest.TestCase):
    """#548: the layers are cut on origin/main when local main is behind it, so a listing counts their commits from there."""
    def setUp(self):
        self.git = Git({"A": {}, "M1": {"parents": ["A"]}, "M2": {"parents": ["M1"]}, "L1": {"parents": ["M2"]}},
                       {"main": "A", "origin/main": "M2", "compose/p-layer-01": "L1"}).patched(self, fc.fc_core)
        self.upstream = "origin/main"
        real = self.git.sh
        def sh(cmd, cwd=None, check=True, **kw):
            if "--symbolic-full-name" in cmd:
                return SimpleNamespace(stdout=self.upstream + "\n", stderr="", returncode=0 if self.upstream else 1)
            return real(cmd, cwd, check=check, **kw)
        for target, name, fake in ((fc.fc_core, "sh", sh), (fc.fc_stack, "layer_base", lambda *a: "main"), (fc.fc_stack, "remote_of", lambda *a: ""),
                                   (fc.fc_layers, "layer_branches", lambda *a: ["compose/p-layer-01"])):
            p = mock.patch.object(target, name, fake)
            p.start(); self.addCleanup(p.stop)

    def test_layers_are_counted_from_the_upstream_when_the_base_is_behind_it(self):
        self.assertEqual(fc.fc_stack.layers_on(REPO, Path("p"), "compose/p"), "origin/main")
        self.assertEqual(fc.fc_ship.layer_commits(REPO, Path("p"), "compose/p"), [("compose/p-layer-01", ["L1"])])  # not M1 and M2, which origin/main holds

    def test_a_base_level_with_or_ahead_of_its_upstream_or_with_none_is_the_base(self):
        self.git.refs["main"] = "M2"
        self.assertEqual(fc.fc_stack.layers_on(REPO, Path("p"), "compose/p"), "main")
        self.git.refs["main"], self.git.refs["origin/main"] = "L1", "M1"
        self.assertEqual(fc.fc_stack.layers_on(REPO, Path("p"), "compose/p"), "main")
        self.upstream = ""
        self.assertEqual(fc.fc_stack.layers_on(REPO, Path("p"), "compose/p"), "main")


if __name__ == "__main__":
    unittest.main()
