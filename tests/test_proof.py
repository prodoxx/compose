import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_ac, fc_evidence, fc_ledger, fc_proof, fc_tasks  # noqa: E402

SEEN, TOP = "1" * 40, "2" * 40  # the commit an earlier hand test stood on, and the stack top
SAVE, API = "AC1: Given a form, When I save, Then it says Saved", "AC2: Given a save, When it runs, Then the row is stored"


class Unproven(unittest.TestCase):
    """Story JOB-1: AC1 is `hand` and AC2 `auto`. Task 001 (form.py) covers both, task 002 (other.py) neither."""
    def setUp(self):
        self.repo, self.proj = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()) / "feat"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text('{"feature": "JOB-0"}')
        (self.proj / "verify.json").write_text('{"checks": ["lint", "unit"]}')
        self.changed = set()  # the paths that differ between SEEN and TOP
        p = mock.patch.object(fc.fc_core, "sh", self.git); p.start(); self.addCleanup(p.stop)
        self.sync()

    def git(self, argv, cwd, check=True):
        """What git answers: one branch, the project's, at TOP; a diff of two commits by `self.changed`."""
        if argv[:3] == ["git", "diff", "--quiet"]:
            a, b, _, *paths = argv[3:]
            hit = a != b and (self.changed & set(paths) if paths else self.changed)
            return subprocess.CompletedProcess(argv, int(bool(hit)) if {a, b} <= {SEEN, TOP} else 128, "", "")
        sha = {"HEAD": TOP, "compose/feat": TOP, TOP: TOP, SEEN: SEEN}.get(argv[-1].removesuffix("^{commit}"), "")
        return subprocess.CompletedProcess(argv, 0 if sha else 1, sha + "\n", "")

    def sync(self, save=SAVE, proof="\n\n## Proof\n* AC1: hand\n* AC2: auto\n"):
        task = lambda issue, tid, files, covers: {"id": issue, "title": tid, "parentId": "JOB-1", "status": "In Review", "description":
            f"## Acceptance criteria\n* works\n\n```compose\nid: {tid}\nfiles: {files}\ncovers: {covers}\ntest: true\n```\n"}
        tasks = [task("JOB-2", "001", "form.py", "AC1, AC2"), task("JOB-3", "002", "other.py", "none")]
        story = {"title": "s", "status": "In Progress", "description": f"## Acceptance criteria\n* {save}\n* {API}{proof}"}
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": [fc_tasks.task_from_issue(t) for t in tasks],
                                                                      "issues": {"JOB-1": story, **{t["id"]: t for t in tasks}}}))

    def row(self, issue, phase, source, result, sha=TOP, tid=None, cid=(), detail=""):
        run = fc_ledger.run_id(self.proj, tid) if tid else ""
        fc_evidence.store(self.proj, issue, [fc_ledger.event(run, sha, [tid] if tid else [], cid, phase, source, result, None, detail)])

    def hand(self, result, sha=TOP, text=SAVE):
        self.row("JOB-1", "hand", "handtest", result, sha, cid=[fc_ledger.story_criterion_id("JOB-1", 1, text)])

    def built(self):
        """Task 001 passed its own check, and a verify at the top passed every check."""
        self.row("JOB-2", "final", "run", "pass", tid="001")
        self.checks(lint="pass", unit="pass")

    def checks(self, **results):
        for cmd, result in results.items():
            self.row("JOB-0", "checks", "verify", result, detail=f"{cmd}: exit {int(result != 'pass')}")

    def accept(self, **row):
        (self.proj / "results" / fc_ac.STORE).write_text(json.dumps({"commit": TOP, "stories": {"JOB-1": {"rows": [{"ac": 2, "criterion": API, "choice": "NOT_MET", **row}]}}}))

    def check(self, *expected):
        """The unproven criteria are these (ac, label, a fragment of why), in order."""
        got = fc_proof.unproven(self.repo, self.proj)
        self.assertEqual([(r["story"], r["ac"], r["label"]) for r in got], [("JOB-1", ac, label) for ac, label, _ in expected])
        for r, (_, _, why) in zip(got, expected):
            self.assertIn(why, r["why"])

    def test_a_hand_criterion_needs_a_met_verdict(self):
        self.built()
        self.check(("AC1", "hand", "no hand test verdict: compose handtest"))
        self.assertEqual(fc_proof.hand_todo(self.repo, self.proj), [{"story": "JOB-1", "ac": "AC1", "text": SAVE}])
        self.hand("fail")
        self.check(("AC1", "hand", "hand test verdict was unmet"))
        self.hand("pass")
        self.check()

    def test_a_verdict_stops_counting_when_a_covering_tasks_file_changes(self):
        self.built()
        self.hand("pass", SEEN)
        self.changed = {"other.py"}
        self.check()
        self.changed = {"form.py"}
        self.check(("AC1", "hand", "the code under it changed since its hand test verdict"))

    def test_an_edited_criterion_is_unproven_again(self):
        self.built()
        self.hand("pass")
        self.sync(save=SAVE + " at once")
        self.check(("AC1", "hand", "no hand test verdict"))

    def test_an_auto_criterion_is_proven_by_its_tasks_at_fast_depth(self):
        self.hand("pass")
        self.check(("AC2", "auto", "task 001 has not passed its check"))
        self.row("JOB-2", "final", "run", "pass", tid="001")
        self.check(("AC2", "auto", "no verify has passed its checks at the stack top"))
        self.checks(lint="fail", unit="pass")  # one row per check: the last one passing is not the verify passing
        self.check(("AC2", "auto", "no verify has passed its checks at the stack top"))
        self.checks(lint="pass")  # the next verify at this commit: the ledger keeps only the row that is new
        self.check()

    def test_empty_checks_prove_nothing_and_the_reason_says_so(self):
        self.built()
        self.hand("pass")
        (self.proj / "verify.json").write_text('{"checks": []}')
        self.check(("AC2", "auto", "verify.json has no checks"))

    def test_a_story_with_no_labels_is_not_held_and_is_counted(self):
        self.sync(proof="")
        self.assertEqual(fc_proof.refresh(self.repo, self.proj), [])
        self.assertEqual(json.loads((self.proj / "results" / "proof.json").read_text()), {"commit": TOP, "stories": {}, "unlabelled": 1})

    def test_a_criterion_added_after_the_labels_is_unproven_and_the_roll_up_reads_it(self):
        self.built()
        self.hand("pass")
        self.sync(proof="\n\n## Proof\n* AC1: hand\n")
        self.check(("AC2", "?", "not labelled: compose route"))
        fc_proof.refresh(self.repo, self.proj)
        self.assertEqual(fc_ac.unproven(self.proj, "JOB-1", {1, 2}), [("AC2", "not labelled: compose route")])

    def test_a_dismissed_criterion_is_proven(self):
        self.built()
        self.accept(id="abc", confirmed=True)
        ids = [fc_ledger.story_criterion_id("JOB-1", 1, SAVE), "abc"]  # AC1 by its own id, AC2 by the id verify printed for its NOT_MET
        (self.proj / "dismissed.json").write_text(json.dumps([{"id": i, "reason": "seen by the owner"} for i in ids]))
        self.check()

    def test_a_confirmed_not_met_holds_an_auto_criterion(self):
        self.built()
        self.hand("pass")
        self.accept(confirmed=False)
        self.check()
        self.accept(confirmed=True, evidence="never stored")
        self.check(("AC2", "auto", "not met at the verified tip"))


if __name__ == "__main__":
    unittest.main()
