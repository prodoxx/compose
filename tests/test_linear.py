import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, re, subprocess, tempfile, unittest, urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import sys
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_evidence, fc_layout, fc_ledger, fc_plan, fc_routectx  # noqa: E402


def issue(ident, title, desc="", blocked_by=()):
    return {"id": ident, "title": title, "description": desc, "status": "Todo", "blockedBy": list(blocked_by)}


def block(**kv):
    return "## Goal\nDo it.\n\n## Acceptance criteria\n- works\n\n```compose\n" + "\n".join(f"{k}: {v}" for k, v in kv.items()) + "\n```\n"


class Sync(unittest.TestCase):
    """The team lead reads Linear through MCP and pipes the feature and its issues to `compose sync`."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "feat"
        self.proj.mkdir()
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        p = mock.patch.object(fc.fc_core, "sh", return_value=subprocess.CompletedProcess([], 0, "", "")); p.start(); self.addCleanup(p.stop)

    def sync(self, issues, feature="ENG-1"):
        return fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": feature, "title": "Feature", "description": "## Plan\nThe plan."}, "issues": issues})

    def test_tasks_come_from_issue_blocks(self):
        tasks = self.sync([
            issue("ENG-2", "Story A", "story text"),
            issue("ENG-3", "First", block(id="001", files="a.go, b.go", protected="a_test.go", test="go test ./...")),
            issue("ENG-4", "Second", block(id="002", files="c.go", test="go test", model="claude"), blocked_by=[{"id": "ENG-3", "title": "First"}, "ENG-77"]),
            issue("ENG-5", "Loose task", block(id="003", files="d.go", test="true"),
                  blocked_by=["ENG-2", {"id": "ENG-80", "status": "Done"}, {"id": "ENG-81", "status": "Canceled"}]),
            issue("ENG-6", "No block: a decision ticket", "## Question\nWhich?")])
        self.assertEqual([t["id"] for t in tasks], ["001", "002", "003"])
        first, second = tasks[0], tasks[1]
        self.assertEqual(first["files"], ["a.go", "b.go"])
        self.assertEqual(first["protected"], ["a_test.go"])
        self.assertEqual(first["linear"], "ENG-3")
        self.assertEqual(first["body"], "## Goal\nDo it.\n\n## Acceptance criteria\n- works")  # the block is not part of the brief
        self.assertEqual(second["after"], "001")  # ENG-77 is outside the feature's tasks: it does not stack, it holds the task
        self.assertEqual((first["waits_on"], second["waits_on"], tasks[2]["waits_on"]), ([], ["ENG-77 (state unknown)"], ["ENG-2 (Todo)"]))
        self.assertEqual(second["model"], "claude")
        self.assertEqual(fc.fc_tasks.load_tasks(self.proj, required=True), tasks)  # the cache serves every later command
        self.assertEqual(fc.fc_tasks.linear_cache(self.proj)["feature"]["description"], "## Plan\nThe plan.")
        self.assertEqual(fc.fc_tasks.criteria_from_tasks(self.proj)[0], ("001", "works"))

    def test_story_scope_and_done_tasks(self):
        def story_task(ident, parent, tid, state="Todo"):
            return {**issue(ident, tid, block(id=tid, files=f"{tid}.go", test="t")), "parentId": parent, "status": state}
        issues = [{**issue("ENG-2", "Story A"), "parentId": "ENG-1"}, {**issue("ENG-9", "Story B"), "parentId": "ENG-1"},
                  story_task("ENG-3", "ENG-2", "001", "Done"), story_task("ENG-4", "ENG-2", "002"), story_task("ENG-5", "ENG-9", "003")]
        self.assertEqual([t["id"] for t in self.sync(issues)], ["001", "002", "003"])  # no stories set: unchanged
        (self.proj / "linear.json").write_text('{"feature": "ENG-1", "stories": ["ENG-9"]}')
        self.assertEqual([t["id"] for t in self.sync(issues)], ["003"])
        with self.assertRaises(SystemExit) as no_parent:  # a scoped project fails loudly on issues synced without parentId
            self.sync([issue("ENG-9", "Story B"), issue("ENG-5", "Task", block(id="003", files="a.go", test="t"))])
        self.assertIn("parentId", str(no_parent.exception))
        self.assertIn("ENG-5", str(no_parent.exception))
        self.assertEqual(set(fc.fc_tasks.linear_cache(self.proj)["issues"]), {"ENG-9", "ENG-5"})
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        done, todo = self.sync(issues)[:2]
        state = lambda m: fc.fc_status.task_state(self.proj, self.proj, m, "HEAD")["state"]
        self.assertEqual((state(done), state(todo)), ("merged", "pending"))
        self.assertTrue(fc.fc_tasks.linear_done(done) and not fc.fc_tasks.linear_done(todo))

    def test_a_design_task_in_review_or_done_on_linear_is_passed_whatever_this_checkout_holds(self):
        """A design task has no branch, so Linear is its record: In Review (what a passing judge or a hand accept sets) or Done is
        passed, even with no result here or a judge `failed` the designer overruled, and the task that waits on it is not blocked."""
        def design(ident, tid, state, after=()):
            return {**issue(ident, f"Design {tid}", block(id=tid, kind="design", nodes=f"P{tid}/Frame", test="t"), blocked_by=after), "status": state}
        self.sync([design("ENG-2", "001", "In Review"), design("ENG-3", "002", "In Review"), design("ENG-4", "003", "Done"),
                   design("ENG-5", "004", "Todo", ["ENG-2", "ENG-3"]), design("ENG-6", "005", "In Progress"), design("ENG-7", "006", "In Review")])
        (self.proj / "results").mkdir(exist_ok=True)
        for tid, status in (("002", "failed"), ("005", "passed"), ("006", "hand_done")):
            (self.proj / "results" / f"{tid}.json").write_text(json.dumps({"id": tid, "status": status, "model": "jev-latest"}))
        rows = {m["id"]: fc.fc_status.task_state(self.proj, self.proj, m, "HEAD") for m in fc.fc_tasks.load_tasks(self.proj)}
        self.assertEqual({t: (r["state"], r["note"]) for t, r in rows.items()},
                         {"001": ("passed", "In Review on Linear"), "002": ("passed", "In Review on Linear"), "003": ("passed", "Done on Linear"),
                          "004": ("pending", "after 001, 002"), "005": ("passed", ""), "006": ("passed (hand)", "")})
        self.assertEqual((rows["001"]["model"], rows["002"]["model"]), ("", "jev-latest"))  # never the code default model a design task does not run on

    def test_big_tasks_are_flagged(self):
        small, wide, long = self.sync([
            issue("ENG-3", "Small", block(id="001", files="a.go, a2.go", test="t")),
            issue("ENG-4", "Wide", block(id="002", files="a.go, b.go, c.go", test="t")),
            issue("ENG-5", "Long", "x" * 3000 + "\n\n" + block(id="003", files="d.go", test="t"))])
        self.assertIsNone(fc.fc_spec.too_big(small))
        self.assertIn("owns 3 files", fc.fc_spec.too_big(wide))
        self.assertIn("brief is", fc.fc_spec.too_big(long))
        self.assertIsNone(fc.fc_spec.too_big({**wide, "kind": "hand", "body": "x" * 3000}))  # a hand task is never dispatched

    def clash_warning(self, *specs):
        """What `tasks` prints about a shared file for (id, after) tasks that all own x.go."""
        tasks = [{"id": i, "title": i, "files": ["x.go"], "protected": [], "test": "t", "after": a, "linear": "", "body": ""} for i, a in specs]
        out = io.StringIO()
        with mock.patch.object(fc.fc_tasks, "load_tasks", return_value=tasks), mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), \
                mock.patch.object(fc.fc_status, "task_state", return_value={"state": "pending"}), mock.patch.object(fc.fc_core, "sh"), \
                mock.patch("sys.stdout", out), contextlib.suppress(SystemExit):  # a transitively ordered chain is a serial chain, which exits 1 after printing
            fc.fc_spec.cmd_tasks(type("A", (), {"repo": str(self.proj)})())
        return "own the same file" in out.getvalue()

    def test_shared_file_clashes_only_between_unordered_tasks(self):
        self.assertFalse(self.clash_warning(("001", ""), ("002", "001"), ("003", "002")))  # a chain, transitively ordered
        self.assertTrue(self.clash_warning(("001", ""), ("002", "")))
        self.assertTrue(self.clash_warning(("001", "002"), ("002", ""), ("003", "002")))  # 001 and 003 are siblings

    def test_criteria_in_linear_bullets(self):
        desc = "## Goal\n\nDo it.\n\n## Acceptance criteria\n\n* one\n* two\n\n## Test plan\n\n* run\n\n```compose\nid: 001\ntest: t\n```"
        self.sync([issue("ENG-3", "A", desc)])
        self.assertEqual(fc.fc_tasks.criteria_from_tasks(self.proj), [("001", "one"), ("001", "two")])

    def test_refusals(self):
        for issues, feature in (([issue("ENG-3", "A", block(id="001", test="t")), issue("ENG-4", "B", block(id="001", test="t"))], "ENG-1"),
                                ([issue("ENG-3", "A", block(files="x"))], "ENG-1"),  # no id or test
                                ([], "ENG-9")):  # another feature than linear.json names
            with self.assertRaises(SystemExit):
                self.sync(issues, feature)
        with self.assertRaises(SystemExit):
            fc.fc_tasks.sync_tasks(self.proj, {"issues": []})

class RepoSync(unittest.TestCase):
    """A task's block names its repo; sync in one repo keeps that repo's tasks and sets the others aside."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "feat"
        self.proj.mkdir()
        (self.proj / "linear.json").write_text('{"feature": "ENG-9"}')
        p = mock.patch.object(fc.fc_core, "sh", return_value=subprocess.CompletedProcess([], 0, "", "")); p.start(); self.addCleanup(p.stop)

    def issue(self, ident, tid, repo=None, blocked_by=(), status="Todo"):
        return dict(issue(ident, "t", block(id=tid, test="true", **({"repo": repo} if repo else {})), blocked_by), status=status)

    def payload(self, *issues):
        return {"feature": {"id": "ENG-9", "title": "F", "description": ""}, "issues": list(issues)}

    def test_a_task_reads_its_repo_and_one_without_reads_empty(self):
        self.assertEqual(fc.fc_tasks.task_from_issue(self.issue("ENG-1", "001", repo="acme/api"))["repo"], "acme/api")
        self.assertEqual(fc.fc_tasks.task_from_issue(self.issue("ENG-2", "002"))["repo"], "")

    def test_sync_keeps_this_repo_and_sets_the_other_aside(self):
        data = self.payload(self.issue("ENG-1", "001", repo="acme/api"), self.issue("ENG-2", "002", repo="ACME/API"), self.issue("ENG-3", "003", repo="acme/web"))
        tasks = fc.fc_tasks.sync_tasks(self.proj, data, repo="acme/api")
        self.assertEqual([t["id"] for t in tasks], ["001", "002"])
        self.assertEqual(fc.fc_tasks.elsewhere(self.proj), [{"linear": "ENG-3", "id": "003", "repo": "acme/web", "title": "t", "status": "Todo"}])

    def test_a_blocker_in_another_repo_holds_and_never_stacks(self):
        data = self.payload(self.issue("ENG-1", "001", repo="acme/api", blocked_by=["ENG-3"]), self.issue("ENG-3", "003", repo="acme/web"))
        (t,) = fc.fc_tasks.sync_tasks(self.proj, data, repo="acme/api")
        self.assertEqual((t["after"], t["waits_on"]), ("", ["ENG-3 (Todo)"]))

    def test_it_is_let_go_once_the_other_repo_merged_it(self):
        data = self.payload(self.issue("ENG-1", "001", repo="acme/api", blocked_by=["ENG-3"]), self.issue("ENG-3", "003", repo="acme/web", status="Done"))
        (t,) = fc.fc_tasks.sync_tasks(self.proj, data, repo="acme/api")
        self.assertEqual(t["waits_on"], [])

    def test_a_task_with_no_repo_stays_so_spec_check_can_fail_it(self):
        tasks = fc.fc_tasks.sync_tasks(self.proj, self.payload(self.issue("ENG-1", "001")), repo="acme/api")
        self.assertEqual([t["id"] for t in tasks], ["001"])

    def test_a_task_with_no_repo_is_held_once_another_task_names_one(self):
        data = self.payload(self.issue("ENG-1", "001"), self.issue("ENG-2", "002", repo="acme/web"), self.issue("ENG-4", "004", status="Done"),
                            self.issue("ENG-5", "005", repo="acme/api"))
        tasks = {t["id"]: t for t in fc.fc_tasks.sync_tasks(self.proj, data, repo="acme/api")}
        self.assertEqual({tid: t["waits_on"] for tid, t in tasks.items()}, {"001": ["its repo (no repo: on the task)"], "004": [], "005": []})  # Done is left alone
        self.assertEqual(fc.fc_tasks.waiting(list(tasks.values())), {"001": {"reason": "waits on its repo (no repo: on the task)"}})

    def test_a_task_with_no_repo_is_not_held_where_no_task_names_one_or_this_repo_has_no_name(self):
        tasks = fc.fc_tasks.sync_tasks(self.proj, self.payload(self.issue("ENG-1", "001"), self.issue("ENG-2", "002")), repo="acme/api")
        self.assertEqual([t["waits_on"] for t in tasks], [[], []])
        tasks = fc.fc_tasks.sync_tasks(self.proj, self.payload(self.issue("ENG-1", "001"), self.issue("ENG-2", "002", repo="acme/web")))
        self.assertEqual([t["waits_on"] for t in tasks], [[], []])

    def test_a_task_with_no_repo_is_held_when_the_list_holds_several_repos_though_no_task_names_one(self):
        data = self.payload(self.issue("ENG-1", "001"), self.issue("ENG-2", "002", status="Done"))
        for several, held in ((True, ["its repo (no repo: on the task)"]), (False, [])):
            tasks = fc.fc_tasks.sync_tasks(self.proj, data, repo="acme/api", several=several)
            self.assertEqual([t["waits_on"] for t in tasks], [held, []], several)

    def test_an_id_used_in_two_repos_is_still_refused(self):
        data = self.payload(self.issue("ENG-1", "001", repo="acme/api"), self.issue("ENG-3", "001", repo="acme/web"))
        with self.assertRaises(SystemExit) as e:
            fc.fc_tasks.sync_tasks(self.proj, data, repo="acme/api")
        self.assertIn("task ids used twice: 001", str(e.exception.code))

    def test_without_a_repo_sync_is_as_before(self):
        data = self.payload(self.issue("ENG-1", "001", repo="acme/api"), self.issue("ENG-3", "003", repo="acme/web"))
        self.assertEqual(len(fc.fc_tasks.sync_tasks(self.proj, data)), 2)
        self.assertEqual(fc.fc_tasks.elsewhere(self.proj), [])

    def test_a_story_with_an_unfinished_task_in_another_repo_does_not_roll_up(self):
        children = [{"identifier": "ENG-1", "state": {"name": "In Review", "type": "started"}},
                    {"identifier": "ENG-3", "state": {"name": "Todo", "type": "unstarted"}}]
        self.assertNotIn(fc.fc_linear.rollup_state(children), ("In Review", "Done"))

