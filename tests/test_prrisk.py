import hermetic  # first: no test sees the real home
import json, os, subprocess, tempfile, unittest
from pathlib import Path
from unittest import mock
from layers_kit import fc
os.environ["HERDR_ENV"] = ""

prrisk = fc.fc_stack.fc_prrisk
ROUTE = ("Build it.\n\n## Route\n\n* workflow: test-first\n* depth: DEEP\n* decided by: jev\n* confidence: 0.90\n"
         "* reason: 3 files under src; floor DEEP from Auth\n* verification requirements: login e2e\n* context hash: h\n")
DIFFS = {"main...compose/p-layer-01": "diff --git a/auth.py b/auth.py\n--- a/auth.py\n+++ b/auth.py\n@@\n+token = read()\n",
         "compose/p-layer-01...compose/p-layer-02": "diff --git a/menu.py b/menu.py\n--- a/menu.py\n+++ b/menu.py\n@@\n+open()\n"}
LAYERS = [{"branch": "compose/p-layer-01", "base": "main", "tasks": ["groundwork", "001"]}, {"branch": "compose/p-layer-02", "base": "compose/p-layer-01", "tasks": ["002"]}]
TASKS = [{"id": "001", "title": "Read the token", "linear": "NEB-1"}, {"id": "002", "title": "Open the menu", "linear": "NEB-2"}]
FINDINGS = [{"file": "./auth.py", "line": 4, "severity": "medium", "note": "the token is read twice"},
            {"file": "other.py", "line": None, "severity": "low", "note": "unused import"}]


