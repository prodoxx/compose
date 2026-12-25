import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, os, sys, unittest
from pathlib import Path
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_ledger, fc_routerec  # noqa: E402  compose.py does not import it, so reach it from bin/ on sys.path

DEPTH = {"choice": "STANDARD", "probabilities": {"STANDARD": 0.72, "DEEP": 0.2, "FAST": 0.08}, "confidence": 0.65}
NO_BUG = {"label": False, "documented": False, "confirmed": False}


def route(**kv):
    return {"workflow": "implement-then-test", "depth": "STANDARD", "decided_by": "jev", "confidence": 0.65, "answers": {"depth": DEPTH},
            "retry": None, "fallback": None, "floor": [], "checks": [], **kv}


def state(files, criteria, other=(), bug=NO_BUG, pin=None):
    return {"task": "T", "criteria": [f"c{i}" for i in range(criteria)], "files": [{"path": p, "top": p.split("/")[0], "exists": e} for p, e in files],
            "other_files": sorted(other), "story": None, "bug": bug, "pin": pin}


class Reason(unittest.TestCase):
    def test_jev_choices_and_floor_after_jevs_own_depth(self):
        r = route(depth="DEEP", floor=["Verification gate", "Secrets"])
        s = state([("bin/x.py", True), ("tests/test_x.py", False)], 3, other=["bin/x.py", "src/y.py"])
        self.assertEqual(fc_routerec.route_reason(r, s), "Jev: depth STANDARD (p 0.72, confidence 0.65), workflow implement-then-test from its proof labels; "
                         "2 files under bin, tests (1 new), 3 criteria, 1 shared with other open tasks; no Bug label; floor DEEP from Verification gate, Secrets")

    def test_jev_pinned_after_retry_with_bug_and_note(self):
        fast = {"choice": "FAST", "probabilities": {"FAST": 0.9, "STANDARD": 0.1}, "confidence": 0.8}
        r = route(workflow="implement-then-test", depth="FAST", answers={"depth": fast}, retry={"callers": {"bin/x.py": ["bin/y.py"]}}, note="policies unavailable: no Linear key")
        s = state([("bin/x.py", True)], 1, bug={"label": True, "documented": True, "confirmed": True}, pin="implement-then-test")
        self.assertEqual(fc_routerec.route_reason(r, s), "Jev: depth FAST (p 0.90, confidence 0.80), workflow implement-then-test pinned after a retry with dependency analysis; "
                         "1 file under bin (0 new), 1 criterion, 0 shared with other open tasks; Bug label, reproduction documented, confirmed; policies unavailable: no Linear key")

    def test_a_pinned_depth_that_fell_back_names_the_confidence_and_the_threshold(self):
        low = {"choice": "DEEP", "probabilities": {"DEEP": 0.4}, "confidence": 0.3}
        r = route(workflow="fix-then-regression-test", depth="STANDARD", decided_by="pin + fallback", confidence=0.3, answers={"depth": low},
                  retry={"unavailable": "trail missing"}, fallback="confidence below 0.6", fell_back=["depth"])
        s = state([("tests/a.py", False), ("bin/b.py", True), ("tests/c.py", False)], 2, other=["bin/b.py", "tests/c.py", "z.py"], pin="fix-then-regression-test")
        self.assertEqual(fc_routerec.route_reason(r, s), "Jev: depth STANDARD fallback (confidence 0.30, below 0.6), workflow fix-then-regression-test pinned"
                         " after a retry, dependency analysis unavailable; 3 files under tests, bin (2 new), 2 criteria, 2 shared with other open tasks; no Bug label")

    def test_a_workflow_decided_by_the_protected_test_says_so(self):
        r = route(workflow="test-first", decided_by="rule + jev", answers={"depth": DEPTH})
        self.assertEqual(fc_routerec.route_reason(r, state(ONE, 1)), f"Jev: depth STANDARD (p 0.72, confidence 0.65), workflow test-first from its protected test; {REST}")
        r = route(workflow="test-first", decided_by="rule + fallback", answers={"depth": DEPTH}, fallback="confidence below 0.6", fell_back=["depth"])
        self.assertEqual(fc_routerec.route_reason(r, state(ONE, 1)), f"Jev: depth STANDARD fallback (confidence 0.65, below 0.6), workflow test-first from its protected test; {REST}")
        r = route(workflow="fix-then-regression-test", decided_by="rule + jev")
        self.assertIn("workflow fix-then-regression-test from its Bug label and protected test;", fc_routerec.route_reason(r, state(ONE, 1, bug={**NO_BUG, "label": True})))

    def test_unsure_labels_are_named_and_an_unreachable_judge_is_a_whole_fallback_so_the_next_route_asks_again(self):
        r = route(decided_by="jev + fallback", fallback="confidence below 0.6", fell_back=["proof2", "proof3"])
        self.assertEqual(fc_routerec.route_reason(r, state(ONE, 1)), f"Jev: depth STANDARD (p 0.72, confidence 0.65), workflow implement-then-test from its proof labels, criteria 2, 3 unsure so check; {REST}")
        r = route(workflow="check-only", decided_by="fallback", answers={}, fallback="Jev unavailable: no key", fell_back=["depth", "proof1"])
        self.assertEqual(fc_routerec.route_reason(r, state(ONE, 1)), f"fallback STANDARD check-only: Jev unavailable: no key; {REST}")


