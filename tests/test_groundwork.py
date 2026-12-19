import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, io, json, os, re, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"  # these cover the plain-worktree path, not the treehouse pool
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)


_mcp = mock.patch.object(fc.fc_mcp, "installed_servers", side_effect=lambda cwd: [])  # no test runs the real `claude mcp list`
_signin = mock.patch.object(fc.fc_mcp, "server_lines", side_effect=lambda cwd, settings=None: None)  # nor the Figma sign-in check of designcrews: one that cannot run never blocks


def setUpModule():
    _mcp.start()
    _signin.start()


def tearDownModule():
    _signin.stop()
    _mcp.stop()

ENV = {"HERDR_ENV": ""}


def repo_with(files):
    """A plain folder holding `files`; the tests that need git's facts mock the function that asks."""
    r = Path(tempfile.mkdtemp())
    for name, text in files.items():
        (r / name).parent.mkdir(parents=True, exist_ok=True)
        (r / name).write_text(text)
    return r, None


class Groundwork(unittest.TestCase):
    """The groundwork brief is a template; test writers get the task plus the shared contract, never a guess."""
    def setUp(self):
        self.env = mock.patch.dict(os.environ, ENV); self.env.start(); self.addCleanup(self.env.stop)
        self.repo, _ = repo_with({"server/go.mod": "module x\n", "client/package.json": "{}", "client/yarn.lock": ""})
        p = mock.patch.object(fc.fc_briefs, "test_written", lambda meta, wt, at="HEAD": set(meta.get("protected") or [])); p.start(); self.addCleanup(p.stop)  # none is on the branch yet: git is not asked
        p = mock.patch.object(fc.fc_taskbase, "base_name", lambda proj, meta: "HEAD"); p.start(); self.addCleanup(p.stop)
        self.proj = self.repo / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        tasks = [{"id": "001", "title": "Store", "files": ["server/store.go"], "protected": ["server/store_test.go"],
                  "test": "cd server && go test ./... -run TestStore", "body": "## Goal\nOpen the store."},
                 {"id": "002", "title": "Form", "files": ["client/src/Form.js"], "protected": ["client/src/Form.test.js"],
                  "test": "cd client && yarn test Form", "body": "## Goal\nShow the form."}]
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": tasks}))

    def patched(self):
        return (mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_herdr, "project_worktree", return_value=self.repo))

    def planner(self, issue=None, extra="Spec: README.md", stdin=""):
        (self.proj / "linear.json").write_text(json.dumps({"feature": "NEB-9"}))
        out = io.StringIO()
        with self.patched()[0], self.patched()[1], mock.patch("sys.stdout", out), mock.patch("sys.stdin", io.StringIO(stdin)):
            fc.fc_briefs.cmd_planner(SimpleNamespace(repo=str(self.repo), project="p", issue=issue, extra=extra))
        return out.getvalue()

    def test_planner_brief_says_what_an_implementer_cannot_do_and_the_route_for_each(self):
        # planners wrote "delete X", `git mv`, `uv lock` and "draw the PNG" into briefs: the limits were in sections/2.md and docs/tasks.md, not in the brief they follow
        out = self.planner()
        for want in ("an implementer writes the text files in its `files:` and runs nothing",
                     "a file it removes goes under `delete:`",
                     "a rename is `delete:` the old path, `files:` the new one, and `reads: <rev>:<old path>` when its content moves",
                     "a new dependency names the package file and its lockfile in `files:`",
                     "`uv lock`, `uv sync` and `uv add <package>`",
                     "a file only a program can make (an image, a font, a build output), or any other command, is a `kind: hand` task (docs/tasks.md)",
                     "Keys: id, covers, files, test, route; `covers: AC1, AC3` names the story's criteria",
                     "every criterion of the story is named by at least one task of it",
                     "`delete: <paths the CLI removes>`; `kind: hand`",
                     "the CLI gives the implementer the repo's package files and, for a new test or story, an existing one of its kind to write it like: never name a test library or environment the package files lack"):
            self.assertIn(want, out)

    def test_planner_brief_includes_the_prd_when_it_exists(self):
        prd = {"id": "d", "title": "PRD", "url": "u/prd", "content": "## Problem\n\nRunners lack shoes.\n"}
        with mock.patch.object(fc.fc_briefs.fc_prd, "read_prd", return_value=prd) as read, mock.patch.object(fc.fc_briefs.fc_config, "LINEAR_KEY", "k"):
            brief = self.planner()
        self.assertIn("The PRD (u/prd)", brief); self.assertIn("Runners lack shoes.", brief)
        self.assertEqual(read.call_args.args[0], self.repo)
        for found in (None, RuntimeError("linear down"), SystemExit("no .compose/linear.json")):
            kw = {"side_effect": found} if isinstance(found, BaseException) else {"return_value": found}
            with mock.patch.object(fc.fc_briefs.fc_prd, "read_prd", **kw), mock.patch.object(fc.fc_briefs.fc_config, "LINEAR_KEY", "k"):
                self.assertNotIn("The PRD (", self.planner())

    def test_one_repo_adds_one_line(self):
        k = fc.fc_repos.Known("acme/api", [("acme/api", "the API")], {"acme/api": "/r/api"})
        self.assertTrue(fc.fc_briefs.fc_planner_brief.with_repos("BRIEF", k).endswith(
            "\nRepo: this Linear project has one repo, acme/api. Every task's compose block carries `repo: acme/api` on the line after `id:`.\n"))

    def test_several_repos_are_listed_with_paths_and_the_rules(self):
        k = fc.fc_repos.Known("acme/api", [("acme/api", "the API"), ("acme/web", "the web app"), ("acme/engine", "the engine")], {"acme/api": "/r/api", "acme/web": "/r/web"})
        out = fc.fc_briefs.fc_planner_brief.with_repos("BRIEF", k)
        for line in ("- acme/api (this repo, /r/api): the API", "- acme/web (/r/web): the web app", "- acme/engine (not on this machine): the engine",
                     "a change in two repos is two tasks", "never stacks on it"):
            self.assertIn(line, out)
        self.assertTrue(out.startswith("BRIEF"))

    def test_a_repo_with_no_about_is_written_without_the_colon_and_this_repo_is_found_in_any_case(self):
        k = fc.fc_repos.Known("Acme/API", [("acme/api", ""), ("acme/web", "")], {"acme/api": "/r/api", "acme/web": "/r/web"})
        out = fc.fc_briefs.fc_planner_brief.with_repos("BRIEF", k)
        self.assertIn("\n- acme/api (this repo, /r/api)\n", out)
        self.assertIn("\n- acme/web (/r/web)\n", out)

    def test_no_listed_repo_leaves_the_brief_as_it_was(self):
        self.assertEqual(fc.fc_briefs.fc_planner_brief.with_repos("BRIEF", fc.fc_repos.Known("acme/api", [], {})), "BRIEF")

    def test_the_planner_command_prints_the_repos(self):
        k = fc.fc_repos.Known("acme/api", [("acme/api", "the API"), ("acme/web", "the web app")], {"acme/api": "/r/api"})
        with mock.patch.object(fc.fc_briefs.fc_config, "LINEAR_KEY", "k"), mock.patch.object(fc.fc_core, "read_link", return_value={"project": "https://linear.app/p"}), \
                mock.patch.object(fc.fc_repolist, "ensure", return_value=k) as ensure, mock.patch.object(fc.fc_repolist, "known") as known:
            brief = self.planner()
        self.assertIn("Repos: this Linear project covers these repos.", brief)
        self.assertIn("- acme/web (not on this machine): the web app", brief)
        self.assertEqual(ensure.call_args.args[0], self.repo)
        known.assert_not_called()  # ensure returns the list it read

    def test_the_planner_command_goes_without_the_repos_when_the_list_cannot_be_read(self):
        for key, link in (("", {"project": "https://linear.app/p"}), ("k", {})):
            with mock.patch.object(fc.fc_briefs.fc_config, "LINEAR_KEY", key), mock.patch.object(fc.fc_core, "read_link", return_value=link), \
                    mock.patch.object(fc.fc_repolist, "ensure") as ensure, mock.patch.object(fc.fc_repolist, "known") as known:
                brief = self.planner()
            self.assertIn("You are the planner teammate", brief)
            self.assertNotIn("Repos: this Linear project", brief); self.assertNotIn("Repo: this Linear project", brief)
            ensure.assert_not_called(); known.assert_not_called()

    def test_a_failed_read_of_the_list_stops_the_planner_with_one_line_and_no_brief(self):
        gone = SystemExit("compose cannot name this repo: it has no origin remote. Ask the user for its <owner>/<name>")
        for patched, why in (({"ensure": RuntimeError("linear down")}, "linear down"), ({"ensure": OSError("disk gone")}, "disk gone"), ({"ensure": gone}, str(gone))):
            kw = {name: {"side_effect": err} for name, err in patched.items()}
            (self.proj / "linear.json").write_text(json.dumps({"feature": "NEB-9"}))
            out = io.StringIO()
            with mock.patch.object(fc.fc_briefs.fc_config, "LINEAR_KEY", "k"), mock.patch.object(fc.fc_core, "read_link", return_value={"project": "https://linear.app/p"}), \
                    mock.patch.object(fc.fc_repolist, "ensure", **kw.get("ensure", {})), mock.patch.object(fc.fc_repolist, "known", **kw.get("known", {})), \
                    self.patched()[0], self.patched()[1], mock.patch("sys.stdout", out), mock.patch("sys.stdin", io.StringIO("")):
                with self.assertRaises(SystemExit) as cm:  # cmd_planner called here, so `out` is the stdout it prints to
                    fc.fc_briefs.cmd_planner(SimpleNamespace(repo=str(self.repo), project="p", issue=None, extra="Spec: README.md"))
            self.assertEqual(cm.exception.code, f"planner: could not read the project's repos ({why}); fix that and run it again")
            self.assertEqual(out.getvalue(), "", why)

    def test_this_repo_with_no_recorded_path_is_written_without_one(self):
        k = fc.fc_repos.Known("acme/api", [("acme/api", "the API"), ("acme/web", "the web app")], {"acme/web": "/r/web"})
        out = fc.fc_briefs.fc_planner_brief.with_repos("BRIEF", k)
        self.assertIn("\n- acme/api (this repo): the API\n", out)
        self.assertIn("\n- acme/web (/r/web): the web app\n", out)

    MCP_TOOLS = ("save_issue", "get_issue", "list_issues", "save_comment", "get_project", "list_issue_labels", "create_issue_label",
                 "save_document", "mcp__claude_ai_Linear")

    def printed(self, cmd, **kw):
        (self.proj / "linear.json").write_text(json.dumps({"feature": "NEB-9"}))
        out = io.StringIO()
        with self.patched()[0], self.patched()[1], mock.patch("sys.stdout", out):
            cmd(SimpleNamespace(repo=str(self.repo), project="p", extra=None, **kw))
        return " ".join(out.getvalue().split())

    def test_planner_issue_overrides_the_feature_and_dash_reads_notes_from_stdin(self):
        brief = self.planner(issue="NEB-12", extra="-", stdin="Story NEB-12 only.\n")
        self.assertIn("NEB-12", brief)
        self.assertTrue(brief.rstrip().endswith("Story NEB-12 only."))
        self.assertNotIn("Project notes", self.planner(extra=None))

    def test_planner_is_a_command_with_issue_and_extra(self):
        def help(*argv):
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["compose", *argv, "--help"]), mock.patch("sys.stdout", out), self.assertRaises(SystemExit) as cm:
                fc.main()
            self.assertEqual(cm.exception.code, 0)
            return out.getvalue()
        self.assertRegex(help(), r"(?m)^    planner ")
        sub = help("planner")
        self.assertIn("--issue", sub); self.assertIn("--extra", sub)

    def test_each_test_crew_gets_its_task_and_the_contract(self):
        (self.proj / "results" / "contract.md").write_text("Store is a value type: store.Store{}")
        out = io.StringIO()
        with self.patched()[0], mock.patch("sys.stdout", out):
            fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only="002", print_=True))
        text = out.getvalue()
        self.assertIn("===== tests-002", text); self.assertNotIn("tests-001", text)
        self.assertIn("client/src/Form.test.js", text)
        self.assertIn("Store is a value type", text)
        self.assertIn("Assert only what the TASK BRIEF states", text)
        self.assertIn("## Goal\nShow the form.", text)

    def test_test_crews_commit_only_their_file_and_never_rewrite_the_shared_branch(self):
        (self.proj / "results" / "contract.md").write_text("c")
        out = io.StringIO()
        with self.patched()[0], mock.patch("sys.stdout", out):
            fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only="002", print_=True))
        text = out.getvalue()
        self.assertIn("git add client/src/Form.test.js && git commit client/src/Form.test.js -m", text)
        self.assertIn("Never run `git commit --amend`, `git reset`, `git rebase`", text)

    def test_one_test_crew_failing_to_start_does_not_stop_the_rest(self):
        (self.proj / "results" / "contract.md").write_text("c")
        started, out = [], io.StringIO()
        def crew(ns):
            if ns.role.endswith("001"):
                raise RuntimeError("agent_prompt_stalled")
            started.append((ns.role, ns.cwd, ns.leased))
        with self.patched()[0], mock.patch.object(fc.fc_crew, "cmd_crew", crew), mock.patch.object(fc.fc_herdr, "herdr_space"), \
             mock.patch.object(fc.fc_briefs, "test_worktree", lambda proj, tid: self.repo), mock.patch("sys.stdout", out):
            fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only=None, print_=False))
        self.assertEqual(started, [("tests-002", str(self.repo), True)])  # each writer runs in the worktree leased for it
        self.assertIn("tests-001 not started: agent_prompt_stalled", out.getvalue())

    def test_the_configs_parallel_caps_test_writers_and_prints_the_rest(self):
        (self.proj / "results" / "contract.md").write_text("c")
        started, out = [], io.StringIO()
        with self.patched()[0], mock.patch.object(fc.fc_crew, "cmd_crew", lambda ns: started.append(ns.role)), mock.patch.object(fc.fc_herdr, "herdr_space"), \
             mock.patch.object(fc.fc_briefs, "test_worktree", lambda proj, tid: self.repo), mock.patch("sys.stdout", out), mock.patch.object(fc.fc_config, "PARALLEL", 1):
            fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only=None, print_=False))
        self.assertEqual(started, ["tests-001"])
        self.assertIn("1 test writer(s) queued past the cap of 1", out.getvalue())
        self.assertIn("compose testcrews --project p --only 002", out.getvalue())

    def test_a_call_whose_writers_are_all_queued_behind_a_full_cap_still_says_so(self):
        (self.proj / "results" / "contract.md").write_text("c")
        started, out = [], io.StringIO()
        with self.patched()[0], mock.patch.object(fc.fc_crew, "cmd_crew", lambda ns: started.append(ns.role)), mock.patch.object(fc.fc_herdr, "herdr_space"), \
             mock.patch.object(fc.fc_briefs, "test_open", lambda proj, tid: tid == "001"), mock.patch("sys.stdout", out), mock.patch.object(fc.fc_config, "PARALLEL", 1):
            fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only="002", print_=False))
        self.assertEqual(started, [])
        self.assertIn("1 test writer(s) queued past the cap of 1", out.getvalue())
        self.assertIn("compose testcrews --project p --only 002", out.getvalue())

    def test_claude_test_writers_stay_within_claude_parallel_but_pi_writers_do_not(self):
        (self.proj / "results" / "contract.md").write_text("c")
        for models, cap, expect in (({}, 1, ["tests-001"]), ({"tests": "claude:opus"}, 1, ["tests-001"]), ({"tests": "pi:zai/glm-5"}, 1, ["tests-001", "tests-002"])):
            started, out = [], io.StringIO()
            with self.patched()[0], mock.patch.object(fc.fc_crew, "cmd_crew", lambda ns: started.append(ns.role)), mock.patch.object(fc.fc_herdr, "herdr_space"), \
                 mock.patch.object(fc.fc_briefs, "test_worktree", lambda proj, tid: self.repo), mock.patch("sys.stdout", out), \
                 mock.patch.object(fc.fc_config, "PARALLEL", None), mock.patch.object(fc.fc_config, "CLAUDE_PARALLEL", cap), mock.patch.object(fc.fc_config, "CREW_MODELS", models):
                fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only=None, print_=False))
            self.assertEqual(sorted(started), expect, models)  # the writers start on threads, so their order is not fixed
            self.assertEqual("queued past the cap of 1" in out.getvalue(), len(expect) == 1, models)

    def test_parallel_flag_starts_that_many_writers_over_both_config_caps(self):
        (self.proj / "results" / "contract.md").write_text("c")
        for models in ({}, {"tests": "claude:opus"}):
            for flag, expect in ((2, ["tests-001", "tests-002"]), (None, ["tests-001"])):
                started, out = [], io.StringIO()
                with self.patched()[0], mock.patch.object(fc.fc_crew, "cmd_crew", lambda ns: started.append(ns.role)), mock.patch.object(fc.fc_herdr, "herdr_space"), \
                     mock.patch.object(fc.fc_briefs, "test_worktree", lambda proj, tid: self.repo), mock.patch("sys.stdout", out), \
                     mock.patch.object(fc.fc_config, "PARALLEL", 1), mock.patch.object(fc.fc_config, "CLAUDE_PARALLEL", 1), mock.patch.object(fc.fc_config, "CREW_MODELS", models):
                    fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only=None, print_=False, parallel=flag))
                self.assertEqual(sorted(started), expect, (models, flag))  # the writers start on threads, so their order is not fixed

    def test_testcrews_takes_parallel_force_and_redo_on_the_command_line(self):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["compose", "testcrews", "--help"]), mock.patch("sys.stdout", out), self.assertRaises(SystemExit) as cm:
            fc.main()
        self.assertEqual(cm.exception.code, 0)
        for flag in ("--parallel", "--force", "--redo"):
            self.assertIn(flag, out.getvalue())

    def test_designcrews_takes_force_on_the_command_line(self):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["compose", "designcrews", "--help"]), mock.patch("sys.stdout", out), self.assertRaises(SystemExit) as cm:
            fc.main()
        self.assertEqual(cm.exception.code, 0)
        self.assertIn("--force", out.getvalue())

    def test_force_goes_on_to_every_writer_and_is_off_without_it(self):
        (self.proj / "results" / "contract.md").write_text("c")
        for flag, expect in ((True, [True, True]), (None, [False, False])):
            forced = []
            with self.patched()[0], mock.patch.object(fc.fc_crew, "cmd_crew", lambda ns: forced.append(ns.force)), mock.patch.object(fc.fc_herdr, "herdr_space"), \
                 mock.patch.object(fc.fc_briefs, "test_worktree", lambda proj, tid: self.repo):
                ns = SimpleNamespace(repo=str(self.repo), project="p", contract=None, only=None, print_=False)
                if flag:
                    ns.force = True
                fc.fc_briefs.cmd_testcrews(ns)
            self.assertEqual(forced, expect, flag)

    def test_a_named_task_that_needs_no_test_writer_says_why(self):
        (self.proj / "results" / "contract.md").write_text("c")
        (self.proj / "results" / "001.json").write_text(json.dumps({"id": "001", "status": "hand_done"}))
        out = io.StringIO()
        with self.patched()[0], mock.patch("sys.stdout", out):
            fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only="001,009", print_=True))
        self.assertIn("001 skipped: its result is hand_done", out.getvalue())
        self.assertIn("009 skipped: no such task", out.getvalue())
        self.assertNotIn("===== tests-001", out.getvalue())

    def test_redo_writes_a_new_test_for_a_passed_task_a_re_plan_changed(self):
        (self.proj / "results" / "contract.md").write_text("c")
        (self.proj / "results" / "001.json").write_text(json.dumps({"id": "001", "status": "passed"}))
        f = self.proj / "results" / "tasks.json"
        data = json.loads(f.read_text())
        data["tasks"].append({**data["tasks"][1], "id": "003", "linear_state": "Done"})
        f.write_text(json.dumps(data))
        def printed(only="001,003", **kw):
            out = io.StringIO()
            with self.patched()[0], mock.patch("sys.stdout", out):
                fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only=only, print_=True, **kw))
            return out.getvalue()
        kept = printed()
        self.assertIn("001 skipped: its result is passed; pass --redo to rewrite its test\n", kept)
        self.assertNotIn("===== tests-001", kept)
        redo = printed(redo=True)
        self.assertIn("===== tests-001", redo)
        self.assertIn("The test server/store_test.go holds is being replaced (the brief changed after it was written, or the team lead sent it back): rewrite it to the TASK BRIEF.", redo)
        self.assertIn("003 skipped: its state is Done\n", redo)  # Done on Linear stays skipped, as in `run --redo`
        self.assertNotIn("rewrite the test", printed(only="002"))  # a task never built gets the plain brief

    def test_no_contract_means_no_test_crews(self):
        with self.patched()[0], self.assertRaises(SystemExit):
            fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only=None, print_=True))


