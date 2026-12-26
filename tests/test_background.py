import hermetic  # first: no test sees the real home
import io, json, os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from tests.test_trail_setup import fc
import fc_fleet, fc_hc, fc_herdr, fc_crew, fc_clean, fc_config, fc_core, fc_implement, fc_models, fc_fleetview, fc_background, fc_repos  # noqa: E402
os.environ["HERDR_ENV"] = ""

HC_ENV = {"COMPOSE_HOST": "hc", "HC_TERMINAL_ID": "t1", "HC_TERMINAL_SOCKET": "/s/default.sock", "COMPOSE_ROLE": ""}
HERDR_ENV = {"HERDR_ENV": "1", "HERDR_SOCKET_PATH": "/s/herdr.sock", "HERDR_PANE_ID": "w1:p1", "COMPOSE_HOST": ""}


def fleet(**settings):
    return mock.patch.object(fc_config, "FLEET", {**fc_config.FLEET_DEFAULTS, **settings})


class Settings(unittest.TestCase):
    def test_the_fleet_settings_are_checked(self):
        self.assertEqual(fc_config.fleet_settings({}), {"background": "auto", "foreground": ["orchestrator"]})
        self.assertEqual(fc_config.fleet_settings({"background": False, "foreground": ["orchestrator", "planner"]})["foreground"], ["orchestrator", "planner"])
        for bad, msg in (({"background": "yes"}, 'fleet.background must be "auto", true or false, not \'yes\''),
                         ({"foreground": "orchestrator"}, "fleet.foreground must be a list of role names, not 'orchestrator'"),
                         ({"shown": []}, "fleet has no setting 'shown': it takes background, foreground"),
                         ([], "fleet must be an object of settings, not []")):
            with self.assertRaises(SystemExit) as e:
                fc_config.fleet_settings(bad)
            self.assertEqual(e.exception.code, f"{fc_config.CONFIG_PATH}: {msg}")


class WhoRunsInTheBackground(unittest.TestCase):
    def test_auto_is_on_in_the_herdr_app_and_rex_and_off_in_herdr(self):
        with mock.patch.dict(os.environ, HC_ENV), fleet():
            self.assertTrue(fc_fleet.hides())
            self.assertEqual([fc_fleet.background(r) for r in ("implementer", "verify", "planner", "orchestrator")], [True, True, True, False])
        with mock.patch.dict(os.environ, {"COMPOSE_HOST": "rex", "HERDR_ENV": ""}), fleet():
            self.assertTrue(fc_fleet.hides())  # a detached block
            self.assertEqual([fc_fleet.background(r) for r in ("implementer", "planner", "orchestrator")], [True, True, False])
        with mock.patch.dict(os.environ, HERDR_ENV), fleet():
            self.assertFalse(fc_fleet.hides())
            self.assertFalse(fc_fleet.background("implementer"))
        with mock.patch.dict(os.environ, HERDR_ENV), fleet(background=True):
            self.assertTrue(fc_fleet.background("implementer"))  # herdr runs these headless instead (WhereImplementersRun)
        with mock.patch.dict(os.environ, HC_ENV), fleet(background=False):
            self.assertFalse(fc_fleet.background("implementer"))
        with mock.patch.dict(os.environ, HC_ENV), fleet(foreground=["orchestrator", "designer"]):
            self.assertFalse(fc_fleet.background("designer"))

    def test_the_team_lead_keeps_its_tab_and_every_other_teammate_starts_with_none(self):
        proj = Path(tempfile.mkdtemp()) / ".compose" / "shop"
        with mock.patch.dict(os.environ, HC_ENV), fleet(), mock.patch.object(fc_hc, "start", return_value={"tab": None, "pane": "t9"}) as st, mock.patch.object(fc_hc, "wait"):
            fc_fleet.start_teammate(proj, "sp9", "orchestrator", "/w", {}, "shop-orchestrator", "claude", "claude", [], role="orchestrator")
            fc_fleet.start_teammate(proj, "sp9", "JOB-7 plan", "/w", {}, "shop-planner", "claude", "claude", [], role="planner", labels={"issue": "JOB-7"})
        self.assertEqual([(c.kwargs["background"], c.kwargs["labels"]) for c in st.call_args_list], [(False, None), (True, {"issue": "JOB-7"})])

    def test_focus_gives_a_background_agent_a_pane_first(self):
        with mock.patch.dict(os.environ, HC_ENV), mock.patch.object(fc_hc, "show", return_value="tbNEW") as sh, mock.patch.object(fc_hc, "focus") as f:
            fc_fleet.focus(space="sp9", tab=None, pane="t9")
        sh.assert_called_once_with("t9")
        f.assert_called_once_with(space="sp9", tab="tbNEW", pane="t9")
        with mock.patch.dict(os.environ, HERDR_ENV):
            self.assertIsNone(fc_background.show("w1:p3"))  # herdr has nothing to show: every agent has a pane