REST = "1 file under bin (0 new), 1 criterion, 0 shared with other open tasks; no Bug label"
ONE = [("bin/x.py", True)]


class CheckOnlyReason(unittest.TestCase):
    def test_a_pinned_check_only_route_with_no_depth_answer_reads_depth_from_check_only(self):
        r = route(workflow="check-only", depth="FAST", decided_by="pin", confidence=None, answers={})
        self.assertEqual(fc_routerec.route_reason(r, state(ONE, 1, pin="check-only")), f"workflow check-only pinned, depth FAST from check-only; {REST}")
        r = route(workflow="check-only", depth="FAST", decided_by="pin", confidence=None, answers={}, retry={"unavailable": "trail missing"}, note="n")
        self.assertEqual(fc_routerec.route_reason(r, state(ONE, 1, pin="check-only")),
                         f"workflow check-only pinned, depth FAST from check-only after a retry, dependency analysis unavailable; {REST}; n")

    def test_a_floored_route_says_the_floor_decided_it(self):
        r = route(workflow="test-first", decided_by="floor", depth="DEEP", floor=["Secrets", "Gate"])
        self.assertEqual(fc_routerec.route_reason(r, state(ONE, 1)),
                         f"Jev: depth STANDARD (p 0.72, confidence 0.65), workflow test-first from the floor, whatever its proof labels say; {REST}; floor DEEP from Secrets, Gate")
        r = route(decided_by="floor", depth="DEEP", confidence=None, answers={}, floor=["Secrets"])
        self.assertEqual(fc_routerec.route_reason(r, state(ONE, 1, pin="check-only")), f"workflow check-only pinned, refused by the floor; {REST}; floor DEEP from Secrets")

R = route(workflow="implement-then-test", proofs=["check", "test", "check"], depth="DEEP", decided_by="pin + jev after retry", confidence=0.7, reason="Jev: depth DEEP; 1 file",
          checks=["python3 -m unittest tests.test_verify", "make e2e"], hash="0123456789abcdef", note="")
SECTION = ("## Route\n\n* workflow: implement-then-test\n* proof: 1 check, 2 test, 3 check\n* depth: DEEP\n* decided by: pin + jev after retry\n* confidence: 0.70\n* reason: Jev: depth DEEP; 1 file\n"
           "* verification requirements: python3 -m unittest tests.test_verify, make e2e\n* context hash: 0123456789abcdef")
FIELDS = {"workflow": "implement-then-test", "proof": "1 check, 2 test, 3 check", "depth": "DEEP", "decided by": "pin + jev after retry", "confidence": "0.70", "reason": "Jev: depth DEEP; 1 file",
          "verification requirements": "python3 -m unittest tests.test_verify, make e2e", "context hash": "0123456789abcdef"}
OLD = "## Route\n\n* workflow: test-first\n* depth: FAST"
FENCE = "```compose\nid: 001\ntest: t\n```\n"


