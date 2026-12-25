import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, sys, unittest
from pathlib import Path
from unittest import mock
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""
_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_routejev  # noqa: E402  (bin is on sys.path now; compose.py does not import it yet)

STATE = {"task": "Greet by name", "criteria": ["works"], "files": [{"path": "bin/x.py", "top": "bin", "exists": True}], "pin": None}
PLAIN = [{"name": "Secrets", "statement": "API keys are checked end to end.", "globs": [], "checks": ["t"]}, {"name": "Docs", "statement": "Docs match the CLI.", "globs": [], "checks": []}]
CALLERS = {"callers": {"bin/x.py": ["bin/y.py"]}}
def ans(choice, conf): return {"choice": choice, "probabilities": {choice: 0.8}, "confidence": conf}
def reply(**answers): return {"model": "jev-test", "answers": answers}
def pick(route, *keys): return tuple(route[k] for k in keys)


class Ask(unittest.TestCase):
    def decide(self, side_effect, state=STATE, cfg=None, plain=()):
        more = mock.Mock(return_value=CALLERS)
        with mock.patch.object(fc.fc_models, "jev_ask", side_effect=side_effect) as ask:
            route = fc_routejev.decide({}, cfg or {}, state, [], list(plain), more)
        return route, ask, more

    def test_questions_follow_the_criteria_and_plain_policies(self):
        q, yn = fc_routejev.route_questions(STATE, PLAIN), {f"policy{i}": ("choice", {"APPLIES", "DOES_NOT_APPLY"}) for i in (0, 1)}
        self.assertEqual({k: (v["type"], set(v["criteria"])) for k, v in q.items()},
                         {"depth": ("choice", {"FAST", "STANDARD", "DEEP"}), "proof1": ("choice", {"TEST", "CHECK"}), **yn})
        self.assertIn(PLAIN[1]["statement"], json.dumps(q["policy1"]["instructions"]))

    def test_confident_answers_route_without_retry(self):
        good = reply(depth=ans("STANDARD", 0.65), proof1=ans("TEST", 0.6), policy0=ans("APPLIES", 0.9))
        route, ask, more = self.decide([good], plain=PLAIN[:1])
        self.assertEqual(route, {"workflow": "test-first", "proofs": ["test"], "depth": "DEEP", "decided_by": "floor", "confidence": 0.6,
                                 "answers": good["answers"], "retry": None, "fallback": None, "fell_back": [], "floor": ["Secrets"], "checks": ["t"]})
        self.assertEqual((ask.call_args.args[2:], more.call_count), ((STATE, fc_routejev.route_questions(STATE, PLAIN[:1]), "Jev route"), 0))
        route, ask, _ = self.decide([reply(depth=ans("FAST", 0.9), proof1=ans("CHECK", 0.9))], state={**STATE, "pin": "fix-then-regression-test"})
        self.assertEqual((ask.call_count, *pick(route, "workflow", "depth", "decided_by", "confidence")), (1, "fix-then-regression-test", "FAST", "pin + jev", 0.9))

    def test_missing_answer_retries_once_with_dependencies(self):
        second = reply(depth=ans("DEEP", 0.9), proof1=ans("TEST", 0.8))
        route, ask, more = self.decide([reply(depth=ans("FAST", 0.9)), second])
        self.assertEqual(ask.call_args_list[1].args[2:], ({**STATE, "dependencies": CALLERS}, ask.call_args_list[0].args[3], "Jev route retry"))
        self.assertEqual((more.call_count, *pick(route, "workflow", "depth", "decided_by", "retry", "answers")), (1, "implement-then-test", "DEEP", "jev after retry", CALLERS, second["answers"]))

    def test_an_unsure_depth_alone_falls_back_to_standard_and_the_sure_label_stands(self):
        route, ask, _ = self.decide([reply(depth=ans("DEEP", 0.7), proof1=ans("TEST", 0.9))] * 2, cfg={"route_threshold": 0.8})
        self.assertEqual((ask.call_count, *pick(route, "depth", "workflow", "decided_by", "fallback", "fell_back", "confidence")),
                         (2, "STANDARD", "implement-then-test", "jev after retry + fallback", "confidence below 0.8", ["depth"], 0.7))

    def test_jev_raising_falls_back_at_once_and_payment_propagates(self):
        route, ask, more = self.decide(RuntimeError("no key"))
        self.assertEqual((route, ask.call_count, more.call_count), ({"workflow": "check-only", "proofs": ["check"], "depth": "STANDARD", "decided_by": "fallback", "confidence": None, "answers": {},
                                 "retry": None, "fallback": "Jev unavailable: no key", "fell_back": ["depth", "proof1"], "floor": [], "checks": []}, 1, 0))
        self.assertRaises(fc.fc_models.PaymentRequired, self.decide, fc.fc_models.PaymentRequired("openrouter", "top up"))