class RefreshBeforeRun(unittest.TestCase):
    """`run` reads the tasks again from Linear, so an edit made since the last sync reaches the implementer."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "feat"
        self.proj.mkdir()
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        self.payload = lambda body: {"feature": {"id": "ENG-1", "title": "F", "description": ""},
                                     "issues": [issue("ENG-3", "One", block(id="001", files="a.go", test="t").replace("Do it.", body)), issue("ENG-4", "Two", block(id="002", files="b.go", test="t"))]}
        fc.fc_tasks.sync_tasks(self.proj, self.payload("Old goal."))

    def refresh(self, key="lin_test", body="New goal."):
        with mock.patch.object(fc.fc_config, "LINEAR_KEY", key), mock.patch.object(fc.fc_linear, "linear_sync_payload", return_value=self.payload(body)) as read, \
                mock.patch("sys.stdout", io.StringIO()) as out:
            fc.fc_linear.refresh_tasks(self.proj)
        return read, out.getvalue()

    def test_a_body_edited_on_linear_since_the_sync_replaces_the_stored_one_and_is_said(self):
        read, out = self.refresh()
        self.assertIn("New goal.", fc.fc_tasks.load_tasks(self.proj)[0]["body"])
        self.assertIn("001 body changed on Linear since the last sync: refreshed", out)
        self.assertNotIn("002 body", out)

    def test_without_a_linear_key_the_stored_tasks_stand_and_the_run_says_so(self):
        read, out = self.refresh(key=None)
        self.assertFalse(read.called)
        self.assertIn("Old goal.", fc.fc_tasks.load_tasks(self.proj)[0]["body"])
        self.assertIn("no Linear key: run uses the tasks synced at", out)

    def test_tasks_spec_check_and_verify_refresh_too_and_say_nothing_about_a_missing_key(self):
        with mock.patch.object(fc.fc_config, "LINEAR_KEY", None), mock.patch("sys.stdout", io.StringIO()) as out:
            fc.fc_linear.refresh_tasks(self.proj, say_stale=False)
        self.assertEqual(out.getvalue(), "")
        for mod, cmd, args in ((fc.fc_spec, "cmd_tasks", SimpleNamespace(repo=str(self.proj), project="feat")), (fc.fc_spec, "cmd_spec_check", SimpleNamespace(repo=str(self.proj), project="feat", stdin=False)),
                               (fc.fc_verify, "cmd_verify", SimpleNamespace(repo=str(self.proj), project="feat", skip_review=False, skip_e2e=True, fix=0, review_only=False))):
            with self.subTest(cmd), mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_linear, "refresh_tasks", side_effect=SystemExit("refreshed")) as refresh, \
                    mock.patch.object(fc.fc_update, "refuse_while_building"), mock.patch.object(fc.fc_init, "start_checks"), mock.patch.object(fc.fc_proc, "keep_awake"), self.assertRaises(SystemExit) as e:
                getattr(mod, cmd)(args)
            self.assertEqual(str(e.exception), "refreshed")
            refresh.assert_called_once_with(self.proj, say_stale=False)

    def test_a_refresh_keeps_this_repos_tasks_by_its_name_listed_or_not_and_a_repo_with_no_name_keeps_every_task(self):
        # the "listed" mark plays no part: a repo whose `compose linear project` never ran still never builds another repo's task
        payload = {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [
            issue("ENG-3", "One", block(id="001", test="t", repo="acme/api"), blocked_by=["ENG-5"]),
            issue("ENG-5", "t", block(id="003", test="t", repo="acme/web"))]}
        link = self.proj / ".compose" / "linear.json"  # outside git a folder's own link, as fc_core.repo_link reads it
        link.parent.mkdir()
        mine, every = [("001", "", ["ENG-5 (Todo)"])], [("001", "003", []), ("003", "", [])]
        for recorded, origin, kept in (({"repo": "acme/api", "listed": "https://linear.app/acme/project/p"}, "", mine), ({"repo": "acme/api"}, "", mine),
                                       ({}, "git@github.com:acme/api.git", mine), ({}, "", every)):
            with self.subTest(recorded=recorded, origin=origin), mock.patch.object(fc.fc_config, "LINEAR_KEY", "lin_test"), \
                    mock.patch.object(fc.fc_repos, "origin_url", return_value=origin), \
                    mock.patch.object(fc.fc_linear, "linear_sync_payload", return_value=payload), mock.patch("sys.stdout", io.StringIO()):
                link.write_text(json.dumps({"project": "https://linear.app/acme/project/p", **recorded}))
                fc.fc_linear.refresh_tasks(self.proj)
                self.assertEqual([(t["id"], t["after"], t["waits_on"]) for t in fc.fc_tasks.load_tasks(self.proj)], kept)
                self.assertEqual([t["linear"] for t in fc.fc_tasks.elsewhere(self.proj)], ["ENG-5"] if kept is mine else [])

    def test_a_refresh_and_a_sync_hold_a_task_with_no_repo_when_the_link_records_several_listed_repos(self):
        payload = {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [issue("ENG-3", "One", block(id="001", test="t"))]}
        link = self.proj / ".compose" / "linear.json"
        link.parent.mkdir()
        for count, held in ((2, ["its repo (no repo: on the task)"]), (1, []), (None, []), ("2", [])):
            for run in (lambda: fc.fc_linear.refresh_tasks(self.proj), lambda: fc.fc_linear.cmd_sync(SimpleNamespace(stdin=False, repo=str(self.proj)))):
                with self.subTest(count=count), mock.patch.object(fc.fc_config, "LINEAR_KEY", "lin_test"), mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), \
                        mock.patch.object(fc.fc_linear, "linear_sync_payload", return_value=payload), mock.patch.object(fc.fc_linear, "refresh_ready"), \
                        mock.patch.object(fc.fc_linear, "linear_feature_after"), mock.patch("sys.stdout", io.StringIO()):
                    link.write_text(json.dumps({"project": "https://linear.app/acme/project/p", "repo": "acme/api", **({"repos": count} if count is not None else {})}))
                    run()
                    self.assertEqual([t["waits_on"] for t in fc.fc_tasks.load_tasks(self.proj)], [held])

    def test_a_project_with_no_feature_keeps_its_stored_tasks_and_reads_nothing(self):
        (self.proj / "linear.json").write_text("{}")
        read, out = self.refresh()
        self.assertFalse(read.called)
        self.assertIn("Old goal.", fc.fc_tasks.load_tasks(self.proj)[0]["body"])


class ScopedSyncNames(unittest.TestCase):
    """A story-scoped sync missing parentId, and the sync and change code, name no Linear MCP tool."""
    def test_missing_parent_names_the_field_and_ids(self):
        proj = Path(tempfile.mkdtemp()) / "feat"
        proj.mkdir()
        (proj / "linear.json").write_text('{"feature": "ENG-1", "stories": ["ENG-9"]}')
        issues = [issue("ENG-9", "Story B"), issue("ENG-5", "Task", block(id="003", files="a.go", test="t")),
                  {**issue("ENG-6", "Task"), "parentId": "ENG-9"}, issue("ENG-7", "Other")]
        with self.assertRaises(SystemExit) as e:
            fc.fc_tasks.sync_tasks(proj, {"feature": {"id": "ENG-1", "title": "F"}, "issues": issues})
        text = str(e.exception)
        self.assertIn("(the `parentId` field of each issue)", text)
        self.assertIn("ENG-5", text)
        self.assertIn("ENG-7", text)
        self.assertNotIn("ENG-6", text)  # has its parentId
        self.assertNotIn("get_issue", text)

class HandTasks(unittest.TestCase):
    """A `kind: hand` task is built by hand: run and quick never dispatch it, and the stack, verify and `done` know it like any code task."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / ".compose" / "p"
        self.proj.mkdir(parents=True)
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        self.tasks = fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [
            issue("ENG-2", "Remove tests", block(id="001", kind="hand", files="tests/a.py", test="python3 -m unittest tests.a")),
            issue("ENG-3", "Store", block(id="002", files="a.go", protected="a_test.go", test="go test"))]})
        self.by = {m["id"]: m for m in fc.fc_tasks.load_tasks(self.proj)}
        for mod, name, value in ((fc_routectx, "context_hash", "h" * 16), (fc.fc_core, "sh", subprocess.CompletedProcess([], 0, "a" * 40, ""))):
            p = mock.patch.object(mod, name, return_value=value); p.start(); self.addCleanup(p.stop)

    def test_sync_keeps_a_hand_task_with_its_kind_and_the_code_filter_keeps_it_for_the_stack(self):
        self.assertEqual((self.by["001"]["kind"], self.by["001"]["files"], self.by["001"]["protected"]), ("hand", ["tests/a.py"], []))
        self.assertEqual([m["id"] for m in fc.fc_tasks.code_tasks(self.tasks)], ["001", "002"])
        self.assertEqual([m["id"] for m in fc.fc_tasks.runnable(self.tasks)], ["002"])

    def test_run_never_dispatches_a_hand_task_but_the_stack_has_its_branch(self):
        (self.proj / "a_test.go").write_text("")
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_run, "run_tasks") as run, \
                mock.patch.object(fc.fc_core, "sh", return_value=SimpleNamespace(returncode=1, stdout="")):
            fc.fc_run.cmd_run(SimpleNamespace(repo=str(self.proj), project="p", only=None, redo=False, no_stack=False))
            with self.assertRaises(SystemExit) as e:
                fc.fc_run.cmd_run(SimpleNamespace(repo=str(self.proj), project="p", only="001", redo=False, no_stack=False))
        self.assertEqual([m["id"] for m in run.call_args.args[2]], ["002"])
        self.assertIn("no tasks on Linear under this feature carry a compose block", str(e.exception))
        with mock.patch.object(fc.fc_worktree, "task_branches", return_value={"compose/p-001": None, "compose/p-002": None}), \
                mock.patch.object(fc.fc_worktree, "task_prefix", return_value="compose/p-"):
            self.assertEqual(fc.fc_worktree.stack_order(Path("."), self.proj), ["compose/p-001", "compose/p-002"])

    def test_done_finds_a_hand_task_by_its_id(self):
        repo = self.proj.parent.parent
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc_ledger, "record_task", return_value=True), \
                mock.patch.object(fc.fc_linear, "linear_event"), mock.patch.object(fc.fc_core, "sh", return_value=SimpleNamespace(returncode=0, stdout="abc")):
            fc.fc_status.cmd_done(SimpleNamespace(repo=str(repo), project="p", only="001", note="removed by hand"))
        self.assertEqual(json.loads((self.proj / "results" / "001.json").read_text())["status"], "hand_done")


A_GO_DIFF = "diff --git a/a.go b/a.go\n+package a\n"  # task 002's own hunk: a task is judged on its code, never on the whole diff