class Section(unittest.TestCase):
    def test_section_lines_with_and_without_confidence_and_checks(self):
        self.assertEqual(fc_routerec.route_section(R), SECTION)
        bare = SECTION.replace("0.70", "-").replace("python3 -m unittest tests.test_verify, make e2e", "none")
        self.assertEqual(fc_routerec.route_section({**R, "confidence": None, "checks": []}), bare)
        one = fc_routerec.route_section({**R, "confidence": 1.0, "checks": ["make e2e"]})
        self.assertEqual(one, SECTION.replace("0.70", "1.00").replace("python3 -m unittest tests.test_verify, make e2e", "make e2e"))

    def test_parse_reads_every_label_with_either_bullet(self):
        self.assertEqual(fc_routerec.parse_route(f"## Goal\nDo it.\n\n{SECTION}\n\n{FENCE}"), FIELDS)
        dashed = SECTION.replace("\n* ", "\n- ").replace("\n- depth", "\nwritten by the CLI\n- depth")
        self.assertEqual(fc_routerec.parse_route(f"{dashed}\n\n## Acceptance criteria\n- works: yes\n"), FIELDS)
        for desc in (f"## Goal\nDo it.\n\n{FENCE}", "### Route\n* workflow: test-first\n", ""):
            self.assertIsNone(fc_routerec.parse_route(desc), desc)

    def test_task_proofs_reads_the_labels_in_order_and_an_unlabelled_task_has_none(self):
        self.assertEqual(fc_routerec.task_proofs(SECTION), ["check", "test", "check"])
        self.assertEqual(fc_routerec.task_proofs(fc_routerec.route_section({**R, "proofs": []})), [])
        for desc in (OLD, fc_routerec.route_section({**R, "proofs": None}), "## Goal\nDo it.\n", ""):
            self.assertIsNone(fc_routerec.task_proofs(desc), desc)

    def test_with_route_replaces_the_section_in_place(self):
        before, after = "## Goal\nDo it.\n\n", "\n\n## Acceptance criteria\n- works\n\n" + FENCE + "after the block\n"
        self.assertEqual(fc_routerec.with_route(before + OLD + after, SECTION), before + SECTION + after)
        self.assertEqual(fc_routerec.with_route(f"{before}{OLD}\n\n{FENCE}", SECTION), f"{before}{SECTION}\n\n{FENCE}")

    def test_the_section_is_replaced_where_it_sits_and_the_compose_blocks_are_never_touched(self):
        # a heading-only Route section was found by its text, which an earlier line holds too (#485: a reroute must never move or add a block)
        earlier = "## Goal\nAdd a `## Route` section.\n\n## Route map\n\nx\n\n"
        for desc in (earlier + "## Route\n\n" + FENCE, earlier + "## Route\n\n* depth: FAST\n\n" + FENCE + "\n" + FENCE.replace("001", "002"), "## Route\n"):
            got = fc_routerec.with_route(desc, SECTION)
            self.assertEqual((got.count("```compose"), got.startswith(earlier) or got == SECTION + "\n"), (desc.count("```compose"), True), desc)
            self.assertEqual(fc_routerec.parse_route(got), FIELDS)
            self.assertEqual(fc_routerec.with_route(got, SECTION), got)
        self.assertEqual(fc.fc_tasks.route_span("## Goal\n\n## Route\n\n* a\n\n```compose\n"), (9, 22))

    def test_without_one_it_goes_right_above_the_compose_block_else_at_the_end(self):
        code = "## Goal\n```python\nx = 1\n```\n"
        self.assertEqual(fc_routerec.with_route(f"{code}\n\n\n{FENCE}after\n", SECTION), f"{code.rstrip()}\n\n{SECTION}\n\n{FENCE}after\n")
        self.assertEqual(fc_routerec.with_route("## Goal\nDo it.\n\n\n", SECTION), f"## Goal\nDo it.\n\n{SECTION}")
        self.assertEqual(fc_routerec.with_route(code, SECTION), f"{code.rstrip()}\n\n{SECTION}")


class Proof(unittest.TestCase):
    def test_the_proof_section_round_trips_and_an_edited_criterion_gets_a_new_id(self):
        story = "## Acceptance criteria\n- AC1: Given a"
        self.assertIsNone(fc_routerec.story_proofs(story))
        desc = fc_routerec.with_proof(story, {1: "hand"})
        self.assertEqual(fc_routerec.story_proofs(desc), {1: "hand"})
        again = fc_routerec.with_proof(desc + "\n## Notes\n\nn\n", {1: "auto", 3: "hand"})
        self.assertEqual((fc_routerec.story_proofs(again), again.count("## Proof"), again.endswith("## Notes\n\nn\n")), ({1: "auto", 3: "hand"}, 1, True))
        self.assertTrue(fc_routerec.proof_current(desc))
        self.assertNotEqual(fc_ledger.story_criterion_id("JOB-1", 1, "Given a"), fc_ledger.story_criterion_id("JOB-1", 1, "Given b"))

    def test_a_fallback_keeps_its_labels_but_is_not_current(self):
        desc = fc_routerec.with_proof("## Acceptance criteria\n- AC1: Given a", {1: "hand"}, fallback=True)
        self.assertIn("* decided by: fallback", desc)
        self.assertEqual((fc_routerec.story_proofs(desc), fc_routerec.proof_current(desc)), ({1: "hand"}, False))

if __name__ == "__main__":
    unittest.main()
