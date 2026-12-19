import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, shutil, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_review  # noqa: E402

PLAN = "## Intent\n\nThe model picks each fill action from a generic page snapshot.\n\n## Decisions so far\n\n- D1: Follow the prototype: no label rules"
RULE = {"file": "src/fill.ts", "line": 9, "severity": "high", "note": "Matches the label against /sponsorship/ and answers it by a client rule: the design says the model picks each action"}
OTHER = {"perspective": "correctness", "severity": "high", "file": "src/util.ts", "line": 3, "note": "add subtracts", "confirmed": True, "evidence": "return a - b", "fix": "return a + b"}
DEPARTS = {**RULE, "perspective": "approach", "confirmed": True, "evidence": "if (/sponsorship/.test(label))", "fix": ""}


class Perspective(unittest.TestCase):
    def review(self, plan, cfg=None, diff="if (/sponsorship/.test(label)) return 'No'\n"):
        """llm_review with the models stubbed: only the approach reviewer raises RULE, every confirm call confirms. Returns (result, the perspectives asked)."""
        asked = []
        def fj(env, system, user, **kw):
            if "strict code reviewer" in system:
                asked.append(system.split("Perspective: ")[1][:20])
                return {"issues": [RULE] if "approach" in system.split("Perspective: ")[1][:40] else []}
            return {"requirement": "The model picks each fill action", "wrong_line": "if (/sponsorship/.test(label))", "fixed_line": "", "proof": "", "confirmed": True}
        with mock.patch.object(fc.fc_models, "fast_json", fj), mock.patch.object(fc.fc_core, "load_env", return_value={}):
            return fc_review.llm_review({"perspectives": ["correctness"], **(cfg or {})}, diff, plan, "", False), asked

    def test_a_plan_with_an_intent_or_decisions_is_reviewed_for_approach_and_a_departure_is_a_finding(self):
        rv, asked = self.review(PLAN)
        self.assertEqual(len(asked), 2)
        self.assertEqual([(i["perspective"], i["file"]) for i in rv["confirmed"]], [("approach", "src/fill.ts")])
        self.assertFalse(rv["pass"])
        self.assertEqual(fc_review.departures(rv["confirmed"]), rv["confirmed"])

    def test_a_plan_with_no_intent_or_decisions_has_no_approach_to_depart_from(self):
        rv, asked = self.review("plan only")
        self.assertEqual((len(asked), rv["confirmed"], rv["pass"]), (1, [], True))

    def test_the_approach_review_is_switched_off_by_the_project(self):
        self.assertEqual(len(self.review(PLAN, {"approach": False})[1]), 1)

    def test_a_perspective_list_that_names_approach_asks_it_once(self):
        self.assertEqual(len(self.review(PLAN, {"perspectives": ["approach"]})[1]), 1)

    def test_the_departure_line_is_a_needs_user_and_names_the_way_out(self):
        line = fc_review.departure_line(DEPARTS)
        self.assertIn(f"needs-user  {fc_review.finding_id(DEPARTS)} src/fill.ts: the approach departs from the design", line)
        self.assertIn("compose decide", line)
        self.assertNotIn("\u2014", line)


class VerifyAndReview(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "feat"
        (self.proj / "results").mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.proj.parent, True)

    def stages(self, confirmed):
        rv = {"pass": False, "issues": confirmed, "confirmed": confirmed, "malformed": 0}
        out = io.StringIO()
        with mock.patch.object(fc.fc_verify.fc_review, "llm_review", return_value=rv), mock.patch.object(fc.fc_verify.fc_increview, "git", return_value=mock.Mock(stdout="", returncode=0)), \
                mock.patch.object(fc.fc_verify, "review_inputs", return_value=("d", "plan", "", [])), mock.patch.object(fc.fc_verify.fc_fixround, "top_task", return_value="264"), \
                mock.patch.object(fc.fc_core, "say"), contextlib.redirect_stdout(out):
            ok, report, findings = fc.fc_verify.run_stages(self.proj, self.proj, {"jev_acceptance": False}, SimpleNamespace(skip_e2e=True, skip_review=False))
        return ok, report, findings, out.getvalue()

    def test_a_departure_fails_verify_goes_up_as_needs_user_and_is_never_handed_to_a_fixer(self):
        ok, report, findings, out = self.stages([DEPARTS, OTHER])
        self.assertFalse(ok)
        self.assertEqual(report["review"]["departures"], [DEPARTS])
        self.assertIn("add subtracts", findings)
        self.assertNotIn("sponsorship", findings)
        self.assertIn(f"needs-user  {fc_review.finding_id(DEPARTS)} src/fill.ts: the approach departs from the design", out)

    def test_a_round_of_only_a_departure_has_no_finding_for_a_fixer(self):
        ok, report, findings, out = self.stages([DEPARTS])
        self.assertEqual((ok, findings), (False, ""))
        self.assertEqual(report["review"]["departures"], [DEPARTS])


if __name__ == "__main__":
    unittest.main()
