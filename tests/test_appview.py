import hermetic  # first: no test sees the real home
import io, json, os, tempfile, time, unittest
from types import SimpleNamespace
from unittest import mock
from pathlib import Path
os.environ["HERDR_ENV"] = ""

from tests.test_trail_setup import fc  # loads compose.py, which puts bin/ on the path
import fc_appview, fc_ask, fc_core, fc_fleetview, fc_host, fc_repos, fc_status


def row(state="pending", attempts=0):
    return {"id": "T1", "title": "a task", "state": state, "attempts": attempts}


_in_flight = fc_status.in_flight  # the real one: InFleet replaces it


def in_flight(kind, **held):
    """The lines `fc_status.in_flight` prints for one live process of that kind."""
    with mock.patch.object(fc_status.fc_update, "live_on", return_value=[{"kind": kind, "since": "10:41", **held}]), \
            mock.patch.object(fc_status, "last_took", return_value=None), mock.patch.object(fc_status.fc_tasks, "fixing", return_value=False):
        return _in_flight(Path("/repo"), Path("/repo/.compose/shop"))


def story(built, total):
    return {"id": "JOB-1", "title": "a story", "status": "Todo", "tasks": {"total": total, "built": built}}


class Stage(unittest.TestCase):
    """One test per row of the stage rule; the first row that matches wins."""
    def check(self, want, rows=(), verify=None, stories=(), team=(), **more):
        got = fc_appview.stage(rows=list(rows), run="none", verify=verify, waiting=[], stories=list(stories), team=list(team), **more)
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
        self.check(("build", 3, "Building · 0 of 1 task"), rows=[row("failed", 1)])

    def test_a_first_attempt_is_building_before_its_turn_is_counted(self):
        self.check(("build", 3, "Building · 0 of 2 tasks"), rows=[row("running"), row()])
        self.check(("build", 3, "Building · 0 of 2 tasks"), rows=[row("interrupted"), row()])

    def test_a_paused_designer_keeps_the_stage(self):
        self.check(("design", 2, "Designing"), rows=[row()], team=[{"role": "designer", "status": "paused"}])

    def test_a_paused_first_turn_has_started(self):
        self.check(("build", 3, "Building · 0 of 2 tasks"), rows=[row("paused"), row()])

    def test_one_story_is_singular(self):
        self.check(("build", 3, "Building · 0 of 1 story done"), rows=[row("running")], stories=[story(0, 1)])

    def test_a_held_or_pending_task_has_not_started(self):
        self.check(("plan", 1, "Planned · 2 tasks"), rows=[row("held"), row()])

    def test_a_running_verify_shows_ahead_of_the_build_and_of_an_old_result(self):
        lines = [l.strip().removeprefix("in flight").strip() for l in in_flight("verify", stages={"checks": 0})]
        self.check(("verify", 5, "Verifying"), rows=[row("passed", 1)], in_flight=lines, verify={"passed": True})
        self.check(("verify", 5, "Verifying"), rows=[row("passed", 1), row("failed", 1)], in_flight=lines)
        self.check(("verify", 5, "Verifying"), rows=[row("passed", 1), row()], team=[{"role": "verify", "status": "working"}])
        self.check(("plan", 1, "Planned · 1 task"), rows=[row()], in_flight=lines)  # nothing has started, so there is nothing to verify

    def test_a_run_in_flight_is_no_verify(self):
        lines = [l.strip().removeprefix("in flight").strip() for l in in_flight("run")]
        self.check(("build", 3, "Building · 0 of 1 task"), rows=[row("running")], in_flight=lines)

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

    def team(self, *rows, **more):
        return fc_appview.team(self.proj, list(rows), **more)

    def test_a_working_lead_says_what_it_does_since_when_and_where(self):
        self.crew("shop-orchestrator", "orchestrator", "working", "x" * 100, pane="w3:p4")
        self.assertEqual(self.team(), [{"role": "lead", "name": "shop-orchestrator", "count": 1, "status": "working",
                                        "doing": "x" * 80, "since": "2026-12-25 10:41:07", "session": "w3:p4", "tasks": []}])

    def test_each_report_state_and_role_has_its_word(self):
        for name, role, state, want in [("a", "planner", "needs-user", ("planner", "stuck")), ("b", "designer", "blocked", ("designer", "stuck")),
                                        ("c", "verify", "done", ("verify", "done")), ("d", "tests-001", None, ("tests", "idle")),
                                        ("e", "", "test ready", ("other", "working"))]:
            with self.subTest(name):
                self.crew(name, role, state)
                got = next(t for t in self.team() if t["name"] == name)
                self.assertEqual((got["role"], got["status"]), want)
        idle = next(t for t in self.team() if t["name"] == "d")
        self.assertEqual((idle["doing"], idle["since"], idle["session"]), ("", None, None))

    def test_only_a_report_that_reaches_the_product_owner_needs_them(self):
        lead = fc_host.agent_name(self.proj.name, "orchestrator")
        for name, more, want in ((lead, {}, "needs_you"), ("p", {"reports_to": "manager"}, "needs_you"), ("t", {"reports_to": "orchestrator"}, "stuck")):
            for state in ("needs-user", "blocked"):
                with self.subTest(name, state=state):
                    self.crew(name, "tests", state, **more)
                    self.assertEqual(next(t["status"] for t in self.team() if t["name"] == name), want)

    def test_a_start_held_at_a_question_needs_the_product_owner_while_its_item_is_open(self):
        self.crew("t", "tests", "blocked", reports_to="orchestrator")
        (self.proj / "results" / "crew" / "t.status").write_text(json.dumps({"state": "blocked", "message": "x", "asked": "the brief"}))
        fc_appview.fc_waiting.open_item(self.proj, "attend", "agent:t", "t waits at a prompt")
        self.assertEqual(self.team()[0]["status"], "needs_you")
        fc_appview.fc_waiting.close_item(self.proj, "agent:t", "settled")
        self.assertEqual(self.team()[0]["status"], "stuck")

    def test_a_closed_record_is_left_out(self):
        self.crew("gone", "planner", "working", closed={"at": "2026-12-25 10:00:00", "why": "done"})
        self.assertEqual(self.team(), [])

    def test_running_rows_are_one_builder_group_from_the_first_attempt_on(self):
        self.assertEqual(self.team(row("running")), [{"role": "builder", "name": "", "count": 1, "status": "working",
                                                      "doing": "1 building", "since": None, "session": None,
                                        "machine": None, "tasks": [{"id": "T1", "issue": "", "title": "a task", "attempt": 1, "since": None, "agent": fc_host.agent_name(self.proj.name, "T1")}]}])
        rows = [row("running"), row("running", 2), row(), row("passed", 1), row("merged (hand)", 1)]
        self.assertEqual([(t["count"], t["doing"]) for t in self.team(*rows)], [(2, "2 building")])

    def test_paused_rows_are_one_paused_group(self):
        self.assertEqual(self.team(row("paused", 1), row("paused")), [{"role": "builder", "name": "", "count": 2, "status": "paused",
                                                                       "doing": "2 paused", "since": None, "session": None, "machine": None,
                                                                       "tasks": [{"id": "T1", "issue": "", "title": "a task", "attempt": 1, "since": None, "agent": fc_host.agent_name(self.proj.name, "T1")}, {"id": "T1", "issue": "", "title": "a task", "attempt": 0, "since": None, "agent": fc_host.agent_name(self.proj.name, "T1")}]}])

    def test_what_the_shed_stopped_reads_paused(self):
        self.crew("d", "designer", "working", pane="w1:p1")
        self.crew("p", "planner", "needs-user", pane="w1:p2", reports_to="manager")
        self.crew("o", "other", "working")  # no pane: a stopped implementer's record has none either
        rows = [{**row(state), "id": tid} for tid, state in (("001", "running"), ("002", "running"), ("003", "running"), ("004", "paused"))]
        stopped = [{"kind": "teammate", "pane": "w1:p1"}, {"kind": "teammate", "pane": "w1:p2"},
                   *({"kind": "implementer", "cwd": f"/p/worktrees/{tid}"} for tid in ("001", "004"))]  # 004 reads paused already
        with mock.patch.object(fc_appview.fc_shed, "stopped_in", return_value=stopped):
            team = self.team(*rows)
        got = [(t["name"], t["status"], t["count"]) for t in team]
        self.assertEqual(got, [("p", "needs_you", 1), ("", "working", 2), ("o", "working", 1), ("d", "paused", 1), ("", "paused", 2)])
        builders = [t for t in team if t["role"] == "builder"]
        self.assertEqual([[(k["id"], k["attempt"]) for k in t["tasks"]] for t in builders],
                         [[("002", 1), ("003", 1)], [("001", 1), ("004", 0)]])  # 001 was cut mid-turn: still on its first attempt
        self.assertEqual([t["count"] for t in builders], [len(t["tasks"]) for t in builders])
        with mock.patch.object(fc_appview.fc_shed, "stopped_in", return_value=stopped):
            self.assertEqual([t["doing"] for t in self.team(rows[0]) if t["role"] == "builder"], ["1 paused"])  # no "0 building"

    def test_a_paused_first_turn_is_on_the_team(self):
        self.assertEqual([(t["status"], t["doing"]) for t in self.team(row("paused"))], [("paused", "1 paused")])

    def test_a_builder_group_names_each_task(self):
        rows = [{**row("running"), "linear": "JOB-2", "started_at": "2026-12-26 10:12:40"}, {**row("running", 1), "id": "T2"}, row()]
        got = self.team(*rows)
        self.assertEqual([(t["count"], [(k["id"], k["attempt"]) for k in t["tasks"]]) for t in got], [(2, [("T1", 1), ("T2", 2)])])
        self.assertEqual([got[0]["tasks"][0][k] for k in ("issue", "title", "since")], ["JOB-2", "a task", "2026-12-26 10:12:40"])

    def test_implementers_are_grouped_by_status_and_machine(self):
        on = lambda tid, state, machine=None: {**row(state, 1), "id": tid, "machine": machine}
        got = self.team(on("1", "running"), on("2", "running", "air"), on("3", "running"), on("4", "paused", "air"), on("5", "failed", "box"))
        self.assertEqual([(t["status"], t["machine"], t["count"], t["doing"], [k["id"] for k in t["tasks"]]) for t in got],
                         [("stuck", "box", 1, "5 failed, attempt 1", ["5"]), ("working", None, 2, "2 building", ["1", "3"]), ("working", "air", 1, "1 building", ["2"]), ("paused", "air", 1, "1 paused", ["4"])])

    def test_a_paused_group_and_a_stuck_builder_name_their_tasks(self):
        got = self.team(row("paused", 1), row("failed", 3))
        self.assertEqual([(t["status"], [k["attempt"] for k in t["tasks"]]) for t in got], [("stuck", [3]), ("paused", [1])])

    def test_a_tasks_agent_is_the_name_compose_starts_it_under(self):
        self.assertEqual(self.team(row("running"))[0]["tasks"][0]["agent"], fc_host.agent_name(self.proj.name, "T1"))

    def test_a_task_without_an_issue_or_a_start_says_so(self):
        task = self.team(row("running"))[0]["tasks"][0]
        self.assertEqual((task["issue"], task["since"]), ("", None))

    def test_only_builders_have_tasks(self):
        self.crew("shop-orchestrator", "orchestrator", "working")
        self.assertEqual([t["tasks"] for t in self.team(in_flight=["verify since 10:41"])], [[], []])

    def test_a_row_nobody_works_on_is_not_on_the_team(self):
        for state in ("pending", "held", "unproven", "blocked", "blocked_by_001", "unclear", "unchained"):
            with self.subTest(state):
                self.assertEqual(self.team(row(state, 1)), [])

    def test_a_running_verify_is_on_the_team_once(self):
        entry = {"role": "verify", "name": "", "count": 1, "status": "working", "doing": "Verifying", "since": None, "session": None, "tasks": []}
        self.assertEqual(self.team(in_flight=["verify since 10:41"]), [entry])
        self.assertEqual(self.team(in_flight=["run since 10:41"]), [])
        self.crew("v", "verify", "working", "checking")
        self.assertEqual([t["name"] for t in self.team(in_flight=["verify since 10:41"])], ["v"])

    def test_a_failed_row_is_a_stuck_builder_of_its_own(self):
        self.assertEqual(self.team(row("rejected_size", 2)), [{"role": "builder", "name": "T1", "count": 1, "status": "stuck",
                                                              "doing": "T1 rejected size, attempt 2", "since": None, "session": None, "machine": None,
                                                              "tasks": [{"id": "T1", "issue": "", "title": "a task", "attempt": 2, "since": None, "agent": fc_host.agent_name(self.proj.name, "T1")}]}])

    def test_an_unreadable_record_is_skipped(self):
        (self.proj / "results" / "crew" / "bad.json").write_text("{")
        (self.proj / "results" / "crew" / "list.json").write_text("[]")
        self.crew("ok", "planner")
        (self.proj / "results" / "crew" / "ok.status").write_text("half a li")
        self.assertEqual([(t["name"], t["status"]) for t in self.team()], [("ok", "idle")])

    def test_a_status_line_whose_state_is_no_word_reads_as_idle_and_drops_nobody(self):
        self.crew("ok", "planner", "working")
        for state in ([], ["working"], {"a": 1}, 7):
            with self.subTest(state):
                self.crew("bad", "designer", "working")
                (self.proj / "results" / "crew" / "bad.status").write_text(json.dumps({"state": state, "message": "x"}) + "\n")
                self.assertEqual([(t["name"], t["status"]) for t in self.team()], [("ok", "working"), ("bad", "idle")])

    def test_each_real_role_name_has_its_family(self):
        families = {"lead": ["orchestrator"], "planner": ["planner", "planner-r2", "planner-895", "planner-w42"],
                    "designer": ["designer", "designer-plan", "design-003", "design-review"],
                    "verify": ["verify", "handtest", "handtest-qa", "ht5-setup", "ht6-explore-b"],
                    "tests": ["tests-1721", "tests-001"],
                    "other": ["", None, "explore", "toolsmith", "review", "fix-ci", "research-verify", "prd-writer", "figma"]}
        for want, names in families.items():
            for name in names:
                with self.subTest(name):
                    self.crew("x", name)
                    self.assertEqual(self.team()[0]["role"], want)

    def test_status_orders_first_then_role(self):
        self.crew("o", "other-thing")
        self.crew("v", "verify", "done")
        self.crew("d", "designer", "working")
        self.crew("l", "orchestrator", "working")
        self.crew("p", "planner", "needs-user", reports_to="manager")
        got = [(t["status"], t["role"]) for t in self.team(row("running", 1), row("failed", 1), row("paused", 1))]
        self.assertEqual(got, [("needs_you", "planner"), ("stuck", "builder"), ("working", "lead"), ("working", "designer"),
                               ("working", "builder"), ("paused", "builder"), ("done", "verify"), ("idle", "other")])

    def test_a_project_with_no_crew_folder_has_no_team_and_gets_none_made(self):
        bare = self.proj / "bare"
        self.assertEqual(fc_appview.team(bare, []), [])
        self.assertFalse(bare.exists())