class DesignTasks(unittest.TestCase):
    """A `kind: design` task is built in Figma: it never clones, stacks, or is judged from files."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / ".compose" / "p"
        self.proj.mkdir(parents=True)
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        design = lambda i, nodes: issue(f"ENG-{i}", f"Page {i}", block(id=f"00{i}", kind="design", nodes=nodes, test="t"))
        self.tasks = fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [
            design(1, " Checkout/Cart ,Checkout/Pay"), issue("ENG-2", "Store", block(id="002", files="a.go, b.go", protected="a_test.go", figma_nodes="7-21, 9:144", test="go test")),
            design(3, "Home/Hero"), design(4, "Checkout/Summary"), design(5, "Home/Footer")]})
        self.by = {m["id"]: m for m in fc.fc_tasks.load_tasks(self.proj)}
        for t in self.tasks:
            (self.proj / "results" / f"{t['id']}.json").write_text('{"status": "passed"}')  # built: verify judges only those
        for mod, name, value in ((fc_routectx, "context_hash", "h" * 16), (fc.fc_core, "sh", subprocess.CompletedProcess([], 0, "a" * 40, ""))):
            p = mock.patch.object(mod, name, return_value=value); p.start(); self.addCleanup(p.stop)

    def test_sync_keeps_kind_and_nodes_and_code_tasks_drops_design(self):
        self.assertEqual((self.by["001"]["kind"], self.by["001"]["nodes"]), ("design", ["Checkout/Cart", "Checkout/Pay"]))
        self.assertEqual({k: self.by["002"][k] for k in ("kind", "nodes", "files", "protected", "figma_nodes")},
                         {"kind": "code", "nodes": [], "files": ["a.go", "b.go"], "protected": ["a_test.go"], "figma_nodes": ["7-21", "9:144"]})
        self.assertEqual([m["id"] for m in fc.fc_tasks.code_tasks(self.tasks + [{"id": "009"}])], ["002", "009"])  # no kind: an older sync, code

    def test_run_stack_and_acceptance_never_see_a_design_task(self):
        (self.proj / "a_test.go").write_text("")
        for f in (self.proj / "results").glob("00?.json"):
            f.unlink()  # setUp built every task for the acceptance tests; run skips a finished one
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_run, "run_tasks") as run, \
                mock.patch.object(fc.fc_core, "sh", return_value=SimpleNamespace(returncode=1, stdout="")):
            fc.fc_run.cmd_run(SimpleNamespace(repo=str(self.proj), project="p", only=None, redo=False, no_stack=False))
            with self.assertRaises(SystemExit) as e:
                fc.fc_run.cmd_run(SimpleNamespace(repo=str(self.proj), project="p", only="001,003", redo=False, no_stack=False))
        self.assertEqual([m["id"] for m in run.call_args.args[2]], ["002"])
        self.assertIn("no tasks on Linear under this feature carry a compose block", str(e.exception))
        with mock.patch.object(fc.fc_worktree, "task_branches", return_value={"compose/p-001": None, "compose/p-002": None}), \
                mock.patch.object(fc.fc_worktree, "task_prefix", return_value="compose/p-"):
            self.assertEqual(fc.fc_worktree.stack_order(Path("."), self.proj), ["compose/p-002"])
        (self.proj / "results" / "002.json").write_text('{"status": "passed"}')  # built: acceptance judges it
        reply = {"model": "m", "answers": {"c0": {"choice": "MET", "probabilities": {"MET": 0.9}}}}
        with mock.patch.object(fc.fc_config, "ENV_FILE", self.proj / "none.env"), mock.patch.object(fc.fc_models, "jev_ask", return_value=reply) as ask:
            fc.fc_accept.jev_acceptance({}, self.proj, A_GO_DIFF)
        self.assertEqual([c.args[3]["c0"]["instructions"]["task"] for c in ask.call_args_list], ["002"])

    def test_acceptance_passes_only_when_every_criterion_is_met(self):
        for choice, ok in (("MET", True), ("UNCLEAR", False), ("NOT_MET", False)):
            reply = {"model": "m", "answers": {"c0": {"choice": choice, "probabilities": {choice: 0.1}}}}
            with mock.patch.object(fc.fc_config, "ENV_FILE", self.proj / "none.env"), mock.patch.object(fc.fc_models, "jev_ask", return_value=reply), \
                    mock.patch.object(fc.fc_models, "fast_json", return_value={"violated": False, "evidence": ""}):
                self.assertEqual(fc.fc_accept.jev_acceptance({}, self.proj, A_GO_DIFF)["pass"], ok, choice)

    def test_acceptance_counts_a_criterion_the_tasks_passing_test_proves_unless_a_violation_is_confirmed(self):
        """Jev's UNCLEAR or unconfirmed NOT_MET alone is a note when the task's test passed at the tip and is on the ledger."""
        cid = fc_ledger.criterion_ids(fc.fc_tasks.load_tasks(self.proj)[1])[0]
        row = lambda eid, phase, result, ids=None: {"event_id": eid, "task_ids": ["002"], "criterion_id": [cid] if ids is None else ids, "phase": phase, "result": result}
        final, scoped_fail = row("f1", "final", "pass"), row("s1", "scoped", "fail")
        cases = [("passing final row", "UNCLEAR", False, [final], True, "f1"), ("scoped pass after final", "UNCLEAR", False, [scoped_fail, row("s2", "scoped", "pass")], True, "s2"),
                 ("row for all criteria", "NOT_MET", False, [row("f2", "final", "pass", [])], True, "f2"), ("no rows", "UNCLEAR", False, [], False, None),
                 ("test failed since", "UNCLEAR", False, [final, scoped_fail], False, None), ("other criterion", "UNCLEAR", False, [row("f3", "final", "pass", ["002.2:x"])], False, None),
                 ("checks row is not the task's test", "UNCLEAR", False, [row("c1", "checks", "pass", [])], False, None),
                 ("violation confirmed", "NOT_MET", True, [final], False, None)]
        for name, choice, confirmed, rows, ok, by in cases:
            reply = {"model": "m", "answers": {"c0": {"choice": choice, "probabilities": {choice: 0.9}}}}
            with mock.patch.object(fc.fc_config, "ENV_FILE", self.proj / "none.env"), mock.patch.object(fc.fc_models, "jev_ask", return_value=reply), \
                    mock.patch.object(fc.fc_models, "fast_json", return_value={"violated": confirmed, "evidence": "package a"}), \
                    mock.patch.object(fc_evidence, "task_rows", return_value=rows), mock.patch.object(fc_ledger, "counted", side_effect=lambda *a: a[-1]):
                res = fc.fc_accept.jev_acceptance({}, self.proj, A_GO_DIFF)
            self.assertEqual((res["pass"], res["criteria"][0].get("proven_by"), len(res["unclear"]), len(res["failed"])), (ok, by, 0 if ok or confirmed else 1, int(confirmed)), name)

    def test_acceptance_re_asks_a_refuted_not_met_once_and_a_confirm_error_never(self):
        first = {"model": "m", "answers": {"c0": {"choice": "NOT_MET", "probabilities": {"NOT_MET": 0.9}}}}
        again = lambda c: {"model": "m", "answers": {"c0": {"choice": c, "probabilities": {c: 0.9}}}}
        for second, confirm, ok, calls in (("MET", {"violated": False, "evidence": "satisfied"}, True, 2), ("NOT_MET", {"violated": False, "evidence": "satisfied"}, False, 2),
                                           ("MET", "nope", True, 1)):  # an unusable confirm reply holds the row (#572): no re-ask, no verdict from it
            with mock.patch.object(fc.fc_config, "ENV_FILE", self.proj / "none.env"), mock.patch.object(fc.fc_models, "jev_ask", side_effect=[first, again(second)]) as ask, \
                    mock.patch.object(fc.fc_models, "fast_json", return_value=confirm):
                res = fc.fc_accept.jev_acceptance({}, self.proj, A_GO_DIFF)
            self.assertEqual((res["pass"], ask.call_count), (ok, calls), (second, confirm))
        self.assertEqual((res["criteria"][0]["choice"]), "NOT_MET")

    def test_acceptance_state_leaves_out_lockfiles_and_stays_under_the_judge_token_limit(self):
        """Jev refuses a state past its token limit (HTTP 400 max_tokens_exceeded); a lockfile is noise, not code."""
        repo = Path(tempfile.mkdtemp())
        (repo / "bun.lock").write_text("lock\n" * 20000)
        (repo / "a.go").write_text("package a\n" * 6000)
        (repo / "b.go").write_text("package b\n")
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [
            issue("ENG-2", "Store", block(id="002", files="bun.lock, a.go", protected="b.go", test="go test"))]})
        reply = {"model": "m", "answers": {"c0": {"choice": "MET", "probabilities": {"MET": 0.9}}}}
        with mock.patch.object(fc.fc_config, "ENV_FILE", self.proj / "none.env"), mock.patch.object(fc.fc_models, "jev_ask", return_value=reply) as ask:
            fc.fc_accept.jev_acceptance({}, self.proj, "diff", repo=repo)
        code = ask.call_args.args[2]["code"]
        self.assertNotIn("bun.lock", code)
        self.assertLessEqual(len(code), fc.fc_accept.JEV_CODE_CAP)

    def test_a_rejected_request_reports_the_providers_error_body(self):
        err = urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(b'{"detail":{"error_type":"max_tokens_exceeded"}}'))
        self.addCleanup(err.close)
        with mock.patch.object(urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(RuntimeError) as e:
                fc.fc_models.http_json(mock.Mock(), "openrouter jev (Jev acceptance)")
        self.assertEqual(str(e.exception), 'openrouter jev (Jev acceptance): HTTP 400 Bad Request: {"detail":{"error_type":"max_tokens_exceeded"}}')
        self.assertTrue(err.fp.closed)

    def test_jev_refusing_too_many_tokens_raises_too_big(self):
        body = b'{"error":{"message":"HTTP 400: {\\"detail\\":{\\"error_type\\":\\"max_tokens_exceeded\\"}}","code":400}}'  # OpenRouter's, as sent
        err = urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(body))
        self.addCleanup(err.close)
        with mock.patch.object(urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(fc.fc_models.TooBig) as e:
                fc.fc_models.jev_ask({"OPENROUTER_API_KEY": "k"}, {}, {"s": "x"}, {}, "Jev readiness")
        self.assertIn("max_tokens_exceeded", str(e.exception))

    def test_jev_goes_on_the_ledger_at_the_dollars_openrouter_reports(self):
        replies = [{"answers": {}, "usage": {"input_tokens": 476, "output_tokens": 31, "cost": 0.00002}}, {"answers": {}, "usage": {"input_tokens": 5}}]
        ledger = fc.fc_core.Ledger()
        with mock.patch.object(fc.fc_core, "LEDGER", ledger), mock.patch.object(fc.fc_models, "http_json", side_effect=replies) as http:
            fc.fc_models.jev_ask({"OPENROUTER_API_KEY": "k"}, {}, {"s": "x"}, {}, "Jev readiness")
            self.assertEqual(ledger.snapshot()["jev"], {"calls": 1, "tokens_in": 476, "tokens_out": 31, "cost": 0.00002, "priced": True})
            fc.fc_models.jev_ask({"OPENROUTER_API_KEY": "k"}, {}, {"s": "x"}, {}, "Jev readiness")
        self.assertFalse(ledger.snapshot()["jev"]["priced"])  # a reply without a cost leaves the row unpriced, never $0
        req, provider = http.call_args.args[:2]
        self.assertEqual((req.full_url, req.get_header("Authorization"), provider), (fc.fc_models.JEV_URL, "Bearer k", "openrouter jev (Jev readiness)"))
        self.assertEqual(json.loads(req.data)["model"], "jev-latest")

    def test_a_refused_payment_closes_the_error_and_still_raises_payment_required(self):
        for code, reason, body in ((402, "Payment Required", b""), (403, "Forbidden", b"insufficient credits on this key")):
            err = urllib.error.HTTPError("u", code, reason, {}, io.BytesIO(body))
            with mock.patch.object(urllib.request, "urlopen", side_effect=err):
                with self.assertRaises(fc.fc_models.PaymentRequired) as e:
                    fc.fc_models.http_json(mock.Mock(), "openrouter")
            self.assertEqual((e.exception.provider, e.exception.message), ("openrouter", body.decode() or f"HTTP {code}"))
            self.assertTrue(err.fp.closed, code)

    def test_acceptance_with_no_criteria_fails_rather_than_passes(self):
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [issue("ENG-2", "Store", "```compose\nid: 002\nfiles: a.go\ntest: go test\n```\n")]})
        with mock.patch.object(fc.fc_config, "ENV_FILE", self.proj / "none.env"), mock.patch.object(fc.fc_models, "jev_ask") as ask:
            res = fc.fc_accept.jev_acceptance({}, self.proj, A_GO_DIFF)
        self.assertEqual((res["pass"], res["note"], ask.called), (False, "no acceptance criteria to judge", False))

    def test_acceptance_confirm_unwraps_a_list_and_holds_a_row_whose_confirm_reply_is_unusable(self):
        reply = {"model": "m", "answers": {"c0": {"choice": "NOT_MET", "probabilities": {"NOT_MET": 0.9}}}}
        for confirm, failed, unjudged in (([{"violated": True, "evidence": "+package a"}], 1, False), ("nope", 0, True)):
            with mock.patch.object(fc.fc_config, "ENV_FILE", self.proj / "none.env"), mock.patch.object(fc.fc_models, "jev_ask", return_value=reply), \
                    mock.patch.object(fc.fc_models, "fast_json", return_value=confirm):
                res = fc.fc_accept.jev_acceptance({}, self.proj, A_GO_DIFF)
            self.assertEqual((len(res["failed"]), "error" in res, res["pass"], [r.get("unjudged", False) for r in res["unclear"]]), (failed, False, unjudged, [True] if unjudged else []))
            self.assertIn("nope" if unjudged else "+package a", res["criteria"][0]["evidence"])

    def test_tasks_lists_nodes_and_warns_once_per_shared_open_page(self):
        out = io.StringIO()
        state = lambda repo, proj, m, head, facts=None: {"state": "passed" if m["id"] == "003" else "pending"}  # a design task's finish
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_status, "task_state", side_effect=state), \
                mock.patch.object(fc.fc_core, "sh", return_value=SimpleNamespace(returncode=0, stdout="abc\n")), mock.patch("sys.stdout", out):
            fc.fc_spec.cmd_tasks(SimpleNamespace(repo=str(self.proj), project="p"))
        text = out.getvalue()
        self.assertIn("Checkout/Cart, Checkout/Pay", text)
        self.assertIn("WARNING two design tasks own the same page (one page per task):", text)
        self.assertIn("Checkout: 001, 004\n", text)  # one id per task, though 001 owns two nodes there
        self.assertNotIn("Home:", text)  # 003 passed, so only 005 is open on Home

    def test_a_passed_design_task_stays_passed(self):
        for tid in ("001", "002"):
            (self.proj / "results" / f"{tid}.json").write_text('{"status": "passed"}')
        with mock.patch.object(fc.fc_core, "sh", return_value=SimpleNamespace(returncode=1, stdout="")):
            rows = [fc.fc_status.task_state(Path("."), self.proj, self.by[t], "HEAD")["state"] for t in ("001", "002")]
        self.assertEqual(rows, ["passed", "merged"])


class ReadyRule(unittest.TestCase):
    @staticmethod
    def node(ident, state, *blockers, labels=()):
        rels = [{"type": t, "issue": {"identifier": i, "state": {"name": s}, "labels": {"nodes": [{"name": n} for n in ls]}}} for t, i, s, ls in blockers]
        return {"identifier": ident, "title": ident, "state": {"name": state}, "labels": {"nodes": [{"name": n} for n in labels]},
                "inverseRelations": {"nodes": rels}}

    def ready(self, *nodes):
        return fc.fc_linear.ready_ids(list(nodes))

    def test_open_states_without_blockers_are_ready_in_input_order(self):
        nodes = [self.node(i, s) for i, s in (("NEB-9", "Todo"), ("NEB-3", "backlog"), ("NEB-5", "In Progress"), ("NEB-1", "TODO"),
                                              ("NEB-2", "In Review"), ("NEB-4", "Done"), ("NEB-6", "Canceled"), ("NEB-7", "BACKLOG"))]
        self.assertEqual(self.ready(*nodes), ["NEB-9", "NEB-3", "NEB-1", "NEB-7"])
        self.assertEqual(self.ready(), [])

    def test_a_ticket_labeled_needs_shaping_is_never_ready(self):
        self.assertEqual(self.ready(self.node("NEB-2", "Todo", labels=("Feature", "Needs-Shaping")), self.node("NEB-3", "Todo")), ["NEB-3"])

    def test_ready_only_when_every_blocker_is_finished(self):
        done, canceled = ("blocks", "NEB-1", "Done", ()), ("blocks", "NEB-2", "Canceled", ())
        self.assertEqual(self.ready(self.node("NEB-3", "Todo", done, canceled)), ["NEB-3"])
        for open_ in ("Todo", "Backlog", "In Progress", "In Review"):
            self.assertEqual(self.ready(self.node("NEB-3", "Todo", done, ("blocks", "NEB-4", open_, ()))), [], open_)

    def test_a_blocker_in_review_is_finished_only_with_the_design_label(self):
        design = lambda state, *ls: ("blocks", "NEB-1", state, ls)
        self.assertEqual(self.ready(self.node("NEB-2", "Todo", design("In Review", "Design")),
                                    self.node("NEB-3", "Backlog", design("In Review", "bug", "design")),
                                    self.node("NEB-4", "Todo", design("In Review", "Bug")),
                                    self.node("NEB-5", "Todo", design("In Progress", "Design")),
                                    self.node("NEB-6", "Todo", design("In Review"), labels=("Design",))), ["NEB-2", "NEB-3"])

    def test_a_sibling_in_review_under_the_same_parent_frees_it(self):
        # NEB-2184: story 1 was verified (In Review, waiting for the merge) and story 2, blocked by it in the same feature, never went Ready
        sib = lambda state, parent="NEB-1": {"type": "blocks", "issue": {"identifier": "NEB-2", "state": {"name": state}, "labels": {"nodes": []},
                                                                           "parent": {"identifier": parent} if parent else None}}
        node = lambda *rels: {**self.node("NEB-3", "Todo"), "inverseRelations": {"nodes": list(rels)}}
        self.assertEqual(fc.fc_linear.ready_ids([node(sib("In Review"))], "NEB-1"), ["NEB-3"])
        self.assertEqual(fc.fc_linear.ready_ids([node(sib("In Review"))]), [])  # no parent given: only finished blockers free it
        for held in (sib("In Progress"), sib("Todo"), sib("In Review", "NEB-9"), sib("In Review", None)):
            self.assertEqual(fc.fc_linear.ready_ids([node(held)], "NEB-1"), [], held)

    def test_a_task_held_by_a_sibling_storys_task_in_review_is_freed(self):
        held = lambda state, feature: {**self.node("NEB-3", "Todo"), "children": {"nodes": [
            {"identifier": "NEB-31", "state": {"name": "Todo"}, "inverseRelations": {"nodes": [{"type": "blocks", "issue": {
                "identifier": "NEB-21", "state": {"name": state}, "labels": {"nodes": []}, "parent": {"identifier": "NEB-2", "parent": {"identifier": feature}}}}]}}]}}
        self.assertEqual(fc.fc_linear.task_holds(held("In Review", "NEB-1"), "NEB-1"), [])
        self.assertEqual(fc.fc_linear.task_holds(held("In Review", "NEB-9"), "NEB-1"), ["NEB-2"])
        self.assertEqual(fc.fc_linear.task_holds(held("In Progress", "NEB-1"), "NEB-1"), ["NEB-2"])
        self.assertEqual(fc.fc_linear.task_holds(held("In Review", "NEB-1")), ["NEB-2"])

    def test_a_blocker_in_a_canceled_type_state_is_finished_whatever_its_name(self):
        gone = lambda name: ("blocks", "NEB-1", name, ())
        for rel in (gone("Duplicate"), gone("Won't Do")):
            blocker = {"type": rel[0], "issue": {"identifier": rel[1], "state": {"name": rel[2], "type": "canceled"}, "labels": {"nodes": []}}}
            self.assertEqual(fc.fc_linear.ready_ids([{**self.node("NEB-3", "Todo"), "inverseRelations": {"nodes": [blocker]}}]), ["NEB-3"], rel[2])
        dupe = {**self.node("NEB-4", "Todo"), "state": {"name": "Duplicate", "type": "canceled"}}
        self.assertEqual(self.ready(dupe), [])

    def test_a_non_open_issue_is_never_ready_even_with_finished_blockers(self):
        done = ("blocks", "NEB-1", "Done", ())
        self.assertEqual(self.ready(*(self.node("NEB-2", s, done) for s in ("In Progress", "In Review", "Done", "Canceled"))), [])

    def test_relations_of_other_types_are_ignored(self):
        rels = [(t, "NEB-1", "In Progress", ()) for t in ("related", "duplicate", "similar")]
        self.assertEqual(self.ready(self.node("NEB-2", "Todo", *rels), self.node("NEB-3", "Todo", rels[0], ("blocks", "NEB-4", "Todo", ()))),
                         ["NEB-2"])


class Writes(unittest.TestCase):
    def test_only_a_mutation_counts_as_a_write(self):
        with mock.patch.object(fc.fc_linear.fc_linearapi, "linear_gql", return_value={}), mock.patch.object(fc.fc_linear, "WRITES", [0]):
            for q in ("query { viewer { id } }", "  mutation { issueUpdate { success } }", "{ issues { nodes { id } } }"):
                fc.fc_linear.linear_gql(q, {})
            self.assertEqual(fc.fc_linear.WRITES, [1])


class MarkReady(unittest.TestCase):
    UPDATE = "mutation($id: String!, $labels: [String!]!) { issueUpdate(id: $id, input: {labelIds: $labels}) { success } }"

    def setUp(self):
        self.reads, self.updates, self.said, self.parent, self.feature_rels = [], [], [], None, []
        self.team = [{"id": "l-bug", "name": "Bug"}, {"id": "l-ready", "name": "Ready"}]
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", "k"), (fc.fc_linear, "linear_gql", self.gql), (fc.fc_core, "say", self.said.append)):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)

    page = staticmethod(lambda nodes: {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes})

    def group(self, ident):
        return self.children if ident == "ENG-1" else self.parent["children"]["nodes"]

    def root(self):
        return {"id": "id-ENG-1", "identifier": "ENG-1", "team": {"labels": {"nodes": self.team}}, "parent": self.parent, "inverseRelations": {"nodes": self.feature_rels}}

    def gql(self, query, variables):
        """Linear with the feature ENG-1 (children: self.children) under self.parent: the root read, then a page of an issue's
        children (ReadyNode each, no children of their own) and a page of its grandchildren (by its uuid, each naming its parent)."""
        if query == fc.fc_linear.LINEAR_READY_ROOT:
            self.reads.append(("root", variables["id"]))
            return {"issue": self.root()}
        if query == fc.fc_linear.LINEAR_READY_CHILDREN:
            self.reads.append(("children", variables["id"]))
            return {"issue": {"children": self.page([{k: v for k, v in n.items() if k != "children"} for n in self.group(variables["id"])])}}
        if query == fc.fc_linear.LINEAR_READY_GRANDCHILDREN:
            self.reads.append(("grandchildren", variables["id"]))
            return {"issues": self.page([{**c, "parent": {"identifier": n["identifier"]}} for n in self.group(variables["id"][3:]) for c in n["children"]["nodes"]])}
        heads = {"id-ENG-1": "ENG-1", **({self.parent["id"]: self.parent["identifier"]} if self.parent else {})}
        if query == fc.fc_linear.LINEAR_READY_ROOTS:
            self.reads.append(("roots", variables["ids"]))
            return {"issues": self.page([self.root() for i in variables["ids"] if i == "ENG-1"])}
        if query == fc.fc_linear.LINEAR_READY_KIDS:
            self.reads.append(("kids", variables["ids"]))
            return {"issues": self.page([{**{k: v for k, v in n.items() if k != "children"}, "parent": {"identifier": heads[h]}}
                                         for h in variables["ids"] for n in self.group(heads[h])])}
        if query == fc.fc_linear.LINEAR_READY_GRANDKIDS:
            self.reads.append(("grandkids", variables["ids"]))
            return {"issues": self.page([{**c, "parent": {"identifier": n["identifier"]}} for h in variables["ids"] for n in self.group(heads[h]) for c in n["children"]["nodes"]])}
        self.assertEqual(query, self.UPDATE)
        self.updates.append(variables)
        return {"issueUpdate": {"success": True}}

    @staticmethod
    def node(ident, state, *labels, blocked=False, tasks=("Todo",), desc=""):
        rels = [{"type": "blocks", "issue": {"identifier": "ENG-99", "state": {"name": "Todo"}, "labels": {"nodes": []}}}] if blocked else []
        return {"id": "id-" + ident, "identifier": ident, "title": "T " + ident, "state": {"name": state},
                "labels": {"nodes": [{"id": "l-" + n.lower(), "name": n} for n in labels]}, "inverseRelations": {"nodes": rels},
                "children": {"nodes": [{"state": {"name": t}} for t in tasks]}, "description": desc}

    @staticmethod
    def rel(kind, ident, state):
        return {"type": kind, "issue": {"identifier": ident, "state": {"name": state}, "labels": {"nodes": []}}}

    def mark(self, *expected):
        self.assertEqual(fc.fc_linear.linear_mark_ready("ENG-1"), [{"id": i, "title": "T " + i} for i in expected])
        self.assertEqual(self.reads[:3], [("root", "ENG-1"), ("children", "ENG-1"), ("grandchildren", "id-ENG-1")])  # one group: three flat reads

    def test_adds_removes_and_leaves_the_label_keeping_other_labels(self):
        self.children = [self.node("ENG-2", "Todo", "Bug", "Area"), self.node("ENG-3", "Todo", "Bug", "Ready", "Area", blocked=True),
                         self.node("ENG-4", "Todo", "Ready"), self.node("ENG-5", "Done", "Bug"), self.node("ENG-6", "Backlog")]
        self.mark("ENG-2", "ENG-4", "ENG-6")
        self.assertCountEqual(self.updates, [{"id": "id-ENG-2", "labels": ["l-bug", "l-area", "l-ready"]},
                                             {"id": "id-ENG-3", "labels": ["l-bug", "l-area"]}, {"id": "id-ENG-6", "labels": ["l-ready"]}])
        self.assertCountEqual(self.said, ["linear ENG-2 -> Ready", "linear ENG-3 -> not Ready", "linear ENG-6 -> Ready"])

    def test_a_story_whose_tasks_wait_on_another_storys_tasks_is_not_ready(self):
        # NEB-2188: every task of the last story waited on tasks of earlier stories, with no story-level block, and it went Ready
        task = lambda ident, *rels: {"identifier": ident, "state": {"name": "Todo"}, "inverseRelations": {"nodes": list(rels)}}
        outside = lambda ident, state, story: {"type": "blocks", "issue": {"identifier": ident, "state": {"name": state}, "labels": {"nodes": []},
                                                                          "parent": {"identifier": story}}}
        held, inside, done = self.node("ENG-2", "Todo"), self.node("ENG-3", "Todo"), self.node("ENG-4", "Todo")
        held["children"]["nodes"] = [task("ENG-21", outside("ENG-31", "In Progress", "ENG-3")), task("ENG-22")]
        inside["children"]["nodes"] = [task("ENG-31"), task("ENG-32", outside("ENG-31", "Todo", "ENG-3"))]  # a block inside the story holds nothing
        done["children"]["nodes"] = [task("ENG-41", outside("ENG-31", "Done", "ENG-3"), outside("ENG-91", "Canceled", "ENG-9"))]
        self.children = [held, inside, done]
        self.mark("ENG-3", "ENG-4")
        self.assertEqual(fc.fc_linear.task_holds(held), ["ENG-3"])

    def test_a_story_blocked_by_a_verified_sibling_goes_ready(self):
        sibling = {"type": "blocks", "issue": {"identifier": "ENG-2", "state": {"name": "In Review"}, "labels": {"nodes": []}, "parent": {"identifier": "ENG-1"}}}
        later = self.node("ENG-3", "Todo")
        later["inverseRelations"]["nodes"] = [sibling]
        self.children = [self.node("ENG-2", "In Review"), later]
        self.mark("ENG-3")

    def test_a_child_labeled_needs_shaping_loses_ready_and_keeps_the_label(self):
        self.team.append({"id": "l-needs-shaping", "name": "needs-shaping"})
        self.children = [self.node("ENG-2", "Todo", "Ready", "needs-shaping")]
        self.mark()
        self.assertEqual(self.updates, [{"id": "id-ENG-2", "labels": ["l-needs-shaping"]}])
        self.assertEqual(self.said, ["linear ENG-2 -> not Ready"])

    def test_a_feature_that_waits_on_an_unbuilt_feature_has_no_ready_story(self):
        self.children = [self.node("ENG-2", "Todo"), self.node("ENG-3", "Todo", "Ready")]
        self.feature_rels = [self.rel("blocks", "ENG-90", "In Progress"), self.rel("related", "ENG-91", "Todo")]
        self.mark()
        self.assertEqual(self.updates, [{"id": "id-ENG-3", "labels": []}])

    def test_a_verified_base_feature_lets_its_dependents_start(self):
        self.children = [self.node("ENG-2", "Todo")]
        self.feature_rels = [self.rel("blocks", "ENG-90", "In Review")]
        self.mark("ENG-2")

    def test_an_issue_with_open_questions_is_not_ready(self):
        asked = "## Open questions\n\n* Where does ENG-2 stop? (readiness check, 2026-10-26)\n"
        self.children = [self.node("ENG-2", "Todo", "Ready", desc=asked), self.node("ENG-3", "Todo", desc="## Open questions\n\nNone.\n")]
        self.mark("ENG-3")
        self.assertCountEqual(self.updates, [{"id": "id-ENG-2", "labels": []}, {"id": "id-ENG-3", "labels": ["l-ready"]}])
        self.assertRegex(fc.fc_linear.READY_NODE, r"fragment ReadyNode on Issue \{[^}]*\bdescription\b")

    def test_a_story_without_a_live_task_is_not_ready(self):
        self.children = [self.node("ENG-2", "Todo", tasks=()), self.node("ENG-3", "Backlog", "Ready", tasks=("Canceled", "canceled")),
                         self.node("ENG-4", "Todo", tasks=("Canceled", "Todo"))]
        self.mark("ENG-4")
        self.assertCountEqual(self.updates, [{"id": "id-ENG-3", "labels": []}, {"id": "id-ENG-4", "labels": ["l-ready"]}])

    def test_the_epic_children_follow_the_feature_children(self):
        self.team = [{"id": "l-ready", "name": "READY"}]
        self.children = [self.node("ENG-9", "Todo")]
        self.parent = {"id": "id-ENG-0", "identifier": "ENG-0", "children": {"nodes": [
            self.node("ENG-1", "Todo", "READY", tasks=()), self.node("ENG-5", "In Progress", "READY"), self.node("ENG-3", "Todo", tasks=())]}}  # features need no story to be ready
        self.mark("ENG-9", "ENG-1", "ENG-3")
        self.assertEqual(self.reads[3:], [("children", "ENG-0"), ("grandchildren", "id-ENG-0")])  # the epic's group: two more flat reads, no second root
        self.assertCountEqual(self.updates, [{"id": "id-ENG-9", "labels": ["l-ready"]}, {"id": "id-ENG-5", "labels": []},
                                             {"id": "id-ENG-3", "labels": ["l-ready"]}])
        self.assertCountEqual(self.said, ["linear ENG-9 -> Ready", "linear ENG-5 -> not Ready", "linear ENG-3 -> Ready"])

    def test_one_set_of_reads_for_every_feature_marks_the_same_as_reading_each(self):
        self.team = [{"id": "l-ready", "name": "READY"}]
        self.children = [self.node("ENG-9", "Todo"), self.node("ENG-8", "Todo", "READY", blocked=True)]
        self.parent = {"id": "id-ENG-0", "identifier": "ENG-0", "children": {"nodes": [
            self.node("ENG-1", "Todo", "READY", tasks=()), self.node("ENG-5", "In Progress", "READY"), self.node("ENG-3", "Todo", tasks=())]}}
        reads = fc.fc_linear.ready_reads(["ENG-1"])
        self.assertEqual(self.reads, [("roots", ["ENG-1"]), ("kids", ["id-ENG-1", "id-ENG-0"]), ("grandkids", ["id-ENG-1", "id-ENG-0"])])
        batched = fc.fc_linear.linear_mark_ready("ENG-1", marked=set(), reads=reads)
        self.assertEqual(self.reads[3:], [])  # the marks read nothing more
        each, writes = self.updates[:], self.updates.clear()
        self.assertEqual((batched, writes), (fc.fc_linear.linear_mark_ready("ENG-1", marked=set()), None))
        self.assertEqual(each, self.updates)

    def test_a_feature_the_reads_do_not_hold_is_no_issue(self):
        with self.assertRaisesRegex(RuntimeError, "no issue ENG-7"):
            fc.fc_linear.linear_mark_ready("ENG-7", reads={"roots": {}, "groups": {}})

    def test_a_group_marked_already_is_not_read_again(self):
        # a reconcile marks every feature of the plan: with one shared `marked` set, each epic's children are read and marked once
        self.children = [self.node("ENG-2", "Todo")]
        self.parent = {"id": "id-ENG-0", "identifier": "ENG-0", "children": {"nodes": [self.node("ENG-1", "Todo", tasks=())]}}
        marked = set()
        self.assertEqual(fc.fc_linear.linear_mark_ready("ENG-1", marked=marked), [{"id": "ENG-2", "title": "T ENG-2"}, {"id": "ENG-1", "title": "T ENG-1"}])
        self.assertEqual(marked, {"ENG-1", "ENG-0"})
        self.assertEqual(self.reads, [("root", "ENG-1"), ("children", "ENG-1"), ("grandchildren", "id-ENG-1"), ("children", "ENG-0"), ("grandchildren", "id-ENG-0")])
        self.reads.clear(); self.updates.clear()
        self.assertEqual(fc.fc_linear.linear_mark_ready("ENG-1", marked=marked), [])
        self.assertEqual((self.reads, self.updates), ([("root", "ENG-1")], []))
        self.reads.clear()
        self.assertEqual(fc.fc_linear.linear_mark_ready("ENG-1", marked={"ENG-0"}), [{"id": "ENG-2", "title": "T ENG-2"}])
        self.assertEqual(self.reads, [("root", "ENG-1"), ("children", "ENG-1"), ("grandchildren", "id-ENG-1")])

    def test_every_live_task_without_skip_qa_gets_it_when_the_team_keeps_the_label(self):
        task = lambda ident, state, *labels, desc="": {"id": "id-" + ident, "identifier": ident, "state": {"name": state}, "description": desc,
                                                       "labels": {"nodes": [{"id": "l-" + n.lower(), "name": n} for n in labels]}}
        story = self.node("ENG-2", "Todo", "Ready")
        story["children"]["nodes"] = [task("ENG-21", "Todo", "Bug", desc="Goal\n\n```compose\nid: 001\n```\n"), task("ENG-22", "Done", "Task"),
                                      task("ENG-23", "Todo", "Task", "Skip QA"), task("ENG-24", "Canceled", "Task"), task("ENG-25", "Todo", "Bug")]
        self.children = [story]
        self.parent = {"id": "id-ENG-0", "identifier": "ENG-0", "children": {"nodes": [self.node("ENG-1", "Todo", "Ready", tasks=())]}}
        self.team.append({"id": "l-skip qa", "name": "skip QA"})
        self.mark("ENG-2", "ENG-1")
        self.assertEqual(self.updates, [{"id": "id-ENG-21", "labels": ["l-bug", "l-skip qa"]}, {"id": "id-ENG-22", "labels": ["l-task", "l-skip qa"]}])
        self.assertEqual(self.said, ["linear ENG-21 -> skip QA", "linear ENG-22 -> skip QA"])
        self.updates.clear(); self.team.pop()  # a team without the label: nothing is marked
        self.mark("ENG-2", "ENG-1")
        self.assertEqual(self.updates, [])

    def test_the_workspace_names_the_label_and_the_labels_that_always_take_it(self):
        group = {"name": "Type"}
        story, design = self.node("ENG-2", "Todo", "Ready"), self.node("ENG-3", "Todo", "Ready")
        story["children"]["nodes"] = [{"id": "id-ENG-21", "identifier": "ENG-21", "state": {"name": "Todo"}, "labels": {"nodes": [{"id": "l-tt", "name": "Tech Task", "parent": group}]}},
                                      {"id": "id-ENG-22", "identifier": "ENG-22", "state": {"name": "Todo"}, "labels": {"nodes": [{"id": "l-tt2", "name": "Tech Task", "parent": None}]}},
                                      {"id": "id-ENG-23", "identifier": "ENG-23", "state": {"name": "Todo"}, "labels": {"nodes": [{"id": "l-task", "name": "Task"}]}}]
        design["labels"]["nodes"].append({"id": "l-dt", "name": "Design Task", "parent": group})  # an always label on a story's own issue counts too
        self.children = [story, design]
        self.team.append({"id": "l-noqa", "name": "No QA"})
        with mock.patch.object(fc.fc_config, "LINEAR_SKIP_QA", {"label": "No QA", "always": ["Type > Tech Task", "Design Task"]}):
            self.mark("ENG-2", "ENG-3")
        self.assertCountEqual(self.updates, [{"id": "id-ENG-3", "labels": ["l-ready", "l-dt", "l-noqa"]}, {"id": "id-ENG-21", "labels": ["l-tt", "l-noqa"]}])  # Task is no longer named
        self.updates.clear(); design["labels"]["nodes"] = [{"id": "l-dt", "name": "Design Task", "parent": group}]  # marked and made Ready in one pass
        with mock.patch.object(fc.fc_config, "LINEAR_SKIP_QA", {"label": "No QA", "always": ["Design Task"]}):
            self.mark("ENG-2", "ENG-3")
        self.assertEqual(self.updates, [{"id": "id-ENG-3", "labels": ["l-dt", "l-noqa"]}, {"id": "id-ENG-3", "labels": ["l-dt", "l-noqa", "l-ready"]}])
        for bad, said in (([], "linear_skip_qa must be an object"), ({"lable": "x"}, "linear_skip_qa must be an object"),
                          ({"label": " "}, "linear_skip_qa.label must be"), ({"always": "Task"}, "linear_skip_qa.always must be a list")):
            with mock.patch.object(fc.fc_config, "LINEAR_SKIP_QA", bad), self.assertRaises(SystemExit) as e:
                fc.fc_linear.fc_labels.skip_qa()
            self.assertIn(said, str(e.exception))

    def test_no_ready_label_on_the_team_raises_before_any_update(self):
        self.team = [{"id": "l-bug", "name": "Bug"}, {"id": "l-not", "name": "Not Ready"}]
        self.children = [self.node("ENG-2", "Todo"), self.node("ENG-3", "Done", "Ready")]
        with self.assertRaises(RuntimeError) as e:
            fc.fc_linear.linear_mark_ready("ENG-1")
        self.assertEqual(str(e.exception), "team has no label 'Ready'; compose linear labels --create Ready makes it")
        self.assertEqual(self.updates, [])


class ReadyCommand(unittest.TestCase):
    ITEMS = [{"id": "ENG-3", "title": "Login form"}, {"id": "ENG-2", "title": "Sign up"}]

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "p"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-7"}))
        self.stored, self.mark = self.proj / "results" / "ready.json", mock.Mock(return_value=self.ITEMS)
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", "k"), (fc.fc_config, "WORKSPACE", "acme"), (fc.fc_linear, "linear_mark_ready", self.mark),
                                 (fc.fc_linear, "linear_gql", mock.Mock(side_effect=AssertionError("Linear called"))),
                                 (fc.fc_core, "project_dir", mock.Mock(return_value=self.proj)), (fc.fc_linear, "linear_plan", mock.Mock())):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)

    def ready(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            fc.fc_linear.cmd_ready(SimpleNamespace(repo=".", project="p"))
        return out.getvalue().splitlines()

    def test_the_line_lists_each_item_in_order_or_says_nothing(self):
        line = fc.fc_linear.ready_line
        self.assertEqual(line([]), "can start now: nothing")
        self.assertEqual(line([{"id": "NEB-1", "title": "A"}]), "can start now: NEB-1 A")
        self.assertEqual(line([{"id": "NEB-1", "title": "A"}, {"id": "NEB-2", "title": "B"}]), "can start now: NEB-1 A, NEB-2 B")
        self.assertEqual(line([{"id": "NEB-9", "title": "Sign up form"}, {"id": "NEB-2", "title": "B"}]), "can start now: NEB-9 Sign up form, NEB-2 B")

    def test_marks_the_project_feature_replaces_the_stored_list_and_prints_the_line(self):
        self.stored.write_text(json.dumps([{"id": "ENG-1", "title": "stale"}]))
        self.assertIn("can start now: ENG-3 Login form, ENG-2 Sign up", self.ready())
        self.mark.assert_called_once_with("ENG-7")
        self.assertEqual(json.loads(self.stored.read_text()), self.ITEMS)
        self.mark.return_value = []
        self.assertIn("can start now: nothing", self.ready())
        self.assertEqual(json.loads(self.stored.read_text()), [])

    def test_without_a_key_exits_before_marking(self):
        with mock.patch.object(fc.fc_config, "LINEAR_KEY", None), self.assertRaises(SystemExit) as e:
            self.ready()
        self.assertEqual(e.exception.code, "ready needs a Linear key for workspace 'acme': pbpaste | compose workspace key acme --linear")
        self.mark.assert_not_called()
        self.assertFalse(self.stored.exists())

    def test_a_label_error_exits_with_its_message_and_stores_nothing(self):
        self.mark.side_effect = RuntimeError("team has no label 'Ready'")
        with self.assertRaises(SystemExit) as e:
            self.ready()
        self.assertEqual(e.exception.code, "ready: team has no label 'Ready'")
        self.assertFalse(self.stored.exists())

class ReadyRefresh(unittest.TestCase):
    def setUp(self):
        self.proj, self.said, self.items = Path(tempfile.mkdtemp()) / "p", [], [{"id": "ENG-3", "title": "Login form"}]
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1"}))
        self.mark = mock.Mock(return_value=self.items)
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", "k"), (fc.fc_config, "WORKSPACE", "work"), (fc.fc_core, "say", self.said.append),
                                 (fc.fc_linear, "linear_mark_ready", self.mark), (fc.fc_linear, "linear_gql", mock.Mock(side_effect=AssertionError("Linear called"))),
                                 (fc.fc_linear, "linear_plan", mock.Mock())):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)
        fc.fc_linear._linear_warned.clear()

    def test_marks_and_stores_skips_without_a_feature_or_key_and_says_errors(self):
        fc.fc_linear.refresh_ready(self.proj)
        fc.fc_linear.refresh_ready(self.proj, "ENG-9")
        self.assertEqual(self.mark.mock_calls, [mock.call("ENG-1"), mock.call("ENG-9")])
        self.assertEqual((self.proj / "results" / "ready.json").read_text(), json.dumps(self.items, indent=2))
        (self.proj / "results").rename(self.proj / "old")
        fc.fc_linear.refresh_ready(self.proj)  # no results directory: marks, writes nothing
        self.assertEqual((self.mark.call_count, self.said, (self.proj / "results").exists()), (3, [], False))
        with mock.patch.object(fc.fc_config, "LINEAR_KEY", None):
            (self.proj / "linear.json").write_text("{}"); fc.fc_linear.refresh_ready(self.proj)
            (self.proj / "linear.json").unlink(); fc.fc_linear.refresh_ready(self.proj)
            self.assertEqual(self.said, [])  # no feature: not even the no-key line
            fc.fc_linear.refresh_ready(self.proj, "ENG-1")
        self.assertEqual((self.mark.call_count, len(self.said)), (3, 1)); self.assertTrue(self.said.pop().startswith("linear skipped: "))
        self.mark.side_effect = RuntimeError("x" * 300)
        fc.fc_linear.refresh_ready(self.proj, "ENG-1")
        self.assertEqual(self.said, ["linear ready: " + "x" * 200])

    def test_roll_up_reconcile_and_sync_from_linear_refresh_once(self):
        gql = lambda q, v: {"issue": {"id": v["id"], "identifier": v["id"], "state": {"name": "Todo", "type": "unstarted"}, "team": {"states": {"nodes": []}},
                                      "parent": {"identifier": "ENG-1"} if v["id"] == "ENG-2" else None, "children": {"nodes": []}}}
        for run in (lambda: fc.fc_linear.linear_roll_up(self.proj, "ENG-2"), lambda: fc.fc_linear.linear_roll_up(self.proj, "ENG-5"),
                    lambda: fc.fc_linear.linear_reconcile(self.proj, verified=True)):  # exits at the feature, past the top, and through reconcile
            with mock.patch.object(fc.fc_linear, "linear_gql", gql), mock.patch.object(fc.fc_linear, "refresh_ready") as r:
                run()
            r.assert_called_once_with(self.proj)
        data = {"feature": {"id": "ENG-1", "title": "F"}, "issues": [issue("ENG-3", "A", block(id="001", test="t"))]}
        for stdin in (True, False):
            calls = mock.Mock()
            with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(sys, "stdin", io.StringIO(json.dumps(data))), \
                    mock.patch.object(fc.fc_linear, "linear_sync_payload", return_value=data), mock.patch.object(fc.fc_linear, "linear_feature_after"), \
                    mock.patch("builtins.print", calls.print), mock.patch.object(fc.fc_linear, "refresh_ready", calls.refresh_ready):
                fc.fc_linear.cmd_sync(SimpleNamespace(stdin=stdin, repo=str(self.proj)))
            self.assertEqual(calls.refresh_ready.mock_calls, [] if stdin else [mock.call(self.proj)])
            self.assertEqual(calls.mock_calls[-1][0], "print" if stdin else "refresh_ready")  # after the task list

    def test_clean_refreshes_the_linked_feature_after_moving_merged_work(self):
        r = Path(tempfile.mkdtemp()).resolve()
        proj = r / ".compose" / "p"; (proj / "results").mkdir(parents=True)
        (proj / "verify.json").write_text("{}"); (proj / "linear.json").write_text(json.dumps({"feature": "ENG-7"}))
        calls = mock.Mock()
        with mock.patch.object(fc.fc_linear, "linear_merged", calls.linear_merged), mock.patch.object(fc.fc_linear, "refresh_ready", calls.refresh_ready), \
                mock.patch("sys.stdout", io.StringIO()), mock.patch.dict(os.environ, {"COMPOSE_NO_TREEHOUSE": "1"}), \
                mock.patch.object(fc.fc_core, "sh", return_value=subprocess.CompletedProcess([], 0, "", "")), mock.patch.object(fc.fc_core, "current_branch", return_value="compose/p"):
            fc.fc_clean.clean_project(r, "p", r, proj, explicit=True)
        self.assertEqual(calls.mock_calls[-2:], [mock.call.linear_merged("ENG-7", [], False, scope=None, proj=proj), mock.call.refresh_ready(proj, "ENG-7")])


class RollUpNamesTheCriterion(unittest.TestCase):
    """#555 through linear_roll_up and linear_reconcile, the end of a task event and of a run."""

    def setUp(self):
        from cleanup_kit import FakeLinear
        self.proj, self.said = Path(tempfile.mkdtemp()) / "p", []
        self.proj.mkdir(parents=True)
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1"}))
        self.linear = FakeLinear(ENG_1=("In Progress", None), ENG_2=("In Progress", "ENG-1"), ENG_3=("In Review", "ENG-2"), ENG_4=("In Review", "ENG-2"))
        crit = "## Acceptance criteria\n- AC1: Given a, When b, Then c\n- AC2: Given d, When e, Then f\n- AC3: Given g, When h, Then i\n"
        task = lambda tid, covers: f"```compose\nid: {tid}\ncovers: {covers}\ntest: t\n```\n"
        self.linear.desc = {"ENG-2": crit, "ENG-3": task("001", "AC1"), "ENG-4": task("002", "AC2")}
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", "k"), (fc.fc_linear, "linear_gql", self.linear), (fc.fc_core, "say", self.said.append),
                                 (fc.fc_linear, "refresh_ready", mock.Mock())):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)

    def test_a_task_event_and_a_reconcile_keep_the_story_in_progress_until_every_criterion_has_a_task(self):
        fc.fc_linear.linear_roll_up(self.proj, "ENG-2")
        self.assertEqual((self.linear.states("ENG-2", "ENG-1"), self.said), (["In Progress", "In Progress"], [
            "linear ENG-2: stays In Progress, AC3 has no task (name it in a task's `covers:`)"]))
        fc.fc_linear.linear_reconcile(self.proj, verified=True)
        self.assertEqual(self.linear.states("ENG-2", "ENG-1"), ["In Progress", "In Progress"])
        self.linear.issues["ENG-5"] = {"state": "In Review", "parent": "ENG-2"}  # the task the planner forgot
        self.linear.desc["ENG-5"] = "```compose\nid: 003\ncovers: AC3\ntest: t\n```\n"
        fc.fc_linear.linear_reconcile(self.proj, verified=True)
        self.assertEqual(self.linear.states("ENG-2", "ENG-1"), ["In Review", "In Review"])


