import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_fixround, fc_tasks  # noqa: E402

DIFF = "diff --git a/main.ts b/main.ts\n--- a/main.ts\n+++ b/main.ts\n@@ -3,2 +3,1 @@\n-  const early = readCopy(x);\n-  }\n+  const late = copy(x);\n"
BACK = "diff --git a/main.ts b/main.ts\n--- a/main.ts\n+++ b/main.ts\n@@ -3,1 +3,2 @@\n+  const early   = readCopy(x);\n+  }\n"


class Built(unittest.TestCase):
    """#532: verify judges, fixes and tests only the tasks that were built; a held or never-dispatched one has nothing in the stack."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "p"; (self.proj / "results").mkdir(parents=True)

    def result(self, tid, status):
        (self.proj / "results" / f"{tid}.json").write_text(json.dumps({"status": status}))

    def test_a_task_is_built_when_it_ran_and_not_when_it_was_held_blocked_or_never_dispatched(self):
        for tid, status in (("1", "passed"), ("2", "failed"), ("3", "hand_done"), ("4", "held"), ("5", "blocked_by_1,2")):
            self.result(tid, status)
        built = lambda tid, **kw: fc_tasks.built(self.proj, {"id": tid, **kw})
        self.assertEqual([built(t) for t in "12345"], [True, True, True, False, False])
        self.assertFalse(built("6"))  # no result: never dispatched
        self.assertTrue(built("6", kind="design"))
        self.assertTrue(built("6", linear_state="Done"))  # on trunk already

    def test_built_tasks_drops_the_unbuilt_ones_of_the_given_list_or_of_the_sync(self):
        self.result("1", "passed")
        tasks = [{"id": "1"}, {"id": "2"}]
        self.assertEqual(fc_tasks.built_tasks(self.proj, tasks), [{"id": "1"}])
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"tasks": tasks}))
        self.assertEqual(fc_tasks.built_tasks(self.proj), [{"id": "1"}])

    def test_fix_tests_and_fix_groups_read_only_built_tasks(self):
        self.result("1", "passed")
        tasks = [{"id": "1", "files": ["a.go"], "protected": [], "test": "ta"}, {"id": "2", "files": ["a.go"], "protected": [], "test": "tb"}]
        tasks = fc_tasks.built_tasks(self.proj, tasks)
        self.assertEqual(fc.fc_verify.fix_tests(tasks, ["a.go"]), ["ta"])  # the held task's test does not run
        finding = fc_fixround.Finding("[high] a.go: x", "review", "a.go")
        self.assertEqual([n for n, _ in fc_fixround.fix_groups([finding], tasks)], ["task 1"])


class Undo(unittest.TestCase):
    """#532: a fix round may not put back a line an earlier round removed (remove, restore, remove again)."""
    def test_changed_lines_reads_each_files_added_and_removed_lines_without_the_short_ones(self):
        got = fc_fixround.changed_lines(DIFF)
        self.assertEqual(got, {"main.ts": {"added": {"const late = copy(x);"}, "removed": {"const early = readCopy(x);"}}})  # the lone `}` is left out

    def test_a_round_that_restores_a_removed_line_is_named_whatever_its_spacing_and_one_that_refines_an_added_line_is_not(self):
        made = {}
        fc_fixround.remember(made, DIFF)
        self.assertEqual(fc_fixround.undone(BACK, made), ["main.ts: const early = readCopy(x);"])
        refine = DIFF.replace("late = copy(x)", "late = clone(x)").replace("-  const early = readCopy(x);", "-  const late = copy(x);")
        self.assertEqual(fc_fixround.undone(refine, made), [])
        self.assertEqual(fc_fixround.undone(BACK, {}), [])

    def test_the_next_fixer_is_told_what_the_earlier_rounds_changed(self):
        made = {}
        fc_fixround.remember(made, DIFF)
        note = fc_fixround.earlier_note(made)
        self.assertEqual(note, "- main.ts: removed `const early = readCopy(x);`\n- main.ts: added `const late = copy(x);`")
        prompt = fc_fixround.fix_prompt("/r", "FIND", [], earlier=note)
        self.assertIn("EARLIER FIX ROUNDS of this verify already committed these lines.", prompt)
        self.assertIn(note, prompt)
        self.assertNotIn("EARLIER FIX ROUNDS", fc_fixround.fix_prompt("/r", "FIND", []))

    def fix(self, made):
        state = iter([{}, {"main.ts": "d"}])
        def sh(cmd, cwd=None, *a, **k):
            return mock.Mock(stdout=BACK if "-U0" in cmd else "", stderr="", returncode=0)
        with mock.patch.object(fc.fc_implement, "implementer", return_value=("s", "Put it back", 1, {"cost": 0.0})), mock.patch.object(fc.fc_verify.fc_trailpack, "trail_pack", return_value=""), \
                mock.patch.object(fc.fc_verify, "changed_files", lambda place: next(state)), mock.patch.object(fc.fc_core, "sh", sh), \
                mock.patch.object(fc.fc_tasks, "built_tasks", return_value=[]), mock.patch.object(fc.fc_core, "digests", return_value={}):
            return fc.fc_verify.fix_in(Path("/r"), Path("/p"), {}, "pi:x/y", {}, "finding", [], {"main.ts"}, None, lambda s: None, "", made)

    def test_a_round_that_puts_back_an_earlier_rounds_removal_is_rejected_with_the_lines_named_and_the_disagreement_said(self):
        made = {}
        fc_fixround.remember(made, DIFF)
        r = self.fix(made)
        self.assertEqual(r["fixed"], ["main.ts"])
        self.assertIn("put back lines an earlier round removed (main.ts: const early = readCopy(x);): a finding and a task criterion disagree", r["why"])
        self.assertNotIn("put back lines", self.fix({})["why"])  # no memory: only the usual check ("answers nothing") applies


if __name__ == "__main__":
    unittest.main()
