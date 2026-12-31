import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_clauses

SETTLED = "## Not yet specified\n\nNone\n\n### Codebase brief\n\nWhere things live.\n\n### Grounding brief\n\nWhat Linear holds.\n\n## Plan\n\nThe plan."
PO = '(product owner, 2026-12-01; said: "yes")'
DECIDED = f"## Decisions so far\n\n- D1: The fill follows the prototype: one batch answers every field first, then the step loop finishes the rest {PO}\n- D2: Labels stay plain {PO}\n\n"
STORY = {"id": "ENG-2", "title": "Story", "description": "## Acceptance criteria\n\n* AC1: the batch answers every field\n* AC2: the step loop finishes the rest", "status": "Todo", "blockedBy": []}


def task(ident, tid, body="", **kv):
    kv = {"id": tid, "covers": "AC1, AC2", "files": f"{tid}.go", "protected": f"{tid}_test.go", "test": "t", **kv}
    desc = f"## Goal\n{body}\n\n## Acceptance criteria\n- works\n\n```compose\n" + "\n".join(f"{k}: {v}" for k, v in kv.items()) + "\n```\n"
    return {"id": ident, "title": "T", "description": desc, "status": "Todo", "blockedBy": [], "parentId": "ENG-2"}


def check(desc, *issues, story=STORY):
    d = {"feature": {"id": "ENG-1", "title": "F", "description": desc}, "issues": [story, *issues]}
    return {i: gaps for _, i, _, gaps in fc.fc_spec.spec_check(d)}


class ClauseGaps(unittest.TestCase):
    def test_a_clause_with_no_criterion_fails_spec_check(self):
        out = check(SETTLED + "\n\n## Decision clauses\n\n- D1.1: one batch answers every field - covered by: ENG-2 AC1\n- D1.2: the step loop finishes the rest - covered by: none\n", task("ENG-3", "001"))
        self.assertEqual(out["ENG-2"], [])
        self.assertEqual(len(out["ENG-1"]), 1)
        self.assertIn("decision clause D1.2", out["ENG-1"][0])
        self.assertIn("covered by: <story id> AC<n>", out["ENG-1"][0])
    def test_feature_clauses_can_name_the_features_own_criteria(self):
        desc = SETTLED + "\n\n## Acceptance criteria\n\n- AC1: show the panel\n\n## Decision clauses\n\n"
        desc += "- D1.1: show it - covered by: AC1\n- D1.2: show it - covered by: ENG-1 AC1\n"
        self.assertEqual(check(desc, task("ENG-3", "001"))["ENG-1"], [])
        desc += "- D1.3: missing - covered by: AC2\n"
        self.assertEqual(check(desc, task("ENG-3", "001"))["ENG-1"], ["decision clause D1.3 names ENG-1 AC2, which does not exist"])


    def test_a_clause_that_names_a_criterion_the_story_does_not_have_fails(self):
        out = check(SETTLED + "\n\n## Decision clauses\n\n- D1.1: one batch - covered by: ENG-2 AC7\n- D1.2: x - covered by: ENG-9 AC1\n", task("ENG-3", "001"))
        self.assertEqual([g.split(", which")[0] for g in out["ENG-1"]], ["decision clause D1.1 names ENG-2 AC7", "decision clause D1.2 names ENG-9 AC1"])

    def test_every_clause_covered_passes_and_a_feature_with_no_clauses_is_unchanged(self):
        self.assertEqual(check(SETTLED + "\n\n## Decision clauses\n\n- D1.1: a - covered by: ENG-2 AC1, ENG-2 AC2\n", task("ENG-3", "001"))["ENG-1"], [])
        self.assertEqual(check(SETTLED, task("ENG-3", "001"))["ENG-1"], [])

    def test_a_story_s_own_clause_names_its_criterion_by_number_alone(self):
        story = {**STORY, "description": STORY["description"] + "\n\n## Decision clauses\n\n- D3.1: x - covered by: AC2\n- D3.2: y - covered by: none\n"}
        out = check(SETTLED, task("ENG-3", "001"), story=story)
        self.assertEqual(len(out["ENG-2"]), 1)
        self.assertIn("D3.2", out["ENG-2"][0])


