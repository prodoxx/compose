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

    def test_a_layer_changed_on_github_stops_the_stack_step_before_it_changes_a_branch_unless_overwrite_is_given(self):
        with mock.patch.object(D, "pushed_over", return_value="layer 1 (x): GitHub holds H2") as over:
            self.assertEqual(self.register(), [])
            self.assertEqual((self.linearized, fc.fc_layers.STACK_STOP, over.call_args.args[2]), ([], "layer 1 (x): GitHub holds H2", "origin/main"))  # asked about the ref the layers are cut on
            self.register(check_only=True)
            self.register(overwrite=True)
        self.assertEqual(over.call_count, 1)  # a verify's check and an overwrite never ask the network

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
        self.assertIn("`compose stack --adopt` makes the task branches and the project branch follow the layers; or put the built tip back with `git branch -f compose/p-layer-01 L1`", why)

    def test_what_a_build_records_is_each_layers_tip_and_tasks_and_the_head_last_pushed_stays(self):
        D.write(self.proj, {self.LAYER: {"built": "L1", "tasks": ["001"], "pushed": "OLD"}})
        D.record_built(REPO, self.proj, [{"branch": self.LAYER, "tasks": ["groundwork", "002"]}, {"branch": "gone", "tasks": []}])
        self.assertEqual(D.recorded(self.proj), {self.LAYER: {"built": "FIX", "tasks": ["002"], "pushed": "OLD"}})
        D.accept(REPO, self.proj, [self.LAYER])  # a land moved it
        self.assertEqual(D.recorded(self.proj)[self.LAYER]["built"], "FIX")


class PushedBase(unittest.TestCase):
    """#602: the base a stack stands on on GitHub is where its lowest pushed layer forks from the upstream."""
    LAYER = "compose/p-layer-01"

    def test_it_is_where_the_lowest_pushed_layer_forks_from_the_upstream_and_none_without_a_push(self):
        proj = Path(tempfile.mkdtemp()).resolve() / "p"
        proj.mkdir()
        git = Git({"A": {}, "N": {"parents": ["A"]}, "L1": {"parents": ["A"]}}, {self.LAYER: "L1", "origin/main": "N"}).patched(self, fc.fc_core)
        p = mock.patch.object(fc.fc_layers, "layer_branches", lambda *a: [self.LAYER]); p.start(); self.addCleanup(p.stop)
        D.write(proj, {self.LAYER: {"built": "L1", "tasks": ["001"]}})
        self.assertEqual(D.pushed_base(REPO, proj, "origin/main"), "")
        D.write(proj, {self.LAYER: {"built": "L1", "tasks": ["001"], "pushed": "L1"}})
        self.assertEqual(D.pushed_base(REPO, proj, "origin/main"), "A")


class FollowPushed(unittest.TestCase):
    """#624: layers pushed by hand at the tips compose built left no `pushed` in the record, so the stack forgot the base they stand on and built on a newer one."""
    LAYER = "compose/p-layer-01"

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / "p"
        self.proj.mkdir()
        self.git = Git({"A": {}, "N": {"parents": ["A"]}, "L1": {"parents": ["A"]}, "L2": {"parents": ["A"]}}, {self.LAYER: "L1", "origin/main": "N"}).patched(self, fc.fc_core)
        p = mock.patch.object(fc.fc_layers, "layer_branches", lambda *a: [self.LAYER]); p.start(); self.addCleanup(p.stop)
        D.write(self.proj, {self.LAYER: {"built": "L1", "tasks": ["001"]}})

    def test_a_layer_pushed_by_hand_at_its_built_tip_is_recorded_pushed_and_keeps_its_base(self):
        self.assertEqual(D.pushed_base(REPO, self.proj, "origin/main"), "")  # what the stack saw before: nothing pushed
        self.git.remote = {f"refs/heads/{self.LAYER}": "L1"}
        self.assertEqual(D.follow_pushed(REPO, self.proj), [self.LAYER])
        self.assertEqual(D.recorded(self.proj)[self.LAYER], {"built": "L1", "tasks": ["001"], "pushed": "L1"})
        self.assertEqual(D.pushed_base(REPO, self.proj, "origin/main"), "A")

    def test_a_head_that_is_not_the_tip_a_recorded_push_and_an_offline_origin_change_nothing(self):
        before = D.recorded(self.proj)
        self.git.remote = {f"refs/heads/{self.LAYER}": "L2"}  # someone else's head: pushed_over judges it
        self.assertEqual(D.follow_pushed(REPO, self.proj), [])
        self.git.remote = {f"refs/heads/{self.LAYER}": "L1"}
        self.git.refuse.add("ls-remote")
        self.assertEqual(D.follow_pushed(REPO, self.proj), [])
        self.assertEqual(D.recorded(self.proj), before)
        D.write(self.proj, {self.LAYER: {"built": "L1", "tasks": [], "pushed": "L1"}})  # recorded already: not one call to the network
        self.git.refuse.clear(); self.git.calls.clear()
        self.assertEqual(D.follow_pushed(REPO, self.proj), [])
        self.assertEqual([c for c in self.git.calls if c[0] == "ls-remote"], [])

    def test_a_tip_compose_did_not_build_is_never_recorded(self):
        self.git.refs[self.LAYER] = "L2"
        self.git.remote = {f"refs/heads/{self.LAYER}": "L2"}
        self.assertEqual(D.follow_pushed(REPO, self.proj), [])


