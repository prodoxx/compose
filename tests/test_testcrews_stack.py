import hermetic  # first: no test sees the real home
import os, tempfile, unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock
from cleanup_kit import fc
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""

LAYER, SHA = "compose/p-1699", "d2f2967"


class StackedTestWriter(unittest.TestCase):
    """A test writer for a task above an unmerged layer starts from, and is collected onto, the base its implementer uses (#567)."""
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.proj = root / "wt" / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        self.wt = root / "wt"
        self.calls = []

    def sh(self, args, cwd=None, **k):
        self.calls.append((args, cwd))
        out = {"rev-list": "1"}.get(args[1], "")
        return mock.Mock(returncode=0, stdout=out, stderr="")

    def test_the_writer_branch_is_cut_from_the_base_of_its_task(self):
        meta = {"id": "1928", "after": "1699", "protected": ["tests/x.test.mjs"]}
        with mock.patch.object(fc.fc_briefs.fc_core, "sh", self.sh), mock.patch.object(fc.fc_briefs.fc_tasks, "load_tasks", return_value=[meta]), \
             mock.patch.object(fc.fc_taskbase, "task_base", return_value=(LAYER, SHA)) as base, \
             mock.patch.object(fc.fc_briefs.fc_worktree, "ready_checkout"), mock.patch.object(fc.fc_briefs.fc_worktree, "slots", return_value={}):
            path = fc.fc_briefs.test_worktree(self.proj, "1928")
        self.assertEqual(base.call_args.args[2], meta)
        add = next(a for a, _ in self.calls if a[1:3] == ["worktree", "add"])
        self.assertEqual(add[add.index("-B") + 1:], ["compose/p-tests-1928", str(path), SHA])

    def test_a_collect_lands_the_commit_on_the_layer_its_task_builds_on(self):
        stack = Path("/stack")
        with mock.patch.object(fc.fc_briefs.fc_core, "sh", self.sh), mock.patch.object(fc.fc_briefs.fc_core, "current_branch", return_value="main"), \
             mock.patch.object(fc.fc_taskbase.fc_stackhold, "stack_hold", lambda *a: nullcontext()), \
             mock.patch.object(fc.fc_briefs.fc_worktree, "stack_worktree", return_value=stack), mock.patch.object(fc.fc_taskbase.fc_layers, "held_stop", return_value=""):
            with fc.fc_taskbase.picking_in(self.proj, self.wt, LAYER) as cw:
                fc.fc_briefs.fc_core.sh(["git", "cherry-pick", "--allow-empty", "abc"], cw)
        self.assertEqual(cw, stack)
        self.assertEqual([(a[1:], c) for a, c in self.calls],
                         [(["checkout", "-q", LAYER], stack), (["cherry-pick", "--allow-empty", "abc"], stack), (["checkout", "-q", "--detach", "main"], stack)])

    def test_a_layer_checked_out_elsewhere_stops_the_collect_and_keeps_the_branch(self):
        with mock.patch.object(fc.fc_briefs.fc_core, "sh", self.sh), mock.patch.object(fc.fc_briefs.fc_core, "current_branch", return_value="main"), \
             mock.patch.object(fc.fc_taskbase.fc_stackhold, "stack_hold", lambda *a: nullcontext()), mock.patch.object(fc.fc_briefs.fc_worktree, "stack_worktree", return_value=Path("/s")), \
             mock.patch.object(fc.fc_taskbase.fc_layers, "held_stop", return_value=f"branch {LAYER} is checked out at /x"):
            with self.assertRaisesRegex(RuntimeError, "checked out at /x"), fc.fc_taskbase.picking_in(self.proj, self.wt, LAYER):
                pass

    def test_a_task_with_no_unmerged_layer_still_picks_in_the_project_worktree(self):
        with fc.fc_taskbase.picking_in(self.proj, self.wt, "HEAD") as cw:
            self.assertEqual(cw, self.wt)

    def test_a_protected_file_only_the_layer_holds_is_not_new_on_the_base(self):
        sh = lambda args, cwd=None, **k: mock.Mock(returncode=int(not (args[-1].startswith(f"{LAYER}:") and "x.test" in args[-1])), stdout="", stderr="")
        meta = {"id": "1928", "protected": ["tests/x.test.mjs", "tests/y.test.mjs"], "test": "bunx vitest run tests/y.test.mjs"}
        with mock.patch.object(fc.fc_briefs.fc_core, "sh", sh):
            self.assertEqual(fc.fc_briefs.test_written(meta, self.wt), {"tests/x.test.mjs", "tests/y.test.mjs"})  # neither is on the project branch
            self.assertEqual(fc.fc_briefs.test_written(meta, self.wt, LAYER), {"tests/y.test.mjs"})  # the layer holds x: it is only read

    def test_run_counts_a_protected_test_its_layer_holds_as_written(self):
        meta = {"id": "1928", "after": "1699"}
        with mock.patch.object(fc.fc_taskbase, "task_base", return_value=(LAYER, SHA)), \
             mock.patch.object(fc.fc_briefs.fc_core, "sh", lambda args, cwd=None, **k: mock.Mock(returncode=int(not args[-1].startswith(SHA)), stdout="", stderr="")):
            self.assertTrue(fc.fc_taskbase.on_base(self.proj, meta, "tests/x.test.mjs"))
        with mock.patch.object(fc.fc_taskbase, "task_base", side_effect=RuntimeError("after: x could not be chained")):
            self.assertFalse(fc.fc_taskbase.on_base(self.proj, meta, "tests/x.test.mjs"))


if __name__ == "__main__":
    unittest.main()