class StoryAcceptanceHoldsTheRollUp(unittest.TestCase):
    """#558: a story criterion that has a task but that verify's story acceptance at the stack tip did not prove keeps the story In Progress."""
    STORY = "## Acceptance criteria\n- AC1: Given a, When b, Then c\n- AC2: Given d, When e, Then f\n"

    def setUp(self):
        from cleanup_kit import FakeLinear
        self.proj, self.said = Path(tempfile.mkdtemp()) / "p", []
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1"}))
        self.linear = FakeLinear(ENG_1=("In Progress", None), ENG_2=("In Progress", "ENG-1"), ENG_3=("In Review", "ENG-2"), ENG_4=("In Review", "ENG-2"))
        task = lambda tid, covers: f"```compose\nid: {tid}\ncovers: {covers}\ntest: t\n```\n"
        self.linear.desc = {"ENG-2": self.STORY, "ENG-3": task("001", "AC1"), "ENG-4": task("002", "AC2")}
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", "k"), (fc.fc_linear, "linear_gql", self.linear), (fc.fc_core, "say", self.said.append),
                                 (fc.fc_linear, "refresh_ready", mock.Mock())):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)

    def store(self, rows, gate=False, stories=None):
        text = [t.strip("- ") for t in self.STORY.splitlines()[1:]]
        full = [{"task": "story-ENG-2", "ac": n, "criterion": text[n - 1], "p_met": 0.1, "p_not_met": 0.8, **r} for n, r in enumerate(rows, 1)]
        full = [{**r, "id": fc.fc_verify.fc_review.acceptance_id(r)} if r.get("choice") != "MET" else r for r in full]  # verify's rows name themselves, as `review --dismiss` takes
        (self.proj / "results" / "story_acceptance.json").write_text(json.dumps({"commit": "abc1234def", "gate": gate, "stories": {"ENG-2": {"rows": full}} if stories is None else stories}))

    def test_a_story_whose_second_criterion_is_not_met_at_the_tip_stays_in_progress_and_names_it(self):
        self.store([{"choice": "MET"}, {"choice": "NOT_MET", "confirmed": True, "evidence": "save() never reruns the score"}])
        fc.fc_linear.linear_reconcile(self.proj, verified=True)
        self.assertEqual(self.linear.states("ENG-2", "ENG-1"), ["In Progress", "In Progress"])
        self.assertEqual(self.said, ["linear ENG-2: stays In Progress, AC2 not met at the verified tip abc1234 (save() never reruns the score)"])

    def test_met_rows_a_dismissal_and_a_story_verify_never_judged_roll_up_as_before(self):
        for rows, stories in (([{"choice": "MET"}, {"choice": "MET"}], None), ([{"choice": "MET"}, {"choice": "NOT_MET", "confirmed": True, "dismissed": "built output"}], None),
                              ([], {})):
            with self.subTest(rows=rows):
                self.store(rows, stories=stories)
                fc.fc_linear.linear_reconcile(self.proj, verified=True)
                self.assertEqual(self.linear.states("ENG-2", "ENG-1"), ["In Review", "In Review"])
                self.linear.issues["ENG-2"]["state"] = self.linear.issues["ENG-1"]["state"] = "In Progress"

    def held(self):
        self.said.clear()
        fc.fc_linear.linear_reconcile(self.proj, verified=True)
        return self.linear.states("ENG-2")[0], [l for l in self.said if "stays" in l]

    def test_unclear_holds_only_with_the_gate_and_an_unanswered_row_or_a_missing_criterion_always_holds(self):
        met, unclear = {"choice": "MET"}, {"choice": "UNCLEAR", "confirmed": False}
        self.store([met, unclear])
        self.assertEqual(self.held()[0], "In Review")
        self.linear.issues["ENG-2"]["state"] = "In Progress"
        self.store([met, unclear], gate=True)
        self.assertEqual(self.held(), ("In Progress", ["linear ENG-2: stays In Progress, AC2 unproven at the verified tip abc1234 (UNCLEAR): prove it with a test or dismiss it"]))
        self.store([met, {"choice": None, "judge_error": True}])
        self.assertIn("AC2 not judged at the verified tip abc1234: verify again", self.held()[1][0])
        self.store([met, {"choice": "NOT_MET", "confirmed": False, "unjudged": True}])  # its confirm reply was unusable (#572): held without the gate too
        self.assertIn("AC2 not judged at the verified tip abc1234: verify again", self.held()[1][0])
        self.store([met])  # the story gained a criterion's task after that verify
        self.assertIn("AC2 has no verdict at the verified tip abc1234: verify again", self.held()[1][0])

    def test_a_dismissal_made_after_verify_frees_the_story_without_a_new_verify(self):
        self.store([{"choice": "MET"}, {"choice": "NOT_MET", "confirmed": True, "evidence": "x"}])
        self.assertEqual(self.held()[0], "In Progress")
        stored = json.loads((self.proj / "results" / "story_acceptance.json").read_text())["stories"]["ENG-2"]["rows"][1]
        fc.fc_verify.fc_review.keep_dismissal(self.proj, fc.fc_verify.fc_review.acceptance_finding(stored), "built output, a test covers it")
        self.assertEqual(self.held()[0], "In Review")


