import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_designjudge, fc_fixround, fc_increview, fc_review  # noqa: E402


class Git:
    """The stack as git answers about it: commits in order, each with the file it adds; `base` is the fork point."""
    def __init__(self):
        self.commits, self.mb = [], "m" * 40
    def add(self, name, text="x"):
        self.commits.append((f"{len(self.commits) + 1:040x}", name, text))
        return self.commits[-1][0]
    def diff(self, after=None):
        i = next((n + 1 for n, c in enumerate(self.commits) if c[0] == after), 0)
        return "".join(f"diff --git a/{n} b/{n}\n+{t}\n" for _, n, t in self.commits[i:])
    def sh(self, cmd, cwd=None, check=True, **k):
        args, out, code = cmd[1:], "", 0
        if args[:2] == ["rev-parse", "HEAD"]:
            out = self.commits[-1][0]
        elif args[0] == "rev-parse":
            pass
        elif args[0] == "merge-base" and "--is-ancestor" in args:
            code = 0 if any(c[0] == args[2] for c in self.commits) else 1
        elif args[0] == "merge-base":
            out = self.mb
        elif args[0] == "diff":
            rng = args[-1]
            after = rng.split("..")[0] if ".." in rng and "..." not in rng else None
            out = self.diff(after) if "--name-only" not in args else "\n".join(n for _, n, _ in self.commits[next((k + 1 for k, c in enumerate(self.commits) if c[0] == after), 0):]) + "\n"
        return subprocess.CompletedProcess(cmd, code, out, "")