class Assess(unittest.TestCase):
    """A passing verify asks the fast model how risky each layer's own diff is to merge, and keeps the answer for the stack to read."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / "p"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": [], "issues": {"NEB-1": {"description": ROUTE}}}))
        self.asked, self.said, self.replies = [], [], []
        def sh(cmd, *a, **k):
            return subprocess.CompletedProcess(cmd, 0, DIFFS.get(cmd[-1], ""), "")
        def fast_object(env, system, user, shape, key, **kw):
            self.asked.append((system, user, shape, key))
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        for p in (mock.patch.object(fc.fc_core, "sh", sh), mock.patch.object(fc.fc_core, "say", self.said.append),
                  mock.patch.object(fc.fc_models, "fast_object", fast_object), mock.patch.object(fc.fc_models, "fast_env", return_value={})):
            p.start(); self.addCleanup(p.stop)

    def assess(self, **kw):
        return prrisk.assess("/repo", self.proj, LAYERS, ["groundwork-001", "002"], TASKS, **kw)

    def kept(self):
        return json.loads((self.proj / "results" / "risk.json").read_text())

    def test_each_layer_is_judged_on_its_own_diff_and_the_answer_is_kept_under_the_key_of_its_diff(self):
        self.replies = [{"risk_level": "High", "risk_rationale": " It changes how the token\n is read. "}, {"risk_level": "low", "risk_rationale": "One new menu."}]
        self.assess(findings=FINDINGS)
        self.assertEqual(self.kept(), {"groundwork-001": {"level": "high", "rationale": "It changes how the token is read.", "diff": prrisk.diff_key(DIFFS["main...compose/p-layer-01"])},
                                       "002": {"level": "low", "rationale": "One new menu.", "diff": prrisk.diff_key(DIFFS["compose/p-layer-01...compose/p-layer-02"])}})
        (system, first, shape, key), (_, second, _, _) = self.asked
        self.assertEqual((shape, key), ('{"risk_level": "low|medium|high", "risk_rationale": str}', "risk_level"))
        for words in ("well-bounded, mostly cosmetic, or straightforward with little ambiguity", "safe to merge first with concerns addressed as follow-ups",
                      "should not be merged without explicit human approval", "one short sentence"):
            self.assertIn(words, system)
        self.assertIn("+token = read()", first)
        self.assertNotIn("+open()", first)
        self.assertIn("- Read the token (built at depth DEEP: 3 files under src; floor DEEP from Auth; checks required: login e2e)", first)
        self.assertIn("- [medium] auth.py:4: the token is read twice", first)
        self.assertNotIn("unused import", first)  # a finding on a file this layer does not change is not this layer's
        self.assertIn("+open()", second)
        self.assertIn("- Open the menu\n", second)  # no route: its title alone
        self.assertIn("REVIEW FINDINGS STILL OPEN ON ITS FILES:\nnone", second)
        self.assertEqual(self.said, ["risk   high    layer 1 of 2 (compose/p-layer-01)  It changes how the token is read.",
                                     "risk   low     layer 2 of 2 (compose/p-layer-02)  One new menu."])

    def test_a_layer_whose_own_diff_is_unchanged_is_not_asked_about_again_unless_fresh(self):
        self.replies = [{"risk_level": "low", "risk_rationale": "A."}, {"risk_level": "low", "risk_rationale": "B."}]
        self.assess()
        with mock.patch.dict(DIFFS, {"compose/p-layer-01...compose/p-layer-02": DIFFS["compose/p-layer-01...compose/p-layer-02"] + "+close()\n"}):
            self.replies = [{"risk_level": "medium", "risk_rationale": "C."}]
            self.assess()
        self.assertEqual(len(self.asked), 3)
        self.assertEqual([self.kept()[n]["rationale"] for n in ("groundwork-001", "002")], ["A.", "C."])
        self.replies = [{"risk_level": "low", "risk_rationale": "D."}, {"risk_level": "low", "risk_rationale": "E."}]
        self.assess(fresh=True)
        self.assertEqual([self.kept()[n]["rationale"] for n in ("groundwork-001", "002")], ["D.", "E."])

    def test_a_layer_a_rebase_moved_with_the_same_change_keeps_its_answer(self):
        """A land or a chain rebase gives the layer new blob ids and line numbers, not another change: no second call."""
        self.replies = [{"risk_level": "low", "risk_rationale": "A."}, {"risk_level": "low", "risk_rationale": "B."}]
        self.assess()
        moved = {k: v.replace("--- a/", "index 1a2b3c4..5d6e7f8 100644\n--- a/", 1).replace("@@\n", "@@ -10,2 +40,3 @@\n", 1) for k, v in DIFFS.items()}
        with mock.patch.dict(DIFFS, moved):
            self.assess()
        self.assertEqual(len(self.asked), 2)

    def test_a_reply_that_is_no_assessment_or_a_call_that_fails_leaves_that_layer_without_one(self):
        self.replies = [{"risk_level": "severe", "risk_rationale": "x"}, RuntimeError("rate limited")]
        self.assess()
        self.assertEqual(self.kept(), {})
        self.assertEqual(self.said, ["risk   not assessed  layer 1 of 2 (compose/p-layer-01): the reply names no level and reason",
                                     "risk   not assessed  layer 2 of 2 (compose/p-layer-02): RuntimeError: rate limited"])
        self.replies = [{"risk_level": "low", "risk_rationale": ""}, {"risk_level": "low", "risk_rationale": "x" * 400}]
        self.assess()
        self.assertEqual(list(self.kept()), ["002"])
        self.assertEqual(len(self.kept()["002"]["rationale"]), prrisk.RATIONALE_CHARS)
        self.replies = [{"risk_level": "low", "risk_rationale": "word " * 80}, {"risk_level": "low", "risk_rationale": "B."}]
        self.assess(fresh=True)
        self.assertEqual(self.kept()["groundwork-001"]["rationale"], ("word " * 59).strip() + "...")  # cut at a word

    def test_a_layer_is_judged_from_the_ref_it_was_cut_on_not_from_the_review_base(self):
        """#498: a review base (`testing`) behind its upstream has the layers cut on `origin/testing`; a diff from the stale base reads the
        upstream's new commits as the layer's, so the model named files the layer never touched."""
        layers = [{**LAYERS[0], "base": "origin/main"}, LAYERS[1]]
        stale = "main...compose/p-layer-01"
        self.replies = [{"risk_level": "low", "risk_rationale": "A."}, {"risk_level": "low", "risk_rationale": "B."}]
        with mock.patch.dict(DIFFS, {stale: DIFFS[stale] + "diff --git a/deploy.sh b/deploy.sh\n--- a/deploy.sh\n+++ b/deploy.sh\n@@\n+echo $SECRET\n",
                                     "origin/main...compose/p-layer-01": DIFFS[stale]}):
            prrisk.assess("/repo", self.proj, layers, ["groundwork-001", "002"], TASKS)
        self.assertIn("+token = read()", self.asked[0][1])
        self.assertNotIn("deploy.sh", self.asked[0][1])

    def test_a_layer_with_no_diff_is_not_asked_about_and_a_regrouped_layers_old_answer_is_dropped(self):
        (self.proj / "results" / "risk.json").write_text(json.dumps({"001-002": {"level": "low", "rationale": "Old.", "diff": "d9"}}))
        self.replies = [{"risk_level": "low", "risk_rationale": "A."}]
        with mock.patch.dict(DIFFS, {"compose/p-layer-01...compose/p-layer-02": ""}):
            self.assess()
        self.assertEqual(list(self.kept()), ["groundwork-001"])
        self.assertEqual(len(self.asked), 1)

    def test_the_review_model_judges_it_when_one_is_set(self):
        seen = []
        self.replies = [{"risk_level": "low", "risk_rationale": "A."}, {"risk_level": "low", "risk_rationale": "B."}]
        with mock.patch.object(fc.fc_config, "REVIEW_MODEL", "claude:opus"), \
                mock.patch.object(fc.fc_models, "fast_object", lambda env, *a, **k: seen.append(env.get("TEXT_MODEL")) or self.replies.pop(0)):
            self.assess()
        self.assertEqual(seen, ["claude:opus", "claude:opus"])


class RiskLines(unittest.TestCase):
    """The stack reads the kept assessment of a layer, and only while the layer's own diff is the one that was judged."""
    LAYER = {"branch": "compose/p-layer-01", "base": "main"}

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / "p"
        (self.proj / "results").mkdir(parents=True)
        self.diff = DIFFS["main...compose/p-layer-01"]
        sh = lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, self.diff, "")
        p = mock.patch.object(fc.fc_core, "sh", sh); p.start(); self.addCleanup(p.stop)

    def keep(self, **entry):
        (self.proj / "results" / "risk.json").write_text(json.dumps({"001": {"level": "low", "rationale": "One new menu.", "diff": prrisk.diff_key(DIFFS["main...compose/p-layer-01"]), **entry}}))

    def lines(self, name="001"):
        return prrisk.risk_lines("/repo", self.proj, name, self.LAYER)

    def test_the_line_is_the_mark_the_level_and_the_reason(self):
        for level, line in (("low", "✅ Low: One new menu."), ("medium", "⚠️ Medium: One new menu."), ("high", "🚨 High: One new menu.")):
            self.keep(level=level)
            self.assertEqual(self.lines(), [line])

    def test_no_line_without_an_assessment_of_this_layer_as_it_stands(self):
        self.assertEqual(self.lines(), [])  # no file
        self.keep()
        self.assertEqual(self.lines("002"), [])  # another layer's
        self.diff += "+more()\n"
        self.assertEqual(self.lines(), [])  # the layer changed since it was judged
        self.diff = DIFFS["main...compose/p-layer-01"]
        for bad in ({"level": "severe"}, {"rationale": ""}, {"diff": ""}):
            self.keep(**bad)
            self.assertEqual(self.lines(), [])
        (self.proj / "results" / "risk.json").write_text("{not json")
        self.assertEqual(self.lines(), [])