class HandTest(unittest.TestCase):
    """The hand test is two teammates on one browser: a driver that acts and a QA that watches the same port and run folder."""
    setUp, patched = Groundwork.setUp, Groundwork.patched
    def handtest(self, print_, extra=None):
        (self.proj / "linear.json").write_text(json.dumps({"feature": "NEB-9"}))
        out, started = io.StringIO(), []
        with self.patched()[0], self.patched()[1], mock.patch("sys.stdout", out), mock.patch.object(fc.fc_core, "free_port", return_value=9411), \
                mock.patch.object(fc.fc_crew, "cmd_crew", side_effect=started.append):
            fc.fc_briefs.cmd_handtest(SimpleNamespace(repo=str(self.repo), project="p", extra=extra, print_=print_))
        return out.getvalue(), started

    def test_under_deny_without_a_browser_host_no_teammate_starts_and_with_one_they_do(self):
        where = lambda **kw: fc.fc_briefs.fc_where.Where({"browser_host": None, "verify_host": None, "verify_e2e_on": "local", "local_runs": "deny", **kw}, {})
        with mock.patch.object(fc.fc_briefs.fc_where, "resolve", return_value=where()), self.assertRaises(SystemExit) as c:
            self.handtest(False)
        self.assertIn("local_runs is deny and no browser_host is set", str(c.exception))
        self.assertFalse((self.proj / "results" / "handtest").exists())
        with mock.patch.object(fc.fc_briefs.fc_where, "resolve", return_value=where()):
            self.assertEqual(self.handtest(True)[1], [])  # --print only prints
        with mock.patch.object(fc.fc_briefs.fc_where, "resolve", return_value=where(browser_host="air")):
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