class DeliveryPlan(unittest.TestCase):
    flat = staticmethod(lambda v: [x for y in (v.values() if isinstance(v, dict) else v) for x in DeliveryPlan.flat(y)] if isinstance(v, (dict, list)) else [v])

    def setUp(self):
        self.sent, self.sections = [], mock.Mock(return_value={"## Start today": "x"})
        for mod, name, value in ((fc.fc_linear, "linear_gql", self.gql), (fc_plan, "plan_sections", self.sections)):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)

    WRITES = ("documentCreate", "issueUpdate", "documentUpdate")
    READS = {"LINEAR_READY_ROOT": "root", "LINEAR_READY_CHILDREN": "children", "LINEAR_READY_GRANDCHILDREN": "grandchildren", "LINEAR_PROJECT_DOCS": "documents", "LINEAR_DOCUMENT": "document", "LINEAR_ISSUE": "issue"}

    def nodes(self):
        """Every issue of self.tree by identifier: the root, its parent, and their children and grandchildren (the first seen wins)."""
        out = {}
        def walk(n):
            if n and n["identifier"] not in out:
                out[n["identifier"]] = n
                walk(n.get("parent"))
                for c in n["children"]["nodes"]:
                    walk(c)
        walk(self.tree)
        return out

    def gql(self, query, variables):
        """Linear holding self.tree: the flat reads (a root, a page of an issue's children without their own, a page of its
        grandchildren by its uuid, a project's documents, one document, as the tree's own object) and the writes, each recorded by kind."""
        kind = next((k for k in DeliveryPlan.WRITES if k in query), next((v for k, v in DeliveryPlan.READS.items() if getattr(fc.fc_linear, k) == query), query))
        self.sent.append((kind, variables))
        nodes, page = DeliveryPlan.nodes(self), lambda items: {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": items}
        if kind in ("root", "issue"):
            return {"issue": nodes[variables["id"]]}
        if kind == "children":
            return {"issue": {"children": page([{k: v for k, v in n.items() if k != "children"} for n in nodes[variables["id"]]["children"]["nodes"]])}}
        if kind == "grandchildren":
            return {"issues": page([{**c, "parent": {"identifier": n["identifier"]}} for n in nodes[variables["id"][3:]]["children"]["nodes"] for c in n["children"]["nodes"]])}
        if kind == "documents":
            docs = [d for n in nodes.values() if n["project"]["id"] == variables["id"] for d in n["project"]["documents"]["nodes"]]
            return {"project": {"documents": page([{k: d[k] for k in ("id", "title", "url")} for d in docs])}}
        if kind == "document":
            return {"document": next(d for n in nodes.values() for d in n["project"]["documents"]["nodes"] if d["id"] == variables["id"])}
        doc = {"id": "d-new", "title": "NEB-7: delivery plan", "url": "https://linear.app/x/document/d-new", "content": fc_plan.plan_skeleton()}
        return {kind: {"success": True, "document": doc}}

    writes = lambda self, name: [self.flat(v) for k, v in self.sent if k == name]

    @staticmethod
    def node(ident, state="Todo", labels=(), rels=(), kids=(), docs=(), parent=None):
        return {"id": "id-" + ident, "identifier": ident, "title": "T " + ident, "url": "u/" + ident, "description": "## Goal\nG.\n", "state": {"name": state},
                "labels": {"nodes": [{"id": "l-" + n, "name": n} for n in labels]}, "children": {"nodes": list(kids)}, "parent": parent,
                "inverseRelations": {"nodes": [{"type": t, "issue": {"identifier": i, "state": {"name": s}, "labels": {"nodes": [{"name": n} for n in ls]}}}
                                               for t, i, s, ls in rels]}, "project": {"id": "p-" + ident, "documents": {"nodes": list(docs)}}}

    def test_a_feature_map_gets_its_plan_created_and_linked_once(self):
        other = {"id": "d-x", "title": "NEB-1: delivery plan", "content": "old", "url": "u/d-x"}  # the parent is no epic, so not the map
        self.tree = self.node("NEB-7", labels=["Feature"], docs=[other], parent=self.node("NEB-1", labels=["Initiative"]), kids=[
            self.node("NEB-8", "Todo", ["Story"], [("blocks", "NEB-9", "Done", ["Design"]), ("related", "NEB-5", "Todo", [])], [self.node("NEB-20")]),
            self.node("NEB-9", "In Review", ["Design"])])
        fc.fc_linear.linear_plan("NEB-7")
        self.assertEqual([k for k, _ in self.sent], ["root", "children", "grandchildren", "documents", "documentCreate", "issue", "issueUpdate", "documentUpdate"])  # the map's description is read again under its lock for the link (#616)
        self.assertEqual(self.sent[:4], [("root", {"id": "NEB-7", "qa": "Skip QA"}), ("children", {"id": "NEB-7", "after": None}), ("grandchildren", {"id": "id-NEB-7", "after": None}),
                                         ("documents", {"id": "p-NEB-7", "after": None})])  # the map is the feature: its own flat reads, never a nested tree
        story = lambda i, s, ls, b: {"id": i, "title": "T " + i, "url": "u/" + i, "state": s, "labels": ls, "blockers": b}
        self.sections.assert_called_once_with([{"id": "NEB-7", "title": "T NEB-7", "url": "u/NEB-7", "stories": [
            story("NEB-8", "Todo", ["Story"], [{"id": "NEB-9", "state": "Done", "labels": ["Design"]}]), story("NEB-9", "In Review", ["Design"], [])]}])
        skeleton, title = fc_plan.plan_skeleton(), "NEB-7: delivery plan"
        self.assertTrue({skeleton, title, "p-NEB-7"} <= set(self.writes("documentCreate")[0]))
        self.assertIn(fc_layout.laid_out(fc_plan.with_plan_link("## Goal\nG.\n", title, "https://linear.app/x/document/d-new")), self.writes("issueUpdate")[0])
        self.assertIn(fc_plan.replace_section(skeleton, "## Start today", "x"), self.writes("documentUpdate")[0])

    def test_an_epic_map_has_a_lane_per_feature_and_only_its_data_sections_are_rewritten(self):
        old = "\n\n".join(f"{h}\n\nold {h[3:]}." for h in fc_plan.PLAN_SECTIONS) + "\n"; doc = {"id": "d-1", "title": "NEB-1: delivery plan", "content": old, "url": "u/d-1"}
        self.tree = self.node("NEB-7", labels=["Feature"], kids=[self.node("NEB-8", "Backlog")], parent=self.node("NEB-1", labels=["epic"], docs=[doc], kids=[
            self.node("NEB-7", labels=["Feature"], kids=[self.node("NEB-8", "Backlog")]), self.node("NEB-6", labels=["Feature"]),
            self.node("NEB-5", labels=["Design"], kids=[self.node("NEB-30")])]))
        self.sections.return_value = {"## Start today": "1. new", "## Lanes": "lanes"}
        fc.fc_linear.linear_plan("NEB-7")
        self.assertEqual([(l["id"], l["url"], [s["id"] for s in l["stories"]]) for l in self.sections.call_args.args[0]], [("NEB-7", "u/NEB-7", ["NEB-8"]), ("NEB-6", "u/NEB-6", [])])
        new = fc_plan.replace_section(fc_plan.replace_section(old, "## Start today", "1. new"), "## Lanes", "lanes")
        self.assertEqual([k for k, _ in self.sent], ["root", "children", "grandchildren", "documents", "document", "documentUpdate"]); self.assertIn(new, self.writes("documentUpdate")[0])
        self.assertEqual(self.sent[1:3], [("children", {"id": "NEB-1", "after": None}), ("grandchildren", {"id": "id-NEB-1", "after": None})])  # the epic is the map: its group is read, the feature's is not
        self.assertEqual(self.sent[4], ("document", {"id": "d-1"}))
        self.assertTrue(all(f"{h}\n\nold {h[3:]}." in new for h in fc_plan.PLAN_SECTIONS[2:]))
        doc["content"] = new; fc.fc_linear.linear_plan("NEB-7")  # nothing changed: no write
        self.assertEqual(len(self.writes("documentUpdate")), 1)

    def test_ready_and_every_refresh_plan_after_storing_the_list_and_a_plan_failure_keeps_it(self):
        proj = Path(tempfile.mkdtemp()) / "p"; (proj / "results").mkdir(parents=True); stored = proj / "results" / "ready.json"
        (proj / "linear.json").write_text(json.dumps({"feature": "ENG-7"})); order, said, out = [], [], io.StringIO()
        plan = mock.Mock(side_effect=lambda f: order.append(("plan", f, stored.exists(), out.getvalue().splitlines())))
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", "k"), (fc.fc_core, "project_dir", mock.Mock(return_value=proj)), (fc.fc_core, "say", said.append), (sys, "stdout", out),
                                 (fc.fc_linear, "linear_mark_ready", lambda f, marked=None: order.append(("mark", f)) or [{"id": "ENG-3", "title": "A"}]), (fc.fc_linear, "linear_plan", plan)):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)
        ready = lambda: fc.fc_linear.cmd_ready(SimpleNamespace(repo=".", project="p"))
        ready(); stored.unlink(); fc.fc_linear.refresh_ready(proj)
        self.assertEqual(order, [("mark", "ENG-7"), ("plan", "ENG-7", True, ["can start now: ENG-3 A"])] * 2)
        plan.side_effect = RuntimeError("x"); stored.unlink()
        with self.assertRaises(SystemExit) as e:
            ready()
        self.assertEqual((e.exception.code, stored.exists()), ("ready: x", True))
        plan.side_effect = RuntimeError("x" * 300); stored.unlink(); fc.fc_linear.refresh_ready(proj, "ENG-9")
        self.assertEqual((said, stored.exists(), plan.call_args), (["linear plan: " + "x" * 200], True, mock.call("ENG-9")))