class Asks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proj = Path(tmp.name)
        (self.proj / "results" / "crew").mkdir(parents=True)

    def asked_by(self, key):
        return fc_appview.asked_by(self.proj, {"key": key})

    def test_a_report_key_names_the_role_of_its_teammate(self):
        (self.proj / "results" / "crew" / "shop-orchestrator.json").write_text(json.dumps({"role": "orchestrator"}))
        self.assertEqual(self.asked_by("report:shop-orchestrator:2026-12-25 10:37:00"), "lead")

    def test_a_teammate_that_fits_no_role_of_the_app_asks_as_the_team_lists_it(self):
        (self.proj / "results" / "crew" / "shop-explore.json").write_text(json.dumps({"role": "explore"}))
        self.assertEqual(self.asked_by("report:shop-explore:2026-12-25 10:37:00"), "other")

    def test_another_key_or_a_missing_or_unreadable_record_names_nobody(self):
        (self.proj / "results" / "crew" / "bad.json").write_text("{")
        for key in ("go:shop", "agent:shop-orchestrator", "report:gone:2026-12-25 10:37:00", "report:bad:"):
            with self.subTest(key):
                self.assertEqual(self.asked_by(key), "")

    def test_the_recommended_option_comes_first(self):
        questions = fc_ask.questions_in("Q3. Which resume?\nA. The first one - affects: fill\nB. The one changed last\nC. Neither\nRecommendation: B")
        item = {"kind": "answer", "ids": ["Q9", "Q3"], "recommendation": ""}
        self.assertEqual(fc_appview.options(item, questions), ["The one changed last", "The first one", "Neither"])

    def test_the_items_recommendation_is_moved_first_never_repeated(self):
        questions = fc_ask.questions_in("Q3. Which resume?\nA. The first one\nB. The one changed last")
        item = {"ids": ["Q3"], "recommendation": "The one changed last"}
        self.assertEqual(fc_appview.options(item, questions), ["The one changed last", "The first one"])

    def test_without_lettered_options_the_recommendation_stands_alone(self):
        one_line = fc_ask.questions_in("- Q3: Which resume? - Recommendation: the last one - it is newest")
        for item, questions in (({"recommendation": "The last one"}, {}), ({"ids": ["Q3"], "recommendation": "The last one"}, one_line)):
            self.assertEqual(fc_appview.options(item, questions), ["The last one"])
        self.assertEqual(fc_appview.options({"recommendation": ""}, {}), [])

    def test_a_confirm_can_be_confirmed_in_one_pick(self):
        # a confirm item is a decision made for the product owner: confirming it takes no words, changing it does
        item = {"kind": "confirm", "line": "D4: Fill attaches the newest resume", "recommendation": "", "ids": []}
        self.assertEqual(fc_appview.options(item, {}), ["Confirm"])

    def test_a_go_is_go_or_not_yet_whatever_else_it_holds(self):
        questions = fc_ask.questions_in("Q3. Which?\nA. x\nB. y")
        item = {"kind": "go", "ids": ["Q3"], "recommendation": "compose submit"}
        self.assertEqual(fc_appview.options(item, questions), ["Go", "Not yet"])

    def product(self, link):
        with mock.patch.object(fc_core, "read_link", return_value=link):
            return fc_repos.product("/repo")

    def test_the_product_is_named_from_its_project_url(self):
        for slug, name in (("autofill-1a2b3c4d5e6f", "Autofill"), ("facade-decade", "Facade decade"), ("autofill-1a2b3c", "Autofill 1a2b3c"), ("resume-builder-1a2b3c4d5e6f/", "Resume builder"),
                           ("resume-builder-1a2b3c4d5e6f/overview", "Resume builder")):
            url = f"https://linear.app/acme/project/{slug}"
            with self.subTest(slug):
                self.assertEqual(self.product({"project": url, "team": "Engineering"}), {"name": name, "url": url})

    def test_a_query_or_fragment_on_the_pasted_link_is_not_part_of_the_name(self):
        for tail in ("?tab=x", "#top", "/overview?a=1#b"):
            url = f"https://linear.app/acme/project/autofill-1a2b3c4d5e6f{tail}"
            with self.subTest(tail):
                self.assertEqual(self.product({"project": url}), {"name": "Autofill", "url": url})

    def test_a_link_that_names_no_project_is_no_product(self):
        for url in ("https://linear.app/acme/team/ENG", "https://linear.app/acme/project/", "https://linear.app/acme/project//overview"):
            with self.subTest(url):
                self.assertIsNone(self.product({"project": url}))

    def test_a_malformed_link_is_no_product(self):
        self.assertIsNone(self.product({"project": "https://[bad/project/x"}))

    def test_no_linear_project_is_no_product(self):
        self.assertIsNone(self.product({}))
        self.assertIsNone(self.product({"team": "Engineering"}))