class Triage(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {**ENV, "TEXT_MODEL_API_KEY": "k"}); self.env.start(); self.addCleanup(self.env.stop)
        self.repo, _ = repo_with({"a.go": "a\n", "b.go": "b\n"})
        self.proj = self.repo / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        tasks = []
        for tid, f in (("001", "a.go"), ("002", "b.go")):
            (self.proj / "results" / f"{tid}.json").write_text(json.dumps({"id": tid, "status": "passed"}))
            tasks.append({"id": tid, "files": [f], "body": "brief"})
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": tasks}))
        self.diffs = {"fast/p/001": "-a\n+001 change\n", "fast/p/002": "-b\n+002 change\n"}  # what `git diff <base> <branch>` shows, by branch
        def sh(cmd, cwd, **kw):  # git, by verb: one base commit, one commit above the trunk, the diff of the branch asked for
            return SimpleNamespace(returncode=1 if "--is-ancestor" in cmd else 0, stdout={"merge-base": "base", "rev-list": "1", "diff": self.diffs.get(cmd[3], "")}[cmd[1]])
        for p in (mock.patch.object(fc.fc_core, "sh", sh), mock.patch.object(fc.fc_core, "current_branch", return_value="main"), mock.patch.object(fc.fc_worktree, "task_branches", return_value={}), mock.patch.object(fc.fc_worktree, "task_prefix", return_value="fast/p/")):
            p.start(); self.addCleanup(p.stop)

    def test_tasks_are_triaged_at_once_and_the_verdict_is_kept(self):
        live, peak, lock = [0], [0], threading.Lock()
        def fake(env, system, user, **kw):
            with lock:
                live[0] += 1; peak[0] = max(peak[0], live[0])
            time.sleep(0.2)
            with lock:
                live[0] -= 1
            return {"verdict": "flag", "reason": "adds a retry flag: `retries := 3`"} if "001 change" in user else {"verdict": "clean"}
        with mock.patch.object(fc.fc_models, "fast_json", fake), mock.patch.object(fc.fc_core, "say"):
            out = fc.fc_run.triage(self.repo, self.proj, ["001", "002"])
        self.assertEqual(peak[0], 2)
        self.assertEqual(out["001"][0], "flag"); self.assertEqual(out["002"][0], "clean")
        self.assertEqual(json.loads((self.proj / "results" / "001.json").read_text())["triage"]["verdict"], "flag")

    def test_a_failed_call_is_unknown_never_a_crash(self):
        with mock.patch.object(fc.fc_models, "fast_json", side_effect=RuntimeError("down")), mock.patch.object(fc.fc_core, "say"):
            out = fc.fc_run.triage(self.repo, self.proj, ["001"])
        self.assertEqual(out["001"][0], "unknown")

    def test_a_reply_that_is_not_a_verdict_object_is_asked_again_then_unknown_with_why(self):
        def replies(*contents):
            calls = []
            def http(req, provider, timeout=90):
                calls.append(json.loads(req.data)["messages"][0]["content"])
                return {"choices": [{"message": {"content": contents[len(calls) - 1]}}]}
            return http, calls
        cut = '{"verdict": "clean", "reason": "the diff only chang'
        for contents, want in ((('["clean"]', '{"verdict": "flag", "reason": "`x := 1`"}'), ("flag", "`x := 1`")),
                               (('[{"verdict": "clean"}]',), ("clean", "")),
                               (('["clean"]', '{"issues": []}'), ("unknown", "triage failed: reply was not a")),
                               ((cut, cut), ("unknown", "triage failed: reply was not valid JSON"))):
            http, calls = replies(*contents)
            with mock.patch.object(fc.fc_models, "http_json", http), mock.patch.object(fc.fc_core, "say"):
                verdict, reason = fc.fc_run.triage(self.repo, self.proj, ["001"])["001"]
            self.assertEqual((verdict, reason[:len(want[1])]), want, contents)
            self.assertEqual(len(calls), len(contents))
            self.assertTrue(len(calls) == 1 or "exactly one JSON object" in calls[1])

    def test_a_reply_cut_off_at_its_token_budget_is_asked_again_with_a_bigger_one(self):
        full = '{"verdict": "flag", "reason": "`retries := 3`"}'
        for cut, need in ((full[:20], 1000), ("", 1000), (full[:20], 10 ** 6)):  # cut mid-object, or before any text
            budgets = []
            def http(req, provider, timeout=90, cut=cut, need=need):  # the whole reply needs `need` tokens
                budgets.append(json.loads(req.data)["max_tokens"])
                short = budgets[-1] < need
                return {"choices": [{"message": {"content": cut if short else full}, "finish_reason": "length" if short else "stop"}]}
            with mock.patch.object(fc.fc_models, "http_json", http), mock.patch.object(fc.fc_core, "say"):
                verdict, reason = fc.fc_run.triage(self.repo, self.proj, ["001"])["001"]
            self.assertEqual(len(budgets), 2)
            self.assertGreaterEqual(budgets[1], 4 * budgets[0])
            if need < 10 ** 6:
                self.assertEqual((verdict, reason), ("flag", "`retries := 3`"), cut)
            else:
                self.assertEqual((verdict, reason), ("unknown", f"triage failed: reply cut off at max_tokens={budgets[1]}"))


