import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, os, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_review, fc_fanout  # noqa: E402


def gitdiff(name, size):
    head = f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n"
    return head + "+" + "x" * (size - len(head) - 2) + "\n"


class Packs(unittest.TestCase):
    def test_a_diff_within_one_reviewers_cut_is_one_pack_untouched(self):
        d = gitdiff("a.py", 500)
        self.assertEqual(fc_review.diff_packs(d, 1000), [(d, [])])

    def test_a_bigger_diff_goes_out_in_packs_of_whole_files_in_order_each_within_the_cut(self):
        parts = [gitdiff(f"src/f{i}.py", 400) for i in range(5)]
        packs = fc_review.diff_packs("".join(parts), 1000)
        self.assertEqual([names for _, names in packs], [["src/f0.py", "src/f1.py"], ["src/f2.py", "src/f3.py"], ["src/f4.py"]])
        self.assertEqual("".join(text for text, _ in packs), "".join(parts))  # nothing lost, nothing twice
        self.assertTrue(all(len(text) <= 1000 for text, _ in packs))

    def test_a_file_over_the_cut_is_a_pack_of_its_own_and_is_never_split(self):
        parts = [gitdiff("a.py", 300), gitdiff("big.py", 2500), gitdiff("b.py", 300), gitdiff("c.py", 300)]
        packs = fc_review.diff_packs("".join(parts), 1000)
        self.assertEqual([names for _, names in packs], [["a.py"], ["big.py"], ["b.py", "c.py"]])
        self.assertEqual(packs[1][0], parts[1])

    def test_verifys_pack_of_whole_files_splits_at_its_file_headers_too(self):
        parts = [f"==== {n} ====\n" + "y" * 600 + "\n\n" for n in ("a.py", "lib/b.py", "c.py")]
        packs = fc_review.diff_packs("".join(parts), 1000)
        self.assertEqual([names for _, names in packs], [["a.py"], ["lib/b.py"], ["c.py"]])
        self.assertEqual("".join(text for text, _ in packs), "".join(parts))

    def test_a_line_of_code_that_looks_like_a_header_mid_line_does_not_split(self):
        d = gitdiff("a.py", 700) + gitdiff("b.py", 700).replace("+x", "+s = 'diff --git a/z b/z'x", 1)
        self.assertEqual([names for _, names in fc_review.diff_packs(d, 1000)], [["a.py"], ["b.py"]])


class ReviewPacks(unittest.TestCase):
    def review(self, diff, results, width=4, plan_of=None, cap=1000):
        seen, live, lock = [], [0, 0], threading.Lock()
        def llm(cfg, pack, plan, docs, tests_pass, dismissed=()):
            with lock:
                seen.append((pack, plan, docs, tests_pass, tuple(dismissed)))
                live[0] += 1; live[1] = max(live[1], live[0])
            time.sleep(0.03)
            with lock:
                live[0] -= 1
            r = results[next(i for i, name in enumerate(self.names) if f"/{name} " in pack or f" {name} =" in pack)] if results else {"pass": True, "issues": [], "confirmed": [], "malformed": 0}
            if isinstance(r, Exception):
                raise r
            return r
        said = []
        with mock.patch.object(fc_review, "llm_review", llm), mock.patch.object(fc_review, "PACK_CHARS", cap), mock.patch.object(fc_fanout, "WIDTH", width), \
                mock.patch.object(fc.fc_core, "say", said.append):
            out = fc_review.review_packs({"c": 1}, diff, "PLAN", "DOCS", True, [{"id": "d1"}], plan_of)
        return out, seen, live[1], said

    names = ["f0.py", "f1.py", "f2.py"]

    def test_a_diff_one_reviewer_can_read_is_one_review_of_the_whole_as_before(self):
        d = gitdiff("f0.py", 500)
        want = {"pass": True, "issues": [], "confirmed": [], "malformed": 0}
        out, seen, _, said = self.review(d, [want])
        self.assertEqual((out, seen, said), (want, [(d, "PLAN", "DOCS", True, ({"id": "d1"},))], []))

    def test_a_bigger_diff_is_reviewed_in_packs_side_by_side_and_the_reviews_are_one_result(self):
        diff = "".join(gitdiff(n, 700) for n in self.names)
        i0, i1, i2 = ({"file": n, "severity": s, "note": "n", "confirmed": c} for n, s, c in (("f0.py", "high", True), ("f1.py", "low", False), ("f2.py", "medium", True)))
        results = [{"pass": False, "issues": [i0], "confirmed": [i0], "malformed": 1, "dismissed": [{"id": "x", "file": "f0.py"}]},
                   {"pass": True, "issues": [i1], "confirmed": [], "malformed": 0, "dismissed": [{"id": "x", "file": "f0.py"}]},
                   {"pass": True, "issues": [i2], "confirmed": [i2], "malformed": 2}]
        out, seen, most, said = self.review(diff, results)
        self.assertEqual(out, {"pass": False, "issues": [i0, i1, i2], "confirmed": [i0, i2], "malformed": 3, "packs": 3, "dismissed": [{"id": "x", "file": "f0.py"}]})
        self.assertEqual((len(seen), most, "".join(sorted(p for p, *_ in seen))), (3, 3, diff))
        self.assertEqual(said, [f"review 3 packs of whole files, side by side: the diff is {len(diff)} characters and one reviewer reads 1000"])

    def test_every_pack_must_pass_and_a_packs_error_is_kept(self):
        diff = "".join(gitdiff(n, 700) for n in self.names)
        ok = {"pass": True, "issues": [], "confirmed": [], "malformed": 0}
        out, _, _, _ = self.review(diff, [ok, {**ok, "pass": False, "error": "no review perspective returned a result"}, ok])
        self.assertEqual((out["pass"], out["error"]), (False, "no review perspective returned a result"))
        self.assertTrue(self.review(diff, [ok, ok, ok])[0]["pass"])

    def test_each_pack_gets_the_plan_for_its_own_files_and_the_width_caps_how_many_run_at_once(self):
        diff = "".join(gitdiff(n, 700) for n in self.names)
        _, seen, most, _ = self.review(diff, None, width=2, plan_of=lambda files: "PLAN for " + ",".join(files))
        self.assertEqual((sorted(plan for _, plan, *_ in seen), most), (["PLAN for f0.py", "PLAN for f1.py", "PLAN for f2.py"], 2))

    def test_a_payment_refusal_in_one_pack_reaches_the_caller(self):
        diff = "".join(gitdiff(n, 700) for n in self.names)
        ok = {"pass": True, "issues": [], "confirmed": [], "malformed": 0}
        with self.assertRaises(fc.fc_models.PaymentRequired):
            self.review(diff, [ok, fc.fc_models.PaymentRequired("openrouter", "no credit"), ok])