TWO = {**STATE, "criteria": ["parses the date", "the button is blue"], "bug": {"label": False}, "test": None}


class Proofs(unittest.TestCase):
    def decide(self, side_effect, **state):
        with mock.patch.object(fc.fc_models, "jev_ask", side_effect=side_effect):
            return fc_routejev.decide({}, {}, {**TWO, **state}, [], [], mock.Mock(return_value=CALLERS))

    def test_each_criterion_gets_the_judges_label(self):
        route = self.decide([reply(depth=ans("STANDARD", 0.9), proof1=ans("TEST", 0.9), proof2=ans("CHECK", 0.9))])
        self.assertEqual(pick(route, "proofs", "workflow"), (["test", "check"], "implement-then-test"))

    def test_a_fast_task_is_all_check_and_is_not_asked(self):
        route = self.decide([reply(depth=ans("FAST", 0.9), proof1=ans("TEST", 0.9), proof2=ans("TEST", 0.9))])
        self.assertEqual(pick(route, "proofs", "workflow"), (["check", "check"], "check-only"))

    def test_an_unsure_or_unreachable_judge_means_check_never_test_first(self):
        unsure = reply(depth=ans("DEEP", 0.2), proof1=ans("TEST", 0.2), proof2=ans("TEST", 0.2))
        for said in ([unsure, unsure], RuntimeError("no key")):
            with self.subTest(said=said):
                self.assertEqual(pick(self.decide(said), "proofs", "workflow", "depth"), (["check", "check"], "check-only", "STANDARD"))

    def test_a_bug_label_alone_forces_no_regression_test(self):
        route = self.decide([reply(depth=ans("STANDARD", 0.9), proof1=ans("CHECK", 0.9), proof2=ans("CHECK", 0.9))], bug={"label": True})
        self.assertEqual(route["workflow"], "check-only")

    def test_a_protected_test_keeps_test_first_and_counts_as_test(self):
        state = {**TWO, "test": {"protected": ["tests/test_x.py"], "command": "t"}}
        with mock.patch.object(fc.fc_models, "jev_ask", side_effect=[reply(depth=ans("DEEP", 0.9))]) as ask:
            route = fc_routejev.decide({}, {}, state, [], [], mock.Mock(return_value=CALLERS))
        self.assertEqual((route["workflow"], set(route["proofs"])), ("test-first", {"test"}))
        self.assertEqual((set(ask.call_args.args[3]), ask.call_count, *pick(route, "depth", "decided_by")), ({"depth"}, 1, "DEEP", "rule + jev"))

    def test_a_pin_then_a_bug_label_win_over_a_protected_test_and_its_labels_stay_test(self):
        for pin, want in ((None, "fix-then-regression-test"), ("implement-then-test", "implement-then-test"), ("check-only", "check-only")):
            with self.subTest(pin=pin):
                route = self.decide([reply(depth=ans("STANDARD", 0.9))], test={"protected": ["tests/test_x.py"], "command": "t"}, bug={"label": True}, pin=pin)
                self.assertEqual(pick(route, "workflow", "proofs"), (want, ["test", "test"]))