class WhereImplementersRun(unittest.TestCase):
    TASK = {"space": "w9", "meta": {"id": "001", "title": "Parse", "linear": "JOB-12"}, "proj": Path("/w/.compose/shop")}

    def turn(self, env, **settings):
        with mock.patch.dict(os.environ, env), fleet(**settings), mock.patch.object(fc_implement, "herdr_pi", return_value="pane") as hp, \
                mock.patch.object(fc_models, "pi_turn", return_value="headless") as pt, mock.patch.object(fc_config, "effort_for", return_value=None):
            return fc_implement.implementer("/w/c", "pi:openrouter/m", "do it", task=self.TASK), hp, pt

    def test_herdr_runs_a_background_implementer_headless_and_the_herdr_app_hides_its_pane(self):
        self.assertEqual(self.turn(HERDR_ENV, background=True)[0], "headless")
        self.assertEqual(self.turn(HERDR_ENV)[0], "pane")  # auto: herdr keeps its implementers tab
        self.assertEqual(self.turn(HC_ENV)[0], "pane")  # the Herdr app: a pane-less terminal, still steerable by name


class IssueLabels(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "shop-wt" / ".compose" / "shop"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {"id": "JOB-1", "title": "Job import"},
                                                                       "tasks": [{"id": "001", "linear": "JOB-12", "title": "Parse the page"}]}))
        self.link = mock.patch.object(fc_core, "read_link", return_value={"project": "https://linear.app/acme/project/import-abc123/overview"})
        self.link.start()
        self.addCleanup(self.link.stop)

    def test_the_issue_page_comes_from_the_projects_organization_with_no_call_to_linear(self):
        self.assertEqual(fc_background.linear_url("/w", "JOB-12"), "https://linear.app/acme/issue/JOB-12")
        self.assertEqual(fc_background.linear_url("/w", ""), "")
        with mock.patch.object(fc_core, "read_link", return_value={}):
            self.assertEqual(fc_background.linear_url("/w", "JOB-12"), "")

    def test_a_teammate_shows_the_feature_unless_its_title_or_role_names_a_ticket(self):
        wt = str(self.proj.resolve().parents[1])
        self.assertEqual(fc_background.agent_labels(self.proj, "implementer", "JOB-12", "Parse\n the  page"),
                         {"project": "shop", "worktree": wt, "workspace": "default", "role": "implementer", "issue": "JOB-12",
                          "issue_title": "Parse the page", "issue_url": "https://linear.app/acme/issue/JOB-12"})
        self.assertEqual(fc_background.teammate_labels(self.proj, "architect", "architect")["issue"], "JOB-1")
        self.assertEqual(fc_background.teammate_labels(self.proj, "architect", "architect")["issue_title"], "Job import")
        with mock.patch.object(fc_config, "WORKSPACE", "personal"):  # the workspace compose is on when it starts the agent
            self.assertEqual(fc_background.agent_labels(self.proj, "implementer")["workspace"], "personal")
        named = fc_background.teammate_labels(self.proj, "planner-job-12", "planner")
        self.assertEqual((named["issue"], named["issue_title"]), ("JOB-12", "Parse the page"))
        titled = fc_background.teammate_labels(self.proj, "planner", "JOB-99: Import from a URL")
        self.assertEqual((titled["issue"], titled["issue_title"]), ("JOB-99", "Import from a URL"))


