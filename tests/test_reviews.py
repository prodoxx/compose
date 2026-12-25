import hermetic  # first: no test sees the real home
import fcntl, json, os, subprocess, tempfile, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from layers_kit import fc
os.environ["HERDR_ENV"] = ""
import fc_reviews as R

LAYER = {"number": 12, "branch": "layer-01", "tasks": ["004"], "below": "main"}


def thread(tid="T1", author="greptile-apps[bot]", line=10, resolved=False, head="h0", last_id=5, kind="Bot"):
    return {"id": tid, "pr": 12, "path": "app.py", "line": line, "resolved": resolved, "author": author, "kind": kind,
            "body": "this drops the error", "last": "this drops the error", "url": "u", "head": head, "last_id": last_id}


class Poll(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "p"
        (self.proj / "results").mkdir(parents=True)
        self.said, self.open = [], {12: [thread()]}
        self.verdict = {"confirmed": True, "evidence": "x = 1", "fix": "x = 2"}
        self.m = {}
        for name, target, kw in (("say", (R.fc_core, "say"), {"side_effect": self.said.append}),
                                 ("reviewers", (R.fc_aireview, "reviewers"), {"return_value": ["greptile-apps"]}),
                                 ("request", (R.fc_aireview, "request"), {}),
                                 ("hand", (R.fc_reviewfix, "hand"), {}),
                                 ("report_stop", (R.fc_ship, "report_stop"), {}),
                                 ("unproven", (R.fc_ship, "unproven"), {"return_value": ([], [])}),
                                 ("layers", (R, "layers"), {"return_value": {12: LAYER}}),
                                 ("own_diff", (R, "own_diff"), {"return_value": "diff one"}),
                                 ("threads", (R, "threads"), {"side_effect": lambda repo, numbers: self.open}),
                                 ("judge", (R, "judge"), {"side_effect": lambda repo, proj, t, layer=None: dict(self.verdict)}),
                                 ("owner", (R, "owner_task"), {"return_value": "004"}),
                                 ("reply", (R, "reply"), {}),
                                 ("resolve", (R, "resolve"), {}),
                                 ("alive", (R.fc_tasks, "run_alive"), {"return_value": False})):
            p = mock.patch.object(*target, **kw)
            self.m[name] = p.start(); self.addCleanup(p.stop)

    def poll(self): return R.poll(Path("/r"), self.proj)

    def outcome(self, tid="T1"): return R.state(self.proj)[tid]["outcome"]

    def test_an_invalid_comment_gets_a_reply_and_stays_open(self):
        self.verdict = {"confirmed": False, "evidence": "a passing test already proves it: test_x", "proof": "test_x", "fix": ""}
        self.assertTrue(self.poll())
        body = self.m["reply"].call_args.args[2]
        self.assertEqual(body, "Not changed: compose's review of this PR found no defect at this line. A passing test already covers it: test_x.")
        self.m["resolve"].assert_not_called()
        self.assertEqual(self.outcome(), "invalid")
        self.assertIn("reviews PR #12 greptile-apps invalid app.py:10", self.said)

    def test_an_unjudged_comment_is_left_for_the_next_poll_and_escalates_on_the_third(self):
        self.verdict = {"confirmed": False, "evidence": "confirm unparseable", "unjudged": True}
        self.poll()
        self.m["reply"].assert_not_called()
        self.assertEqual((self.outcome(), R.state(self.proj)["T1"]["tries"]), ("unjudged", 1))
        self.poll()
        self.m["report_stop"].assert_not_called()
        self.poll()
        self.assertEqual(self.m["judge"].call_count, 3)
        self.assertEqual(self.outcome(), "escalated")
        self.assertEqual(R.state(self.proj)["T1"]["why"], "the review could not judge it")
        self.poll()
        self.assertEqual(self.m["judge"].call_count, 3)  # never judged again
        self.m["reply"].assert_not_called()

    def test_a_valid_comment_goes_to_its_owner_task(self):
        self.poll()
        text = (self.proj / "results" / "004.review.md").read_text()
        self.assertIn("## app.py:10", text)
        self.assertIn("this drops the error", text)
        self.assertIn("x = 2", text)
        self.m["hand"].assert_called_once_with(Path("/r"), self.proj, ["004"])
        rec = R.state(self.proj)["T1"]
        self.assertEqual((rec["outcome"], rec["task"], rec["rounds"]), ("fixing", "004", 1))
        self.m["reply"].assert_not_called()
        self.assertIn("reviews PR #12 greptile-apps valid app.py:10", self.said)

    def test_a_comment_judged_test_asks_for_a_case_only_on_a_task_that_owns_a_test_file(self):
        review = self.proj / "results" / "004.review.md"
        for files, label, asks in ((["app.py", "tests/test_app.py"], True, True), (["app.py", "tests/test_app.py"], False, False), (["app.py"], True, False)):
            self.verdict["test"] = label
            (self.proj / "results" / "reviews.json").unlink(missing_ok=True); review.unlink(missing_ok=True)
            with mock.patch.object(R.fc_tasks, "load_tasks", return_value=[{"id": "004", "files": files, "protected": [], "test": "python3 -m unittest tests/test_app.py"}]):
                self.poll()
            self.assertEqual(review.read_text().strip().endswith("Add one test case for this in tests/test_app.py."), asks, (files, label))

    def test_the_tasks_ready_in_one_poll_go_to_one_run(self):
        self.open = {12: [thread(), thread("T2", line=11)]}
        self.m["owner"].side_effect = lambda repo, proj, layer, below, path, line: {10: "004", 11: "005"}[line]
        self.poll()
        self.m["hand"].assert_called_once_with(Path("/r"), self.proj, ["004", "005"])  # one `run --only 004,005`: two runs started at once would race
        self.assertTrue((self.proj / "results" / "005.review.md").exists())

    def test_a_second_comment_waits_for_the_fix_in_flight_and_goes_after_it(self):
        self.poll()
        self.open = {12: [thread(), thread("T2")]}
        self.poll()
        self.assertEqual(self.m["hand"].call_count, 1)
        self.assertEqual(R.state(self.proj)["T2"]["outcome"], "fixing")
        self.assertEqual((self.proj / "results" / "004.review.md").read_text().count("## app.py:10"), 1)
        time.sleep(0.01)
        (self.proj / "results" / "004.json").write_text(json.dumps({"status": "failed"}))
        self.poll()
        self.assertEqual(self.outcome(), "escalated")
        self.assertEqual(self.m["hand"].call_count, 2)
        self.assertEqual((self.proj / "results" / "004.review.md").read_text().count("## app.py:10"), 1)  # the escalated fix's comments were archived
        self.assertEqual(len(list((self.proj / "results").glob("004.review.*.escalated.md"))), 1)

    def test_a_failed_fix_escalates_every_thread_handed_with_it_and_answers_none(self):
        (self.proj / "results" / "004.json").write_text(json.dumps({"status": "passed", "branch": "new"}))
        self.open = {12: [thread(), thread("T2", line=11)]}
        self.poll()  # both handed to one fix; the task's passed result is kept
        self.assertEqual([r["handed"] for r in R.state(self.proj).values()], [True, True])
        self.result("failed")
        (self.proj / "layer-heads.json").write_text(json.dumps({"layer-01": {"pushed": "abcdef1234567890"}}))  # the layer moved meanwhile
        self.open = {12: [thread(head="abcdef1234567890"), thread("T2", line=11, head="abcdef1234567890")]}
        self.poll()
        self.assertEqual((self.outcome(), self.outcome("T2")), ("escalated", "escalated"))
        self.assertEqual(self.m["report_stop"].call_count, 2)
        self.m["reply"].assert_not_called(); self.m["resolve"].assert_not_called()
        self.assertEqual(json.loads((self.proj / "results" / "004.json").read_text())["branch"], "new")

    def test_a_line_no_task_of_the_layer_changed_escalates(self):
        self.m["owner"].return_value = None
        self.poll()
        self.m["report_stop"].assert_called_once()
        self.assertEqual(self.m["report_stop"].call_args.args[1:3], ("reviews", "PR #12 greptile-apps comment needs you"))
        self.m["reply"].assert_not_called()
        self.m["hand"].assert_not_called()
        self.assertEqual(self.outcome(), "escalated")

    def test_an_outdated_thread_with_no_line_escalates(self):
        self.open = {12: [thread(line=None)]}
        self.poll()
        self.m["owner"].assert_not_called()
        self.m["report_stop"].assert_called_once()
        self.assertEqual(self.outcome(), "escalated")

    def test_a_human_thread_is_never_touched(self):
        self.open = {12: [thread(author="reggie", kind="User"), thread("T2", kind="User")]}  # T2: a person whose login reads like a bot's
        self.poll()
        self.m["judge"].assert_not_called()
        self.m["reply"].assert_not_called()
        self.assertEqual(R.state(self.proj), {})

    def test_a_fourth_round_escalates(self):
        R.save(self.proj, {"T1": {"pr": 12, "bot": "greptile-apps", "path": "app.py", "line": 10, "outcome": "fixed", "task": "004",
                                  "rounds": R.FIX_CAP, "since": 0, "why": "", "seen": 4}})
        self.poll()
        self.m["hand"].assert_not_called()
        self.m["report_stop"].assert_called_once()
        self.assertEqual(self.outcome(), "escalated")

    def test_a_passed_fix_on_github_is_answered_resolved_and_rereviewed_only_where_its_diff_changed(self):
        self.poll()
        (self.proj / "results" / "004.json").write_text(json.dumps({"status": "unproven"}))
        os.utime(self.proj / "results" / "004.json", (time.time() + 5,) * 2)
        self.m["alive"].return_value = True
        self.poll()
        self.assertEqual(self.outcome(), "fixing")  # unproven while its run is live: wait
        (self.proj / "results" / "004.json").write_text(json.dumps({"status": "passed"}))
        os.utime(self.proj / "results" / "004.json", (time.time() + 5,) * 2)
        (self.proj / "layer-heads.json").write_text(json.dumps({"layer-01": {"pushed": "abcdef1234567890"}}))
        self.poll()
        self.assertEqual(self.outcome(), "fixing")  # GitHub still shows the old head
        self.open = {12: [thread(head="abcdef1234567890")]}
        self.poll()
        self.m["reply"].assert_called_once_with(Path("/r"), "T1", "Fixed in abcdef123456.")
        self.m["resolve"].assert_called_once_with(Path("/r"), "T1")
        self.assertEqual(self.outcome(), "fixed")
        self.m["request"].assert_not_called()  # the layer's diff is the same as at the comment
        self.assertIn("reviews PR #12 greptile-apps fixed app.py:10", self.said)

    def test_a_fix_that_changed_the_layer_diff_asks_for_a_new_review(self):
        self.poll()
        self.m["own_diff"].return_value = "diff two"
        (self.proj / "results" / "004.json").write_text(json.dumps({"status": "passed"}))
        os.utime(self.proj / "results" / "004.json", (time.time() + 5,) * 2)
        (self.proj / "layer-heads.json").write_text(json.dumps({"layer-01": {"pushed": "abcdef1234567890"}}))
        self.open = {12: [thread(head="abcdef1234567890")]}
        self.poll()
        self.m["request"].assert_called_once_with(Path("/r"), [12], self.proj)

    def test_an_unproven_fix_with_no_run_left_escalates(self):
        self.poll()
        (self.proj / "results" / "004.json").write_text(json.dumps({"status": "unproven"}))
        os.utime(self.proj / "results" / "004.json", (time.time() + 5,) * 2)
        self.poll()
        self.assertEqual(self.outcome(), "escalated")
        self.m["reply"].assert_not_called()

    def result(self, status, age=-5):
        f = self.proj / "results" / "004.json"
        f.write_text(json.dumps({"status": status}))
        os.utime(f, (time.time() - age,) * 2)

    def age(self, tid, seconds):
        s = R.state(self.proj); s[tid]["since"] -= seconds; R.save(self.proj, s)

    def test_the_reply_never_carries_the_judges_own_words(self):
        self.verdict = {"confirmed": False, "evidence": "evidence is not a quote from the code: x = 1", "fix": ""}
        self.poll()
        self.assertEqual(self.m["reply"].call_args.args[2], "Not changed: compose's review of this PR found no defect at this line.")

    def test_a_kill_between_threads_does_not_repeat_a_reply(self):
        self.verdict = {"confirmed": False, "evidence": "fine as is", "fix": ""}
        self.open = {12: [thread(), thread("T2")]}
        self.m["reply"].side_effect = [None, RuntimeError("killed")]
        with self.assertRaises(RuntimeError):
            self.poll()
        self.m["reply"].side_effect = None
        self.poll()
        self.assertEqual([c.args[1] for c in self.m["reply"].call_args_list], ["T1", "T2", "T2"])  # T2's failed reply is sent again, T1's never
        self.assertEqual(self.m["judge"].call_count, 2)

    def test_a_failed_resolve_does_not_post_the_reply_again(self):
        self.poll()
        self.result("passed")
        (self.proj / "layer-heads.json").write_text(json.dumps({"layer-01": {"pushed": "abcdef1234567890"}}))
        self.open = {12: [thread(head="abcdef1234567890")]}
        self.m["resolve"].side_effect = [RuntimeError("gh down"), None]
        with self.assertRaises(RuntimeError):
            self.poll()
        self.poll()
        self.assertEqual(self.m["reply"].call_count, 1)
        self.assertEqual(self.m["resolve"].call_count, 2)
        self.assertEqual(self.outcome(), "fixed")

    def test_a_fix_with_no_result_within_the_stall_escalates(self):
        self.poll()
        self.poll()
        self.assertEqual(self.outcome(), "fixing")
        self.age("T1", R.STALL + 1)
        self.poll()
        self.assertEqual(self.outcome(), "escalated")
        self.assertIn("no result", R.state(self.proj)["T1"]["why"])

    def test_a_passed_fix_that_never_reaches_its_pr_escalates_after_the_stall(self):
        self.poll()
        self.m["alive"].return_value = True  # a live run does not hold it back
        self.age("T1", 2 * R.STALL)
        self.result("passed", age=R.STALL // 2)
        self.poll()
        self.assertEqual(self.outcome(), "fixing")
        self.result("passed", age=R.STALL + 1)
        self.poll()
        self.assertEqual(self.outcome(), "escalated")
        self.assertIn("did not reach PR #12", R.state(self.proj)["T1"]["why"])
        self.assertIn("early_push is off: compose stack --submit --update pushes it", R.state(self.proj)["T1"]["why"])
        self.m["reply"].assert_not_called()

    def test_with_early_push_on_a_passed_fix_that_never_reaches_its_pr_does_not_blame_early_push(self):
        (self.proj / "verify.json").write_text(json.dumps({"early_push": True}))
        self.poll()
        self.age("T1", 2 * R.STALL)
        self.result("passed", age=R.STALL + 1)
        self.poll()
        self.assertEqual(self.outcome(), "escalated")
        self.assertNotIn("early_push", R.state(self.proj)["T1"]["why"])

    def test_a_fixing_thread_that_leaves_the_watch_keeps_its_task_until_its_fix_ends(self):
        self.poll()
        self.m["alive"].return_value = True
        self.open = {12: [thread("T2")]}  # T1 was resolved by someone while its fix runs
        self.poll()
        self.assertEqual(self.outcome(), "fixing")
        self.assertEqual(self.outcome("T2"), "fixing")
        self.assertEqual(self.m["hand"].call_count, 1)  # T2 waits for T1's fix
        self.result("passed")
        self.m["alive"].return_value = False
        self.poll()
        self.assertEqual(self.outcome(), "fixed")
        self.m["reply"].assert_not_called(); self.m["resolve"].assert_not_called()
        self.assertEqual(self.m["hand"].call_count, 2)  # then T2 goes

    def test_a_fix_that_left_the_watch_and_failed_escalates_once_no_run_is_live(self):
        self.poll()
        self.open = {12: []}
        self.result("failed")
        self.poll()
        self.assertEqual(self.outcome(), "escalated")
        self.m["reply"].assert_not_called()

    def test_a_waiting_comment_closed_before_its_hand_is_dropped(self):
        self.poll()
        self.open = {12: [thread(), thread("T2")]}
        self.poll()
        self.open = {12: [thread()]}  # T2 resolved by a person while it waited
        self.result("passed")
        self.poll()
        self.assertEqual(self.outcome("T2"), "dropped")
        self.assertEqual(self.m["report_stop"].call_count, 0)
        self.assertEqual(self.m["hand"].call_count, 1)
        self.assertIn("reviews PR #12 greptile-apps dropped app.py:10", self.said)

    def test_an_unresolved_fixed_thread_with_no_newer_bot_comment_starts_no_round(self):
        R.save(self.proj, {"T1": {"pr": 12, "bot": "greptile-apps", "path": "app.py", "line": 10, "outcome": "fixed", "task": "004",
                                  "rounds": 1, "since": 0, "why": "", "seen": 5}})
        self.poll()
        self.m["judge"].assert_not_called()
        self.open = {12: [thread(last_id=6)]}
        self.poll()
        self.assertEqual(R.state(self.proj)["T1"]["rounds"], 2)

    def test_the_watcher_ends_when_every_pr_is_closed(self):
        self.open = {}
        self.assertFalse(self.poll())


class Threads(unittest.TestCase):
    def test_one_call_reads_the_open_prs_threads_from_their_first_comment(self):
        c = lambda who, body: {"author": {"login": who, "__typename": "User" if who == "reggie" else "Bot"}, "body": body, "databaseId": 1, "url": "u"}
        data = {"data": {"repository": {
            "p12": {"state": "OPEN", "headRefOid": "h", "reviewThreads": {"nodes": [{"id": "T1", "isResolved": False, "isOutdated": False, "path": "a.py", "line": 3,
                    "comments": {"nodes": [c("greptile-apps", "first"), c("reggie", "no"), c("greptile-apps", "again")]}}]}},
            "p13": {"state": "MERGED", "headRefOid": "g", "reviewThreads": {"nodes": []}}}}}
        calls = []
        with mock.patch.object(R.fc_core, "sh", lambda cmd, cwd, **kw: (calls.append(cmd), subprocess.CompletedProcess(cmd, 0, json.dumps(data), ""))[1]):
            got = R.threads(Path("/r"), [12, 13])
        self.assertEqual(len(calls), 1)
        self.assertIn("author { login __typename }", calls[0][4])
        self.assertEqual(list(got), [12])
        self.assertEqual(got[12][0], {"id": "T1", "pr": 12, "path": "a.py", "line": 3, "resolved": False, "author": "greptile-apps", "kind": "Bot",
                                      "body": "first", "url": "u", "head": "h", "last": "again", "last_id": 1})


class OwnDiff(unittest.TestCase):
    def test_a_layers_own_diff_never_runs_an_external_diff_or_colours(self):
        import fc_layergate
        calls = []
        sh = lambda cmd, cwd=None, check=True, **kw: (calls.append(cmd), subprocess.CompletedProcess(cmd, 0, "", ""))[1]
        with mock.patch.object(R.fc_core, "sh", sh):
            R.own_diff(Path("/r"), LAYER)
            fc_layergate.own_stamp(Path("/r"), "main", "layer-01", [])
        self.assertEqual(calls, [["git", "diff", "--no-ext-diff", "--no-color", "main..layer-01"]] * 2)


class Watcher(unittest.TestCase):
    def test_a_second_watcher_exits(self):
        proj = Path(tempfile.mkdtemp()) / "p"
        (proj / "results").mkdir(parents=True)
        f = open(proj / "results" / "reviews.lock", "w")
        self.addCleanup(f.close)
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        f.write(str(os.getpid())); f.flush()
        said = []
        with mock.patch.object(R.fc_core, "project_dir", return_value=proj), mock.patch.object(R.fc_core, "say", side_effect=said.append), \
             mock.patch.object(R, "poll") as poll:
            R.cmd_reviews(SimpleNamespace(repo="/r", project="p", once=True))
        poll.assert_not_called()
        self.assertEqual(said, [f"reviews already watched by pid {os.getpid()}"])

    def test_one_watcher_polls_once_with_once(self):
        proj = Path(tempfile.mkdtemp()) / "p"
        (proj / "results").mkdir(parents=True)
        with mock.patch.object(R.fc_core, "project_dir", return_value=proj), mock.patch.object(R, "poll", return_value=True) as poll:
            R.cmd_reviews(SimpleNamespace(repo="/r", project="p", once=True))
        poll.assert_called_once()


class Owner(unittest.TestCase):
    """The tests may not run git (hermetic.py), so git answers from a table: a layer is a rebuilt copy of two stacked task branches,
    its commits L1 and L2 new hashes of the tasks' A1 and A2 with the same commit_key (author, author date, files)."""
    BLAME = {1: "B0", 2: "L1", 3: "L2"}
    OWN = {"main..t/001": "A1", "main..t/002": "A1 A2"}
    KEYS = {"L1": "k1", "A1": "k1", "L2": "k2", "A2": "k2", "B0": "k0"}

    def sh(self, cmd, cwd, check=True, **kw):
        out, rc = "", 0
        if cmd[1] == "blame":
            out = f"{self.BLAME[int(cmd[4].split(',')[0])]} 1 1 1\nauthor a\n"
        elif cmd[1] == "merge-base":
            rc = 0 if cmd[3] == "B0" else 1
        elif cmd[1] == "rev-list":
            out = self.OWN.get(cmd[2], "")
        return subprocess.CompletedProcess(cmd, rc, out, "")

    def test_owner_task_blames_to_the_task_whose_commit_matches(self):
        proj = Path(tempfile.mkdtemp())
        with mock.patch.object(R.fc_core, "sh", self.sh), mock.patch.object(R.fc_worktree, "task_branch", lambda repo, proj, tid: f"t/{tid}"), \
             mock.patch.object(R.fc_layerapply, "commit_key", lambda repo, c: self.KEYS[c]):
            layer = {"number": 12, "branch": "layer-01", "tasks": ["001", "002"]}
            self.assertEqual(R.owner_task(Path("/r"), proj, layer, "main", "app.py", 3), "002")
            self.assertEqual(R.owner_task(Path("/r"), proj, layer, "main", "app.py", 2), "001")
            self.assertIsNone(R.owner_task(Path("/r"), proj, layer, "main", "app.py", 1))  # the base's line
            self.assertIsNone(R.owner_task(Path("/r"), proj, layer, "main", "app.py", None))
            self.OWN = {}
            self.assertIsNone(R.owner_task(Path("/r"), proj, layer, "main", "app.py", 3))  # no task of the layer has it


if __name__ == "__main__":
    unittest.main()