class DiffBase(unittest.TestCase):
    """A task's own diff starts at the layer below it, not at the trunk under the whole chain."""
    depth = {"fork": 0, "compose/p-001": 2, "compose/p-002": 5}.__getitem__

    def test_a_stacked_task_starts_at_the_nearest_layer_below_it(self):
        self.assertEqual(fc.fc_run.own_diff_base("fork", ["compose/p-001", "compose/p-002"], self.depth), "compose/p-002")
        self.assertEqual(fc.fc_run.own_diff_base("fork", ["compose/p-001"], self.depth), "compose/p-001")

    def test_a_task_with_no_layer_below_starts_at_the_trunk_fork_point(self):
        self.assertEqual(fc.fc_run.own_diff_base("fork", [], self.depth), "fork")

    def test_a_tie_keeps_the_fork_point(self):
        self.assertEqual(fc.fc_run.own_diff_base("fork", ["same"], {"fork": 3, "same": 3}.__getitem__), "fork")


class ReadFailure(unittest.TestCase):
    def test_haiku_writes_the_brief_read_only_and_failures_add_nothing(self):
        meta, calls = {"test": "pytest t.py", "files": ["a.py"]}, []
        def once(cwd, prompt, timeout=900, model=None, tools=None):
            calls.append((model, tools, prompt))
            return None, "\nt.py::test_x expected 2, got 1; look at a.py:3\n", 2, {"cost": 0.0, "reference_cost": 0.002}
        with mock.patch.object(fc.fc_claude, "claude_once", once):
            brief, usage = fc.fc_reader.read_failure(Path("/w"), meta, "FAIL test_x", Path("/w/001.test.log"))
        self.assertEqual((brief, usage["reference_cost"]), ("t.py::test_x expected 2, got 1; look at a.py:3", 0.002))
        model, tools, prompt = calls[0]
        self.assertEqual((model, tools), ("claude-haiku-5-5", "Read,Grep,Glob"))
        for part in ("FAIL test_x", "pytest t.py", "/w/001.test.log", "a.py", "file:line"):
            self.assertIn(part, prompt)
        with mock.patch.object(fc.fc_claude, "claude_once", side_effect=subprocess.TimeoutExpired("claude", 120)):
            self.assertEqual(fc.fc_reader.read_failure(Path("/w"), meta, "FAIL", Path("/w/l")), ("", None))
        with mock.patch.object(fc.fc_config, "TEST_READER", None), mock.patch.object(fc.fc_claude, "claude_once", side_effect=AssertionError("no reader set")):
            self.assertEqual(fc.fc_reader.read_failure(Path("/w"), meta, "FAIL", Path("/w/l")), ("", None))


class CrewWorkdir(unittest.TestCase):
    """A teammate pointed at another repo works in its own worktree; the repo's checkout never switches branches."""
    def setUp(self):
        self.env = mock.patch.dict(os.environ, ENV); self.env.start(); self.addCleanup(self.env.stop)
        self.project, _ = repo_with({"README.md": "project\n"})
        self.tool, _ = repo_with({"bin/tool": "v1\n"}); self.tool = self.tool.resolve()
        self.made = mock.Mock(return_value=(self.tool / ".claude" / "worktrees" / "shop-toolsmith-1", "shop-toolsmith-1"))
        for p in (mock.patch.object(fc.fc_worktree, "common_dir", lambda path: self.tool / ".git" if str(path) == str(self.tool) else None),  # the tool folder is a repository's checkout
                  mock.patch.object(fc.fc_worktree, "repo_worktree", self.made)):
            p.start(); self.addCleanup(p.stop)
        self.home = Path(tempfile.mkdtemp())
        trusted = {"projects": {str(self.tool.resolve()): {"hasTrustDialogAccepted": True}}}
        (self.home / ".claude.json").write_text(json.dumps(trusted))

    def test_another_repo_gets_a_worktree_on_a_new_branch_and_its_checkout_is_left_alone(self):
        with mock.patch.object(Path, "home", return_value=self.home):
            path, branch = fc.fc_crew.crew_workdir(str(self.tool), self.project, "shop-toolsmith")
        self.assertEqual((path.parent, branch), (self.tool / ".claude" / "worktrees", "shop-toolsmith-1"))
        self.made.assert_called_once_with(str(self.tool), "shop-toolsmith")

    def test_a_leased_worktree_and_plain_folders_run_where_pointed(self):
        self.assertEqual(fc.fc_crew.crew_workdir(str(self.project), self.project, "x", leased=True), (self.project, None))
        plain = tempfile.mkdtemp()
        self.assertEqual(fc.fc_crew.crew_workdir(plain, self.project, "x"), (Path(plain), None))
        self.assertEqual(fc.fc_crew.crew_workdir(None, self.project, "x"), (self.project, None))

    def test_an_untrusted_repo_is_named_up_front(self):
        (self.home / ".claude.json").write_text(json.dumps({"projects": {}}))
        with mock.patch.object(Path, "home", return_value=self.home), self.assertRaises(SystemExit) as e:
            fc.fc_crew.crew_workdir(str(self.tool), self.project, "shop-toolsmith")
        self.assertIn("trust", str(e.exception))
        self.made.assert_not_called()  # nothing created


