import hermetic  # first: no test sees the real home
import json, os, subprocess, tempfile, unittest
from pathlib import Path
from unittest import mock
from layers_kit import fc, unit
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""

L = fc.fc_layers
names = lambda layers: [[u["name"] for u in g] for g in layers]


class Grouping(unittest.TestCase):
    """The learnings layer is first and holds nothing else, whatever the budget."""
    def test_learnings_commit_is_its_own_first_layer(self):
        self.assertEqual(names(L.group_units([unit("groundwork", 10), unit("learnings", 5), unit("001", 10)], 300)),
                         [["learnings"], ["groundwork"], ["001"]])

    def test_no_learnings_cuts_as_before(self):
        units = [unit("groundwork", 40), unit("groundwork", 500), unit("001", 105), unit("002", 125), unit("003", 100)]
        self.assertEqual(names(L.group_units(units, 300)), [["groundwork", "groundwork"], ["001", "002"], ["003"]])

    def test_a_pr_cap_never_folds_the_learnings_layer_into_another(self):
        groups = L.group_by_record(Path(tempfile.mkdtemp()), [unit("learnings", 5), unit("001", 10), unit("002", 10)], 10, max_prs=1)
        self.assertEqual([[u["name"] for u in g] for _, g, _ in groups], [["learnings"], ["001", "002"]])

    def test_a_new_learnings_commit_after_its_layer_landed_is_new_work_not_dropped(self):
        proj = Path(tempfile.mkdtemp())
        (proj / "layers.json").write_text(json.dumps({"p-layer-01": ["learnings"], "p-layer-02": ["001"]}))
        groups = L.group_by_record(proj, [unit("learnings", 5), unit("001", 10), unit("002", 10)], 300,
                                   landed=["p-layer-01"], on_base=lambda u: False)
        self.assertEqual([(b, [u["name"] for u in g]) for b, g, _ in groups], [("p-layer-02", ["001"]), (None, ["learnings"]), (None, ["002"])])

    def test_new_learnings_on_a_stack_recorded_without_a_learnings_layer_go_on_top_and_say_why(self):
        proj, out = Path(tempfile.mkdtemp()), []
        (proj / "layers.json").write_text(json.dumps({"p-layer-01": ["groundwork"], "p-layer-02": ["001"]}))
        with mock.patch.object(fc.fc_core, "say", out.append):
            groups = L.group_by_record(proj, [unit("learnings", 5), unit("groundwork", 5), unit("001", 10)], 300)
        self.assertEqual([(b, [u["name"] for u in g]) for b, g, _ in groups], [("p-layer-01", ["groundwork"]), ("p-layer-02", ["001"]), (None, ["learnings"])])
        self.assertEqual(out, ["stack  note  the learnings layer sits on top: the stack's layers were already recorded, so no new layer goes below them"])
        out.clear()
        with mock.patch.object(fc.fc_core, "say", out.append):
            L.group_by_record(Path(tempfile.mkdtemp()), [unit("learnings", 5), unit("001", 10)], 300)
        self.assertEqual(out, [])  # a stack not yet recorded puts it at the bottom, with nothing to say

    def test_a_learnings_commit_made_after_the_stack_was_submitted_joins_the_recorded_bottom_layer(self):
        proj = Path(tempfile.mkdtemp())
        (proj / "layers.json").write_text(json.dumps({"p-layer-01": ["learnings"], "p-layer-02": ["001"]}))
        groups = L.group_by_record(proj, [{**unit("learnings", 9), "commits": ["l1", "l2"]}, unit("001", 10)], 300)
        self.assertEqual([(b, [u["name"] for u in g]) for b, g, _ in groups], [("p-layer-01", ["learnings"]), ("p-layer-02", ["001"])])


