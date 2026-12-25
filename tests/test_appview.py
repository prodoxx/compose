import hermetic  # first: no test sees the real home
import json, os, tempfile, unittest
from pathlib import Path
os.environ["HERDR_ENV"] = ""

from tests.test_trail_setup import fc  # loads compose.py, which puts bin/ on the path
import fc_appview


def row(state="ready", attempts=0):
    return {"id": "T1", "title": "a task", "state": state, "attempts": attempts}


def story(built, total):
    return {"id": "JOB-1", "title": "a story", "status": "Todo", "tasks": {"total": total, "built": built}}


class Stage(unittest.TestCase):
    """One test per row of the stage rule; the first row that matches wins."""
    def check(self, want, rows=(), verify=None, stories=(), team=()):
        got = fc_appview.stage(rows=list(rows), run="none", verify=verify, waiting=[], stories=list(stories), team=list(team))
        self.assertEqual((got["step"], got["index"], got["note"], got["waits"]), (*want, False))

    def test_nothing_yet_is_shaping(self):
        self.check(("shape", 0, "Shaping"))

    def test_a_working_designer_before_any_build_is_designing(self):
        self.check(("design", 2, "Designing"), rows=[row()], team=[{"role": "designer", "status": "working"}])
        self.check(("design", 2, "Designing"), stories=[story(0, 0)], team=[{"role": "designer", "status": "working"}])

    def test_no_started_row_is_planned(self):
        self.check(("plan", 1, "Planned · 2 tasks"), rows=[row(), row()], team=[{"role": "designer", "status": "idle"}])
        self.check(("plan", 1, "Planning"), stories=[story(0, 0)])

    def test_a_passed_verify_is_ready_to_ship(self):
        self.check(("ship", 6, "Verified · ready to ship"), rows=[row("passed", 1)], verify={"passed": True})

    def test_a_working_or_failed_verify_is_verifying(self):
        self.check(("verify", 5, "Verifying"), rows=[row("passed", 1)], team=[{"role": "verify", "status": "working"}])
        self.check(("verify", 5, "Verify failed"), rows=[row("passed", 1)], verify={"passed": False})

    def test_every_row_done_is_in_review(self):
        self.check(("review", 4, "Built · 2 tasks in review"), rows=[row("merged"), row("hand_done")])

    def test_a_state_with_words_after_it_still_counts_as_done(self):
        self.check(("review", 4, "Built · 1 task in review"), rows=[row("merged (hand)")])

    def test_otherwise_building_counts_stories_else_tasks(self):
        rows = [row("passed", 1), row("failed", 2), row()]
        self.check(("build", 3, "Building · 1 of 3 stories done"), rows=rows, stories=[story(2, 2), story(1, 2), story(0, 0)])
        self.check(("build", 3, "Building · 1 of 3 tasks"), rows=rows, team=[{"role": "designer", "status": "working"}])

    def test_an_old_verify_result_never_hides_unbuilt_tasks(self):
        rows = [row("passed", 1), row()]
        want = ("build", 3, "Building · 1 of 2 tasks")
        self.check(want, rows=rows, verify={"passed": True})
        self.check(want, rows=rows, verify={"passed": False})

    def test_a_working_verify_teammate_outranks_an_old_pass(self):
        self.check(("verify", 5, "Verifying"), rows=[row("passed", 1)], verify={"passed": True},
                   team=[{"role": "verify", "status": "working"}])

    def test_one_task_is_singular(self):
        self.check(("plan", 1, "Planned · 1 task"), rows=[row()])

    def test_an_item_that_does_not_stop_leaves_the_stage_running(self):
        got = fc_appview.stage(rows=[], run="none", verify=None, waiting=[{"stops": False}], stories=[], team=[])
        self.assertFalse(got["waits"])

    def test_a_stopping_item_makes_the_stage_wait(self):
        got = fc_appview.stage(rows=[], run="none", verify=None, waiting=[{"stops": True}], stories=[], team=[])
        self.assertEqual((got["step"], got["index"], got["waits"]), ("shape", 0, True))

    def test_every_step_has_its_index(self):
        self.assertEqual([fc_appview.STEPS.index(s) for s in fc_appview.STEPS], list(range(7)))