class VerifyStages(unittest.TestCase):
    """`verify_stages`: the last round of verify.json, one entry per stage that ran."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proj = Path(tmp.name)

    def stages(self, *rounds, **vd):
        return [(s["name"], s["result"], s["bad"], s["total"]) for s in fc_appview.verify_stages(self.proj, {"rounds": list(rounds), **vd})]

    def test_each_stage_that_ran_is_listed_in_order(self):
        ran = {"design": {"pass": False, "failed": [{}]}, "acceptance": {"pass": True, "criteria": [{}, {}], "failed": []},
               "story_acceptance": {"pass": True, "criteria": [{}], "failed": []}, "review": {"pass": False, "confirmed": [{}, {}]},
               "e2e": [{"exit": 0}], "checks": [{"exit": 1}, {"exit": 0}, {"exit": 0}], "scoped": []}
        self.assertEqual(self.stages(ran), [("checks", "failed", 1, 3), ("browser", "passed", 0, 1), ("review", "failed", 2, 0),
                                            ("criteria", "passed", 0, 3), ("design", "failed", 1, 0)])
        self.assertEqual(self.stages({"checks": [], "scoped": [], "e2e": [], "review": None, "acceptance": None}), [])
        self.assertEqual(self.stages(), [])

    def test_a_dismissed_failure_is_a_pass(self):
        self.assertEqual(self.stages({"e2e": [{"exit": 1, "dismissed": "flaky"}]}), [("browser", "passed", 0, 1)])

    def test_a_fix_rounds_scoped_checks_stand_in_for_the_full_ones(self):
        self.assertEqual(self.stages({"checks": [], "scoped": [{"exit": 1}]}), [("checks", "failed", 1, 1)])
        self.assertEqual(self.stages({"checks": [{"exit": 0}, {"exit": 0}], "scoped": [{"exit": 0}]}), [("checks", "passed", 0, 2)])

    def test_criteria_that_fail_nothing_are_unsure(self):
        missed = {"task": "T1", "criterion": "it saves", "p_not_met": 0.9}
        judged = {"acceptance": {"pass": False, "criteria": [missed], "failed": [missed]}}
        self.assertEqual(self.stages(judged), [("criteria", "failed", 1, 1)])
        (self.proj / "verify.json").write_text(json.dumps({"acceptance_gate": False}))
        self.assertEqual(self.stages(judged), [("criteria", "unsure", 0, 1)])
        (self.proj / "verify.json").unlink()
        self.assertEqual(self.stages({"acceptance": {"pass": False, "criteria": [{}], "failed": []}}), [("criteria", "unsure", 0, 1)])
        self.assertEqual(self.stages({"acceptance": {"pass": False, "criteria": [], "failed": [], "error": "no key"}}), [("criteria", "unsure", 0, 0)])
        nothing = {"pass": False, "criteria": [], "failed": [], "unclear": [], "note": "no acceptance criteria to judge"}
        self.assertEqual(self.stages({"acceptance": nothing, "story_acceptance": nothing}), [])
        self.assertEqual(self.stages({"acceptance": {"pass": True, "criteria": [], "failed": []}}), [])

    def test_the_gate_the_round_recorded_beats_the_projects_file(self):
        missed = {"task": "T1", "criterion": "it saves"}
        judged = {"acceptance": {"pass": False, "criteria": [missed], "failed": [missed]}}
        (self.proj / "verify.json").write_text(json.dumps({"acceptance_gate": False}))
        self.assertEqual(self.stages({**judged, "acceptance_gate": True}), [("criteria", "failed", 1, 1)])
        (self.proj / "verify.json").write_text(json.dumps({"acceptance_gate": True}))
        self.assertEqual(self.stages({**judged, "acceptance_gate": False}), [("criteria", "unsure", 0, 1)])

    def test_a_story_criterion_gates_unless_a_hand_test_proves_it(self):
        issues = {"JOB-1": {"description": "## Acceptance criteria\n* AC1: it shows\n* AC2: it stores\n\n## Proof\n* AC1: hand\n* AC2: auto\n"},
                  "JOB-2": {"description": "## Acceptance criteria\n* AC1: it shows\n"}}
        (self.proj / "results").mkdir()
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": [], "issues": issues}))
        for sid, text, want in (("JOB-1", "AC2: it stores", ("failed", 1)), ("JOB-2", "AC1: it shows", ("failed", 1)), ("JOB-1", "AC1: it shows", ("unsure", 0))):
            missed = {"task": f"story-{sid}", "criterion": text}
            self.assertEqual(self.stages({"story_acceptance": {"pass": False, "criteria": [missed], "failed": [missed]}}), [("criteria", *want, 1)], (sid, text))

    def test_a_verify_that_passed_shows_no_criteria_failed(self):
        missed = {"task": "story-JOB-2", "criterion": "it shows"}  # it would gate, by the labels as they are now
        judged = {"story_acceptance": {"pass": False, "criteria": [missed], "failed": [missed]}}
        self.assertEqual(self.stages(judged), [("criteria", "failed", 1, 1)])
        self.assertEqual(self.stages(judged, passed=True), [("criteria", "unsure", 0, 1)])

    def test_a_failed_layer_check_is_a_stage_of_its_own(self):
        self.assertEqual(self.stages({"checks": [{"exit": 0}]}, layers=["layer 1: lint", "layer 2: lint"]),
                         [("checks", "passed", 0, 1), ("layers", "failed", 2, 0)])

    def test_only_the_last_round_counts(self):
        self.assertEqual(self.stages({"checks": [{"exit": 1}], "review": {"pass": False, "confirmed": [{}]}}, {"checks": [{"exit": 0}]}),
                         [("checks", "passed", 0, 1)])


class OnStories(unittest.TestCase):
    """Who stands on each story, and which story a question is about."""
    PARENTS = {"JOB-11": "JOB-10", "JOB-12": "JOB-10", "JOB-21": "JOB-20", "JOB-22": "JOB-20", "JOB-10": "JOB-1", "JOB-20": "JOB-1"}

    def on(self, rows=(), team=(), items=()):
        got = fc_appview.on_stories(Path("/x/shop"), [{"id": "JOB-10"}, {"id": "JOB-20"}], list(rows), list(team), list(items), self.PARENTS)
        self.assertEqual([s["id"] for s in got], ["JOB-10", "JOB-20"])
        return got

    def task(self, tid, linear, state):
        return {**row(state, 1), "id": tid, "linear": linear}

    def writer(self, status, name="shop-tests-21"):
        return {"role": "tests", "name": name, "count": 1, "status": status, "doing": "writing", "since": None, "session": "w1:p2"}

    def doing(self, stories):
        return [[(t["role"], t["status"], t["doing"], t["count"]) for t in s["team"]] for s in stories]

    def test_implementers_stand_on_the_story_of_their_task(self):
        rows = [self.task("11", "JOB-11", "running"), self.task("12", "JOB-12", "running"), self.task("21", "JOB-21", "paused"),
                self.task("22", "JOB-22", "failed"), self.task("30", "", "running")]
        self.assertEqual(self.doing(self.on(rows)), [[("builder", "working", "2 building", 2)],
                                                     [("builder", "stuck", "22 failed, attempt 1", 1), ("builder", "paused", "1 paused", 1)]])

    def test_a_storys_builder_holds_its_own_tasks_in_the_projects_shape(self):
        rows = [self.task("11", "JOB-11", "running"), self.task("21", "JOB-21", "running")]
        got = [s["team"][0] for s in self.on(rows)]
        self.assertEqual([[k["id"] for k in t["tasks"]] for t in got], [["11"], ["21"]])
        self.assertEqual(got, [fc_appview.team(Path("/x/shop"), [r])[0] for r in rows])

    def test_a_test_writer_stands_on_its_tasks_story(self):
        writer = self.writer("working")
        got = self.on([self.task("21", "JOB-21", "pending")], [writer])
        self.assertEqual([s["team"] for s in got], [[], [writer]])

    def test_a_finished_or_idle_test_writer_stands_nowhere(self):
        for status in ("done", "idle"):
            with self.subTest(status):
                self.assertEqual(self.doing(self.on([self.task("21", "JOB-21", "pending")], [self.writer(status)])), [[], []])

    def test_a_lead_is_on_no_story_whatever_it_says(self):
        lead = {**self.writer("working", "shop-orchestrator"), "role": "lead", "doing": "21: reviewing JOB-21"}
        self.assertEqual(self.doing(self.on([self.task("21", "JOB-21", "pending")], [lead])), [[], []])

    def test_a_question_on_a_story_or_its_task_makes_it_wait_and_one_on_the_feature_does_not(self):
        for issue, want in (("JOB-10", [True, False]), ("JOB-21", [False, True]), ("JOB-1", [False, False]), (None, [False, False])):
            with self.subTest(issue):
                self.assertEqual([s["waits"] for s in self.on(items=[{"issue": issue, "stops": True}])], want)

    def test_an_item_that_does_not_stop_makes_nothing_wait(self):
        self.assertEqual([s["waits"] for s in self.on(items=[{"issue": "JOB-10", "stops": False}])], [False, False])

    def test_an_issue_that_is_no_string_marks_nothing_and_costs_nobody_their_team(self):
        got = self.on([self.task("11", "JOB-11", "running")], items=[{"issue": ["JOB-20"], "stops": True}, {"issue": "JOB-10", "stops": True}])
        self.assertEqual(self.doing(got), [[("builder", "working", "1 building", 1)], []])
        self.assertEqual([s["waits"] for s in got], [True, False])


class InFleet(unittest.TestCase):
    """The four fields on a project of `compose fleet --json --state`, read from its own files."""
    URL = "https://linear.app/acme/project/autofill-1a2b3c4d5e6f"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wt = Path(tmp.name)
        self.proj = self.wt / ".compose" / "shop"
        (self.proj / "results" / "crew").mkdir(parents=True)
        (self.proj / "results" / "crew" / "shop-orchestrator.json").write_text(json.dumps({"name": "shop-orchestrator", "role": "orchestrator", "pane": "w3:p4"}))
        (self.proj / "results" / "crew" / "shop-orchestrator.status").write_text(
            json.dumps({"at": "2026-12-25 10:37:00", "state": "needs-user", "message": "Which resume?"}) + "\n")
        (self.proj / "results" / "waiting.json").write_text(json.dumps({"next": 2, "items": [
            {"id": "WAIT1", "key": "report:shop-orchestrator:2026-12-25 10:37:00", "kind": "answer", "line": "Which resume?", "recommendation": "The one changed last",
             "ids": ["Q3"], "stops": True, "opened": "2026-12-25 10:37:00", "seen": None, "closed": None}]}))
        self.cache("## Not yet specified\n\nQ3. Which resume?\nA. The first one\nB. The one changed last\nRecommendation: B\n")
        rows = [{**row("passed", 1), "cost": 0, "reference_cost": 0}, {**row("running", 1), "id": "T2", "cost": 0, "reference_cost": 0}]
        for p in (mock.patch.object(fc_core, "read_link", return_value={"project": self.URL}),
                  mock.patch.object(fc_fleetview.fc_repos, "repo_name", return_value="acme/shop"),
                  mock.patch.object(fc_fleetview.fc_status, "board", return_value={"rows": rows}),
                  mock.patch.object(fc_fleetview.fc_status, "in_flight", return_value=[]),
                  mock.patch.object(fc_fleetview.fc_history, "read", return_value=[]),
                  mock.patch.object(fc_fleetview.fc_cost, "rows", return_value=[])):
            p.start()
            self.addCleanup(p.stop)

    def cache(self, description):
        (self.proj / "results" / "tasks.json").write_text(json.dumps({
            "feature": {"id": "JOB-1", "title": "Autofill", "description": description}, "tasks": [], "issues": {"JOB-2": {"title": "no description"}}}))

    def view(self, full=True):
        return fc_fleetview.project_view(self.wt, self.proj, full=full)

    def test_state_has_the_stage_team_product_and_who_asks_what(self):
        v = self.view()
        self.assertEqual(v["stage"], {"step": "build", "index": 3, "note": "Building \u00b7 1 of 2 tasks", "waits": True})
        self.assertEqual(v["team"], [
            {"role": "lead", "name": "shop-orchestrator", "count": 1, "status": "needs_you", "doing": "Which resume?", "since": "2026-12-25 10:37:00", "session": "w3:p4", "tasks": []},
            {"role": "builder", "name": "", "count": 1, "status": "working", "doing": "1 building", "since": None, "session": None, "machine": None,
             "tasks": [{"id": "T2", "issue": "", "title": "a task", "attempt": 2, "since": None, "agent": "shop-T2"}]}])
        self.assertEqual(v["product"], {"name": "Autofill", "url": self.URL})
        self.assertEqual(v["waiting"], [{"id": "WAIT1", "kind": "answer", "line": "Which resume?", "recommendation": "The one changed last", "stops": True,
                                         "opened": "2026-12-25 10:37:00", "seen": None, "by": "lead", "options": ["The one changed last", "The first one"]}])

    def test_a_teammates_question_shows_at_once_and_goes_once_it_works_again_without_asking_the_host(self):
        crew = self.proj / "results" / "crew"
        (crew / "shop-explore.json").write_text(json.dumps({"role": "explore", "reports_to": "manager"}))
        fc_fleetview.fc_waiting.open_item(self.proj, "attend", "agent:shop-explore-2", "it waits at a prompt")  # only the host knows whether it still does
        for state, want in (("needs-user", ["WAIT1", "WAIT2", "WAIT3"]), ("working", ["WAIT1", "WAIT2"])):
            (crew / "shop-explore.status").write_text(json.dumps({"at": "2026-12-25 11:00:00", "state": state, "message": "Blue?"}) + "\n")
            with self.subTest(state), mock.patch.object(fc_fleetview.fc_fleet, "agents", side_effect=AssertionError("the host was asked")):
                self.assertEqual([i["id"] for i in self.view()["waiting"]], want)

    def test_a_question_an_agent_stopped_at_carries_what_answers_it(self):
        stop = {"ask": "trust", "program": "claude", "folder": "/Users/me/shop", "pane": "w3:p4"}
        store = self.proj / "results" / "waiting.json"
        item = json.loads(store.read_text())["items"][0]
        store.write_text(json.dumps({"next": 2, "items": [{**item, "key": "agent:shop-orchestrator-2", "kind": "attend", "ids": [], **stop}]}))
        record = self.proj / "results" / "crew" / "shop-orchestrator.json"
        record.write_text(json.dumps({**json.loads(record.read_text()), "agent": "shop-orchestrator-2"}))  # the host's name for it, which the item carries
        record.with_suffix(".status").unlink()  # it asked nothing itself
        [got] = self.view()["waiting"]
        self.assertEqual(({k: got[k] for k in stop}, got["by"]), (stop, "lead"))

    def test_state_carries_the_stages_of_the_last_verify(self):
        (self.proj / "results" / "verify.json").write_text(json.dumps({"passed": True, "rounds": [{"checks": [{"exit": 0}]}]}))
        self.assertEqual(self.view()["verify"]["stages"], [{"name": "checks", "result": "passed", "bad": 0, "total": 1}])

    def test_a_damaged_verify_keeps_the_state(self):
        for passed in (True, False):
            (self.proj / "results" / "verify.json").write_text(json.dumps({"passed": passed, "rounds": 7}))
            v = self.view()["verify"]
            self.assertEqual((v["passed"], v["why"], v["stages"]), (passed, "", []))

    def test_when_a_task_started_and_where_reaches_the_team_from_its_result_file(self):
        (self.proj / "results" / "T2.json").write_text(json.dumps({"status": "running", "attempts": 0, "started_at": "2026-12-26 10:12:40", "machine": "air"}))
        with mock.patch.object(fc_status.fc_tasks, "run_alive", return_value=True):
            built = fc_status.task_state(self.wt, self.proj, {"id": "T2", "title": "a task"}, "", {"prefix": "compose/", "have": set(), "merged": set()})
        with mock.patch.object(fc_fleetview.fc_status, "board", return_value={"rows": [built]}):
            self.assertEqual([(t["machine"], k["since"]) for t in self.view()["team"] for k in t["tasks"]], [("air", "2026-12-26 10:12:40")])

    def test_a_running_verify_reaches_the_stage_the_team_and_in_flight_from_one_read(self):
        with mock.patch.object(fc_fleetview.fc_status, "in_flight", return_value=in_flight("verify")) as read:
            v = self.view()
        self.assertEqual((v["in_flight"], v["stage"]["note"], read.call_count), (["verify since 10:41"], "Verifying", 1))
        self.assertEqual([t["doing"] for t in v["team"] if t["role"] == "verify"], ["Verifying"])

    def test_without_state_none_of_them_is_there(self):
        v = self.view(full=False)
        self.assertEqual([k for k in ("stage", "team", "product", "waiting") if k in v], [])

    def test_a_cache_with_no_usable_maps_leaves_the_recommendation(self):
        for description in ("", 7):
            with self.subTest(description):
                self.cache(description)
                self.assertEqual(self.view()["waiting"][0]["options"], ["The one changed last"])

    def test_a_team_that_cannot_be_read_never_fails_the_state(self):
        with mock.patch.object(fc_appview, "team", side_effect=OSError):
            v = self.view()
        self.assertEqual((v["team"], len(v["waiting"]), v["stage"]["step"]), ([], 1, "build"))

    def test_a_story_always_has_its_team_and_whether_it_waits(self):
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {"id": "JOB-1"}, "tasks": [], "issues": {"JOB-2": {"title": "S", "labels": ["Story"]}}}))
        for error in (OSError, ValueError, KeyError, TypeError, AttributeError):
            with self.subTest(error), mock.patch.object(fc_appview, "on_stories", side_effect=error):
                v = self.view()
                self.assertEqual([(s["id"], s["team"], s["waits"]) for s in v["stories"]], [("JOB-2", [], False)])
                self.assertEqual((len(v["team"]), len(v["waiting"])), (2, 1))

    def test_a_story_says_who_is_on_it_and_that_a_question_about_its_task_makes_it_wait(self):
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {"id": "JOB-1"}, "tasks": [], "issues": {
            "JOB-2": {"title": "S", "labels": ["Story"], "parentId": "JOB-1"}, "JOB-3": {"title": "T", "parentId": "JOB-2"}}}))
        (self.proj / "results" / "waiting.json").write_text(json.dumps({"next": 2, "items": [
            {"id": "WAIT1", "key": "report:shop-orchestrator:2026-12-25 10:37:00", "kind": "answer", "line": "JOB-3: which?", "recommendation": "", "ids": [], "issue": "JOB-3",
             "stops": True, "opened": "2026-12-25 10:37:00", "seen": None, "closed": None}]}))
        fc_fleetview.fc_status.board.return_value = {"rows": [{**row("running", 1), "id": "T2", "linear": "JOB-3", "cost": 0, "reference_cost": 0}]}
        story = self.view()["stories"][0]
        self.assertEqual(([(t["role"], t["status"], t["doing"]) for t in story["team"]], story["waits"]), ([("builder", "working", "1 building")], True))

    def test_a_bad_waiting_item_still_shows_and_drops_no_other(self):
        store = self.proj / "results" / "waiting.json"
        good = json.loads(store.read_text())["items"][0]
        for ids in (7, [["Q3"]]):
            with self.subTest(ids):
                store.write_text(json.dumps({"next": 3, "items": [good, {**good, "id": "WAIT2", "ids": ids}]}))
                got = [(i["id"], i["line"], i["by"], i["options"]) for i in self.view()["waiting"]]
                self.assertEqual(got, [("WAIT1", "Which resume?", "lead", ["The one changed last", "The first one"]), ("WAIT2", "Which resume?", "", [])])

    def test_only_what_openrouter_billed_is_paid(self):
        glm, codex = "pi:openrouter-fast/z-ai/glm-5.3-flash", "pi:openai-codex/gpt-6"
        turn = lambda cost, **more: {"usage": {"cost": cost}, **more}
        switched = lambda a, b: [turn(1.0, fallback={"from": a, "to": b}), turn(2.0)]
        for want, result in (((3.0, False), {"model": glm}), ((3.0, False), {"model": "openrouter/openai/gpt-oss-120b"}), ((0, False), {"model": codex}),
                             ((0, False), {"model": "anthropic/claude-opus-5-5"}), ((1.0, False), {"model": codex, "log": switched(glm, codex)}),
                             ((2.0, False), {"model": glm, "log": switched(codex, glm)}), ((3.0, False), {"model": "orchestrator", "log": [turn(3.0)]}), ((0, True), {})):
            ran = [{"at": "2026-12-01 10:00:00", "kind": "task", "task": "001", "model": glm}] if result.get("model") == "orchestrator" else []  # finished by hand: only the history names the model
            with self.subTest(result), mock.patch.object(fc_fleetview.fc_history, "read", return_value=ran):
                (self.proj / "results" / "001.json").write_text(json.dumps(result))
                got = fc_fleetview.cost(self.wt, self.proj, [{"id": "001", "cost": 3.0, "reference_cost": 0}])
                self.assertEqual((got["real"], got["unpriced"]), want)

    def bill(self, *past, results=()):
        """(real, unpriced) of a project with these history lines, as (time, kind, fields), and these task results."""
        for r in results:
            (self.proj / "results" / f"{r['id']}.json").write_text(json.dumps(r))
        lines = [{"at": f"2026-12-01 {at}:00", "kind": kind, **more} for at, kind, more in past]
        with mock.patch.object(fc_fleetview.fc_history, "read", return_value=lines):
            got = fc_fleetview.cost(self.wt, self.proj, [{"reference_cost": 0, **r} for r in results])
        return round(got["real"], 4), got["unpriced"]

    GLM, OTHER = "pi:openrouter-fast/z-ai/glm-5.3-flash", "pi:openai-codex/gpt-6"
    OLD = {"openrouter": {"calls": 1}, "jev": {"calls": 1}, "claude-subscription": {"calls": 1}, "typesafe": {"calls": 1}}  # a line from before it held dollars

    def test_the_whole_bill_is_counted_once(self):
        task = lambda i, cost, began, **more: {"id": i, "cost": cost, "model": self.GLM, "started_at": f"2026-12-01 {began}:00", **more}
        first = [("10:00", "run-start", {}), ("10:20", "task", {"task": "001", "cost": 1.0, "model": self.GLM}),
                 ("10:30", "run-end", {"cost": 1.5, "seconds": 1700, "providers": self.OLD})]  # its judges and own calls cost 0.5
        again = [("11:00", "run-start", {}), ("11:10", "task", {"task": "001", "cost": 2.0, "model": self.GLM})]  # then it died
        verify = ("12:00", "verify-end", {"cost": 0.25, "rounds": 1, "outcome": "pass"})
        for name, past, results, want in (
                ("a run and its result", first, [task("001", 1.0, "10:01")], 1.5),
                ("a verify", [*first, verify], [task("001", 1.0, "10:01")], 1.75),
                ("a run again that died", [*first, *again], [task("001", 2.0, "11:01")], 3.5),
                ("the task it was on when it died", [*first, *again], [task("001", 0.75, "11:20")], 4.25),
                ("a run after one that died", [*again[:1], ("11:05", "run-start", {}), again[1], ("11:20", "run-end", {"cost": 2.5, "seconds": 890, "providers": self.OLD})], [task("001", 2.0, "11:06")], 2.5),
                ("a pause left when its run ended", first, [task("001", 1.0, "10:01"), task("002", 0.3, "10:02")], 1.5),
                ("a run whose start line is lost", [first[1], ("10:30", "run-end", {**first[2][2], "seconds": 1740})], [task("001", 1.0, "10:01")], 1.5),
                ("no history", [], [task("001", 1.0, "10:01")], 1.0)):
            with self.subTest(name):
                self.assertEqual(self.bill(*past, results=results), (want, False))

    def test_a_line_counts_only_what_openrouter_billed_and_says_when_that_is_not_known(self):
        new = {"openrouter": {"cost": 1.0}, "jev": {"cost": 0.5}, "openai-codex": {"cost": 4.0}, "claude-subscription": {"cost": 0.0}}
        end = lambda kind, cost, **more: ("10:30", kind, {"cost": cost, "seconds": 60, **more})
        for name, line, want in (
                ("dollars by provider", end("run-end", 5.5, providers=new), (1.5, False)),
                ("a call without a price", end("run-end", 1.0, providers={"openrouter": {"cost": 1.0, "priced": False}}), (1.0, True)),
                ("one sum over another provider", end("run-end", 5.5, providers={**self.OLD, "openai-codex": {"calls": 1}}), (0, True)),
                ("a verify that may have run a fixer", end("verify-end", 0.7, rounds=1, outcome="fail"), (0, True)),
                ("a new verify", end("verify-end", 5.5, rounds=3, outcome="fail", providers=new), (1.5, False))):
            with self.subTest(name):
                self.assertEqual(self.bill(line), want)
        (self.proj / "results" / "verify.json").write_text(json.dumps({"passed": False, "rounds": [], "cost": {**new, "total": 0.7}}))  # its own result still says who
        self.assertEqual(self.bill(end("verify-end", 0.7, rounds=1, outcome="fail")), (1.5, False))

    def test_a_fallback_between_models_openrouter_bills_loses_no_turn_the_log_misses(self):
        log = [{"usage": {"cost": 1.0}, "fallback": {"from": self.GLM, "to": "openrouter/openai/gpt-oss-120b"}}, {"usage": {"cost": 1.5}}, {"rate_limited": True}]
        self.assertEqual(self.bill(results=[{"id": "001", "cost": 3.0, "model": "openrouter/openai/gpt-oss-120b", "log": log}]), (3.0, False))

    def test_a_teammates_session_is_paid_only_when_its_model_names_openrouter(self):
        for model, want in (("openrouter/openai/gpt-oss-120b", (0.35, False)), ("other/model", (0, True)), ("claude-opus-5-5", (0, False))):
            member = {"name": "t", "role": "tests", "model": model, "turns": 1, "input": 1_000_000, "cache_created": 0, "cache_read": 0, "output": 0}
            with self.subTest(model), mock.patch.dict(fc_fleetview.fc_config.PRICES, {"other/model": (1, 1)}), \
                    mock.patch.object(fc_fleetview.fc_cost, "rows", return_value=[member]):
                got = fc_fleetview.cost(self.wt, self.proj, [])
                self.assertEqual((got["real"], got["unpriced"]), want)

    def test_the_managers_commands_are_no_choice_for_a_person(self):
        (self.proj / "results" / "resume.json").write_text(json.dumps({"halted_at": "t", "provider": "openrouter"}))
        (self.proj / "results" / "verify.json").write_text(json.dumps({"passed": True, "head": "abc"}))
        got = {i["kind"]: (i["recommendation"], i["options"]) for i in self.view()["waiting"]}
        self.assertEqual((got["attend"], got["go"]), (("", []), ("", ["Go", "Not yet"])))
        self.assertIn("compose resume", " ".join(fc_fleetview.fc_waiting.footer([{**i, "project": "shop"} for i in fc_fleetview.fc_waiting.open_items(self.proj) if i["key"] == "halt:t"])))

    def test_a_malformed_linear_link_never_stops_the_fleet(self):
        with mock.patch.object(fc_core, "read_link", return_value={"project": "https://[bad/project/x"}):
            self.assertIsNone(self.view()["product"])


class ManagersHerdrSession(unittest.TestCase):
    def test_the_manager_names_the_herdr_session_its_pane_is_in_or_none(self):
        for more, want in (({"herdr": "personal"}, "personal"), ({}, None), ({"herdr": ""}, None), ({"herdr": 7}, None), ({"herdr": ["personal"]}, None)):
            with self.subTest(more), mock.patch.object(fc_fleetview.fc_fleet, "manager_record", return_value={"session": "w1:p1", "since": "10:00", **more}), \
                    mock.patch.object(fc_fleetview, "seat_live", return_value=True):
                self.assertEqual(fc_fleetview.manager(Path("/repo/.compose/shop")), {"session": "w1:p1", "host": "herdr", "live": True, "since": "10:00", "herdr": want})

    def test_a_manager_in_another_herdr_session_is_looked_for_there_once_and_briefly(self):
        for panes, live in (({"w1:p1"}, True), (set(), False), (None, False)):
            fc_fleetview.seat_live.cache_clear(); fc_fleetview.panes_in.cache_clear()
            with self.subTest(panes), mock.patch.object(fc_fleetview.fc_herdr, "herdr_panes_in", return_value=panes) as ask, \
                    mock.patch.object(fc_fleetview.fc_herdr, "herdr_manager_live", return_value=not live):
                for pane in ("w1:p2", "w1:p1"):
                    with mock.patch.object(fc_fleetview.fc_fleet, "manager_record", return_value={"session": pane, "herdr": "work"}):
                        got = fc_fleetview.manager(Path("/repo/.compose/shop"))["live"]
                self.assertIs(got, live)
                ask.assert_called_once_with("work", timeout=2)

    def test_the_manager_names_its_conversation_only_when_the_record_holds_a_whole_one(self):
        whole = {"agent": "claude", "value": "a-1"}
        for held, want in ((whole, whole), (None, None), ("a-1", None), ({"agent": "claude"}, None), ({"agent": "claude", "value": 7}, None)):
            with self.subTest(held), mock.patch.object(fc_fleetview.fc_fleet, "manager_record", return_value={"session": "w1:p1", "conversation": held}), \
                    mock.patch.object(fc_fleetview, "seat_live", return_value=True):
                self.assertEqual(fc_fleetview.manager(Path("/repo/.compose/shop")).get("conversation"), want)

    def test_the_manager_carries_its_id_and_what_it_chose_and_a_damaged_record_costs_only_the_choice(self):
        choice = fc_fleetview.fc_choice
        account, chose, empty = "a" + "1" * 16, "m" + "1" * 16, "m" + "2" * 16
        choice.file().parent.mkdir(parents=True)
        choice.fc_accounts.file().write_text(json.dumps({"accounts": [{"id": account, "program": "claude", "name": "Work"}]}))
        records = json.dumps({"managers": {chose: {"accounts": {"claude": account}, "machines": ["here", "air"]}, empty: {"accounts": {}}}})
        choice.file().write_text(records)
        def more(held):
            with mock.patch.object(fc_fleetview.fc_fleet, "manager_record", return_value={"session": "w1:p1", "id": held}), mock.patch.object(fc_fleetview, "seat_live", return_value=True):
                return {k: v for k, v in fc_fleetview.manager(Path("/repo/.compose/shop")).items() if k not in ("session", "host", "live", "since", "herdr")}
        whole = {"id": chose, "choice": {"accounts": {"claude": {"id": account, "name": "Work"}}, "machines": ["here", "air"]}}
        for held, want in ((chose, whole), (empty, {"id": empty}), (None, {}), (["m"], {})):
            with self.subTest(held):
                self.assertEqual(more(held), want)
        for file in (choice.file(), choice.fc_accounts.file()):
            choice.file().write_text(records)
            file.write_text("{")
            with self.subTest(file.name):
                self.assertEqual(more(chose), {"id": chose})


class ManagerFilter(unittest.TestCase):
    """`compose fleet --manager <session>` prints that session's projects and reads nothing more of the others."""
    def fleet(self, project=None, manager=None):
        with tempfile.TemporaryDirectory() as tmp:
            projects = {}
            for slug, session in (("cart", "w1:p1"), ("shop", "w3:p4"), ("undriven", None)):
                proj = Path(tmp) / ".compose" / slug
                (proj / "results").mkdir(parents=True)
                if session:
                    (proj / "results" / "manager.json").write_text(json.dumps({"session": session}))
                projects[slug] = (Path(tmp), proj)
            with mock.patch.object(fc_core, "all_projects", return_value=projects), mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                    mock.patch.object(fc_fleetview, "project_view", side_effect=lambda wt, proj, live, full: {"project": proj.name}) as view:
                fc_fleetview.cmd_fleet(SimpleNamespace(repo=tmp, project=project, json=True, manager=manager))
        return [p["project"] for p in json.loads(out.getvalue())["projects"]], [c.args[1].name for c in view.call_args_list]

    def test_only_the_projects_of_the_sessions_asked_for_are_read_and_printed(self):
        for manager, want in ((None, ["cart", "shop", "undriven"]), (["w3:p4"], ["shop"]), (["w3:p4", "w1:p1"], ["cart", "shop"]), (["w9:p9"], [])):
            with self.subTest(manager):
                self.assertEqual(self.fleet(manager=manager), (want, want))

    def test_it_combines_with_project(self):
        self.assertEqual(self.fleet("shop", ["w3:p4"])[0], ["shop"])
        self.assertEqual(self.fleet("cart", ["w3:p4"])[0], [])