class PlanStoredNewline(unittest.TestCase):
    setUp, gql, writes, flat = DeliveryPlan.setUp, DeliveryPlan.gql, DeliveryPlan.writes, DeliveryPlan.__dict__["flat"]
    DATA = {h: f"{h[3:]} now." for h in fc_plan.PLAN_SECTIONS[:4]}

    def plan(self, sections, content):
        """Runs linear_plan on a feature map whose plan Linear stores as content; returns the names of the writes it sent."""
        self.doc = {"id": "d-1", "title": "NEB-7: delivery plan", "content": content, "url": "u/d-1"}
        self.tree = DeliveryPlan.node("NEB-7", labels=["Feature"], docs=[self.doc], kids=[DeliveryPlan.node("NEB-8")])
        self.sections.return_value, start = sections, len(self.sent)
        fc.fc_linear.linear_plan("NEB-7")
        return [k for k, _ in self.sent[start:] if k in DeliveryPlan.WRITES]

    def stored(self, data):  # every section in place, as Linear keeps it: no final newline
        return "\n\n".join(f"{h}\n\n{data.get(h, 'Kept ' + h[3:] + '.')}" for h in fc_plan.PLAN_SECTIONS)

    def test_a_current_plan_stored_without_its_final_newline_gets_no_write(self):
        self.assertEqual(self.plan(self.DATA, self.stored(self.DATA)), [])
        self.assertEqual(self.plan({"## Start today": self.DATA["## Start today"]}, self.stored(self.DATA)), [])

    def test_a_changed_section_is_written_once_and_its_stored_copy_is_not_rewritten(self):
        old, sections = self.stored(self.DATA), {**self.DATA, "## Waves": "Waves changed."}
        self.assertEqual(self.plan(sections, old), ["documentUpdate"])
        new = fc_plan.replace_section(old, "## Waves", "Waves changed.")
        self.assertIn(new, self.writes("documentUpdate")[0])
        self.assertTrue("Waves changed." in new and all(f"Kept {h[3:]}." in new for h in fc_plan.PLAN_SECTIONS[4:]))
        self.assertEqual(self.plan(sections, new.rstrip("\n")), [])  # Linear dropped the final newline of what was sent
        self.assertEqual(self.plan(sections, new), [])


