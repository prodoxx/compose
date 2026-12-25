import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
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
    """Story JOB-1: AC1 is `hand` and AC2 `auto`. Task 001 (form.py) covers both and is built, task 002 (other.py) covers neither and is not."""
    def setUp(self):
        self.repo, self.proj = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()) / "feat"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text('{"feature": "JOB-0"}')
        (self.proj / "verify.json").write_text('{"checks": ["lint", "unit"]}')
        self.changed = set()  # the paths that differ between SEEN and TOP
        p = mock.patch.object(fc.fc_core, "sh", self.git); p.start(); self.addCleanup(p.stop)
        self.sync()
        self.result("001", "passed")

    def git(self, argv, cwd, check=True):
        """What git answers: one branch, the project's, at TOP; a diff of two commits by `self.changed`."""
        if "--quiet" in argv:
            a, b, _, *paths = argv[argv.index("--quiet") + 1:]
            hit = a != b and (self.changed & set(paths) if paths else self.changed)
            return subprocess.CompletedProcess(argv, int(bool(hit)) if {a, b} <= {SEEN, TOP} else 128, "", "")
        sha = {"HEAD": TOP, "compose/feat": TOP, TOP: TOP, SEEN: SEEN}.get(argv[-1].removesuffix("^{commit}"), "")
        return subprocess.CompletedProcess(argv, 0 if sha else 1, sha + "\n", "")

    def sync(self, save=SAVE, proof="\n\n## Proof\n* AC1: hand\n* AC2: auto\n", other="none", state="In Review", here=True, first="AC1, AC2"):
        """The synced story and tasks; task 001 covers `first` and task 002 `other` (None: its block has no `covers:`), which stands in `state` and is another repo's unless `here`."""
        task = lambda issue, tid, files, covers: {"id": issue, "title": tid, "parentId": "JOB-1", "status": "In Review", "description":
            f"## Acceptance criteria\n* works\n\n```compose\nid: {tid}\nfiles: {files}\n" + (f"covers: {covers}\n" if covers else "") + "test: true\n```\n"}
        tasks = [task("JOB-2", "001", "form.py", first), task("JOB-3", "002", "other.py", other)]
        tasks[1]["status"] = state
        story = {"title": "s", "status": "In Progress", "description": f"## Acceptance criteria\n* {save}\n* {API}{proof}"}
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": [fc_tasks.task_from_issue(t) for t in tasks[:1 + here]], "elsewhere": [] if here else [{"id": "002"}],
                                                                      "issues": {"JOB-1": story, **{t["id"]: t for t in tasks}}}))

    def result(self, tid, status):
        (self.proj / "results" / f"{tid}.json").write_text(json.dumps({"status": status}))

    def row(self, issue, phase, source, result, sha=TOP, cid=(), detail=""):
        fc_evidence.store(self.proj, issue, [fc_ledger.event("", sha, [], cid, phase, source, result, None, detail)])

    def hand(self, result, sha=TOP, text=SAVE):
        self.row("JOB-1", "hand", "handtest", result, sha, cid=[fc_ledger.story_criterion_id("JOB-1", 1, text)])

    def checks(self, results=(("lint", "pass"), ("unit", "pass"))):
        """One verify at the top: a row per check."""
        for cmd, result in results:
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
        self.checks()
        self.check(("AC1", "hand", "no hand test verdict: compose handtest"))
        self.assertEqual(fc_proof.hand_todo(self.repo, self.proj), [{"story": "JOB-1", "ac": "AC1", "text": SAVE}])
        self.hand("fail")
        self.check(("AC1", "hand", "hand test verdict was unmet"))
        self.hand("pass")
        self.check()
        self.sync(other="AC1")  # seen and met: what it waits on is a task, not another hand test
        self.check(("AC1", "hand", "task 002 has not passed its check"))
        self.assertEqual(fc_proof.hand_todo(self.repo, self.proj), [])

    def test_a_verdict_stops_counting_when_a_covering_tasks_file_changes(self):
        self.checks()
        self.hand("pass", SEEN)
        self.changed = {"other.py"}
        self.check()
        self.changed = {"form.py"}
        self.check(("AC1", "hand", "the code under it changed since its hand test verdict"))

    def test_an_edited_criterion_is_unproven_again(self):
        self.checks()
        self.hand("pass")
        self.sync(save=SAVE + " at once")
        self.check(("AC1", "hand", "no hand test verdict"))

    def test_an_auto_criterion_is_proven_by_its_tasks_at_fast_depth(self):
        self.hand("pass")
        self.check(("AC2", "auto", "no verify has passed its checks at the stack top"))
        self.checks([("lint", "fail"), ("unit", "pass")])  # one row per check: the last one passing is not the verify passing
        self.check(("AC2", "auto", "no verify has passed its checks at the stack top"))
        self.checks([("lint", "pass")])  # the next verify at this commit: the ledger keeps only the row that is new
        self.check()

    def test_a_check_that_flips_at_one_commit_stands_by_its_last_run(self):
        self.hand("pass")
        for result in ("fail", "pass", "fail", "pass"):  # fail, pass, fail then pass, fail, pass: a repeat is the same event recorded again
            self.checks([("lint", result), ("unit", "pass")])
            self.check(*[("AC2", "auto", "no verify has passed its checks at the stack top")] * (result == "fail"))

    def test_a_hand_verdict_that_flips_at_one_commit_stands_by_the_last_one(self):
        self.checks()
        for result in ("fail", "pass", "fail", "pass"):
            self.hand(result)
            self.check(*[("AC1", "hand", "hand test verdict was unmet")] * (result == "fail"))

    def test_a_task_of_another_repo_holds_the_criterion_until_it_is_done(self):
        self.hand("pass")
        self.checks()
        self.sync(other="AC2", state="In Progress", here=False)
        self.check(("AC2", "auto", "task 002 has not passed its check"))
        self.sync(other="AC2", state="Done", here=False)
        self.check()

    def test_only_the_commands_now_in_checks_are_judged_also_where_verify_moved_their_paths(self):
        self.hand("pass")
        (self.proj / "verify.json").write_text(json.dumps({"checks": ["lint", f"sh {self.repo}/unit.sh"]}))
        (self.proj / "results" / "slots.json").write_text('{"stackroot": "/slot"}')
        self.checks([("lint", "pass"), ("unit", "fail")])  # `unit` was replaced after it failed; the new command has not run yet
        self.check(("AC2", "auto", "no verify has passed its checks at the stack top"))
        self.checks([("sh /slot/unit.sh", "pass")])
        self.check()

    def test_a_task_done_by_hand_with_no_ledger_row_counts_once_the_checks_pass(self):
        self.result("001", "hand_done")
        self.hand("pass")
        self.checks()
        self.check()

    def test_a_criterion_is_judged_only_once_a_task_that_covers_it_is_built(self):
        self.hand("pass")
        self.checks()
        self.sync(other="AC2")
        self.check(("AC2", "auto", "task 002 has not passed its check"))
        self.result("001", "failed")
        self.check()
        self.assertEqual(fc_proof.refresh(self.repo, self.proj), [])
        self.assertEqual(json.loads((self.proj / "results" / "proof.json").read_text())["stories"], {})  # not judged, which is not proven

    def test_a_labelled_story_whose_tasks_name_no_criteria_is_counted_as_not_judged_and_never_as_proven(self):
        self.checks()
        self.sync(first=None, other=None)  # planned before `covers:`, labelled by a later run
        self.assertEqual(fc_proof.refresh(self.repo, self.proj), [])
        kept = json.loads((self.proj / "results" / "proof.json").read_text())
        self.assertEqual((kept["stories"], kept["unlabelled"], kept.get("uncovered")), ({}, 0, 1))
        self.assertEqual(fc_proof.hand_todo(self.repo, self.proj), [])
        self.assertIn("1 stories have tasks without covers: their criteria cannot be judged; add covers: to the task blocks", fc_proof.verify_lines(self.repo, self.proj, TOP))

    def test_empty_checks_and_a_judge_switched_off_prove_nothing_and_the_reason_says_so(self):
        self.checks()
        self.hand("pass")
        self.check()  # no judge ran (a FAST verify) and the judge is on: proven
        (self.proj / "verify.json").write_text('{"checks": []}')
        self.check(("AC1", "hand", "verify.json has no checks"), ("AC2", "auto", "verify.json has no checks"))
        self.assertEqual(fc_proof.hand_todo(self.repo, self.proj), [])  # seen and met: no hand test clears it
        (self.proj / "verify.json").write_text('{"checks": ["lint", "unit"], "jev_acceptance": false}')
        self.check(("AC2", "auto", "the acceptance judge is off in verify.json (jev_acceptance)"))

    def test_a_story_with_no_labels_is_counted_and_only_a_confirmed_not_met_holds_it(self):
        self.sync(proof="")
        self.assertEqual(fc_proof.refresh(self.repo, self.proj), [])
        kept = json.loads((self.proj / "results" / "proof.json").read_text())
        self.assertEqual([kept[k] for k in ("commit", "stories", "holds_push", "unlabelled")], [TOP, {}, 0, 1])
        self.assertEqual(fc_ac.unproven(self.proj, "JOB-1", {2}), [])
        self.accept(confirmed=True, evidence="never stored")
        self.assertEqual(fc_ac.unproven(self.proj, "JOB-1", {2}), [("AC2", "not met at the verified tip 2222222 (never stored)")])

    def test_a_criterion_added_after_the_labels_is_unproven_and_the_roll_up_reads_it(self):
        self.checks()
        self.hand("pass")
        self.sync(proof="\n\n## Proof\n* AC1: hand\n")
        self.check(("AC2", "?", "not labelled: compose route"))
        fc_proof.refresh(self.repo, self.proj)
        self.assertEqual(fc_ac.unproven(self.proj, "JOB-1", {1, 2}), [("AC2", "not labelled: compose route")])
        self.sync()
        fc_proof.refresh(self.repo, self.proj)
        self.accept(confirmed=None, choice=None)  # a judged story with every criterion proven reads its empty entry, not the judge's file
        self.assertEqual(fc_ac.unproven(self.proj, "JOB-1", {1, 2}), [])

    def test_a_dismissed_criterion_is_proven_and_stays_listed_with_its_reason(self):
        self.checks()
        self.accept(id="abc", confirmed=True)
        ids = [fc_ledger.story_criterion_id("JOB-1", 1, SAVE), "abc"]  # AC1 by its own id, AC2 by the id verify printed for its NOT_MET
        (self.proj / "dismissed.json").write_text(json.dumps([{"id": i, "reason": f"seen by the owner {n}"} for n, i in enumerate(ids, 1)]))
        self.check()
        self.assertEqual(fc_proof.verify_lines(self.repo, self.proj, TOP), ["proof  ok", "2 criteria dismissed:", "  JOB-1 AC1 seen by the owner 1", "  JOB-1 AC2 seen by the owner 2"])
        self.assertEqual(fc.fc_status.proof_lines(self.proj), ["  2 criteria dismissed:", "    JOB-1 AC1 seen by the owner 1", "    JOB-1 AC2 seen by the owner 2"])
        self.sync(proof="")  # a story with no labels: its NOT_MET fails verify, and the dismissal that answers it stays in sight too
        self.assertEqual(fc_proof.verify_lines(self.repo, self.proj, TOP)[2:], ["2 criteria dismissed:", "  JOB-1 AC1 seen by the owner 1", "  JOB-1 AC2 seen by the owner 2"])

    def refusal(self):
        """What the submit gate says before it looks at a layer, "" when it goes on to them."""
        with mock.patch.object(fc.fc_ship.fc_layers, "stack_top", return_value=TOP), mock.patch.object(fc.fc_ship.fc_layergate, "layer_checks", return_value="reached the layers"), \
                mock.patch.object(fc.fc_ship.fc_sidetrees, "release"):
            why = fc.fc_ship.layer_gate(SimpleNamespace(update=False), self.repo, self.proj, [{"branch": "top"}], "main", self.repo)
        return "" if why == "reached the layers" else why

    def test_a_criterion_only_another_repos_task_holds_does_not_refuse_the_submit(self):
        self.checks()
        self.hand("pass")
        self.sync(other="AC1, AC2", state="In Progress", here=False)
        self.assertEqual(self.refusal(), "")
        self.check(("AC1", "hand", "task 002 has not passed its check"), ("AC2", "auto", "task 002 has not passed its check"))  # the roll-up still waits for it
        self.hand("fail")
        self.assertIn("submit refused: 1 criterion unproven", self.refusal())
        self.hand("pass")
        self.sync(other="AC1, AC2")  # the same task, of this repo and not built
        self.assertIn("submit refused: 2 criteria unproven", self.refusal())

    def test_a_fix_rounds_layer_gate_opens_the_proof_gate_without_a_verify_and_a_new_layer_or_a_stale_hand_verdict_still_refuses(self):
        ship, ran = fc.fc_ship, []
        layers = [{"branch": "low"}, {"branch": "top"}]
        (self.proj / "layers.json").write_text('{"low": ["groundwork", "groundwork after 000", "000"], "top": ["001"]}')  # as the last submit recorded them
        built = lambda *top: (self.proj / "layer-heads.json").write_text(json.dumps({"low": {"tasks": ["000"]}, "top": {"tasks": top}}))
        built("001")
        prs = {}  # each layer's pull request state, as GitHub answers it
        heads, during, lost = {}, {}, []  # each PR's head when it is not the local tip, the heads that change while the checks run, and the PRs GitHub no longer answers for after them
        info = lambda b, wt: {"number": 1, "state": prs[b], "headRefOid": heads.get(b, "")} if b in prs else None
        def gate(checks=""):
            with mock.patch.object(ship.fc_layers, "stack_top", return_value=TOP), mock.patch.object(ship.fc_layergate, "layer_checks", side_effect=lambda *a: heads.update(during) or [prs.pop(b) for b in lost] and None or ran.append(set(a[6])) or checks), \
                    mock.patch.object(ship.fc_sidetrees, "release"), mock.patch.object(ship.fc_stack, "layers_on", return_value="main"), mock.patch.object(ship, "pr_info", side_effect=info):
                return ship.layer_gate(SimpleNamespace(update=True), self.repo, self.proj, layers, "main", self.repo)
        prs.update(low="OPEN", top="OPEN")
        self.hand("pass", SEEN)
        self.changed = {"form.py"}  # the fix changed what the hand test saw
        self.assertIn("the code under it changed since its hand test verdict", gate())
        self.assertEqual(ran, [])  # refused before a check runs
        self.changed = set()
        # a layer with no PR (or none that can be read), a closed one, a task that joined one since: only a verify stands the checks
        for states, top in (({"low": "OPEN"}, ["001"]), ({"low": "CLOSED", "top": "OPEN"}, ["001"]), ({"low": "OPEN", "top": "OPEN"}, ["001", "002"])):
            prs.clear(); prs.update(states); built(*top)
            self.assertIn("no verify has passed its checks at the stack top: compose verify", gate())
        self.assertEqual((ran, [r for r in fc_evidence.stored(self.proj) if r["phase"] == "checks"]), ([], []))
        built("001")
        self.assertEqual(gate("the top fails lint"), "the top fails lint")
        self.check(("AC2", "auto", "no verify has passed its checks at the stack top"))
        self.assertEqual(gate(), "")
        self.check()
        self.assertEqual(ran, [{"low", "top"}] * 2)  # the layers a fix round does not check below the top
        built("001", "002")
        self.assertEqual((gate(), ran[-1]), ("", set()))  # the checks stand, and new work has every layer checked
        built("001")
        during["low"] = "9" * 40  # someone commits on the lower PR while a fix round's checks run
        with mock.patch.object(ship.fc_drift, "foreign_push", side_effect=lambda repo, proj, b, head, *a: f"({b}): GitHub holds {head[:9]}; someone pushed it"), \
                mock.patch.object(ship, "lease_push", side_effect=AssertionError("pushed")):
            self.assertIn("layer 1 (low): GitHub holds 999999999; someone pushed it", gate())
        during.clear(); heads.clear(); lost.append("top")  # GitHub answered for it before the checks, and not after them
        self.assertEqual(gate(), "layer 2 (top): its pull request could not be read after the checks. Nothing was pushed; run the submit again")

    def test_an_unproven_hand_criterion_dismissed_with_a_reason_no_longer_refuses_the_submit(self):
        self.checks()
        self.assertTrue(self.refusal().splitlines()[-1].endswith('compose review --project feat --dismiss JOB-1:AC1 --reason "<why it counts as met>"'))
        a = SimpleNamespace(repo=str(self.repo), project="feat", only=None, range=None, dismiss="JOB-1:AC1", reason=" ")
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_ship.fc_layers, "stack_top", return_value=TOP), mock.patch("builtins.print"):
            with self.assertRaisesRegex(SystemExit, "needs --reason"):
                fc.fc_taskreview.cmd_review(a)
            self.assertIn("submit refused", self.refusal())
            a.reason = "the owner saw it: the browser host is down"
            fc.fc_taskreview.cmd_review(a)
        with mock.patch.object(fc.fc_core, "say") as say:
            self.assertEqual(self.refusal(), "")
        self.assertEqual([c.args[0] for c in say.call_args_list], ["1 criterion dismissed:", "  JOB-1 AC1 the owner saw it: the browser host is down"])  # the submit goes on, and still shows it

    def test_a_confirmed_not_met_holds_an_auto_criterion(self):
        self.checks()
        self.hand("pass")
        self.accept(confirmed=False)
        self.check()
        self.accept(confirmed=True, evidence="never stored")
        self.check(("AC2", "auto", "not met at the verified tip"))

    def test_a_landed_story_is_judged_at_the_stack_top_it_was_verified_at_and_reaches_done(self):
        """After a merge the trunk stands on a commit no verify and no hand test ever saw."""
        from cleanup_kit import FakeLinear
        landed = lambda argv, cwd, check=True: subprocess.CompletedProcess(argv, 0, "3" * 40 + "\n", "") if argv[-1].removesuffix("^{commit}") in ("HEAD", "compose/feat") else self.git(argv, cwd, check)
        self.hand("pass")
        self.checks()
        (self.proj / "results" / "evidence-adopted.json").write_text('["JOB-0", "JOB-1"]')  # no old evidence comments to read from Linear
        (self.proj / "results" / "proof.json").write_text(json.dumps({"commit": TOP, "stories": {"JOB-1": [["AC1", "no hand test verdict"]]}}))
        linear, issues = FakeLinear(JOB_0=("In Review", None), JOB_1=("In Review", "JOB-0"), JOB_2=("In Review", "JOB-1")), fc_tasks.linear_cache(self.proj)["issues"]
        linear.desc = {i: issues[i]["description"] for i in ("JOB-1", "JOB-2")}
        clean = fc.fc_clean
        with mock.patch.object(fc.fc_core, "sh", landed), mock.patch.object(fc.fc_config, "LINEAR_KEY", "k"), mock.patch.object(clean.fc_linear, "linear_gql", linear), mock.patch.object(clean.fc_linear, "refresh_ready"), \
                mock.patch.object(clean, "live_crew", return_value=[]), mock.patch.object(clean, "merge_evidence", return_value="PR merged"), mock.patch.object(clean.fc_worktree, "slots", return_value={}), \
                mock.patch.object(clean.fc_worktree, "own_branches", return_value=["compose/feat-001"]), mock.patch.object(clean.fc_worktree, "task_prefix", return_value="compose/feat-"), mock.patch("builtins.print"):
            clean.clean_project(self.repo, "feat", self.repo, self.proj, explicit=True)
        self.assertEqual(linear.states("JOB-2", "JOB-1"), ["Done", "Done"])


if __name__ == "__main__":
    unittest.main()
