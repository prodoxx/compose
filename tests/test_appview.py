import hermetic  # first: no test sees the real home
import os, unittest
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


if __name__ == "__main__":
    unittest.main()