class SeveralRepos(unittest.TestCase):
    """`compose fleet --repo <a> --repo <b>`: every repository's projects in one read, each naming the `--repo` that led to it."""
    REPOS = {"/shop": {"cart": "w1:p1", "pay": "w3:p4"}, "/blog": {"posts": "w3:p4", "cart": None}}

    def fleet(self, *argv, broken=(), slow=(), damaged=()):
        """What `compose fleet --json <argv>` prints; /shop/web is a folder of /shop and /shop-wt a linked worktree of it."""
        def checkout(path):
            if str(path) == "/locked":
                raise PermissionError(path)
            top = next((r for r in self.REPOS if str(path).startswith(r)), None)
            return top and fc_core.Checkout((Path(top), Path(top) / ".git", Path(top) / ".git"))

        def projects(repo, left_out=None, check=False):
            top = next((r for r in self.REPOS if str(repo).startswith(r)), None)
            if top in damaged:
                raise RuntimeError("git died\n  twice")
            return {slug: (Path(top), Path(top) / ".compose" / slug) for slug in self.REPOS.get(top, {})}

        def view(wt, proj, live, full):
            if proj.name in broken:
                raise ValueError("damaged")
            if proj.name in slow:
                time.sleep(5)
            return {"project": proj.name}
        self.read = []
        with mock.patch.object(fc_core, "checkout", side_effect=checkout), mock.patch.object(fc_core, "all_projects", side_effect=projects), \
                mock.patch.object(fc_fleetview.fc_fleet, "manager_record", side_effect=lambda p: {"session": self.REPOS[str(p.parent.parent)][p.name]}), \
                mock.patch.object(fc_fleetview, "project_view", side_effect=lambda *a: self.read.append(a[1].name) or view(*a)), \
                mock.patch.object(fc.fc_config, "apply_config", return_value="default"), mock.patch.object(fc_core, "session_id", return_value=None), \
                mock.patch("sys.argv", ["compose", "fleet", "--json", *argv]), mock.patch("sys.stderr", new_callable=io.StringIO) as self.err, \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            fc.main()
        said = json.loads(out.getvalue())
        self.left_out = [(x["asked"], x["project"], x["why"]) for x in said["left_out"]] if "left_out" in said else None
        return [(p["project"], p["asked"], p["asked_too"]) for p in said["projects"]]

    def test_two_repos_print_both_sets_in_the_order_given(self):
        self.assertEqual(self.fleet("--repo", "/shop", "--repo", "/blog"),
                         [("cart", "/shop", []), ("pay", "/shop", []), ("cart", "/blog", []), ("posts", "/blog", [])])

    def test_a_folder_that_is_no_repo_or_cannot_be_read_is_skipped_among_several(self):
        with tempfile.TemporaryDirectory() as notes:  # in no repository, so it holds no project; each of the others may hold some
            self.assertEqual(self.fleet("--repo", notes, "--repo", "/gone", "--repo", "/locked", "--repo", "/blog"), [("cart", "/blog", []), ("posts", "/blog", [])])
            self.assertEqual(self.left_out, [("/gone", None, "FileNotFoundError: no folder /gone"), ("/locked", None, "PermissionError: /locked")])
            self.assertEqual((self.fleet("--repo", notes), self.left_out), ([], []))
            (Path(notes) / ".git").mkdir()  # git fails, which reads like no repository
            self.assertEqual((self.fleet("--repo", notes), [x[:2] for x in self.left_out]), ([], [(notes, None)]))

    def test_a_worktree_whose_repository_was_moved_says_so(self):
        with tempfile.TemporaryDirectory() as wt:
            (sub := Path(wt) / "src").mkdir()
            for named, says in ((f"{wt}/gone/.git/worktrees/x", f"{wt}/gone/.git/worktrees/x"), ("../old/.git", f"{Path(wt).resolve()}/../old/.git"),
                                (wt, None)):  # the last is there, so git failed for another reason
                (Path(wt) / ".git").write_text(f"gitdir: {named}\n")
                self.assertEqual(self.fleet("--repo", str(sub)), [])
                self.assertEqual(self.left_out, [(str(sub), None, f"its repository was moved or deleted: {says}" if says else "OSError: git did not say which repository this is")])

    def test_a_git_that_fails_after_the_checkout_was_found_leaves_the_repo_out(self):
        failed = SimpleNamespace(returncode=69, stdout="", stderr="no licence")
        with tempfile.TemporaryDirectory() as repo, mock.patch.object(fc_core, "checkout", return_value=fc_core.Checkout((Path(repo),) * 3)), \
                mock.patch.object(fc_core.subprocess, "run", return_value=failed):
            found, left_out = fc_fleetview.several(SimpleNamespace(repos=[repo]))
        self.assertEqual((found, [(x["asked"], x["project"]) for x in left_out]), ([], [(repo, None)]))

    def test_one_repo_alone_leaves_out_what_cannot_be_read_and_takes_its_time(self):
        self.assertEqual(self.fleet("--repo", "/shop/web"), [("cart", "/shop/web", []), ("pay", "/shop/web", [])])
        self.assertEqual(self.left_out, [])
        self.assertEqual((self.fleet("--repo", "/gone"), [x[:2] for x in self.left_out]), ([], [("/gone", None)]))
        with mock.patch.object(fc_fleetview, "budget", side_effect=AssertionError("timed")):
            self.assertEqual(self.fleet("--repo", "/shop", broken=["pay"]), [("cart", "/shop", [])])
        self.assertEqual(self.left_out, [("/shop", "pay", "ValueError: damaged")])
        with self.assertRaises(ValueError):  # one project asked for by name is as before
            self.fleet("--repo", "/shop", "--project", "pay", broken=["pay"])

    def test_the_same_repo_twice_prints_once_and_names_every_folder_that_led_to_it(self):
        self.assertEqual(self.fleet("--repo", "/shop-wt", "--repo", "/blog", "--repo", "/shop/web", "--manager", "w3:p4"),
                         [("pay", "/shop-wt", ["/shop/web"]), ("posts", "/blog", [])])

    def test_manager_filters_across_all_of_them_before_a_project_is_read(self):
        self.assertEqual(self.fleet("--repo", "/shop", "--repo", "/blog", "--manager", "w3:p4"), [("pay", "/shop", []), ("posts", "/blog", [])])
        self.assertEqual(self.read, ["pay", "posts"])

    def test_a_damaged_project_is_left_out_and_its_neighbours_are_printed(self):
        self.assertEqual(self.fleet("--repo", "/shop", "--repo", "/blog", broken=["pay"]), [("cart", "/shop", []), ("cart", "/blog", []), ("posts", "/blog", [])])
        self.assertEqual(self.left_out, [("/shop", "pay", "ValueError: damaged")])

    def test_a_repo_that_cannot_be_read_is_left_out_under_every_folder_that_led_to_it(self):
        self.assertEqual(self.fleet("--repo", "/shop", "--repo", "/blog", "--repo", "/shop-wt", damaged=["/shop"]), [("cart", "/blog", []), ("posts", "/blog", [])])
        self.assertEqual(self.left_out, [(r, None, "RuntimeError: git died twice") for r in ("/shop", "/shop-wt")])

    def test_a_repo_that_takes_too_long_is_left_out_whole(self):
        start = time.monotonic()
        with mock.patch.object(fc_fleetview, "REPO_SECONDS", 0.1):
            self.assertEqual(self.fleet("--repo", "/shop", "--repo", "/blog", slow=["pay"]), [("cart", "/blog", []), ("posts", "/blog", [])])
        self.assertEqual(self.left_out, [("/shop", None, "took too long")])
        self.assertLess(time.monotonic() - start, 4)

    def test_a_damaged_verify_json_or_manager_json_hides_only_its_own_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkouts = [(Path(tmp) / "main", "main"), (Path(tmp) / "wt", "compose/pay")]
            for wt, _ in checkouts:  # a merged project's folder shows up in both
                for slug in ("cart", "pay"):
                    (wt / ".compose" / slug / "results").mkdir(parents=True)
                    (wt / ".compose" / slug / "verify.json").write_text("{" if slug == "pay" else "{}")
                    (wt / ".compose" / slug / "results" / "manager.json").write_text(json.dumps({"session": "w1:p1"}))
            left = {}
            with mock.patch.object(fc_core, "worktree_branches", return_value=checkouts):
                self.assertEqual((list(fc_core.all_projects(tmp, left)), list(left)), (["cart"], ["pay"]))
                with self.assertRaises(ValueError):  # everyone else still hears of it
                    fc_core.all_projects(tmp)
            (checkouts[0][0] / ".compose" / "pay" / "results" / "manager.json").write_text("[]")
            views = lambda: fc_fleetview.views(SimpleNamespace(manager=["w1:p1"]), {s: (checkouts[0][0], checkouts[0][0] / ".compose" / s) for s in ("cart", "pay")}, ["/r"], left)
            for view, shown, out in ((lambda wt, proj, live, full: {"project": proj.name}, ["cart"], []), (ValueError("damaged"), [], ["cart"])):  # `[]` is no manager record, so pay matches no session
                left = []
                with mock.patch.object(fc_fleetview, "project_view", side_effect=view):
                    self.assertEqual(([p["project"] for p in views()], [x["project"] for x in left]), (shown, out))

    def test_project_with_several_is_refused(self):
        with self.assertRaises(SystemExit) as stop:
            self.fleet("--repo", "/shop", "--repo", "/blog", "--project", "cart")
        self.assertEqual(stop.exception.code, "fleet --project takes one --repo")


if __name__ == "__main__":
    unittest.main()