class EndingBackgroundAgents(unittest.TestCase):
    """No tab holds a background agent, so teardown and clean end them by name, as they close the tabs of the others."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / ".compose" / "shop"
        self.proj.mkdir(parents=True)
        for name, role in (("shop-orchestrator", "orchestrator"), ("shop-tests", "tests"), ("shop-e2e", "e2e")):
            (fc_crew.crew_dir(self.proj) / f"{name}.json").write_text(json.dumps({"name": name, "role": role, "title": role, "tab": None, "pane": f"t-{name}"}))
        fc_crew.write_report(self.proj, "shop-tests", "done", "tests committed")
        fc_crew.write_report(self.proj, "shop-e2e", "working", "checking")
        bg = lambda name, project="shop": {"name": name, "pane_id": f"t-{name}", "workspace_id": "sp9", "background": True, "labels": {"compose.project": project}}
        self.agents = [bg("shop-orchestrator"), bg("shop-tests"), bg("shop-e2e"), bg("shop-001"), bg("shop-verify"), bg("other-001", "other"),
                       {"name": "shop-002", "pane_id": "t2", "workspace_id": "sp9", "background": False, "labels": {}}]

    def close(self, **kw):
        with mock.patch.object(fc_fleet, "live_agents", return_value=self.agents), mock.patch.object(fc_fleet, "close_pane") as cp, mock.patch("builtins.print"):
            ended = fc_background.close_background(self.proj, "sp9", **kw)
        return ended, [c.args[0] for c in cp.call_args_list]

    def test_teardown_ends_the_done_teammates_implementers_and_verify_and_keeps_the_lead(self):
        ended, panes = self.close()
        self.assertEqual(ended, ["shop-tests", "shop-001", "shop-verify"])
        self.assertEqual(panes, ["t-shop-tests", "t-shop-001", "t-shop-verify"])

    def test_clean_with_force_ends_every_one_of_the_project_and_nothing_else(self):
        ended, _ = self.close(force=True, keep_lead=False, verb="clean")
        self.assertEqual(ended, ["shop-orchestrator", "shop-tests", "shop-e2e", "shop-001", "shop-verify"])

    def test_a_background_agent_left_running_keeps_the_projects_space(self):
        with mock.patch.object(fc_fleet, "unname_manager"), mock.patch.object(fc_fleet, "project_space", return_value="sp9"), \
                mock.patch.object(fc_background, "close_background"), mock.patch.object(fc_background, "background_agents", return_value=[{"name": "shop-e2e"}]), \
                mock.patch.object(fc_fleet, "project_tabs", return_value=[{"tab_id": "tb1", "label": "shell"}]), mock.patch.object(fc_herdr, "space_record", return_value=self.proj / "none.json"), \
                mock.patch.object(fc_fleet, "space_is", return_value=True), mock.patch.object(fc_fleet, "close_space") as cs, mock.patch.object(fc_fleet, "close_tab") as ct:
            fc_clean.close_space(self.proj, "shop", False)
        cs.assert_not_called()
        ct.assert_called_once_with("tb1")


class FleetView(unittest.TestCase):
    """`compose fleet` reads the project's own files: the feature, task progress, and the stack's PRs with risk and Linear pages."""
    BODY = ("## Why\nRead jobs on any employer site.\nKeep the job when the description is missing.\n\n## What changed\n- feat: x\n\n"
            "## Risk Assessment\n⚠️ Medium: page-watch polls every 500 ms; check its cost.\n\n- Closes JOB-12\n")

    def setUp(self):
        self.wt = Path(tempfile.mkdtemp()) / "shop-wt"
        self.proj = self.wt / ".compose" / "shop"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "results" / "tasks.json").write_text(json.dumps({
            "feature": {"id": "JOB-1", "title": "Job import"}, "issues": {"JOB-12": {"title": "Parse the page", "parentId": "JOB-5"}, "JOB-5": {"title": "Import a job", "parentId": "JOB-1"}},
            "tasks": [{"id": "001", "linear": "JOB-12", "title": "Parse the page", "linear_state": "Done"}, {"id": "002", "linear": "JOB-13", "title": "Save", "linear_state": "In Review"}]}))
        (self.proj / "layers.json").write_text(json.dumps({"compose/shop-layer-01": ["001"], "compose/shop-layer-02": ["002"]}))
        (self.proj / "results" / "prs.json").write_text(json.dumps({"compose/shop-layer-02": 42, "compose/shop-layer-01": 41}))
        (self.proj / "pr_text.json").write_text(json.dumps({"compose/shop-layer-01": {"title": "page job: read the job (1/2)", "body": self.BODY},
                                                            "compose/shop-layer-02": {"title": "JOB-13: save the job (2/2)", "body": "## Why\nSave it."}}))
        for p in (mock.patch.object(fc_core, "read_link", return_value={"project": "https://linear.app/acme/project/import-abc"}),
                  mock.patch.object(fc_fleetview.fc_repos, "repo_name", return_value="acme/shop")):
            p.start()
            self.addCleanup(p.stop)

    def test_each_pr_has_its_number_repo_title_risk_summary_and_linear_page_bottom_first(self):
        v = fc_fleetview.project_view(self.wt, self.proj)
        self.assertEqual((v["feature"], v["tasks"]), ({"id": "JOB-1", "title": "Job import", "url": "https://linear.app/acme/issue/JOB-1"},
                                                      {"total": 2, "done": 1, "states": {"Done": 1, "In Review": 1}}))
        first, second = v["prs"]
        self.assertEqual(first, {"number": 41, "repo": "acme/shop", "title": "page job: read the job (1/2)", "branch": "compose/shop-layer-01", "layer": 1,
                                 "github_url": "https://github.com/acme/shop/pull/41", "issue": "JOB-12", "issue_title": "Parse the page",
                                 "linear_url": "https://linear.app/acme/issue/JOB-12",
                                 "risk": {"level": "medium", "text": "⚠️ Medium: page-watch polls every 500 ms; check its cost."},
                                 "summary": "Read jobs on any employer site. Keep the job when the description is missing."})
        self.assertEqual((second["number"], second["issue"], second["risk"]["level"], second["summary"]), (42, "JOB-13", "", "Save it."))

    def test_every_synced_issue_has_its_parent_so_a_panel_can_put_a_task_under_its_story(self):
        issues = fc_fleetview.project_view(self.wt, self.proj)["issues"]
        self.assertEqual(issues["JOB-12"], {"title": "Parse the page", "parent": "JOB-5", "url": "https://linear.app/acme/issue/JOB-12"})
        self.assertEqual(issues["JOB-5"]["parent"], "JOB-1")

    def test_state_adds_where_the_project_stands_without_changing_the_waiting_list(self):
        (self.proj / "results" / "verify.json").write_text(json.dumps({"passed": False, "rounds": [{"checks": [{"exit": 1}, {"exit": 0}]}]}))
        (self.proj / "results" / "waiting.json").write_text(json.dumps({"next": 3, "items": [
            {"id": "WAIT1", "key": "report:a", "kind": "attend", "line": "Sign in to Linear", "recommendation": "", "stops": True, "opened": "2026-12-05 10:00:00", "seen": None, "closed": None},
            {"id": "WAIT2", "key": "d:1", "kind": "confirm", "line": "old", "stops": False, "opened": "2026-12-04 10:00:00", "closed": "2026-12-05 09:00:00"}]}))
        before = (self.proj / "results" / "waiting.json").read_text()
        rows = [{"id": "001", "state": "merged", "attempts": 1, "cost": 0.5, "reference_cost": 0.0}, {"id": "002", "state": "failed", "attempts": 2, "cost": 0.25, "reference_cost": 1.0}]
        crew = [{"name": "shop-planner", "role": "planner", "model": "claude-opus-5-5", "turns": 3, "input": 10, "cache_created": 0, "cache_read": 5, "output": 7, "note": ""}]
        with mock.patch.object(fc_fleetview.fc_status, "board", return_value={"rows": rows}), mock.patch.object(fc_fleetview.fc_status, "in_flight", return_value=["  in flight  verify since 10:00  3m"]), \
                mock.patch.object(fc_fleetview.fc_history, "read", return_value=[]), mock.patch.object(fc_fleetview.fc_cost, "rows", return_value=crew), \
                mock.patch.object(fc_fleetview.fc_cost, "priced", return_value=(0.0, 2.0)):
            v = fc_fleetview.project_view(self.wt, self.proj, full=True)
        self.assertEqual(v["board"], {"total": 2, "built": 1, "failed": ["002"]})
        self.assertEqual((v["run"], v["verify"]["passed"], v["verify"]["why"], v["in_flight"]), ("none", False, "checks 1/2 failed", ["verify since 10:00  3m"]))
        self.assertEqual([(w["id"], w["stops"], w["line"]) for w in v["waiting"]], [("WAIT1", True, "Sign in to Linear")])  # open items only
        self.assertEqual((self.proj / "results" / "waiting.json").read_text(), before)  # read, never synced
        self.assertEqual(v["stories"], [{"id": "JOB-5", "title": "Import a job", "status": "", "url": "https://linear.app/acme/issue/JOB-5", "tasks": {"total": 1, "built": 1}, "team": [], "waits": False}])
        self.assertEqual((v["cost"]["real"], v["cost"]["list"], v["cost"]["rows"][0]["tokens_in"]), (0.75, 3.0, 15))
        self.assertEqual(v["prs"][0]["body"], self.BODY)  # the whole PR text, for a panel that shows it
        plain = fc_fleetview.project_view(self.wt, self.proj)
        self.assertNotIn("board", plain)  # only when asked: the board costs git calls
        self.assertNotIn("body", plain["prs"][0])

    def test_state_names_the_engineering_manager_its_host_and_whether_it_still_runs(self):
        """A panel takes the product owner to the pane where a question is answered: the project's engineering manager."""
        quiet = (mock.patch.object(fc_fleetview.fc_status, "board", return_value={"rows": []}), mock.patch.object(fc_fleetview.fc_status, "in_flight", return_value=[]),
                 mock.patch.object(fc_fleetview.fc_history, "read", return_value=[]), mock.patch.object(fc_fleetview.fc_cost, "rows", return_value=[]),
                 mock.patch.object(fc_fleetview.fc_cost, "priced", return_value=(0.0, 0.0)))
        for p in quiet:
            p.start()
            self.addCleanup(p.stop)
        self.assertIsNone(fc_fleetview.project_view(self.wt, self.proj, full=True)["manager"])  # nobody has driven it yet
        (self.proj / "results" / "manager.json").write_text(json.dumps({"session": "block:01a2-99", "since": "2026-12-04 19:54:11"}))
        fc_fleetview.seat_live.cache_clear()
        with mock.patch.object(fc_fleetview.fc_rex, "live", return_value=True) as live:
            a, b = fc_fleetview.project_view(self.wt, self.proj, full=True), fc_fleetview.project_view(self.wt, self.proj, full=True)
        self.assertEqual(a["manager"], {"session": "block:01a2-99", "host": "rex", "live": True, "since": "2026-12-04 19:54:11", "herdr": None})
        self.assertEqual((b["manager"], live.call_count), (a["manager"], 1))  # one session drives many projects: its host is asked once
        (self.proj / "results" / "manager.json").write_text(json.dumps({"session": "t7", "since": "x"}))
        with mock.patch.object(fc_fleetview.fc_hc, "live", return_value=False):
            self.assertEqual(fc_fleetview.project_view(self.wt, self.proj, full=True)["manager"], {"session": "t7", "host": "hc", "live": False, "since": "x", "herdr": None})

    def test_show_manager_takes_the_person_to_it_in_its_own_host_and_says_why_when_it_cannot(self):
        self.assertEqual(fc_fleetview.show_manager(self.proj), {"project": "shop", "session": None, "host": None, "shown": False, "why": "no engineering manager session has driven it yet"})
        (self.proj / "results" / "manager.json").write_text(json.dumps({"session": "block:9", "since": "x"}))
        fc_fleetview.seat_live.cache_clear()
        with mock.patch.object(fc_fleetview.fc_rex, "live", return_value=False), mock.patch.object(fc_fleetview.fc_rex, "focus") as focus:
            got = fc_fleetview.show_manager(self.proj)
        self.assertEqual((got["shown"], got["why"], focus.called), (False, "its engineering manager's session has ended (Rex pane block:9)", False))
        fc_fleetview.seat_live.cache_clear()
        with mock.patch.object(fc_fleetview.fc_rex, "live", return_value=True), mock.patch.object(fc_fleetview.fc_rex, "find", return_value=("session:1", {"block_id": "block:9", "window_id": "window:4"})), \
                mock.patch.object(fc_fleetview.fc_rex, "focus", return_value=None) as focus, mock.patch.object(fc_fleetview.sys, "platform", "darwin"), \
                mock.patch.object(fc_fleetview.subprocess, "run") as run:
            got = fc_fleetview.show_manager(self.proj)
        self.assertEqual(got, {"project": "shop", "session": "block:9", "host": "rex", "shown": True, "why": ""})
        focus.assert_called_once_with(space="session:1", tab="window:4", pane="block:9")
        self.assertEqual(run.call_args.args[0], ["open", "-a", "Rex"])  # the manager is in another app: its window comes forward
        (self.proj / "results" / "manager.json").write_text(json.dumps({"session": "w1:p2", "since": "x"}))
        fc_fleetview.seat_live.cache_clear()
        with mock.patch.object(fc_fleetview.fc_herdr, "herdr_manager_live", return_value=True):
            got = fc_fleetview.show_manager(self.proj)
        self.assertEqual((got["shown"], got["why"]), (False, "its engineering manager sits in herdr pane w1:p2, which only herdr's own terminal shows"))

    def test_live_adds_each_prs_state_from_one_graphql_call(self):
        answer = {"data": {"repository": {"p41": {"number": 41, "state": "MERGED", "isDraft": False, "reviewDecision": "APPROVED"},
                                          "p42": {"number": 42, "state": "OPEN", "isDraft": True, "reviewDecision": None}}}}
        with mock.patch.object(fc_fleetview.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(answer), stderr="")) as run:
            v = fc_fleetview.project_view(self.wt, self.proj, live=True)
        self.assertEqual([(p["state"], p["review"]) for p in v["prs"]], [("merged", "approved"), ("draft", "")])
        argv = run.call_args.args[0]
        self.assertEqual(argv[:3], ["gh", "api", "graphql"])
        self.assertIn("p41: pullRequest(number: 41)", argv[4])
        with mock.patch.object(fc_fleetview.subprocess, "run", side_effect=OSError("no gh")):
            self.assertEqual([p["state"] for p in fc_fleetview.project_view(self.wt, self.proj, live=True)["prs"]], ["", ""])

    def test_workspaces_lists_each_one_with_its_repositories_and_the_active_one(self):
        here = Path(tempfile.mkdtemp())
        (here / "shop").mkdir()
        held = {"work": {"acme/shop": str(here / "shop"), "acme/gone": str(here / "gone")}, "old": {"acme/x": str(here / "shop")}}
        with mock.patch.object(fc_repos, "read_all", return_value=held), mock.patch.object(fc_config, "WORKSPACE", "work"), \
             mock.patch.object(fc_config, "read_config", return_value={"workspace": "work", "workspaces": {"work": {}, "personal": {}}}):
            got = fc_fleetview.workspaces()
        self.assertEqual(got, {"active": "work", "workspaces": [{"name": "default", "repos": {}},
                                                                 {"name": "work", "repos": {"acme/shop": str(here / "shop")}},  # a folder that is gone is left out
                                                                 {"name": "personal", "repos": {}}]})  # a removed workspace's map is not listed

    def test_the_text_form_is_one_line_per_pr(self):
        with mock.patch.object(fc_core, "all_projects", return_value={"shop": (self.wt, self.proj)}), mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            fc_fleetview.cmd_fleet(SimpleNamespace(repo=str(self.wt), project=None, json=False, live=False))
        self.assertEqual(out.getvalue().splitlines(), [
            "shop  [JOB-1]: Job import  1/2 tasks done  https://linear.app/acme/issue/JOB-1",
            "  #41 acme/shop  page job: read the job (1/2)  [JOB-12]  risk MEDIUM  https://linear.app/acme/issue/JOB-12",
            "  #42 acme/shop  JOB-13: save the job (2/2)  [JOB-13]  risk unjudged  https://linear.app/acme/issue/JOB-13"])


if __name__ == "__main__":
    unittest.main()