class ClaudeTrust(unittest.TestCase):
    """Claude Code's own rule: a folder in a repo is trusted through the repo's main checkout or a folder between it and the
    repo's top, never through a folder above the repo; outside git any parent counts."""
    def setUp(self):
        self.env = mock.patch.dict(os.environ, ENV); self.env.start(); self.addCleanup(self.env.stop)
        self.home = Path(tempfile.mkdtemp())

    def trusted(self, path, *accepted):
        (self.home / ".claude.json").write_text(json.dumps({"projects": {str(p): {"hasTrustDialogAccepted": True} for p in accepted}}))
        with mock.patch.object(Path, "home", return_value=self.home):
            return fc.fc_claude.claude_trusted(path)

    def checkout(self, top, main=None):
        """fc_core.checkout answering for the folders under `top`: a checkout of the repository whose main checkout is `main` (default `top`)."""
        found = fc.fc_core.Checkout((top, (main or top) / ".git", (main or top) / ".git"))
        return mock.patch.object(fc.fc_core, "checkout", lambda path: found if Path(path).is_relative_to(top) else None)

    def test_a_repo_nested_in_a_trusted_folder_still_asks(self):
        outer = Path(tempfile.mkdtemp()).resolve()
        (outer / "repo" / "src").mkdir(parents=True)
        (outer / "plain" / "sub").mkdir(parents=True)
        with self.checkout(outer / "repo"):
            self.assertIs(self.trusted(outer / "repo", outer), False)
            self.assertIs(self.trusted(outer / "repo" / "src", outer), False)
            self.assertIs(self.trusted(outer / "repo" / "src", outer / "repo"), True)
            self.assertIs(self.trusted(outer / "plain" / "sub", outer), True)

    def test_a_worktree_shares_its_main_checkouts_trust(self):
        main, wt = Path(tempfile.mkdtemp()).resolve(), Path(tempfile.mkdtemp()).resolve() / "wt"
        with self.checkout(wt, main):  # a linked worktree: its common dir is the main checkout's .git
            self.assertIs(self.trusted(wt / "src", main), True)
            self.assertIs(self.trusted(wt, main / "src"), False)
            self.assertIs(self.trusted(wt / "src", wt / "src"), True)


class DesignerBrief(unittest.TestCase):
    """The designer's brief names the project, its Figma file, and the tools and gates the designer must use."""
    def setUp(self):
        self.wt = Path(tempfile.mkdtemp()).resolve()
        self.proj = self.wt / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        self.write({"feature": "ENG-1"})
        home, bin_ = Path(os.environ["HOME"]), self.wt / "bin"  # the designer's rows ok: claude, Framelink at user scope, its token
        bin_.mkdir(); (bin_ / "claude").write_text("#!/bin/sh\n"); (bin_ / "claude").chmod(0o755)
        (home / ".claude.json").write_text(json.dumps({"mcpServers": {"framelink-figma": {}}}))
        token = home / ".config" / "figma-context-mcp" / ".env"
        token.parent.mkdir(parents=True); token.write_text("FIGMA_API_KEY=figd-test\n")
        for p in (mock.patch.dict(os.environ, {"PATH": f"{bin_}:{os.environ['PATH']}"}), mock.patch.object(fc.fc_init.fc_steps, "FRAMELINK_ENV", token)):
            p.start(); self.addCleanup(p.stop)

    def write(self, data):
        (self.proj / "linear.json").write_text(json.dumps(data))

    def brief(self, extra=None, figma=None, stdin=""):
        out = io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_herdr, "project_worktree", return_value=self.wt), \
                mock.patch.object(sys, "stdin", io.StringIO(stdin)), mock.patch.object(fc.fc_core, "say"), mock.patch("sys.stdout", out):
            fc.fc_figma.cmd_designer(SimpleNamespace(repo=str(self.wt), project="p", extra=extra, figma=figma))
        return out.getvalue()

    def test_figma_url_stores_the_key_before_printing(self):
        self.write({"feature": "ENG-1", "figma": "OldKey000000"})
        brief = self.brief(figma="https://www.figma.com/design/AbCdEf123456/Shop?node-id=1-2")
        self.assertEqual(json.loads((self.proj / "linear.json").read_text()), {"feature": "ENG-1", "figma": "AbCdEf123456"})
        self.assertIn("AbCdEf123456", brief)
        self.assertNotIn("OldKey000000", brief)

    def test_an_unreadable_figma_link_exits_without_storing_or_printing(self):
        with mock.patch.object(fc.fc_core, "figma_key", return_value=None), mock.patch.object(fc.fc_figma, "store_figma") as store, \
                self.assertRaises(SystemExit) as e:
            self.brief(figma="https://example.com/nope")
        self.assertNotIn(e.exception.code, (0, None))
        store.assert_not_called()
        self.assertEqual(json.loads((self.proj / "linear.json").read_text()), {"feature": "ENG-1"})

    def test_extra_from_stdin_ends_the_brief_under_the_notes_header(self):
        brief = self.brief(extra="-", stdin="Checkout only.\n")
        self.assertIn("Project notes from the team lead:\nCheckout only.", brief)
        self.assertTrue(brief.rstrip().endswith("Checkout only."))