class Run(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "feat"
        (self.proj / "results").mkdir(parents=True)
        self.git, self.seen, self.say = Git(), [], []
        self.reply = lambda diff: {"pass": True, "issues": [], "confirmed": [], "malformed": 0}
        self.git.add("a.py"), self.git.add("b.py")

    def packs(self, cfg, diff, plan, docs, tests_pass, dismissed=(), plan_of=None):
        self.seen.append((diff, plan, tuple(d["id"] for d in dismissed)))
        return self.reply(diff)

    def stages(self, **flags):
        a = SimpleNamespace(skip_e2e=True, skip_review=False, **flags)
        cfg = {"review_base": "main", "jev_acceptance": False}
        with mock.patch.object(fc.fc_core, "sh", self.git.sh), mock.patch.object(fc_review, "review_packs", self.packs), \
                mock.patch.object(fc.fc_tasks, "built_tasks", return_value=[]), mock.patch.object(fc.fc_tasks, "linear_cache", return_value={"feature": {}}), \
                mock.patch.object(fc.fc_fleet, "verify_panes"), mock.patch.object(fc.fc_fleet, "stage"), mock.patch.object(fc_designjudge, "stage", return_value=True), \
                mock.patch.object(fc_fixround, "held_findings", return_value=[]), mock.patch.object(fc.fc_core, "say", self.say.append), \
                mock.patch.object(fc_increview.fc_core, "say", self.say.append), contextlib.redirect_stdout(io.StringIO()):
            return fc.fc_verify.run_stages(Path("/repo"), self.proj, cfg, a)

    def test_the_second_verify_after_a_new_layer_reviews_only_that_layer_and_the_line_names_the_range(self):
        _, report, _ = self.stages()
        first = self.git.commits[-1][0]
        self.assertEqual(self.seen[0][0], self.git.diff())  # the whole stack
        self.assertIn("whole stack (no earlier review is recorded)", report["review"]["range"]["text"])
        self.git.add("c.py", "fix")
        _, report, _ = self.stages()
        self.assertEqual(len(self.seen), 2)
        self.assertIn("diff --git a/c.py", self.seen[1][0])
        self.assertNotIn("a.py", self.seen[1][0])
        self.assertIn("INCREMENTAL REVIEW", self.seen[1][1])
        self.assertEqual(report["review"]["range"]["from"], first)
        self.assertTrue(any(f"incremental from {first[:9]}" in s and "1 file(s)" in s for s in self.say), self.say)

    def test_full_review_reads_the_whole_stack_again(self):
        self.stages()
        self.git.add("c.py")
        _, report, _ = self.stages(full_review=True)
        self.assertEqual(self.seen[1][0], self.git.diff())
        self.assertIn("--full-review", report["review"]["range"]["text"])

    def test_a_rewritten_stack_a_moved_fork_point_and_a_missing_record_read_the_whole_stack_and_say_why(self):
        self.stages()
        self.git.commits[-1] = (f"{99:040x}", "b.py", "x")  # the reviewed tip is gone
        self.stages()
        self.assertIn("not in the stack any more", self.seen_range())
        self.stages()
        self.git.mb = "n" * 40
        self.git.add("d.py")
        self.stages()
        self.assertIn("fork point", self.seen_range())
        self.assertEqual(self.seen[-1][0], self.git.diff())
        fc_increview.reviewed_file(self.proj).write_text("{damaged")
        self.stages()
        self.assertIn("no earlier review", self.seen_range())

    def seen_range(self):
        return " ".join(s for s in self.say if "review " in s)

    def test_a_stack_whose_tip_was_reviewed_pays_for_no_call(self):
        self.stages()
        _, report, _ = self.stages()
        self.assertEqual(len(self.seen), 1)
        self.assertEqual((report["review"]["pass"], report["review"]["range"]["chars"]), (True, 0))

    def high(self, file, note="breaks"):
        return {"file": file, "line": 3, "severity": "high", "note": note, "perspective": "correctness", "confirmed": True, "evidence": "e"}

    def test_a_confirmed_finding_in_a_file_the_delta_did_not_touch_stays_open_and_one_in_a_touched_file_goes_to_the_reviewers_again(self):
        found = [self.high("a.py", "old a"), self.high("b.py", "old b")]
        self.reply = lambda diff: {"pass": False, "issues": found, "confirmed": found, "malformed": 0}
        self.stages()
        self.reply = lambda diff: {"pass": True, "issues": [], "confirmed": [], "malformed": 0}  # the delta review finds nothing in b.py: it was fixed
        self.git.add("b.py", "fixed")
        _, report, findings = self.stages()
        self.assertIn("old b", self.seen[1][1])  # put to the reviewers again, as a finding to recheck
        self.assertNotIn("old a", self.seen[1][1])
        rv = report["review"]
        self.assertEqual([(i["file"], i["carried"]) for i in rv["confirmed"]], [("a.py", True)])
        self.assertFalse(rv["pass"])
        self.assertEqual(len(findings.parts if hasattr(findings, "parts") else [findings]), 1)
        self.assertIn("old a", findings)
        self.assertEqual([i["note"] for i in json.loads(fc_increview.reviewed_file(self.proj).read_text())["open"]], ["old a"])

    def test_a_finding_dismissed_since_is_not_carried(self):
        found = [self.high("a.py", "old a")]
        self.reply = lambda diff: {"pass": False, "issues": found, "confirmed": found, "malformed": 0}
        self.stages()
        fc_review.keep_dismissal(self.proj, found[0], "it is false")
        self.reply = lambda diff: {"pass": True, "issues": [], "confirmed": [], "malformed": 0}
        self.git.add("c.py")
        _, report, _ = self.stages()
        self.assertEqual((report["review"]["confirmed"], report["review"]["pass"]), ([], True))
        self.assertEqual(self.seen[1][2], (fc_review.finding_id(found[0]),))  # and the reviewers are given it

    def test_a_review_with_a_tool_error_or_an_unjudged_claim_is_not_recorded_as_read(self):
        self.reply = lambda diff: {"pass": False, "issues": [], "confirmed": [], "malformed": 0, "error": "1 confirm call(s) failed: x"}
        self.stages()
        self.assertFalse(fc_increview.reviewed_file(self.proj).exists())
        self.reply = lambda diff: {"pass": True, "issues": [{"file": "a.py", "severity": "high", "note": "n", "confirmed": False, "unjudged": True}], "confirmed": [], "malformed": 0}
        self.stages()
        self.assertFalse(fc_increview.reviewed_file(self.proj).exists())


class DismissedClaimsAreToldPerFile(unittest.TestCase):
    def test_the_confirm_call_is_told_the_dismissals_of_the_claims_own_file_even_when_twenty_newer_ones_exist(self):
        dismissed = [{"id": "old", "file": "src/x.py", "note": "the x claim", "reason": "r"}] + [{"id": f"d{n}", "file": f"o{n}.py", "note": f"n{n}", "reason": "r"} for n in range(25)]
        asked = []
        issue = {"file": "src/x.py", "line": 1, "severity": "high", "note": "the same x claim, reworded"}
        def fast_object(env, system, user, schema, key):
            asked.append(user)
            return {"requirement": "r", "wrong_line": "", "fixed_line": "", "proof": "", "confirmed": False}
        with mock.patch.object(fc.fc_models, "fast_json_whole", return_value={"issues": [issue]}), mock.patch.object(fc.fc_models, "fast_object", fast_object):
            fc_review.llm_review({"perspectives": ["correctness"]}, "diff", "plan", "", True, dismissed)
        self.assertIn("the x claim", asked[0])
        self.assertEqual(asked[0].count("(reason:"), 20)


if __name__ == "__main__":
    unittest.main()