class Stories(unittest.TestCase):
    def labels(self, said, criteria, browser=True):
        with mock.patch.object(fc.fc_models, "jev_ask", side_effect=said) as self.ask:
            return fc_routejev.story_labels({}, {}, criteria, browser)

    def test_story_criteria_are_labelled_hand_or_auto(self):
        said = [reply(s1=ans("HAND", 0.9), s2=ans("AUTO", 0.9))]
        self.assertEqual(self.labels(said, ["Given a card, Then the card shows", "Given a job, Then the job is queued"]), (["hand", "auto"], False))

    def test_an_unsure_judge_means_hand_an_unreachable_one_is_a_fallback_and_payment_propagates(self):
        for said, fallback in (([reply(s1=ans("AUTO", 0.2))], False), ([reply()], False), (RuntimeError("no key"), True)):
            with self.subTest(said=said):
                self.assertEqual(self.labels(said, ["Given a"]), (["hand"], fallback))
        self.assertRaises(fc.fc_models.PaymentRequired, self.labels, fc.fc_models.PaymentRequired("openrouter", "top up"), ["Given a"])

    def test_a_project_with_no_browser_product_is_all_auto_and_is_not_asked(self):
        self.assertEqual((self.labels([], ["Given a"], browser=False), self.ask.called), ((["auto"], False), False))


GATE = {"name": "Gate", "statement": "Verify decides what ships.", "globs": ["bin/x.py"], "checks": ["v"]}
TRIO = [{"name": "Secrets", "statement": "Keys.", "globs": [], "checks": ["t", "v"]}, {"name": "Docs", "statement": "Docs.", "globs": [], "checks": ["d"]},
        {"name": "Style", "statement": "Style.", "globs": [], "checks": ["t"]}]
SURE = {"depth": ans("STANDARD", 0.9), "proof1": ans("TEST", 0.9)}


class Floor(unittest.TestCase):
    def decide(self, side_effect, matched=(), plain=()):
        with mock.patch.object(fc.fc_models, "jev_ask", side_effect=side_effect) as ask:
            return fc_routejev.decide({}, {}, STATE, list(matched), list(plain), mock.Mock(return_value=CALLERS)), ask.call_count

    def test_glob_match_and_applying_plain_policies_floor_deep_and_force_test_first(self):
        good = reply(**SURE, policy0=ans("DOES_NOT_APPLY", 0.6), policy1=ans("APPLIES", 0.9), policy2=ans("DOES_NOT_APPLY", 0.95))
        bare, _ = self.decide([good])
        self.assertEqual(pick(bare, "depth", "floor", "checks"), ("STANDARD", [], []))
        route, calls = self.decide([good], [GATE], TRIO)
        self.assertEqual((route, calls), ({**bare, "workflow": "test-first", "decided_by": "floor", "depth": "DEEP", "floor": ["Gate", "Docs"], "checks": ["v", "d"]}, 1))

    def test_floor_reads_the_last_reply_and_an_unsure_policy_floors_without_a_fallback(self):
        first = reply(**SURE, policy0=ans("APPLIES", 0.9), policy1=ans("DOES_NOT_APPLY", 0.4), policy2=ans("APPLIES", 0.9))
        last = reply(**SURE, policy0=ans("DOES_NOT_APPLY", 0.3), policy1=ans("DOES_NOT_APPLY", 0.9))
        route, calls = self.decide([first, last], [GATE], TRIO)
        self.assertEqual((calls, *pick(route, "fallback", "depth", "floor", "checks")), (2, None, "DEEP", ["Gate", "Secrets", "Style"], ["v", "t"]))

    def test_jev_unavailable_plain_policies_keep_checks_but_set_no_floor(self):
        route, _ = self.decide(RuntimeError("no key"), plain=TRIO)
        self.assertEqual(pick(route, "depth", "floor", "checks", "fallback"), ("STANDARD", [], ["t", "v", "d"], "Jev unavailable: no key"))
        route, _ = self.decide(RuntimeError("no key"), [GATE], TRIO)
        self.assertEqual(pick(route, "depth", "floor", "checks"), ("DEEP", ["Gate"], ["v", "t", "d"]))


CHECK = {**STATE, "check": "python3 -m unittest tests/test_a.py"}
RECORDED = {"recorded": {"workflow": "check-only", "depth": "FAST", "checks": []}, "pin": "check-only"}