class ForeignPush(unittest.TestCase):
    """#547: the head GitHub holds for a layer is pushed over only when compose pushed it, or the local layer holds a copy of everything in it."""
    LAYER = "compose/p-layer-01"

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / "p"
        self.proj.mkdir()
        # local layer L2 (rebuilt on base N); origin holds H1 (a hand rebase with its own resolution) and H2 (H1 plus a commit made on the PR)
        self.git = Git({"A": {}, "N": {"parents": ["A"]}, "L1": {"parents": ["A"], "patch": "task"}, "L2": {"parents": ["N"], "patch": "task"},
                        "H1": {"parents": ["N"], "patch": "resolved", "subject": "feat: the task, resolved by hand"}, "H2": {"parents": ["H1"], "patch": "fix", "subject": "fix: made on the PR"},
                        "R": {"parents": ["N"], "patch": "task"}},
                       {self.LAYER: "L2"}).patched(self, fc.fc_core)
        D.write(self.proj, {self.LAYER: {"built": "L2", "tasks": ["001"], "pushed": "L1"}})
        p = mock.patch.object(fc.fc_layers, "layer_branches", lambda *a: [self.LAYER])
        p.start(); self.addCleanup(p.stop)

    def test_the_head_compose_pushed_is_pushed_over_without_a_look_at_git(self):
        self.assertEqual(D.foreign_push(REPO, self.proj, self.LAYER, "L1", "L2", "N"), "")
        self.assertEqual(self.git.calls, [])

    def test_a_head_with_commits_the_layer_has_no_copy_of_is_named(self):
        why = D.foreign_push(REPO, self.proj, self.LAYER, "H2", "L2", "N")
        self.assertIn("(compose/p-layer-01): GitHub holds H2, not the L1 compose pushed; someone pushed it, with 2 commits (H1 feat: the task, resolved by hand; H2 fix: made on the PR)", why)
        self.assertIn(["fetch", "-q", "origin", "+refs/heads/compose/p-layer-01:refs/remotes/origin/compose/p-layer-01"], self.git.calls)

    def test_a_head_that_is_only_a_rebase_of_the_layer_loses_nothing(self):
        self.assertEqual(D.foreign_push(REPO, self.proj, self.LAYER, "R", "L2", "N"), "")  # GitHub moved the layer onto the base: the same patch

    def test_the_commits_of_a_newer_base_are_not_commits_nobody_has_a_copy_of(self):
        """#547: the hand rebase put the layer on a base that moved on; the base's own commits are on origin's base, not the PR's."""
        self.git.commits["N2"] = {**self.git.commits["N"], "parents": ["N"], "subject": "feat: main moved", "patch": "N2"}
        self.git.commits["H3"] = {**self.git.commits["N"], "parents": ["N2"], "patch": "task", "subject": "feat: the task"}
        self.git.refs["origin/main"] = "N2"
        self.assertEqual(D.foreign_push(REPO, self.proj, self.LAYER, "H3", "L2", "origin/main"), "")
        self.assertIn("1 commit (N2 feat: main moved)", D.foreign_push(REPO, self.proj, self.LAYER, "H3", "L2", "N"))  # counted from the old base they would be

    def test_a_head_git_cannot_read_stops_too(self):
        self.git.refuse.add("fetch")
        self.assertIn("commits this repository cannot read", D.foreign_push(REPO, self.proj, self.LAYER, "H2", "L2", "N"))

    def test_no_push_on_record_is_said_so(self):
        D.write(self.proj, {self.LAYER: {"built": "L2", "tasks": []}})
        self.assertIn("not the push compose recorded (none)", D.foreign_push(REPO, self.proj, self.LAYER, "H2", "L2", "N"))

    def test_a_stack_stops_before_it_rebuilds_over_a_layer_changed_on_github(self):
        self.git.remote = {f"refs/heads/{self.LAYER}": "H2"}
        why = D.pushed_over(REPO, self.proj, "N")
        self.assertTrue(why.startswith("layer 1 (compose/p-layer-01): GitHub holds H2, not the L1 compose pushed"), why)
        self.assertIn("Nothing was changed", why)
        self.assertIn("`compose stack --adopt origin`", why)
        self.assertIn("`--overwrite`", why)

    def test_a_stack_goes_on_when_origin_holds_what_compose_pushed_or_nothing_or_cannot_be_asked(self):
        self.git.remote = {f"refs/heads/{self.LAYER}": "L1"}
        self.assertEqual(D.pushed_over(REPO, self.proj, "N"), "")
        self.git.remote = {}
        self.assertEqual(D.pushed_over(REPO, self.proj, "N"), "")
        self.git.remote = {f"refs/heads/{self.LAYER}": "H2"}
        self.git.refuse.add("ls-remote")  # offline
        self.assertEqual(D.pushed_over(REPO, self.proj, "N"), "")
        D.write(self.proj, {})  # no push recorded: nothing to compare, and not one call to the network
        self.git.refuse.clear(); self.git.calls.clear()
        self.assertEqual((D.pushed_over(REPO, self.proj, "N"), self.git.calls), ("", []))

    def test_what_is_pushed_is_recorded_per_layer(self):
        D.record_pushed(REPO, self.proj, [self.LAYER, "gone"])
        self.assertEqual(D.recorded(self.proj)[self.LAYER]["pushed"], "L2")