class Team(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proj = Path(tmp.name)
        (self.proj / "results" / "crew").mkdir(parents=True)

    def crew(self, name, role, state=None, message="", **more):
        d = self.proj / "results" / "crew"
        (d / f"{name}.json").write_text(json.dumps({"name": name, "role": role, **more}))
        if state:
            last = {"at": "2026-12-25 10:41:07", "state": state, "message": message}
            (d / f"{name}.status").write_text(json.dumps({**last, "state": "working"}) + "\n" + json.dumps(last) + "\n")

    def team(self, *rows):
        return fc_appview.team(self.proj, list(rows))

    def test_a_working_lead_says_what_it_does_since_when_and_where(self):
        self.crew("shop-orchestrator", "orchestrator", "working", "x" * 100, pane="w3:p4")
        self.assertEqual(self.team(), [{"role": "lead", "name": "shop-orchestrator", "count": 1, "status": "working",
                                        "doing": "x" * 80, "since": "2026-12-25 10:41:07", "session": "w3:p4"}])

    def test_each_report_state_and_role_has_its_word(self):
        for name, role, state, want in [("a", "planner", "needs-user", ("planner", "needs_you")), ("b", "designer", "blocked", ("designer", "needs_you")),
                                        ("c", "verify", "done", ("verify", "done")), ("d", "tests-001", None, ("tests", "idle")),
                                        ("e", "", "test ready", ("other", "working"))]:
            with self.subTest(name):
                self.crew(name, role, state)
                got = next(t for t in self.team() if t["name"] == name)
                self.assertEqual((got["role"], got["status"]), want)
        idle = next(t for t in self.team() if t["name"] == "d")
        self.assertEqual((idle["doing"], idle["since"], idle["session"]), ("", None, None))

    def test_a_closed_record_is_left_out(self):
        self.crew("gone", "planner", "working", closed={"at": "2026-12-25 10:00:00", "why": "done"})
        self.assertEqual(self.team(), [])

    def test_started_rows_are_one_builder_group(self):
        rows = [row("ready", 1), row("running", 2), row("ready", 1), row(), row("passed", 1), row("merged (hand)", 1)]
        self.assertEqual(self.team(*rows), [{"role": "builder", "name": "", "count": 3, "status": "working",
                                             "doing": "3 building", "since": None, "session": None}])

    def test_a_failed_row_is_a_stuck_builder_of_its_own(self):
        self.assertEqual(self.team(row("rejected_size", 2)), [{"role": "builder", "name": "T1", "count": 1, "status": "stuck",
                                                              "doing": "T1 rejected size, attempt 2", "since": None, "session": None}])

    def test_an_unreadable_record_is_skipped(self):
        (self.proj / "results" / "crew" / "bad.json").write_text("{")
        (self.proj / "results" / "crew" / "list.json").write_text("[]")
        self.crew("ok", "planner")
        (self.proj / "results" / "crew" / "ok.status").write_text("half a li")
        self.assertEqual([(t["name"], t["status"]) for t in self.team()], [("ok", "idle")])

    def test_status_orders_first_then_role(self):
        self.crew("o", "other-thing")
        self.crew("v", "verify", "done")
        self.crew("d", "designer", "working")
        self.crew("l", "orchestrator", "working")
        self.crew("p", "planner", "needs-user")
        got = [(t["status"], t["role"]) for t in self.team(row("ready", 1), row("failed", 1))]
        self.assertEqual(got, [("needs_you", "planner"), ("stuck", "builder"), ("working", "lead"), ("working", "designer"),
                               ("working", "builder"), ("done", "verify"), ("idle", "other")])

    def test_a_project_with_no_crew_folder_has_no_team_and_gets_none_made(self):
        bare = self.proj / "bare"
        self.assertEqual(fc_appview.team(bare, []), [])
        self.assertFalse(bare.exists())


if __name__ == "__main__":
    unittest.main()