class Prototype(unittest.TestCase):
    def test_a_decision_to_follow_a_prototype_needs_a_criterion_that_names_it(self):
        out = check(SETTLED + "\n\n" + DECIDED, task("ENG-3", "001"))
        self.assertEqual(len(out["ENG-1"]), 1)
        self.assertIn("D1 says to follow a prototype", out["ENG-1"][0])
        named = {**STORY, "description": STORY["description"] + "\n* AC3: the fill answers what the prototype's fill.ts answers for the same page"}
        self.assertEqual(check(SETTLED + "\n\n" + DECIDED, task("ENG-3", "001"), story=named)["ENG-1"], [])

    def test_keep_the_existing_x_in_a_brief_is_a_departure_when_a_decision_says_to_follow_the_prototype(self):
        out = check(SETTLED + "\n\n" + DECIDED, task("ENG-3", "001", "Keep the existing batch and change when the step loop runs."))
        self.assertTrue(any("keeps" not in g and "Keep the existing batch" in g and "D1" in g and "needs-user" in g for g in out["ENG-3"]), out["ENG-3"])
        self.assertEqual(check(SETTLED, task("ENG-3", "001", "Keep the existing batch."))["ENG-3"], [])  # no prototype decision: nothing to depart from

    def test_a_departure_the_product_owner_confirmed_is_named_in_the_brief(self):
        desc = SETTLED + "\n\n" + DECIDED.replace("- D2: Labels stay plain", "- D2: The old batch stays for now")
        ok = check(desc, task("ENG-3", "001", "Keep the existing batch. Departure approved: D2"))
        self.assertEqual(ok["ENG-3"], [])
        self.assertNotEqual(check(desc, task("ENG-3", "001", "Keep the existing batch. Departure approved: D9"))["ENG-3"], [])
        unconfirmed = desc.replace(PO + "\n\n", "(away recommendation, unconfirmed, 2026-12-01)\n\n")
        self.assertNotEqual(check(unconfirmed, task("ENG-3", "001", "Keep the existing batch. Departure approved: D2"))["ENG-3"], [])

    def test_a_built_task_is_not_checked_again(self):
        built = {**task("ENG-3", "001", "Keep the existing batch."), "status": "Done"}
        self.assertEqual(check(SETTLED + "\n\n" + DECIDED, built)["ENG-3"], [])


class Decide(unittest.TestCase):
    MAP = f"## Destination\n\nA fill.\n\n## Decisions so far\n\n- D1: one {PO}\n\n## Not yet specified\n\n- Q1: Which? - Recommendation: A - why\n"

    def run_decide(self, children, new, quote="go"):
        body = {"v": self.MAP}
        def gql(query, variables):
            if "issueUpdate" in query:
                body["v"] = variables["in"]["description"]
                return {"issueUpdate": {"success": True}}
            if "children" in query:
                return {"issue": {"children": {"nodes": children, "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
            return {"issue": {"id": "u1", "identifier": "NEB-1", "description": body["v"]}}
        proj = Path(tempfile.mkdtemp()) / ".compose" / "shop"
        (proj / "results").mkdir(parents=True)
        (proj / "linear.json").write_text(json.dumps({"feature": "NEB-1"}))
        a = SimpleNamespace(repo=".", project="shop", answers=[], quote=quote, accept_all=False, issue=None, change=None, new=[new], replaces=None, closes=["Q1"], drop=[], ruling=False, retract=None, reason=None)
        out = io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=proj), mock.patch.object(fc.fc_linear, "linear_gql", gql), \
                mock.patch.object(fc.fc_linear_cmd, "SETTLE_SECONDS", 0), contextlib.redirect_stdout(out):
            fc.fc_decide.cmd_decide(a)
        return body["v"], out.getvalue()

    def test_a_decision_on_an_issue_with_work_under_it_owes_its_clauses(self):
        body, out = self.run_decide([{"identifier": "NEB-2", "state": {"name": "Todo"}}], "Follow the prototype: one batch, then the step loop")
        self.assertIn("## Decision clauses\n\n- D2: Follow the prototype: one batch, then the step loop - covered by: none", body)
        self.assertNotIn("closes", body.split("## Decision clauses")[1].split("---")[0])
        self.assertIn("list its clauses under `## Decision clauses`", out)
        gaps = fc_clauses.gaps(body, "NEB-1", [])
        self.assertEqual(len(gaps), 1)
        self.assertIn("D2", gaps[0])

    def test_a_decision_before_any_work_is_cut_or_a_build_go_owes_nothing(self):
        body, out = self.run_decide([], "Follow the prototype")
        self.assertNotIn("Decision clauses", body)
        body, out = self.run_decide([{"identifier": "NEB-2", "state": {"name": "Canceled", "type": "canceled"}}], "Follow the prototype")
        self.assertNotIn("Decision clauses", body)
        body, out = self.run_decide([{"identifier": "NEB-2", "state": {"name": "Todo"}}], "build go for NEB-1: yes")
        self.assertNotIn("Decision clauses", body)


if __name__ == "__main__":
    unittest.main()