class CheckOnlyDecide(unittest.TestCase):
    def decide(self, side_effect, state=CHECK, matched=(), plain=()):
        with mock.patch.object(fc.fc_models, "jev_ask", side_effect=side_effect) as ask:
            return fc_routejev.decide({}, {}, state, list(matched), list(plain), mock.Mock(return_value=CALLERS)), ask

    def test_a_check_only_pin_asks_no_depth_and_with_no_question_left_makes_no_call(self):
        pinned = {**CHECK, "pin": "check-only"}
        self.assertEqual(fc_routejev.route_questions(pinned, []), {})
        route, ask = self.decide([], state=pinned)
        self.assertEqual((ask.call_count, *pick(route, "workflow", "depth", "decided_by", "answers", "confidence")), (0, "check-only", "FAST", "pin", {}, None))
        route, ask = self.decide([reply(policy0=ans("DOES_NOT_APPLY", 0.9))], state=pinned, plain=PLAIN[:1])
        self.assertEqual((ask.call_count, set(ask.call_args.args[3]), *pick(route, "workflow", "depth")), (1, {"policy0"}, "check-only", "FAST"))

    def test_a_floor_turns_check_only_into_test_first_deep_decided_by_floor(self):
        gate = {"name": "Gate", "statement": "Verify.", "globs": ["bin/x.py"], "checks": ["v"]}
        want = ("test-first", "DEEP", "floor", ["Gate"], ["v"])
        route, _ = self.decide([reply(proof1=ans("CHECK", 0.9), depth=ans("FAST", 0.9))], matched=[gate])
        self.assertEqual(pick(route, "workflow", "depth", "decided_by", "floor", "checks"), want)
        route, ask = self.decide([], state={**CHECK, "pin": "check-only"}, matched=[gate])
        self.assertEqual((ask.call_count, *pick(route, "workflow", "depth", "decided_by", "floor", "checks")), (0, *want))
        route, _ = self.decide([reply(proof1=ans("CHECK", 0.9), depth=ans("FAST", 0.9), policy0=ans("APPLIES", 0.9))], plain=PLAIN[:1])
        self.assertEqual(pick(route, "workflow", "depth", "decided_by", "floor"), ("test-first", "DEEP", "floor", ["Secrets"]))

    def test_a_floored_task_counts_every_criterion_as_test(self):
        gate = {"name": "Gate", "statement": "Verify.", "globs": ["bin/x.py"], "checks": []}
        for first, bug, want in (("CHECK", False, "test-first"), ("TEST", False, "test-first"), ("TEST", True, "fix-then-regression-test")):
            with self.subTest(first=first, bug=bug):
                said = reply(depth=ans("STANDARD", 0.9), proof1=ans(first, 0.9), proof2=ans("CHECK", 0.9))
                route, _ = self.decide([said], state={**TWO, "bug": {"label": bug}}, matched=[gate])
                self.assertEqual(pick(route, "workflow", "proofs", "depth"), (want, ["test", "test"], "DEEP"))

    def test_a_reassessment_keeps_check_only_asks_the_depth_and_a_floor_only_deepens(self):
        state = {**CHECK, **RECORDED}
        self.assertEqual(set(fc_routejev.route_questions(state, [])), {"depth"})
        route, ask = self.decide([reply(depth=ans("STANDARD", 0.9))], state=state)
        self.assertEqual((ask.call_count, *pick(route, "workflow", "depth")), (1, "check-only", "STANDARD"))
        route, _ = self.decide([reply(depth=ans("FAST", 0.9))], state=state, matched=[{"name": "Gate", "statement": "V.", "globs": ["bin/x.py"], "checks": []}])
        self.assertEqual(pick(route, "workflow", "depth", "floor"), ("check-only", "DEEP", ["Gate"]))

    def test_the_fallback_keeps_a_check_only_pin_at_fast(self):
        route, _ = self.decide(RuntimeError("no key"), state={**CHECK, "pin": "check-only"}, plain=PLAIN[:1])
        self.assertEqual(pick(route, "workflow", "depth", "fallback"), ("check-only", "FAST", "Jev unavailable: no key"))