class FeatureAfterLink(unittest.TestCase):
    MAKE = "mutation($a: String!, $b: String!) { issueRelationCreate(input: {issueId: $a, relatedIssueId: $b, type: blocks}) { success } }"

    def setUp(self):
        self.root, self.said, self.calls, self.blockers = Path(tempfile.mkdtemp()), [], [], {"ENG-1": ["ENG-5"]}
        self.proj, base, bare = self.root / "p", self.root / "base", self.root / "bare"
        for d, link in ((self.proj, {"feature": "ENG-1"}), (base, {"feature": "ENG-9"}), (bare, {})):
            d.mkdir(); (d / "linear.json").write_text(json.dumps(link))
        self.projects = mock.Mock(return_value={"base": (self.root, base), "bare": (self.root, bare)})
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", "k"), (fc.fc_linear, "linear_gql", self.gql), (fc.fc_core, "say", self.said.append),
                                 (fc.fc_core, "all_projects", self.projects)):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)

    def gql(self, query, variables):
        """Answers every read with the union of LINEAR_ISSUE and LINEAR_BLOCKERS, keyed by identifier or node id; a link it makes shows up after."""
        self.calls.append((query, variables))
        if "mutation" in query:
            self.blockers[variables["b"].removeprefix("id-")].append(variables["a"].removeprefix("id-"))
            return {"issueRelationCreate": {"success": True}}
        ident = variables["id"].removeprefix("id-")
        rels = [{"id": f"r-{b}", "type": "blocks", "issue": {"id": f"id-{b}", "identifier": b}} for b in self.blockers.get(ident, [])]
        rels.append({"id": "r-rel", "type": "related", "issue": {"id": "id-ENG-9", "identifier": "ENG-9"}})  # related is not blocked by
        return {"issue": {"id": f"id-{ident}", "identifier": ident, "state": {"name": "Todo", "type": "unstarted"}, "team": {"states": {"nodes": []}},
                          "parent": None, "children": {"nodes": []}, "inverseRelations": {"nodes": rels}}}

    def link(self, verify, times=1):
        (self.proj / "verify.json").write_text(json.dumps(verify))
        self.calls.clear(); self.said.clear()
        for _ in range(times):
            fc.fc_linear.linear_feature_after(self.root, self.proj)
        return [c for c in self.calls if "mutation" in c[0]]

    def test_adds_a_missing_link_once_and_keeps_other_blockers(self):
        for verify in ({"after": "base"}, {"review_base": "compose/base"}):
            self.blockers["ENG-1"] = ["ENG-5"]
            self.assertEqual(self.link(verify, times=2), [(self.MAKE, {"a": "id-ENG-9", "b": "id-ENG-1"})])
            self.assertEqual(self.said, ["linear ENG-1 blocked by ENG-9"])
            self.projects.assert_called_with(self.root)
        self.assertEqual(self.link({"after": "base"}), [])  # already blocked by ENG-9: no mutation, ENG-5 kept

    def test_sync_from_linear_links_after_refreshing_and_stdin_does_not(self):
        data = {"feature": {"id": "ENG-1", "title": "F"}, "issues": [issue("ENG-3", "A", block(id="001", test="t"))]}
        for stdin in (True, False):
            calls = mock.Mock()
            with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(sys, "stdin", io.StringIO(json.dumps(data))), \
                    mock.patch.object(fc.fc_linear, "linear_sync_payload", return_value=data), mock.patch("sys.stdout", io.StringIO()), \
                    mock.patch.object(fc.fc_linear, "refresh_ready", calls.refresh_ready), mock.patch.object(fc.fc_linear, "linear_feature_after", calls.after):
                fc.fc_linear.cmd_sync(SimpleNamespace(stdin=stdin, repo=str(self.root / "p" / "..")))
            self.assertEqual(calls.mock_calls[-1:], [] if stdin else [mock.call.after(self.root.resolve(), self.proj)])  # last: after refresh_ready