class Units(unittest.TestCase):
    """review_units on a faked git: trunk carries groundwork `g`; task 001 is `c1`, task 002 is `c2` with learnings commits above it."""
    def units(self, trunk_log, chain_commits, kept=()):
        files = {"g": ["app.ts"], "c1": ["a.ts"], "c2": ["b.ts"], "l1": [".trail/learnings/one.md"], "l2": [".trail/learnings/two.md", ".trail/learnings/one.md"]}
        def sh(cmd, *a, **k):
            out = ""
            if cmd[1] == "show":
                out = "" if "--diff-filter=D" in cmd else "".join(f"1\t0\t{f}\n" for f in files[cmd[-1]])
            elif cmd[1] == "log" and "--reverse" in cmd:
                out = "".join(f"{c} 100\n" for c in trunk_log)
            elif cmd[1] == "log":
                out = "\n".join(f for c in chain_commits[cmd[-1]] for f in files[c])
            elif cmd[1] == "rev-list":
                out = "\n".join(chain_commits[cmd[-1]])
            return subprocess.CompletedProcess(cmd, 0, out, "")
        tasks = [{"id": "001", "protected": ["a.test.ts"]}, {"id": "002", "protected": ["b.test.ts"]}]
        with mock.patch.object(fc.fc_core, "sh", sh), mock.patch.object(fc.fc_tasks, "load_tasks", return_value=tasks), \
             mock.patch.object(fc.fc_worktree, "task_prefix", return_value="p-"):
            return L.review_units(Path("."), Path("p"), "main", "trunk", ["p-001", "p-002"], kept=kept)

    def test_a_learnings_commit_recorded_in_an_older_layer_stays_in_it(self):
        with mock.patch.object(L.fc_layerapply, "commit_key", lambda repo, c: f"key-{c}"):
            units = self.units(["l1", "g"], {"trunk..p-001": ["c1"], "p-001..p-002": ["c2", "l2"]}, kept={"key-l1"})
        self.assertEqual([(u["name"], u["commits"]) for u in units], [("learnings", ["l2"]), ("groundwork", ["l1"]), ("groundwork", ["g"]), ("001", ["c1"]), ("002", ["c2"])])

    def test_recorded_learnings_are_those_a_recorded_layer_other_than_the_learnings_layer_holds(self):
        proj = Path(tempfile.mkdtemp())
        (proj / "layers.json").write_text(json.dumps({"p-layer-01": ["groundwork"], "p-layer-02": ["learnings"], "p-layer-03": ["001"], "p-layer-04": ["002"]}))
        own = {"main..p-layer-01": ["g", "l1"], "p-layer-01..p-layer-02": ["l2"], "p-layer-02..p-layer-03": ["c1", "l3"], "p-layer-03..p-layer-04": ["l4"]}
        files = {"g": "app.ts", "c1": "a.ts"}
        def sh(cmd, *a, **k):
            if cmd[1] == "rev-list":
                return subprocess.CompletedProcess(cmd, 0, "\n".join(own[cmd[-1]]), "")
            out = "" if "--diff-filter=D" in cmd else f"1\t0\t{files.get(cmd[-1], '.trail/learnings/x.md')}\n"
            return subprocess.CompletedProcess(cmd, 0, out, "")
        with mock.patch.object(fc.fc_core, "sh", sh), mock.patch.object(L.fc_layerapply, "commit_key", lambda repo, c: f"key-{c}"):
            self.assertEqual(L.recorded_learnings(Path("."), proj, "main", landed=["p-layer-04"]), {"key-l1", "key-l3"})

    def test_learnings_added_after_tasks_still_land_at_the_bottom(self):
        units = self.units(["g"], {"trunk..p-001": ["c1"], "p-001..p-002": ["c2", "l1"]})
        self.assertEqual([(u["name"], u["commits"]) for u in units], [("learnings", ["l1"]), ("groundwork", ["g"]), ("001", ["c1"]), ("002", ["c2"])])

    def test_two_learnings_commits_share_one_layer(self):
        units = self.units(["l1", "g"], {"trunk..p-001": ["c1"], "p-001..p-002": ["c2", "l2"]})
        self.assertEqual([(u["name"], u["commits"]) for u in units], [("learnings", ["l1", "l2"]), ("groundwork", ["g"]), ("001", ["c1"]), ("002", ["c2"])])

    def test_a_commit_touching_code_beside_learnings_is_not_learnings(self):
        with mock.patch.object(fc.fc_core, "sh", lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, "" if "--diff-filter=D" in cmd else "1\t0\t.trail/learnings/x.md\n1\t0\tapp.ts\n", "")):
            self.assertFalse(L.learnings_only(Path("."), "c"))
        with mock.patch.object(fc.fc_core, "sh", lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, "", "")):
            self.assertFalse(L.learnings_only(Path("."), "c"))  # an empty commit is no learnings commit


if __name__ == "__main__":
    unittest.main()