class ReviewPlan(unittest.TestCase):
    TASKS = [{"id": "001", "title": "A", "body": "brief a", "files": ["a.py"], "protected": ["a_test.py"]},
             {"id": "002", "title": "B", "body": "brief b", "files": ["b.py"], "protected": []},
             {"id": "003", "title": "C", "body": "brief c", "files": ["c.py", "b.py"], "protected": []}]

    def plan(self, files=None, cfg=None):
        with mock.patch.object(fc.fc_tasks, "linear_cache", return_value={"feature": {"description": "FEATURE"}}):
            return fc.fc_verify.review_plan(Path("/p"), cfg or {}, self.TASKS, files)

    def test_the_plan_is_the_feature_then_every_task_in_order_under_the_projects_design_context(self):
        self.assertEqual(self.plan(), "FEATURE\n\n# Task 001: A\nbrief a\n\n# Task 002: B\nbrief b\n\n# Task 003: C\nbrief c")
        self.assertTrue(self.plan(cfg={"review_context": "ctx"}).startswith("DESIGN CONTEXT FROM THE PROJECT (authoritative; do not report these as findings):\nctx\n\nFEATURE"))

    def test_a_packs_plan_puts_the_tasks_that_own_its_files_first_and_keeps_the_rest(self):
        order = lambda plan: [l.split(":")[0] for l in plan.splitlines() if l.startswith("# Task")]
        self.assertEqual(order(self.plan(["b.py"])), ["# Task 002", "# Task 003", "# Task 001"])
        self.assertEqual(order(self.plan(["a_test.py", "zzz.py"])), ["# Task 001", "# Task 002", "# Task 003"])
        self.assertEqual(order(self.plan(["zzz.py"])), ["# Task 001", "# Task 002", "# Task 003"])

    def test_review_inputs_no_longer_cuts_a_big_diff_so_every_file_reaches_a_pack(self):
        repo, big = Path(tempfile.mkdtemp()), "diff --git a/a.py b/a.py\n" + "+x\n" * 100000
        with mock.patch.object(fc.fc_worktree, "project_diff", return_value=big), mock.patch.object(fc.fc_tasks, "linear_cache", return_value={"feature": {}}):
            diff, plan, _, _ = fc.fc_verify.review_inputs(repo, Path("/p"), {}, self.TASKS)
        self.assertEqual((diff, plan.count("# Task")), (big, 3))


class ConfirmClaim(unittest.TestCase):
    CLAIM = {"severity": "medium", "file": "a.py", "line": 1, "note": "n"}

    def judge(self, wrong):
        reply = {"requirement": "r", "wrong_line": wrong, "fixed_line": "x = 2", "proof": "", "confirmed": True}
        with mock.patch.object(fc_review.fc_models, "fast_object", return_value=reply):
            return fc_review.confirm_claim({}, {}, "plan", "+x = 1\n", "", True, dict(self.CLAIM))

    def test_a_claim_is_confirmed_alone_only_when_its_wrong_line_is_quoted_from_the_diff(self):
        self.assertTrue(self.judge("x = 1")["confirmed"])
        got = self.judge("y = 9")
        self.assertFalse(got["confirmed"])
        self.assertIn("not a quote", got["evidence"])

    def test_a_claim_a_passing_test_disproves_names_that_test(self):
        reply = {"requirement": "r", "wrong_line": "x = 1", "fixed_line": "x = 2", "proof": "test_x", "confirmed": True}
        with mock.patch.object(fc_review.fc_models, "fast_object", return_value=reply):
            got = fc_review.confirm_claim({}, {}, "plan", "+x = 1\n+def test_x(): pass\n", "", True, dict(self.CLAIM))
        self.assertEqual((got["confirmed"], got["proof"]), (False, "test_x"))


if __name__ == "__main__":
    unittest.main()