class DesignCrews(unittest.TestCase):
    """designcrews briefs and starts one design-NNN builder per open design task, with the stored Figma key."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1", "figma": "AbCdEf123456"}))
        def issue(n, status="Todo", **kv):
            block = "\n".join(f"{k}: {v}" for k, v in {"id": n, "kind": "design", "test": f"judge {n}", **kv}.items())
            return {"id": f"ENG-{n}", "title": f"Task {n}", "description": f"## Goal\nDraw {n}.\n\n```compose\n{block}\n```\n", "status": status, "blockedBy": []}
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [
            issue("001", nodes="Checkout/Cart, Checkout/Pay"), issue("002", kind="code", files="a.go"), issue("003", "Done", nodes="Home/Hero"),
            issue("004", "In Review", nodes="Home/Nav"), issue("005", nodes="Account/Profile")]})

    def run_crews(self, only=None, print_=False, busy=(), max=None, live=(), redo=False, force=False):
        started, out = [], io.StringIO()
        def crew(ns):
            started.append(ns)
            if ns.role in busy: raise SystemExit("busy")
        agents = [{"name": fc.fc_herdr.agent_name("p", role), "workspace_id": "w1"} for role in live]
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_herdr, "herdr_space") as space, \
                mock.patch.object(fc.fc_herdr, "live_agents", return_value=agents), mock.patch.object(fc.fc_herdr, "herdr_project_space", return_value="w1"), \
                mock.patch.object(fc.fc_crew, "cmd_crew", side_effect=crew), mock.patch.object(fc.fc_linear, "linear_event") as self.ev, mock.patch("sys.stdout", out):
            fc.fc_figma.cmd_designcrews(SimpleNamespace(repo=".", project="p", only=only, print_=print_, max=max, redo=redo, force=force))
        return started, out.getvalue(), space

    def test_no_builder_starts_when_the_figma_plugin_needs_a_sign_in_and_no_connector_is_signed_in(self):
        """#493: one check for all the builders, ahead of the parallel starts, instead of one refusal per builder."""
        plain = ["plugin:figma:figma: https://mcp.figma.com/mcp (HTTP) - ! Needs authentication", "framelink-figma: npx x - ✔ Connected"]
        with mock.patch.object(fc.fc_mcp, "server_lines", side_effect=lambda cwd, settings=None: plain[1:] if settings else plain), \
                mock.patch.object(fc.fc_config, "PROBE_CACHE", self.proj / "model-probe.json"), mock.patch.object(fc.fc_figma.fc_figmaauth, "_ROUTE", {}):
            with self.assertRaises(SystemExit) as e:
                self.run_crews()
        self.assertIn("no builder started: plugin:figma:figma needs a sign-in", str(e.exception))

    def test_print_shows_one_brief_per_open_design_task(self):
        started, out, space = self.run_crews(print_=True)
        for text in ("===== design-001", "===== design-005", "Figma file AbCdEf123456", "Checkout/Cart", "Checkout/Pay", str(self.proj / "results" / "001.tree.txt"), "judge 001", "figma:figma-use", "TASK BRIEF:", "## Goal\nDraw 001."):
            self.assertIn(text, out)
        self.assertEqual((out.count("====="), started, space.call_count), (2, [], 0))
        flat = " ".join(out.split())
        for text in ("WRITES ONLY", "mcp__framelink-figma__get_figma_data", "compose figma tree --project p --only 001", "never a read-only `use_figma` script", "Never use another `plugin:*figma*`",
                     "`use_figma` (and the `create_session` it needs)", "A `use_figma` script that sets nothing is a read, even when it only measures layout, sizes, or positions: measure from Framelink tree data"):
            self.assertIn(text, flat)
        for text in ("whoami", "get_libraries", "search_design_system"):  # named once each, in the ban on them
            self.assertEqual(flat.count(text), 2)  # one builder brief per open task, two tasks

    def test_default_pace_is_three_builders_at_once(self):
        def issue(n):
            return {"id": f"ENG-{n}", "title": n, "description": f"```compose\nid: {n}\nkind: design\ntest: t\nnodes: P{n}/A\n```\n", "status": "Todo", "blockedBy": []}
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [issue(f"10{i}") for i in range(5)]})
        with mock.patch.object(fc.fc_config, "PARALLEL", 20):  # the config's parallel never raises it: Figma's write rate limit sets it
            started, out, _ = self.run_crews()
        self.assertEqual((len(started), "queued past the cap of 3" in out), (3, True))

    def test_starts_one_crew_per_open_design_task_and_reports_one_that_fails(self):
        started, out, space = self.run_crews(busy={"design-001"})
        self.assertEqual(sorted(ns.role for ns in started), ["design-001", "design-005"])
        self.assertEqual(space.call_count, 1); self.assertIn("design-001 not started: busy", out)
        ns, meta = next(ns for ns in started if ns.role == "design-005"), fc.fc_tasks.load_tasks(self.proj)[-1]
        self.assertEqual((ns.project, ns.action, ns.title, ns.force, ns.cwd, ns.model), ("p", "start", "design 005", False, None, None))
        self.assertEqual(ns.brief, fc.fc_figma.design_brief(meta, "AbCdEf123456", self.proj / "results"))
        self.assertEqual([ns.role for ns in self.run_crews(only="005")[0]], ["design-005"])

    def test_force_is_passed_to_each_started_design_builder(self):
        started, _, _ = self.run_crews(force=True)
        self.assertEqual([ns.force for ns in started], [True, True])

    def test_starts_at_most_the_cap_and_prints_the_rest_with_the_command_to_start_them(self):
        started, out, _ = self.run_crews(max=1)
        self.assertEqual([ns.role for ns in started], ["design-001"])
        self.assertIn("queued past the cap of 1: 005", out)
        self.assertIn("compose designcrews --project p --only 005", out)
        (self.proj / "verify.json").write_text(json.dumps({"design_concurrency": 1}))
        self.assertEqual(len(self.run_crews()[0]), 1)
        self.assertEqual(len(self.run_crews(max=2)[0]), 2)
        (self.proj / "verify.json").unlink()
        started, out, _ = self.run_crews()  # the default of 3 holds both open tasks
        self.assertEqual((len(started), "queued" in out), (2, False))

    def test_a_named_id_that_is_skipped_prints_one_line_with_the_reason(self):
        started, out, _ = self.run_crews(only="003,004,002,099,005", print_=True)
        for line in ("003 skipped: its state is Done", "004 skipped: its state is In Review", "002 skipped: not a design task (kind code)", "099 skipped: no such task"):
            self.assertIn(line, out)
        self.assertEqual((out.count("skipped"), out.count("=====")), (4, 1))
        self.assertNotIn("skipped", self.run_crews(only="005", print_=True)[1])

    def test_a_task_whose_result_is_passed_or_hand_done_is_not_started_again_before_linear_catches_up(self):
        for tid, status in (("001", "hand_done"), ("005", "passed")):
            (self.proj / "results" / f"{tid}.json").write_text(json.dumps({"id": tid, "status": status}))
        started, out, _ = self.run_crews(only="001,005")
        self.assertEqual(started, [])
        for line in ("001 skipped: its result is hand_done", "005 skipped: its result is passed"):
            self.assertIn(line, out)
        (self.proj / "results" / "005.json").write_text(json.dumps({"id": "005", "status": "failed"}))
        self.assertEqual([ns.role for ns in self.run_crews()[0]], ["design-005"])

    def test_redo_reopens_a_hand_accepted_task_for_a_new_builder_and_sets_its_result_aside(self):
        hand = json.dumps({"id": "004", "status": "hand_done"})
        res = self.proj / "results" / "004.json"
        res.write_text(hand)
        self.assertEqual(self.run_crews(only="004")[0], [])  # without --redo it stays refused
        started, out, _ = self.run_crews(only="004", redo=True)
        self.assertEqual([ns.role for ns in started], ["design-004"])
        self.assertFalse(res.exists())
        self.assertEqual((self.proj / "results" / "004.json.before-redo").read_text(), hand)
        self.assertEqual([(c.args[1]["id"], c.args[2]) for c in self.ev.call_args_list], [("004", "dispatched")])
        self.assertIn("004 reopened", out)

    def test_a_reopened_task_is_no_longer_shown_as_passed_while_the_new_builder_works(self):
        def row(tid):
            meta = next(m for m in fc.fc_tasks.load_tasks(self.proj) if m["id"] == tid)
            return fc.fc_status.task_state(".", self.proj, meta, "", {"prefix": "t/", "have": set(), "merged": set()})
        (self.proj / "results" / "004.json").write_text(json.dumps({"id": "004", "status": "passed"}))
        self.assertEqual(row("004")["state"], "passed")
        self.run_crews(only="004", redo=True)
        self.assertEqual((row("004")["state"], row("004")["note"]), ("pending", ""))
        self.assertEqual(fc.fc_tasks.load_tasks(self.proj)[3]["linear_state"], "In Progress")
        self.assertEqual(row("003")["state"], "passed")  # the other tasks keep what the last sync said
        cache = json.loads((self.proj / "results" / "tasks.json").read_text())
        cache["tasks"][3]["linear_state"] = "In Review"
        (self.proj / "results" / "tasks.json").write_text(json.dumps(cache))
        self.run_crews(only="004", redo=True, busy={"design-004"})  # a builder that does not start leaves the task as it was
        self.assertEqual(row("004")["state"], "passed")

    def test_redo_needs_only_leaves_done_tasks_closed_and_touches_nothing_when_the_builder_does_not_start(self):
        with self.assertRaises(SystemExit) as e:
            self.run_crews(redo=True)
        self.assertIn("--redo needs --only", str(e.exception))
        self.assertIn("003 skipped: its state is Done", self.run_crews(only="003", redo=True)[1])
        res = self.proj / "results" / "004.json"
        res.write_text(json.dumps({"id": "004", "status": "hand_done"}))
        started, out, _ = self.run_crews(only="004", redo=True, busy={"design-004"})
        self.assertIn("design-004 not started: busy", out)
        self.assertEqual(json.loads(res.read_text())["status"], "hand_done")
        self.assertEqual((self.ev.called, (self.proj / "results" / "004.json.before-redo").exists()), (False, False))
        started, out, _ = self.run_crews(only="004", redo=True, live=("design-004",))
        self.assertEqual((started, res.exists(), self.ev.called), ([], True, False))

    def test_a_builder_already_running_is_skipped_with_its_reason_not_reported_as_a_failure(self):
        started, out, _ = self.run_crews(live=("design-001",))
        self.assertEqual([ns.role for ns in started], ["design-005"])
        self.assertIn("design-001 is already running", out)
        self.assertNotIn("not started", out)
        self.assertNotIn("start them again", out)

    def test_a_builder_herdr_lists_after_its_process_exited_is_closed_and_started_again(self):
        """#411: the pane is back at its shell, herdr still lists the agent, and designcrews called it already running."""
        agents = [{"name": fc.fc_herdr.agent_name("p", "design-001"), "workspace_id": "w1", "pane_id": "p1"}]
        started = []
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_herdr, "herdr_space"), \
                mock.patch.object(fc.fc_herdr, "live_agents", return_value=agents), mock.patch.object(fc.fc_herdr, "herdr_project_space", return_value="w1"), \
                mock.patch.object(fc.fc_herdr, "pane_processes", return_value=[]), mock.patch.object(fc.fc_crew, "cmd_crew", side_effect=started.append), \
                mock.patch.object(fc.fc_linear, "linear_event"), mock.patch("sys.stdout", io.StringIO()) as out:
            fc.fc_figma.cmd_designcrews(SimpleNamespace(repo=".", project="p", only="001", print_=False, max=None, redo=False, force=False))
        self.assertEqual([(ns.action, ns.role) for ns in started], [("stop", "design-001"), ("start", "design-001")])
        self.assertNotIn("already running", out.getvalue())

    def test_a_builder_whose_pane_will_not_close_does_not_end_the_command_for_the_others(self):
        """#465: `crew stop` raised KeyError on a record with no tab, which ended designcrews before any builder started."""
        agents = [{"name": fc.fc_herdr.agent_name("p", "design-001"), "workspace_id": "w1", "pane_id": "p1"}]
        started = []
        def crew(ns):
            started.append((ns.action, ns.role))
            if ns.action == "stop":
                raise KeyError("tab")
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_herdr, "herdr_space"), \
                mock.patch.object(fc.fc_herdr, "live_agents", return_value=agents), mock.patch.object(fc.fc_herdr, "herdr_project_space", return_value="w1"), \
                mock.patch.object(fc.fc_herdr, "pane_processes", return_value=[]), mock.patch.object(fc.fc_crew, "cmd_crew", side_effect=crew), \
                mock.patch.object(fc.fc_linear, "linear_event"), mock.patch("sys.stdout", io.StringIO()) as out:
            fc.fc_figma.cmd_designcrews(SimpleNamespace(repo=".", project="p", only="001,005", print_=False, max=None, redo=False, force=False))
        self.assertIn("design-001 not closed: 'tab'", out.getvalue())
        self.assertEqual(sorted(started), [("start", "design-005"), ("stop", "design-001")])  # 001 stays listed, so it is not started over; 005 starts

    def test_a_task_figma_line_names_its_own_file_else_the_stored_key(self):
        def issue(n, **kv):
            block = "\n".join(f"{k}: {v}" for k, v in {"id": n, "kind": "design", "test": "t", "nodes": "P/A", **kv}.items())
            return {"id": f"ENG-{n}", "title": n, "description": f"```compose\n{block}\n```\n", "status": "Todo", "blockedBy": []}
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [
            issue("123", figma="https://www.figma.com/design/LibKey123456789/Lib?node-id=1-2"), issue("124")]})
        out = self.run_crews(print_=True)[1]
        self.assertEqual((out.count("Figma file LibKey123456789"), out.count("Figma file AbCdEf123456")), (1, 1))
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1"}))
        self.assertIn("design-123", self.run_crews(only="123", print_=True)[1])  # every task names its file: no stored key needed
        with self.assertRaises(SystemExit):
            self.run_crews(only="124")
        with self.assertRaises(SystemExit) as e:
            fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [issue("125", figma="junk")]})
        self.assertIn("figma is not a Figma file url or key: junk", str(e.exception))

    def test_no_stored_figma_key_refuses(self):
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1"}))
        with self.assertRaises(SystemExit) as e:
            self.run_crews()
        self.assertEqual(str(e.exception), "no Figma file: compose figma check --figma <url or key>")