class Refresh(unittest.TestCase):
    """A submit judges the layers again before it writes their PRs, so a layer changed since its verify has the assessment of what it holds."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / "p"
        (self.proj / "results").mkdir(parents=True)
        self.asked = []
        sh = lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, DIFFS.get(cmd[-1], ""), "")
        for p in (mock.patch.object(fc.fc_core, "sh", sh), mock.patch.object(fc.fc_core, "say"), mock.patch.object(fc.fc_models, "fast_env", return_value={}),
                  mock.patch.object(fc.fc_models, "fast_object", lambda env, system, user, *a, **k: self.asked.append(user) or {"risk_level": "low", "risk_rationale": "Fine."})):
            p.start(); self.addCleanup(p.stop)

    def refresh(self):
        return prrisk.refresh("/repo", self.proj, LAYERS, ["groundwork-001", "002"], TASKS)

    def test_a_layer_changed_since_its_verify_is_judged_and_one_that_was_not_costs_no_call(self):
        self.refresh()
        self.assertEqual(len(self.asked), 2)
        self.refresh()
        self.assertEqual(len(self.asked), 2)
        with mock.patch.dict(DIFFS, {"main...compose/p-layer-01": DIFFS["main...compose/p-layer-01"] + "+fix()\n"}):
            self.refresh()
        self.assertEqual(len(self.asked), 3)
        self.assertIn("+fix()", self.asked[2])

    def test_the_findings_of_the_last_verify_are_told_to_the_model(self):
        (self.proj / "results" / "verify.json").write_text(json.dumps({"rounds": [{}, {"review": {"confirmed": FINDINGS}}]}))
        self.refresh()
        self.assertIn("- [medium] auth.py:4: the token is read twice", self.asked[0])

    def test_a_project_with_its_review_off_judges_nothing(self):
        (self.proj / "verify.json").write_text(json.dumps({"review": False}))
        self.assertEqual(self.refresh(), {})
        self.assertEqual(self.asked, [])


class WithRisk(unittest.TestCase):
    """The Risk Assessment of a body a person has edited is set alone: everything else of the body stays as it is."""
    BODY = "## Why\nIt broke.\n\n## What changed\n- Keep it\n\n## Risk Assessment\n✅ Low: Old.\n\n## How it was tested\n- compose verify passed\n\n## Tickets\n- https://linear.app/x"
    NEW = ["🚨 High: New."]

    def test_the_section_is_replaced_where_it_stands(self):
        self.assertEqual(prrisk.with_risk(self.BODY, self.NEW), self.BODY.replace("✅ Low: Old.", "🚨 High: New."))

    def test_what_a_person_added_after_the_section_or_anywhere_else_stays(self):
        body = self.BODY.replace("✅ Low: Old.\n", "✅ Low: Old.\n\nReviewer note: ask QA.\n") + "\n\nFollow-up: JOB-9"
        self.assertEqual(prrisk.with_risk(body, self.NEW), body.replace("✅ Low: Old.", "🚨 High: New."))
        last = "## Why\nIt broke.\n\n## Risk Assessment\n✅ Low: Old.\n\nA note."
        self.assertEqual(prrisk.with_risk(last, self.NEW), "## Why\nIt broke.\n\n## Risk Assessment\n🚨 High: New.\n\nA note.")

    def test_a_body_without_the_section_gets_it_after_what_changed_else_before_how_it_was_tested_else_at_the_end(self):
        bare = self.BODY.replace("## Risk Assessment\n✅ Low: Old.\n\n", "")
        self.assertEqual(prrisk.with_risk(bare, self.NEW), self.BODY.replace("✅ Low: Old.", "🚨 High: New."))
        self.assertEqual(prrisk.with_risk("## Why\nx\n\n## How it was tested\n- y", self.NEW), "## Why\nx\n\n## Risk Assessment\n🚨 High: New.\n\n## How it was tested\n- y")
        self.assertEqual(prrisk.with_risk("Just words.", self.NEW), "Just words.\n\n## Risk Assessment\n🚨 High: New.")

    def test_a_layer_with_no_assessment_loses_the_stale_section_and_nothing_else(self):
        self.assertEqual(prrisk.with_risk(self.BODY, []), self.BODY.replace("## Risk Assessment\n✅ Low: Old.\n\n", ""))
        self.assertEqual(prrisk.with_risk("## Why\nx\n\n## Risk Assessment\n✅ Low: Old.", []), "## Why\nx")
        self.assertEqual(prrisk.with_risk("## Why\nx", []), "## Why\nx")

    def test_a_body_a_web_edit_gave_crlf_line_endings_keeps_them(self):
        crlf = self.BODY.replace("\n", "\r\n")
        self.assertEqual(prrisk.with_risk(crlf, self.NEW), crlf.replace("✅ Low: Old.", "🚨 High: New."))


if __name__ == "__main__":
    unittest.main()