class ReadyQueries(unittest.TestCase):
    """The Ready and plan reads are flat and paged (a root, a page of children, a page of grandchildren, a page of documents), so
    each costs Linear a few hundred complexity points: the nested tree they replaced cost millions, and one reconcile ran through
    the hour's budget."""
    QUERIES = ("LINEAR_READY_ROOT", "LINEAR_READY_CHILDREN", "LINEAR_READY_GRANDCHILDREN", "LINEAR_PROJECT_DOCS", "LINEAR_DOCUMENT")
    PAGES = ("LINEAR_READY_CHILDREN", "LINEAR_READY_GRANDCHILDREN", "LINEAR_PROJECT_DOCS")

    def query(self, name):
        return getattr(fc.fc_linear, name)

    def test_braces_balance_and_no_prefix_closes_more_than_it_opens(self):
        for name in self.QUERIES + ("READY_NODE",):
            depth = 0
            for i, ch in enumerate(self.query(name)):
                depth += {"{": 1, "}": -1}.get(ch, 0)
                self.assertGreaterEqual(depth, 0, f"{name} closes more than it opens at {i}")
            self.assertEqual(depth, 0, name)

    def test_every_connection_is_bounded_and_the_pages_page(self):
        for name in self.QUERIES:
            text = self.query(name)
            for m in re.finditer(r"(\w+)(\([^{]*?\))?\s*\{\s*(?:pageInfo \{[^}]*\}\s*)?nodes\b", text):
                first = re.search(r"\bfirst: (\d+)", m.group(2) or "")
                self.assertTrue(first and int(first.group(1)) <= 50, f"{name}: {m.group(1)} asks for an unbounded or too large page")
            if name in self.PAGES:
                self.assertTrue(all(x in text for x in ("$after: String", "after: $after", "pageInfo { hasNextPage endCursor }")), name)
            else:
                self.assertNotIn("$after", text)

    def test_the_root_reads_the_issue_its_parent_and_the_team_label_and_no_children(self):
        root = self.query("LINEAR_READY_ROOT")
        self.assertNotIn("children", root)
        self.assertNotIn("ReadyNode", root)
        self.assertIn('team { labels(first: 5, filter: { or: [{ name: { eqIgnoreCase: "Ready" } }, { name: { eqIgnoreCase: $qa } }] }) { nodes { id name } } }', root)
        self.assertRegex(root, r"parent \{ id identifier title url description project \{ id \} labels\(first: 10\)")
        self.assertTrue(self.query("LINEAR_READY_CHILDREN").endswith(fc.fc_linear.READY_NODE))
        self.assertTrue(self.query("LINEAR_READY_GRANDCHILDREN").endswith(fc.fc_linear.READY_NODE))
        self.assertIn("filter: { parent: { parent: { id: { eq: $id } } } }", self.query("LINEAR_READY_GRANDCHILDREN"))
        self.assertNotIn("children", fc.fc_linear.READY_NODE)

    @classmethod
    def cost(cls, text):
        """An upper bound on Linear's complexity for a query: a field costs 1, and a block under a field asking `first: N` counts
        N times. Arguments (filters hold braces of their own) become a multiplier mark; a fragment spread is inlined."""
        frag = re.search(r"fragment \w+ on \w+ \{(.*)\}\s*$", text, re.S)
        if frag:
            text = text[:frag.start()].replace("...ReadyNode", frag.group(1))
        text = re.sub(r"\(([^()]*)\)", lambda m: " @%s " % (re.search(r"first: (\d+)", m.group(1)) or [None, 1])[1] if "first:" in m.group(1) else " ", text)
        tokens = re.findall(r"\{|\}|@\d+|[^\s{}]+", text)
        def block(i):
            total, mult = 0, 1
            while tokens[i] != "}":
                if tokens[i].startswith("@"):
                    mult, i = int(tokens[i][1:]), i + 1
                elif tokens[i] == "{":
                    sub, i = block(i + 1)
                    total, mult = total + mult * sub, 1
                else:
                    total, i = total + 1, i + 1
            return total, i + 1
        return block(tokens.index("{") + 1)[0]

    def test_the_estimated_cost_of_each_read_stays_far_under_a_tree(self):
        self.assertEqual(self.cost("query { issue { id labels(first: 10) { nodes { id name } } } }"), 1 + 1 + 1 + 10 * 3)
        ceilings = {"LINEAR_READY_ROOT": 2000, "LINEAR_READY_CHILDREN": 50000, "LINEAR_READY_GRANDCHILDREN": 50000, "LINEAR_PROJECT_DOCS": 500, "LINEAR_DOCUMENT": 10}
        for name, ceiling in ceilings.items():
            self.assertLessEqual(self.cost(self.query(name)), ceiling, name)


class EvidenceBrief(unittest.TestCase):
    """The CLI-owned Evidence section after the compose block is not part of the implementer's brief."""
    setUp, sync = Sync.setUp, Sync.sync
    SECTION = "\n## Evidence\n\nVerdict: not judged\n\n| id | at | detail |\n|---|---|---|\n| abc123 | 2026-10-21 10:00 | a |\n"
    BRIEF = "## Goal\nDo it.\n\n## Acceptance criteria\n- works"

    def task(self, desc):
        return self.sync([issue("ENG-3", "First", desc)])[0]

    def test_the_section_and_its_table_are_cut_from_the_body_and_the_other_fields_stay(self):
        meta = self.task(block(id="001", files="a.go", protected="a_test.go", test="go test") + self.SECTION)
        self.assertEqual(meta["body"], self.BRIEF)
        self.assertEqual((meta["id"], meta["files"], meta["protected"], meta["test"]), ("001", ["a.go"], ["a_test.go"], "go test"))
        self.assertEqual(self.task(block(id="001", test="t"))["body"], self.BRIEF)  # no section: as before

    def test_trailing_blanks_still_cut_but_a_mention_or_a_longer_heading_does_not(self):
        self.assertEqual(self.task(block(id="001", test="t") + self.SECTION.replace("## Evidence", "## Evidence \t"))["body"], self.BRIEF)
        for line in ("See ## Evidence below", "### Evidence", "## Evidence log", " ## Evidence"):
            desc = block(id="001", test="t") + f"\nNote:\n{line}\nmore\n"
            self.assertEqual(self.task(desc)["body"], self.BRIEF + f"\nNote:\n{line}\nmore", line)


class RoutePin(unittest.TestCase):
    """A task may pin its workflow with `route:`; the Route section the CLI writes into a description is never part of the brief."""
    ROUTE = "## Route\n\n* workflow: test-first\n### Why\n* depth: STANDARD"

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "feat"
        self.proj.mkdir()
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')

    def task(self, desc):
        return fc.fc_tasks.task_from_issue(issue("ENG-3", "T", desc))

    def test_route_text_ends_at_the_next_section_or_the_block(self):
        fence = "```compose\nid: 001\ntest: t\n```\n"
        self.assertEqual(fc.fc_tasks.route_text(f"## Goal\nDo it.\n\n{self.ROUTE}\n\n\n{fence}"), self.ROUTE)
        self.assertEqual(fc.fc_tasks.route_text(f"## Goal\nDo it.\n\n{self.ROUTE}\n\n## Acceptance criteria\n- works\n"), self.ROUTE)
        for desc in (block(id="001", test="t"), "## Routes\n* workflow: test-first\n\n" + fence, "### Route\n* workflow: test-first\n"):
            self.assertEqual(fc.fc_tasks.route_text(desc), "", desc)

    def test_the_body_leaves_the_route_section_out(self):
        plain = self.task(block(id="001", test="t"))["body"]
        above_block = block(id="001", test="t").replace("\n\n```compose", f"\n\n{self.ROUTE}\n\n```compose")
        between = block(id="001", test="t").replace("## Acceptance", f"{self.ROUTE}\n\n\n## Acceptance")
        first = f"{self.ROUTE}\n\n" + block(id="001", test="t")
        for desc in (above_block, between, first):
            self.assertIn(self.ROUTE, desc)
            self.assertEqual(self.task(desc)["body"], plain, desc)

    def test_a_valid_pin_is_kept_and_no_pin_means_no_route_key(self):
        for workflow in fc.fc_tasks.WORKFLOWS:
            self.assertEqual(self.task(block(id="001", test="t", route=workflow))["route"], workflow)
        self.assertNotIn("route", self.task(block(id="001", test="t")))
        tasks = fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""},
                                                   "issues": [issue("ENG-3", "T", block(id="001", test="t", route="implement-then-test"))]})
        self.assertEqual(tasks[0]["route"], "implement-then-test")

    def test_a_check_only_pin_is_kept_through_sync_and_stored(self):
        self.assertEqual(self.task(block(id="001", test="t", route="check-only"))["route"], "check-only")
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""},
                                           "issues": [issue("ENG-3", "T", block(id="001", test="t", route="check-only"))]})
        self.assertEqual(fc.fc_tasks.load_tasks(self.proj)[0]["route"], "check-only")
        self.assertEqual(json.loads((self.proj / "results" / "tasks.json").read_text())["tasks"][0]["route"], "check-only")

    def test_sync_exits_on_a_route_that_is_not_a_workflow(self):
        for value in ("Test-First", "TEST_FIRST", "DEEP", "quick", "check_only", "Check-Only"):
            with self.assertRaises(SystemExit) as e:
                fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""},
                                                   "issues": [issue("ENG-7", "T", block(id="001", test="t", route=value))]})
            self.assertEqual(e.exception.code,
                             f"ENG-7: route must be test-first, implement-then-test, fix-then-regression-test or check-only, not {value}")


class BlockedByOrder(unittest.TestCase):
    def test_new_blockers_are_created_before_old_ones_are_deleted(self):
        calls = []
        def gql(query, variables):
            calls.append("delete" if "issueRelationDelete" in query else "create" if "issueRelationCreate" in query else "read")
            return {"issue": {"inverseRelations": {"nodes": [{"id": "r1", "type": "blocks", "issue": {"id": "u5", "identifier": "ENG-5"}}]}}}
        with mock.patch.object(fc.fc_linear, "linear_gql", gql), mock.patch.object(fc.fc_linear, "linear_issue", lambda i: {"id": "u-" + i}):
            fc.fc_linear.linear_blocked_by({"id": "u12"}, ["ENG-9"])
        self.assertEqual(calls, ["read", "create", "delete"])  # a failed create leaves the old blocker in place


class OpenQuestions(unittest.TestCase):
    def test_open_questions_reads_star_bullets_and_treats_none_as_empty(self):
        self.assertEqual(fc.fc_linear.open_questions("## Open questions\n\n* a\n- b\n\n## Notes\n\nx"), ["a", "b"])
        self.assertEqual(fc.fc_linear.open_questions("## Open questions\n\nNone.\n"), [])
        self.assertEqual(fc.fc_linear.open_questions(""), [])

    def test_open_questions_reads_only_the_h2_section_and_its_h3_children(self):
        self.assertEqual(fc.fc_linear.open_questions("## Notes\n\n### Open questions\n\n- mine\n"), [])
        self.assertEqual(fc.fc_linear.open_questions("## Open questions:\n\n- a\n\n### Detail\n\n- b\n\n## After\n\n- c\n"), ["a", "b"])
