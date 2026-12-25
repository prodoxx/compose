import hermetic  # first: no test sees the real home
import argparse, io, json, os, re, shutil, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""
import test_proof  # its fixture: story JOB-1, whose AC1 is `hand` and AC2 `auto`, both built, on a stubbed git
from test_proof import SAVE, SEEN, TOP, fc
import fc_evidence, fc_handtest, fc_layers, fc_ledger  # noqa: E402


class Verdict(unittest.TestCase):
    git, sync, result, row = test_proof.Unproven.git, test_proof.Unproven.sync, test_proof.Unproven.result, test_proof.Unproven.row

    def setUp(self):
        test_proof.Unproven.setUp(self)
        p = mock.patch.object(fc_layers, "chain_order", return_value=["layer-001", TOP]); p.start(); self.addCleanup(p.stop)
        self.frame = self.repo / "0007.png"
        self.frame.write_text("")

    def test_a_verdict_is_a_ledger_row_on_the_story_at_the_stack_top(self):
        ev = fc_handtest.verdict(self.repo, self.proj, "JOB-1", 1, True, "it says Saved", self.frame, "qa")
        self.assertEqual((ev["phase"], ev["source"], ev["result"], ev["commit_sha"]), ("hand", "handtest", "pass", TOP))
        self.assertEqual(ev["criterion_id"], [fc_ledger.story_criterion_id("JOB-1", 1, SAVE)])
        self.assertEqual(ev["detail"], "qa: it says Saved; frame 0007.png")
        self.assertEqual([r["event_id"] for r in fc_evidence.rows(self.proj, "JOB-1")], [ev["event_id"]])
        proof = lambda: [ac for ac, _ in json.loads((self.proj / "results" / "proof.json").read_text())["stories"]["JOB-1"]]
        self.assertEqual(proof(), ["AC2"])
        self.assertEqual(fc_handtest.verdict(self.repo, self.proj, "JOB-1", 1, False, "nothing shows", self.frame, "qa")["result"], "fail")
        self.assertEqual(proof(), ["AC1", "AC2"])

    def test_the_hand_test_starts_on_the_unproven_hand_criteria_on_none_when_all_are_proven_and_the_old_way_without_covers(self):
        def start():
            out, started = io.StringIO(), []
            with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch("sys.stdout", out), mock.patch.object(fc.fc_core, "free_port", return_value=9411), \
                    mock.patch.object(fc.fc_crew, "cmd_crew", side_effect=started.append):
                fc_handtest.cmd_handtest(SimpleNamespace(repo=str(self.repo), project="feat", extra=None, print_=False, verdict=None))
            return out.getvalue(), [s.brief for s in started]
        out, briefs = start()
        self.assertEqual(len(briefs), 2)
        for brief in briefs:  # only the unproven `hand` criterion, not the `auto` one
            self.assertIn(f"The criteria this hand test has to see, by story:\nJOB-1\n- {SAVE}\n", brief)
            self.assertNotIn("row is stored", brief)
        test_proof.Unproven.hand(self, "pass")
        self.assertEqual(start(), (f"no hand criterion is unproven at {TOP[:7]}\n", []))
        self.sync(first=None, other=None)  # labelled, and its tasks predate `covers:`: nothing says which criteria are built
        out, briefs = start()
        self.assertIn("1 stories have tasks without covers: their criteria cannot be judged; add covers: to the task blocks\n", out)
        self.assertEqual(len(briefs), 2)
        for brief in briefs:
            self.assertIn("each story's acceptance criteria", brief)
            self.assertNotIn("The criteria this hand test has to see", brief)

    def test_a_verdict_names_the_commit_of_the_hand_test_its_frame_is_from_and_the_stack_top_for_a_frame_from_elsewhere(self):
        run = self.proj / "results" / "handtest" / "20261224-090000"
        (run / "frames").mkdir(parents=True)
        (run / "top").write_text(SEEN)
        frame = run / "frames" / "0007.png"
        frame.write_text("")
        self.assertEqual(fc_handtest.verdict(self.repo, self.proj, "JOB-1", 1, True, "it says Saved", frame, "qa")["commit_sha"], SEEN)
        self.assertEqual(json.loads((self.proj / "results" / "proof.json").read_text())["commit"], TOP)
        by_hand = fc_handtest.verdict(self.repo, self.proj, "JOB-1", 1, True, "it says Saved", self.frame, "ana")  # a person's screenshot of today's build
        self.assertEqual(by_hand["commit_sha"], TOP)  # not the commit of the older hand test

    def test_the_verdict_that_clears_a_storys_last_unproven_criterion_starts_the_roll_up(self):
        (self.proj / "results" / "verify.json").write_text(json.dumps({"passed": True, "head": TOP}))
        with mock.patch.object(fc_handtest.fc_linear, "linear_reconcile") as roll:
            fc_handtest.verdict(self.repo, self.proj, "JOB-1", 1, True, "it says Saved", self.frame, "qa")
            roll.assert_not_called()  # AC2 still waits for its checks
            test_proof.Unproven.checks(self)
            fc_handtest.verdict(self.repo, self.proj, "JOB-1", 1, True, "it says Saved", self.frame, "qa")
        roll.assert_called_once_with(self.proj, verified=True)  # a full verify passed at this top, so the feature may go In Review too

    def test_a_verdict_without_its_frame_or_for_a_criterion_not_labelled_hand_is_refused(self):
        def refused(why, sid="JOB-1", n=1, frame=self.frame):
            with self.assertRaisesRegex(SystemExit, why):
                fc_handtest.verdict(self.repo, self.proj, sid, n, True, "seen", frame, "qa")
        refused("missing.png", frame=Path("missing.png"))
        refused("auto", n=2)
        refused("no criterion AC9", n=9)
        refused("JOB-7", sid="JOB-7")
        self.sync(proof="")
        refused("compose route")
        self.assertEqual(fc_evidence.rows(self.proj, "JOB-1"), [])

    def test_the_verdict_flags_are_read_strictly(self):
        def run(value, seen="seen", frame=str(self.frame)):
            a = argparse.Namespace(repo=str(self.repo), project="feat", verdict=value, seen=seen, frame=frame, by="qa")
            with mock.patch.object(fc_handtest.fc_core, "project_dir", return_value=self.proj), mock.patch("builtins.print"):
                fc_handtest.cmd_handtest(a)
        for value in ("JOB-1:AC1", "JOB-1:AC1=Met", "JOB-1:AC1=met ", "JOB-1:1=met", "AC1=met"):
            with self.assertRaisesRegex(SystemExit, "<story>:AC<n>=met"):
                run(value)
        with self.assertRaisesRegex(SystemExit, "--seen"):
            run("JOB-1:AC1=met", seen=None)
        with self.assertRaisesRegex(SystemExit, "--frame"):
            run("JOB-1:AC1=met", frame=None)
        self.assertEqual(fc_evidence.rows(self.proj, "JOB-1"), [])
        run("JOB-1:AC1=unmet")
        self.assertEqual([r["result"] for r in fc_evidence.rows(self.proj, "JOB-1")], ["fail"])