class DesignCrewsWait(unittest.TestCase):
    """designcrews holds back a design task until every blocker is In Review or Done: not started, not briefed, no slot under the cap."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1", "figma": "AbCdEf123456"}))
        def issue(n, status="Todo", kind="design", after=()):
            block = f"id: {n}\nkind: {kind}\ntest: t\n" + (f"nodes: P{n}/A\n" if kind == "design" else "files: a.go\n")
            return {"id": f"ENG-{n}", "title": n, "description": f"```compose\n{block}```\n", "status": status, "blockedBy": [f"ENG-{b}" for b in after]}
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [
            issue("001", "Done", "code"), issue("002", "In Progress", "code"), issue("003", kind="code"), issue("004", after=("001", "002", "003")),
            issue("005", after=("001", "006")), issue("006", "In Review"), issue("007"), issue("008", after=("006",)), issue("009")]})

    def run_crews(self, only=None, print_=False, max=None, ignore_waits=False):
        started, out = [], io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_herdr, "herdr_space"), \
                mock.patch.object(fc.fc_crew, "cmd_crew", side_effect=started.append), mock.patch("sys.stdout", out):
            fc.fc_figma.cmd_designcrews(SimpleNamespace(repo=".", project="p", only=only, print_=print_, max=max, redo=False, ignore_waits=ignore_waits))
        return sorted(ns.role for ns in started), out.getvalue()

    def assert_waits_once(self, out):
        self.assertIn("004 waits on 002,003", out.splitlines())
        self.assertEqual(len(re.findall(r"\b004\b", out)), 1)  # no brief, failure, queue or skipped line names it

    def test_tasks_whose_blockers_are_in_review_or_done_start_and_one_with_open_blockers_waits(self):
        started, out = self.run_crews(max=10)
        self.assertEqual(started, ["design-005", "design-007", "design-008", "design-009"])
        self.assert_waits_once(out)

    def test_a_held_back_task_takes_no_slot_under_the_cap(self):
        started, out = self.run_crews(max=3)
        self.assertEqual((len(started), "design-004" in started), (3, False))
        left = ({"005", "007", "008", "009"} - {r.removeprefix("design-") for r in started}).pop()
        self.assertIn(f"queued past the cap of 3: {left}", out)
        self.assert_waits_once(out)

    def test_print_briefs_only_the_tasks_that_can_start(self):
        started, out = self.run_crews(print_=True)
        self.assertEqual((started, out.count("====="), "===== design-004" in out), ([], 4, False))
        self.assert_waits_once(out)

    def test_a_held_back_task_named_with_only_prints_its_waits_line_not_skipped(self):
        started, out = self.run_crews(only="004")
        self.assertEqual((started, out.splitlines()[0]), ([], "004 waits on 002,003"))
        self.assertIn("read from the last sync (20", out)  # the hold says how old its view of Linear is, and what refreshes it
        self.assertIn("compose sync --project p refreshes", out)
        started, out = self.run_crews(only="004", ignore_waits=True)
        self.assertEqual((started, "waits" in out), (["design-004"], False))
        started, out = self.run_crews(only="004,005,003")
        self.assertEqual(started, ["design-005"])
        self.assertIn("003 skipped: not a design task (kind code)", out)
        self.assert_waits_once(out)


class TestWriterBrief(unittest.TestCase):
    """A test writer is briefed for the fewest cases that guard the behavior, and told what never to test."""
    META = {"id": "001", "title": "deny list", "test": "node --test tests/d.test.js", "protected": ["tests/d.test.js"], "files": ["d.js"], "body": "b"}

    def test_it_asks_for_one_case_per_criterion_and_at_most_two_holdouts(self):
        out = fc.fc_briefs.test_brief(self.META, "")
        self.assertIn("fewest cases", out); self.assertIn("at most two holdout cases", out)
        self.assertIn("Budget: at most 60 lines, holdouts included.", out)
        self.assertNotIn("plus holdout cases it does not list", out)

    def test_it_names_what_is_never_tested_and_lets_the_writer_report_blocked_instead_of_filling_the_budget(self):
        out = fc.fc_briefs.test_brief(self.META, "")
        for part in ("styling", "constants", "dependency lists", "glue that only forwards", "framework's own behavior", "second case for a behavior",
                     "report `blocked` naming why; never write a test to fill the budget"):
            self.assertIn(part, out)


class ToolsmithBrief(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()).resolve()
        self.log = self.home / ".compose" / "tool-bugs.jsonl"
        for p in (mock.patch.object(fc.fc_crew, "TOOL_BUGS", self.log),
                  mock.patch.object(fc.fc_config, "CONFIG_PATH", self.home / ".compose" / "config.json"),
                  mock.patch.object(fc.fc_core, "project_dir", return_value=self.home / "shop")):
            p.start(); self.addCleanup(p.stop)

    def entry(self, project, message, **kw):
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "a") as f:
            f.write(json.dumps({"at": "2026-10-17 15:30:00", "project": project, "reporter": f"{project}-tests", "message": message,
                                "cli_commit": "abc1234", "cli_repo": "/Users/alice9/code/compose", **kw}) + "\n")

    def brief(self, state):
        with mock.patch.object(fc.fc_toolbug, "gh_status", return_value=(state, None if state == "no-gh" else "alice9")) as gh, \
                mock.patch("sys.stdout", io.StringIO()) as out:
            fc.fc_briefs.cmd_toolsmith(SimpleNamespace(repo=".", project="shop"))
        self.assertEqual(gh.call_count, 1)
        return out.getvalue()

    def test_the_filing_command_names_only_this_projects_newest_entry(self):
        self.entry("shopping", "a project whose name starts with shop", at="2026-10-16 08:00:00")
        self.entry("shop", "older", at="2026-10-16 09:00:00")
        self.entry("shop", "newest", at="2026-10-16 21:45:07")
        self.entry("shopping", "a later entry of that project", at="2026-10-16 23:00:00")
        for state in ("maintainer", "reporter", "no-gh"):
            out = self.brief(state)
            self.assertEqual(out.count('compose tool-bug file --project shop --entry "2026-10-16 21:45:07"'), 1, state)
            self.assertEqual(out.count('--entry "2026-10-16 21:45:07"'), 1, state)
            self.assertNotIn("--entry 2026", out, state)
            for s in ("08:00:00", "09:00:00", "23:00:00"):
                self.assertNotIn(s, out, state)
        self.assertIn("run the same filing command with `--approved`", self.brief("reporter"))

    def test_no_toolsmith_is_briefed_to_fix_anything(self):
        self.entry("shop", "boom")
        for state in ("maintainer", "reporter", "no-gh"):
            out = self.brief(state)
            self.assertIn("never edit, commit, push, or fix", out, state)
            for word in ("tool-bug pr", "open PR", "--worktree", "Fixes #", "own branch"):
                self.assertNotIn(word, out, state)

    def test_the_brief_carries_the_projects_misses_that_point_at_compose_as_evidence_never_as_a_second_assignment(self):
        self.entry("shop", "boom")
        self.assertNotIn("ended on compose", self.brief("maintainer"))
        proj = self.home / "shop"
        (proj / "results").mkdir(parents=True)
        fc.fc_retro.record(proj, {"id": "004", "title": "Save it", "files": []}, {"id": "004", "status": "failed", "model": "m", "attempts": 1, "cost": 0.0, "log": [{"attempt": 1, "error": "implementer timed out"}]})
        fc.fc_retro.record(proj, {"id": "005", "title": "Show it", "files": []}, {"id": "005", "status": "failed", "model": "m", "attempts": 1, "cost": 0.0, "log": [{"attempt": 1, "test_exit": 1}]})
        out = self.brief("maintainer")
        self.assertIn("Tasks of this project that ended on compose or a provider, not the code", out)
        self.assertIn("  004 Save it: failed after 1 attempt(s); attempt 1: implementer timed out\n", out)
        self.assertNotIn("005 Show it", out)
        self.assertIn("a different failure is not your assignment", out)
        self.assertIn("compose retro --project shop --task <id>", out)

    def test_no_entry_for_the_project_exits_naming_it(self):
        for setup in (lambda: None, lambda: self.entry("other", "not ours")):
            setup()
            with self.assertRaises(SystemExit) as cm, mock.patch.object(fc.fc_toolbug, "gh_status", return_value=("maintainer", "alice9")):
                fc.fc_briefs.cmd_toolsmith(SimpleNamespace(repo=".", project="shop"))
            self.assertNotIn(cm.exception.code, (0, None))
            self.assertIn("shop", str(cm.exception.code))


class NoTestToWrite(unittest.TestCase):
    """A task with no protected test has no writer, no brief, and says so."""
    def setUp(self):
        self.env = mock.patch.dict(os.environ, ENV); self.env.start(); self.addCleanup(self.env.stop)
        self.repo, _ = repo_with({"README.md": "x\n"})
        p = mock.patch.object(fc.fc_briefs, "test_written", lambda meta, wt, at="HEAD": set(meta.get("protected") or [])); p.start(); self.addCleanup(p.stop)  # none is on the branch yet: git is not asked
        p = mock.patch.object(fc.fc_taskbase, "base_name", lambda proj, meta: "HEAD"); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(fc.fc_worktree, "task_prefix", return_value="fast/p/"); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(fc.fc_briefs, "test_open", return_value=False); p.start(); self.addCleanup(p.stop)
        self.proj = self.repo / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        tasks = [{"id": "001", "title": "Store", "files": ["server/store.go"], "protected": ["server/store_test.go"], "test": "go test ./...", "body": "## Goal\nOpen."},
                 {"id": "002", "title": "Copy", "files": ["README.md"], "protected": [], "test": "grep -q x README.md", "body": "## Goal\nFix the copy."},
                 {"id": "003", "title": "Form", "files": ["Form.js"], "protected": ["Form.test.js"], "test": "yarn test Form", "body": "## Goal\nShow."}]
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": tasks}))
        (self.proj / "results" / "contract.md").write_text("c")

    def testcrews(self, only=None, print_=True):
        started, out = [], io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_herdr, "project_worktree", return_value=self.repo), \
             mock.patch.object(fc.fc_crew, "cmd_crew", lambda ns: started.append(ns.role)), mock.patch.object(fc.fc_herdr, "herdr_space"), \
             mock.patch.object(fc.fc_briefs, "test_worktree", lambda proj, tid: self.repo), mock.patch("sys.stdout", out):
            fc.fc_briefs.cmd_testcrews(SimpleNamespace(repo=str(self.repo), project="p", contract=None, only=only, print_=print_))
        return out.getvalue(), sorted(started)

    def test_print_briefs_only_the_tasks_with_a_protected_test(self):
        text, _ = self.testcrews()
        self.assertIn("===== tests-001", text); self.assertIn("===== tests-003", text)
        self.assertNotIn("===== tests-002", text)
        self.assertIn("002 skipped: no protected test to write", text)

    def test_only_names_a_skipped_task_and_still_briefs_the_others(self):
        text, _ = self.testcrews(only="002")
        self.assertIn("002 skipped: no protected test to write", text); self.assertNotIn("===== tests-", text)
        text, _ = self.testcrews(only="001,002")
        self.assertIn("002 skipped: no protected test to write", text); self.assertIn("===== tests-001", text)
        self.assertNotIn("skipped", self.testcrews(only="001")[0])  # only the named ids

    def test_no_writer_starts_for_it_and_the_others_still_start(self):
        text, started = self.testcrews(print_=False)
        self.assertEqual(started, ["tests-001", "tests-003"])
        self.assertEqual(self.testcrews(only="002", print_=False)[1], [])
        self.assertEqual(self.testcrews(only="003", print_=False)[1], ["tests-003"])


class ContractSlice(unittest.TestCase):
    CONTRACT = "pre\n## types\nT\n### sub\ns\n## task 001\nA\n### a-sub\nx\n## task 002\nB\n### b-sub\ny\n## helpers\nH\n### task 009\nnot a section\n## task 10\nC\n"

    def test_keeps_shared_parts_and_its_own_section_in_contract_order(self):
        self.assertEqual(fc.fc_briefs.contract_slice(self.CONTRACT, "001"),
                         "pre\n## types\nT\n### sub\ns\n## task 001\nA\n### a-sub\nx\n## helpers\nH\n### task 009\nnot a section\n")
        self.assertEqual(fc.fc_briefs.contract_slice(self.CONTRACT, "002"),
                         "pre\n## types\nT\n### sub\ns\n## task 002\nB\n### b-sub\ny\n## helpers\nH\n### task 009\nnot a section\n")

    def test_the_id_must_equal_the_heading_id(self):
        sliced = fc.fc_briefs.contract_slice(self.CONTRACT, "10")
        self.assertIn("## task 10\nC\n", sliced)
        self.assertNotIn("## task 001", sliced); self.assertNotIn("## task 002", sliced)

    def test_a_contract_without_task_sections_comes_back_unchanged(self):
        for text in ("", "plain text", "pre\n## types\nT\n### sub\ns\n", "## a\nb\n## c\nd"):
            self.assertEqual(fc.fc_briefs.contract_slice(text, "001"), text)

if __name__ == "__main__":
    unittest.main()