class Adopt(unittest.TestCase):
    """#540, #547: layers rebased by hand onto a new base N; the task branches and the project branch still stand on the old base A."""
    NAMES = ["compose/p-layer-01", "compose/p-layer-02", "compose/p-layer-03"]
    TASKS = ["compose/p-001", "compose/p-002", "compose/p-003"]

    def commit(self, parent, at, subject, who="dev@x"):
        return {"parents": [parent], "at": at, "subject": subject, "who": who}

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        self.said = []
        c = self.commit
        self.git = Git({"A": {}, "N": c("A", 5, "feat: main moved"), "c1": c("A", 100, "feat: one"), "c2": c("c1", 200, "feat: two"), "c3": c("c2", 300, "feat: three"),
                        "x1": c("N", 100, "feat: one"), "x2": c("x1", 200, "feat: two, reworded"), "x3": c("x2", 300, "feat: three"), "fix": c("x3", 999, "fix: made on the PR"),
                        "c4": c("c3", 400, "feat: four")},
                       {"main": "N", "compose/p": "A", "compose/p-001": "c1", "compose/p-002": "c2", "compose/p-003": "c3", "compose/p-004": "c4",
                        "compose/p-layer-01": "x1", "compose/p-layer-02": "x2", "compose/p-layer-03": "fix"}, on="compose/p")
        self.git.remote = {f"refs/heads/{b}": h for b, h in zip(self.NAMES, ("o1", "o2", "o3"))}
        for h, parent in (("o1", "N"), ("o2", "o1"), ("o3", "o2")):
            self.git.commits[h] = {**self.git.commits["x1"], "parents": [parent], "at": {"o1": 100, "o2": 200, "o3": 300}[h], "subject": f"feat: from origin {h}", "patch": h}
        self.order = list(self.TASKS)
        for target, name, fake in ((fc.fc_core, "sh", self.git.sh), (fc.fc_core, "say", self.said.append), (fc.fc_layers, "layer_branches", lambda *a: list(self.NAMES)),
                                   (fc.fc_worktree, "stack_order", lambda *a: self.order), (fc.fc_worktree, "task_prefix", lambda *a: "compose/p-"),
                                   (fc.fc_stack, "layers_on", lambda *a: "main"), (fc.fc_worktree, "branch_holder", lambda *a: "")):
            p = mock.patch.object(target, name, fake)
            p.start(); self.addCleanup(p.stop)

    def adopt(self, source="local"):
        return fc.fc_ship.fc_adopt.adopt(REPO, self.proj, "compose/p", source)

    def test_the_task_branches_and_the_project_branch_follow_the_layers_and_the_last_task_takes_the_layer_head(self):
        self.assertEqual(self.adopt(), "")
        r = self.git.refs
        self.assertEqual((r["compose/p-001"], r["compose/p-002"], r["compose/p-003"]), ("x1", "x2", "fix"))  # 003 is the last of layer 3: the commit made on its PR is kept
        self.assertEqual(r["compose/p"], "N")  # the project branch is the base under the bottom layer
        self.assertEqual([r[k] for k in r if k.startswith("refs/compose/adopted/p/")], ["A", "c1", "c2", "c3"])  # old tips, for undo
        self.assertTrue(self.said[-1].startswith("stack  adopt  3 task branches and compose/p follow 3 layers (local)"), self.said)
        self.assertEqual(D.recorded(self.proj)["compose/p-layer-03"], {"built": "fix", "tasks": ["003"]})

    def test_a_project_branch_set_onto_the_first_layer_takes_no_copy_from_a_task_when_every_commit_has_the_same_date(self):
        """#540: the project branch is layer 1's tip (a copy of itself), and a script made every commit in one second."""
        for c in ("c1", "c2", "c3", "x1", "x2", "x3", "fix"):
            self.git.commits[c]["at"] = 100
        self.git.commits["x2"]["subject"] = "feat: two"
        self.git.refs["compose/p"] = "x1"
        self.assertEqual(self.adopt(), "")
        r = self.git.refs
        self.assertEqual((r["compose/p-001"], r["compose/p-002"], r["compose/p-003"], r["compose/p"]), ("x1", "x2", "fix", "N"))

    def test_a_task_with_no_commit_in_any_layer_is_left_for_the_next_rebase(self):
        self.order.append("compose/p-004")
        self.assertEqual(self.adopt(), "")
        self.assertEqual(self.git.refs["compose/p-004"], "c4")

    def test_a_task_commit_with_no_copy_stops_all_of_it(self):
        self.git.commits["x2"]["at"] = 201  # the hand rebase lost its date, so no commit is its copy
        why = self.adopt()
        self.assertIn("1 commit of the project has no copy in the layers (same author and date): c2 feat: two", why)
        self.assertTrue(why.endswith("nothing was moved"))
        self.assertEqual((self.git.refs["compose/p"], self.git.refs["compose/p-001"], [k for k in self.git.refs if k.startswith("refs/compose")]), ("A", "c1", []))

    def test_layers_that_are_not_one_chain_stop(self):
        self.git.commits["x2"]["parents"] = ["N"]
        self.assertIn("layer 2 (compose/p-layer-02) does not hold layer 1 (compose/p-layer-01), so they are not one chain; nothing was moved", self.adopt())

    def test_a_project_branch_commit_with_no_copy_stops(self):
        self.git.commits["g"] = self.commit("A", 50, "chore: groundwork")
        self.git.refs["compose/p"] = "g"
        self.assertIn("chore: groundwork", self.adopt())
        self.assertEqual(self.git.refs["compose/p"], "g")

    def layers(self):
        return json.loads((self.proj / "layers.json").read_text())

    def test_the_layers_a_task_was_moved_to_by_hand_are_recorded_and_the_file_keeps_its_age(self):
        """#579: the next stack put 003 back into the layer it had been in."""
        (self.proj / "layers.json").write_text(json.dumps({"compose/p-layer-00": ["000"], "compose/p-layer-01": ["001"], "compose/p-layer-02": ["002", "003"]}))
        os.utime(self.proj / "layers.json", (5000, 5000))
        c = self.commit
        self.git.commits.update({"y1": c("N", 100, "feat: one"), "y3": c("y1", 300, "feat: three"), "y2": c("y3", 200, "feat: two")})
        self.NAMES = self.NAMES[:2]
        self.git.refs.update({"compose/p-layer-01": "y3", "compose/p-layer-02": "y2"})
        self.assertEqual(self.adopt(), "")
        self.assertEqual(self.layers(), {"compose/p-layer-00": ["000"], "compose/p-layer-01": ["001", "003"], "compose/p-layer-02": ["002"]})
        self.assertEqual((self.proj / "layers.json").stat().st_mtime, 5000)  # the submit it tells about is as old as it was

    def test_groundwork_keeps_its_layer_and_the_project_branch_holds_it(self):
        c = self.commit
        self.git.commits.update({"g": c("A", 50, "chore: groundwork"), "h": {**c("N", 50, "chore: groundwork")}})
        self.git.commits["c1"]["parents"], self.git.commits["x1"]["parents"] = ["g"], ["h"]
        self.git.refs.update({"compose/p": "g", "compose/p-layer-01": "h", "compose/p-layer-02": "x1", "compose/p-layer-03": "fix"})
        self.assertEqual(self.adopt(), "")
        self.assertEqual((self.git.refs["compose/p"], self.git.refs["compose/p-001"]), ("h", "x1"))
        self.assertEqual(self.layers(), {"compose/p-layer-01": ["groundwork"], "compose/p-layer-02": ["001"], "compose/p-layer-03": ["002", "003"]})

    def test_a_task_that_changed_nothing_follows_the_task_it_stands_on_and_one_in_no_layer_is_named(self):
        self.git.refs["compose/p-005"] = "c2"
        self.order[2:2] = ["compose/p-005"]
        self.order.append("compose/p-004")
        self.assertEqual(self.adopt(), "")
        self.assertEqual((self.git.refs["compose/p-005"], self.git.refs["compose/p-004"]), ("x2", "c4"))
        self.assertIn("left as before: compose/p-004;", self.said[-2])

    def test_a_task_branch_reset_to_the_same_commits_under_other_hashes_follows_too(self):
        """#578: 002 was reset from another machine, so it holds commits 1 and 2 under other hashes than 001 and 003 do."""
        self.git.commits.update({"m1": self.commit("A", 100, "feat: one"), "m2": self.commit("m1", 200, "feat: two")})
        self.git.refs["compose/p-002"] = "m2"
        self.assertEqual(self.adopt(), "")
        self.assertEqual([self.git.refs[b] for b in self.TASKS], ["x1", "x2", "fix"])

    def lower(self):
        """The project was built on the branch `lower` (commits b1, b2), squash merged into main as N; its layers were rebased onto main."""
        c = self.commit
        self.git.commits.update({"b1": c("A", 10, "feat: lower"), "b2": {**c("b1", 20, "feat: lower too"), "squashed_in": "N"}})
        self.git.commits["c1"]["parents"] = ["b2"]
        self.git.refs.update({"compose/p": "b2", "lower": "b2"})

    def test_the_commits_of_a_base_that_was_squash_merged_need_no_copy(self):
        self.lower()
        self.assertEqual(self.adopt(), "")
        self.assertEqual((self.git.refs["compose/p"], self.git.refs["compose/p-001"]), ("N", "x1"))

    def test_commits_under_the_project_that_the_new_base_lacks_still_stop(self):
        self.lower()
        self.git.commits["b2"]["squashed_in"] = ""
        self.assertIn("b1 feat: lower; b2 feat: lower too", self.adopt())
        self.assertEqual(self.git.refs["compose/p"], "b2")

    def test_layers_rebased_off_the_review_base_stop_and_name_the_setting(self):
        """#578: the project branch went back to the old fork point on main."""
        self.lower()
        with mock.patch.object(fc.fc_stack, "layers_on", lambda *a: "lower"):
            why = self.adopt()
        self.assertIn("the layers do not stand on lower any more", why)
        self.assertIn("`review_base` in verify.json", why)
        self.assertEqual(self.git.refs["compose/p"], "b2")

    def test_a_branch_another_worktree_holds_is_named_and_nothing_moves(self):
        with mock.patch.object(fc.fc_worktree, "branch_holder", lambda repo, b, besides: "/elsewhere" if b == "compose/p-002" else ""):
            self.assertEqual(self.adopt(), "compose/p-002 is checked out at /elsewhere: free it first; nothing was moved")
        self.assertEqual(self.git.refs["compose/p-002"], "c2")

    def test_a_project_branch_git_will_not_move_stops_with_the_command_before_any_other_branch_moves(self):
        self.git.refuse.add("reset")
        self.assertIn("compose/p cannot move onto N (git said no); `git -C /repo reset --keep N` does it. Nothing else was moved", self.adopt())
        self.assertEqual(self.git.refs["compose/p-001"], "c1")

    def test_from_origin_the_local_layers_and_the_recorded_push_follow_the_heads_of_the_prs(self):
        self.assertEqual(self.adopt("origin"), "")
        r = self.git.refs
        self.assertEqual([r[b] for b in self.NAMES], ["o1", "o2", "o3"])
        self.assertEqual((r["compose/p-001"], r["compose/p-003"]), ("o1", "o3"))
        self.assertEqual(D.recorded(self.proj)["compose/p-layer-02"]["pushed"], "o2")

    def test_origin_without_every_layer_stops(self):
        self.git.refuse.add("fetch")
        self.assertIn("origin does not hold every layer", self.adopt("origin"))

    def test_no_layers_is_said(self):
        with mock.patch.object(fc.fc_layers, "layer_branches", lambda *a: []):
            self.assertIn("there are no layers to adopt", self.adopt())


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