class HandTest(unittest.TestCase):
    """The hand test is two teammates on one browser: a driver that acts and a QA that watches the same port and run folder."""
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.proj = self.repo / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)

    def handtest(self, print_, extra=None, crew=None):
        (self.proj / "linear.json").write_text(json.dumps({"feature": "NEB-9"}))
        out, started = io.StringIO(), []
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch("sys.stdout", out), mock.patch.object(fc.fc_core, "free_port", return_value=9411), \
                mock.patch.object(fc.fc_layers, "stack_top", return_value=TOP), \
                mock.patch.object(fc.fc_crew, "cmd_crew", side_effect=crew or started.append):
            fc.fc_handtest.cmd_handtest(SimpleNamespace(repo=str(self.repo), project="p", extra=extra, print_=print_, verdict=None))
        return out.getvalue(), started

    def test_under_deny_without_a_browser_host_no_teammate_starts_and_with_one_they_do(self):
        where = lambda **kw: fc.fc_handtest.fc_where.Where({"browser_host": None, "verify_host": None, "verify_e2e_on": "local", "local_runs": "deny", **kw}, {})
        with mock.patch.object(fc.fc_handtest.fc_where, "resolve", return_value=where()), self.assertRaises(SystemExit) as c:
            self.handtest(False)
        self.assertIn("local_runs is deny and no browser_host is set", str(c.exception))
        self.assertFalse((self.proj / "results" / "handtest").exists())
        with mock.patch.object(fc.fc_handtest.fc_where, "resolve", return_value=where()):
            self.assertEqual(self.handtest(True)[1], [])  # --print only prints
        with mock.patch.object(fc.fc_handtest.fc_where, "resolve", return_value=where(browser_host="air")):
            self.assertEqual(len(self.handtest(False)[1]), 2)

    def test_print_shows_both_briefs_on_one_port_and_run_folder_and_starts_nothing(self):
        out, started = self.handtest(True, extra="Sign in as demo@shop.test")
        self.assertEqual(started, [])
        self.assertFalse((self.proj / "results" / "handtest").exists())
        driver, qa = out.split("===== handtest\n")[1], out.split("===== handtest-qa\n")[1].split("===== handtest\n")[0]
        run = re.search(r"results/handtest/\d{8}-\d{6}", qa).group(0)
        for brief in (driver, qa):
            self.assertIn("BP_PORT=9411", brief)
            self.assertIn(f"{run}/steps.md", brief)
            self.assertIn("NEB-9", brief)
            self.assertIn("Sign in as demo@shop.test", brief)
        self.assertIn('bp record "" ', qa)
        self.assertIn("compose crew prompt --project p --role handtest", qa)
        self.assertIn("qa: finished", driver)

    def test_start_opens_the_run_folder_and_starts_qa_before_the_driver(self):
        out, started = self.handtest(False)
        self.assertEqual([s.role for s in started], ["handtest-qa", "handtest"])
        self.assertTrue(all(s.action == "start" and s.project == "p" and s.model is None for s in started))
        self.assertEqual(len(list((self.proj / "results" / "handtest").iterdir())), 1)
        self.assertIn("findings land in", out)
        shutil.rmtree(self.proj / "results" / "handtest")
        with self.assertRaises(SystemExit):  # a start that was refused leaves no teammate, and no run folder with a `top` nobody tested
            self.handtest(False, crew=[None, SystemExit("did not start")])
        self.assertEqual(list((self.proj / "results" / "handtest").iterdir()), [])
        with self.assertRaises(SystemExit), mock.patch.object(fc.fc_crew, "crew_record", return_value={"name": "up"}):  # the driver came up but waits at a dialog: the test goes on once the lead answers it
            self.handtest(False, crew=[None, SystemExit("blocked")])
        self.assertEqual([p.read_text() for p in (self.proj / "results" / "handtest").glob("*/top")], [TOP])


if __name__ == "__main__":
    unittest.main()
