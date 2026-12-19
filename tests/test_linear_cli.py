import hermetic  # first: no test sees the real home
import http.client, importlib.machinery, importlib.util, io, json, os, socket, subprocess, tempfile, threading, time, unittest, urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import sys
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)

KEY = "lin_api_SECRET_do_not_print"
STATES = [{"id": f"s-{n}", "name": n, "type": t} for n, t in
          (("Todo", "unstarted"), ("In Progress", "started"), ("In Review", "started"), ("Done", "completed"))]


class FakeLinear:
    """Linear's GraphQL API in memory: feature ENG-1 > story ENG-2 > tasks ENG-3, ENG-4."""
    def __init__(self):
        self.state = {"ENG-1": "Todo", "ENG-2": "Todo", "ENG-3": "Todo", "ENG-4": "Todo"}
        self.parent = {"ENG-2": "ENG-1", "ENG-3": "ENG-2", "ENG-4": "ENG-2"}
        self.comments, self.calls = [], 0
        self.lag, self.before = False, None  # lag: the first read after a move still shows the states from before it

    def node(self, i, seen=None):
        name = (seen or self.state)[i]
        return {"name": name, "type": next(s["type"] for s in STATES if s["name"] == name)}

    def __call__(self, query, variables):
        self.calls += 1
        if "issueUpdate" in query:
            self.before = dict(self.state) if self.lag else None
            self.state[variables["id"]] = next(s["name"] for s in STATES if s["id"] == variables["s"])
            return {"issueUpdate": {"success": True}}
        if "commentCreate" in query:
            self.comments.append((variables["id"], variables["b"]))
            return {"commentCreate": {"success": True}}
        i, seen, self.before = variables["id"], self.before, None
        return {"issue": {"id": i, "identifier": i, "state": self.node(i, seen), "team": {"states": {"nodes": STATES}},
                          "parent": {"identifier": self.parent[i]} if i in self.parent else None,
                          "children": {"nodes": [{"identifier": c, "state": self.node(c, seen)} for c, p in self.parent.items() if p == i]}}}


class LinearKey(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.cfg, self.auth = root / "config.json", root / "auth.json"
        self.cfg.write_text(json.dumps({"workspace": "work", "workspaces": {"work": {}}}))
        self.auth.write_text(json.dumps({"workspaces": {"work": {"openrouter": "sk-or-x"}}}))
        for p in (mock.patch.object(fc.fc_config, "CONFIG_PATH", self.cfg), mock.patch.object(fc.fc_config, "AUTH_PATH", self.auth),
                  mock.patch.object(fc.fc_config, "ENV_FILE", root / ".env")):
            p.start(); self.addCleanup(p.stop)

    def workspace(self, *args, stdin=""):
        a = SimpleNamespace(name=args[0] if args else None, target=args[1] if len(args) > 1 else None, linear="--linear" in args)
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(stdin)), redirect_stdout(out):
            fc.fc_config.cmd_workspace(a)
        return out.getvalue()

    def test_the_key_comes_from_stdin_is_stored_per_workspace_and_never_printed(self):
        out = self.workspace("key", "work", "--linear", stdin=KEY + "\n")
        self.assertEqual(json.loads(self.auth.read_text())["workspaces"]["work"]["linear"], KEY)
        self.assertNotIn(KEY, out + self.cfg.read_text())
        listing = self.workspace()
        self.assertIn("linear key set", listing); self.assertNotIn(KEY, listing)

class LinearStates(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp())
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1"}))
        self.lin = FakeLinear()
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", KEY), (fc.fc_linear, "linear_gql", self.lin), (fc.fc_core, "say", lambda m: None),
                           (fc.fc_core, "sh", lambda *a, **k: subprocess.CompletedProcess([], 0, "", "")), (fc.fc_core, "checkout", lambda p: None)):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)
        fc.fc_linear._linear_warned.clear()

    def result(self, status="passed", log=None):
        return {"status": status, "branch": "fast/p/001", "attempts": 2, "cost": 0.0123, "model": "pi:x/glm", "log": log or []}

    def test_the_state_table_runs_from_cli_events(self):
        self.lin.lag = True  # each roll-up reads right after its own move
        fc.fc_linear.linear_event(self.proj, {"linear": "ENG-3"}, "dispatched")
        self.assertEqual([self.lin.state[i] for i in ("ENG-3", "ENG-2", "ENG-1")], ["In Progress"] * 3)
        fc.fc_linear.linear_event(self.proj, {"linear": "ENG-3"}, "passed", self.result())
        self.assertEqual((self.lin.state["ENG-3"], self.lin.state["ENG-2"]), ("In Review", "In Progress"))  # ENG-4 not started
        fc.fc_linear.linear_event(self.proj, {"linear": "ENG-4"}, "dispatched")
        fc.fc_linear.linear_event(self.proj, {"linear": "ENG-4"}, "passed", self.result())
        self.assertEqual(self.lin.state["ENG-2"], "In Review")
        self.assertEqual(self.lin.state["ENG-1"], "In Progress")  # every story In Review, but verify has not passed
        fc.fc_linear.linear_reconcile(self.proj, verified=True)
        self.assertEqual(self.lin.state["ENG-1"], "In Review")
        self.assertIn("fast/p/001", self.lin.comments[0][1]); self.assertIn("2 attempt(s)", self.lin.comments[0][1])
        self.assertIn("$0.0123", self.lin.comments[0][1]); self.assertIn("pi:x/glm", self.lin.comments[0][1])

    def test_a_story_a_task_event_left_behind_rolls_up_after_the_run_and_at_verify_pass(self):
        """A task event rolls up from the one read after its own move, which can miss (parallel tasks, a read behind the
        write): every task In Review, the story and the feature still In Progress, as the event left them."""
        self.lin.lag = True
        self.lin.state.update({"ENG-1": "In Progress", "ENG-2": "In Progress", "ENG-3": "In Review", "ENG-4": "In Review"})
        (self.proj / "results").mkdir()
        passed = lambda repo, proj, meta, attempts: {"id": meta["id"], "title": "t", "status": "passed", "attempts": 1, "seconds": 0.0, "cost": 0.0, "branch": "-"}
        with mock.patch.object(fc.fc_implement, "run_task", passed), mock.patch.object(fc.fc_run, "preflight", lambda m: None), mock.patch.object(fc.fc_run, "move_behind_stack"), \
                mock.patch.object(fc.fc_herdr, "herdr_space", lambda p: None), mock.patch.object(fc.fc_run, "triage", lambda *x: None), \
                redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            fc.fc_run.run_tasks(Path("."), self.proj, [{"id": "004", "model": "pi:x/glm", "linear": "ENG-4"}],
                                SimpleNamespace(trunk="main", parallel=1, attempts=1, no_stack=True))
        self.assertEqual((self.lin.state["ENG-2"], self.lin.state["ENG-1"]), ("In Review", "In Progress"))  # verify has not passed
        self.lin.state["ENG-2"] = "In Progress"
        fc.fc_linear.linear_reconcile(self.proj, verified=True)
        self.assertEqual((self.lin.state["ENG-2"], self.lin.state["ENG-1"]), ("In Review", "In Review"))

    def test_a_failure_stays_in_progress_with_its_cause(self):
        fc.fc_linear.linear_event(self.proj, {"linear": "ENG-3"}, "failed",
                        self.result("failed", [{"test_output": "ok a\nFAIL TestScore: got 1 want 2"}]))
        self.assertEqual(self.lin.state["ENG-3"], "In Progress")
        self.assertIn("FAIL TestScore: got 1 want 2", self.lin.comments[0][1])

    def test_no_key_skips_once_with_how_to_set_it(self):
        said = []
        with mock.patch.object(fc.fc_config, "LINEAR_KEY", None), mock.patch.object(fc.fc_core, "say", said.append):
            fc.fc_linear.linear_event(self.proj, {"linear": "ENG-3"}, "dispatched")
            fc.fc_linear.linear_event(self.proj, {"linear": "ENG-4"}, "dispatched")
        self.assertEqual(self.lin.calls, 0)
        self.assertEqual(len(said), 1); self.assertIn("--linear", said[0])

    def test_a_linear_outage_never_stops_the_run(self):
        said = []
        with mock.patch.object(fc.fc_linear, "linear_gql", side_effect=OSError("connection refused")), mock.patch.object(fc.fc_core, "say", said.append):
            fc.fc_linear.linear_event(self.proj, {"linear": "ENG-3"}, "passed", self.result())
            fc.fc_linear.linear_reconcile(self.proj, verified=True)
        self.assertTrue(any("update failed" in s for s in said))

    def test_untracked_tasks_leave_linear_alone(self):
        fc.fc_linear.linear_event(self.proj, {}, "dispatched")
        self.assertEqual(self.lin.calls, 0)

    def done(self, only):
        (self.proj / "results").mkdir(exist_ok=True)
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"tasks": [{"id": "003", "title": "a", "linear": "ENG-3"},
                                                                                {"id": "004", "title": "b", "linear": "ENG-4"}]}))
        with redirect_stdout(io.StringIO()), mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj):
            fc.fc_status.cmd_done(SimpleNamespace(repo=str(self.proj), only=only, note="finished by hand in the lead's tab"))

    def test_done_by_hand_moves_the_task_in_review_and_rolls_up(self):
        self.done("003")
        self.assertEqual([self.lin.state[i] for i in ("ENG-3", "ENG-2", "ENG-1")], ["In Review", "In Progress", "In Progress"])
        self.assertIn("finished by hand in the lead's tab", self.lin.comments[0][1])
        self.done("004")
        self.assertEqual([self.lin.state[i] for i in ("ENG-4", "ENG-2", "ENG-1")], ["In Review", "In Review", "In Progress"])

    def test_done_by_hand_records_in_review_in_the_stored_tasks_before_the_next_sync(self):
        (self.proj / "results").mkdir(exist_ok=True)
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": "003", "title": "a", "linear": "ENG-3", "linear_state": "Todo"}, {"id": "004", "title": "b", "linear": "ENG-4", "linear_state": "Todo"}]}))
        with redirect_stdout(io.StringIO()), mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj):
            fc.fc_status.cmd_done(SimpleNamespace(repo=str(self.proj), only="003", note="by hand"))
        self.assertEqual([m["linear_state"] for m in fc.fc_tasks.linear_cache(self.proj)["tasks"]], ["In Review", "Todo"])

    def test_done_by_hand_without_a_key_leaves_the_stored_state_alone(self):
        (self.proj / "results").mkdir(exist_ok=True)
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"tasks": [{"id": "003", "title": "a", "linear": "ENG-3", "linear_state": "Todo"}]}))
        with redirect_stdout(io.StringIO()), mock.patch.object(fc.fc_config, "LINEAR_KEY", None), mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj):
            fc.fc_status.cmd_done(SimpleNamespace(repo=str(self.proj), only="003", note="by hand"))
        self.assertEqual(fc.fc_tasks.linear_cache(self.proj)["tasks"][0]["linear_state"], "Todo")

    def test_done_by_hand_closes_the_pi_pane_its_earlier_attempts_left(self):
        with mock.patch.object(fc.fc_fleet, "close_task") as close:
            self.done("003,004")
        self.assertEqual([c.args[1] for c in close.call_args_list], ["003", "004"])

    def test_done_by_hand_ends_the_design_builder_that_never_reported_done(self):
        """#479: `compose done` on a design task exited 0 and wrote no report, so its builder stayed `working` and `crew stop` refused."""
        crew = self.proj / "results" / "crew"
        crew.mkdir(parents=True)
        name = fc.fc_herdr.agent_name(self.proj.name, "design-003")
        (crew / f"{name}.json").write_text(json.dumps({"name": name, "role": "design-003", "tab": "t1"}))
        fc.fc_crew.write_report(self.proj, name, "working", "design ready: C5 chips")
        with mock.patch.object(fc.fc_crew, "close_after_turn") as close, mock.patch.object(fc.fc_crew, "crew_attention"):
            self.done("003")
            self.done("003")  # run again: the builder is already done, and says nothing twice
            self.done("004")  # a task with no builder of its own
        last = fc.fc_crew.crew_reports(self.proj, name)
        self.assertEqual([r["state"] for r in last], ["working", "done"])
        self.assertEqual(last[-1]["message"], "task 003 accepted by hand: finished by hand in the lead's tab")
        close.assert_called_once_with(self.proj, name)
        self.assertEqual(list(crew.glob("*.status")), [crew / f"{name}.status"])

class SyncFromLinear(unittest.TestCase):
    """Feature ENG-1 > stories ENG-2, ENG-3 > tasks; ENG-2 has 3 tasks served 2 per page."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp())
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1"}))
        self.queries = []
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", KEY), (fc.fc_linear, "linear_gql", self.gql), (fc.fc_core, "say", lambda m: None)):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)

    def node(self, i, parent, blocked=()):
        task = parent in ("ENG-2", "ENG-22")
        desc = f"brief {i}\n\n```compose\nid: 00{i[-1]}\ntest: t\n```" if task else f"text {i}"
        return {"identifier": i, "title": f"T{i}", "description": desc, "state": {"name": "Todo"}, "parent": {"identifier": parent} if parent else None,
                "labels": {"nodes": [{"name": "Task" if task else "Story"}] if parent else []},
                "inverseRelations": {"nodes": [{"type": "blocks", "issue": {"identifier": b, "state": {"name": state}, "labels": {"nodes": [{"name": l} for l in labels]}}}
                                               for b, state, labels in blocked] + [{"type": "related", "issue": {"identifier": "ENG-99"}}]}}

    def gql(self, query, variables):
        self.queries.append(query)
        kids = {"ENG-1": ["ENG-2", "ENG-3"], "ENG-2": ["ENG-4", "ENG-5", "ENG-6"], "ENG-3": [],
                "ENG-20": ["ENG-21"], "ENG-30": ["ENG-1"], "ENG-21": ["ENG-22"], "ENG-22": ["ENG-23"]}  # ENG-20: a design-system epic > feature > story > task
        if "children" not in query:
            return {"issue": self.node("ENG-1", None)}
        ids, after = kids[variables["id"]], variables["after"]
        start = int(after) if after else 0
        chunk = ids[start:start + 2] if variables["id"] == "ENG-2" else ids
        blocked = {"ENG-5": [("ENG-4", "Todo", [])], "ENG-6": [("ENG-90", "In Review", ["Design"]), ("ENG-91", "In Progress", ["Design"])]}
        nodes = [self.node(i, variables["id"], blocked.get(i, ())) for i in chunk]
        more = start + len(chunk) < len(ids)
        return {"issue": {"children": {"pageInfo": {"hasNextPage": more, "endCursor": str(start + 2)}, "nodes": nodes}}}

    def sync(self, stdin=False):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj):
            fc.fc_linear.cmd_sync(SimpleNamespace(stdin=stdin, repo=str(self.proj)))
        return out.getvalue()

    def fails(self, gql=None):
        """The exit text of a sync from Linear, with linear_gql answering by `gql` when given; it never holds the key."""
        err = io.StringIO()
        with redirect_stderr(err), mock.patch.object(fc.fc_linear, "linear_gql", gql or self.gql), self.assertRaises(SystemExit) as e:
            self.sync()
        code = e.exception.code
        text = (code if isinstance(code, str) else "") + err.getvalue()
        self.assertEqual(1 if isinstance(code, str) else code, 1); self.assertNotIn(KEY, text)
        return text

    def test_payload_is_the_stdin_shape_with_every_page(self):
        data = fc.fc_linear.linear_sync_payload(self.proj)
        self.assertEqual(data["feature"], {"id": "ENG-1", "title": "TENG-1", "description": "text ENG-1"})
        self.assertEqual([i["id"] for i in data["issues"]], ["ENG-2", "ENG-4", "ENG-5", "ENG-6", "ENG-3"])
        task = data["issues"][2]
        self.assertEqual((task["parentId"], task["status"], task["blockedBy"]), ("ENG-2", "Todo", [{"id": "ENG-4", "status": "Todo", "labels": []}]))
        self.assertEqual((task["labels"], data["issues"][0]["labels"]), (["Task"], ["Story"]))
        self.assertIn("```compose", task["description"])
        self.assertFalse(any(w in q for q in self.queries for w in ("mutation", KEY)))  # read-only

    def test_the_feature_keeps_the_epic_it_sits_under_so_a_go_on_the_epic_reaches_it(self):
        """#535: LINEAR_TREE_FIELDS fetched the feature's parent and the sync dropped it."""
        def gql(query, variables):
            got = self.gql(query, variables)
            if "children" not in query:
                got["issue"]["parent"] = {"identifier": "ENG-30"}
            return got
        with mock.patch.object(fc.fc_linear, "linear_gql", gql):
            self.assertEqual(fc.fc_linear.linear_sync_payload(self.proj)["feature"]["parentId"], "ENG-30")
            self.sync()
        self.assertEqual(fc.fc_tasks.linear_cache(self.proj)["feature"]["parentId"], "ENG-30")

    def test_sync_stores_the_tasks_with_their_blockers(self):
        self.assertIn("3 task(s) synced", self.sync())
        tasks = json.loads((self.proj / "results" / "tasks.json").read_text())["tasks"]
        self.assertEqual([(t["id"], t["after"], t["waits_on"]) for t in tasks],
                         [("004", "", []), ("005", "004", []), ("006", "", ["ENG-91 (In Progress)"])])  # a design at In Review is finished
        self.assertEqual(json.loads((self.proj / "results" / "tasks.json").read_text())["issues"]["ENG-5"]["labels"], ["Task"])

    def test_sync_in_a_listed_repo_keeps_its_own_tasks_and_names_the_others(self):
        repos = {"ENG-4": "acme/api", "ENG-5": "Acme/API", "ENG-6": "acme/web"}
        def gql(query, variables):
            got = self.gql(query, variables)
            for n in (got.get("issue") or {}).get("children", {}).get("nodes", []):
                if n["identifier"] in repos:
                    n["description"] = n["description"].replace("test: t", f"test: t\nrepo: {repos[n['identifier']]}")
            return got
        link = self.proj / ".compose" / "linear.json"
        link.parent.mkdir()
        named = (["004", "005"], "  elsewhere: 006 ENG-6 in acme/web\n")
        for recorded, origin, (kept, aside) in (({"repo": "acme/api", "listed": "https://linear.app/acme/project/p"}, "", named), ({}, "https://github.com/acme/api", named),
                                                ({}, "", (["004", "005", "006"], ""))):
            with self.subTest(recorded=recorded, origin=origin), mock.patch.object(fc.fc_linear, "linear_gql", gql), mock.patch.object(fc.fc_repos, "origin_url", return_value=origin):
                link.write_text(json.dumps({"project": "https://linear.app/acme/project/p", **recorded}))
                out = self.sync()
                self.assertEqual([t["id"] for t in json.loads((self.proj / "results" / "tasks.json").read_text())["tasks"]], kept)
                self.assertEqual("  elsewhere:" in out, bool(aside))
                self.assertIn(aside, out)

    def test_a_duplicate_issue_is_read_as_canceled_by_its_state_type_not_its_name(self):
        # #488: Linear files Duplicate (and Won't Do) under the canceled type; ENG-6 repeats task id 005 and is a Duplicate of ENG-5
        def gql(query, variables):
            got = self.gql(query, variables)
            for n in (got.get("issue") or {}).get("children", {}).get("nodes", []):
                if n["identifier"] == "ENG-6":
                    n["state"] = {"name": "Duplicate", "type": "canceled"}
                    n["description"] = n["description"].replace("id: 006", "id: 005")
                if n["identifier"] == "ENG-5":
                    n["inverseRelations"]["nodes"].append({"type": "blocks", "issue": {"identifier": "ENG-92", "state": {"name": "Won't Do", "type": "canceled"},
                                                                                     "labels": {"nodes": []}}})
            return got
        with mock.patch.object(fc.fc_linear, "linear_gql", gql):
            data = fc.fc_linear.linear_sync_payload(self.proj)
            self.assertIn("2 task(s) synced", self.sync())
        by_id = {i["id"]: i for i in data["issues"]}
        self.assertEqual(by_id["ENG-6"]["status"], "Canceled")
        self.assertEqual(by_id["ENG-5"]["blockedBy"][-1], {"id": "ENG-92", "status": "Canceled", "labels": []})
        tasks = json.loads((self.proj / "results" / "tasks.json").read_text())["tasks"]
        self.assertEqual([(t["id"], t["waits_on"]) for t in tasks], [("004", []), ("005", [])])  # the canceled blocker holds nothing
        self.assertTrue(any("state { name type }" in q for q in self.queries))

    def test_stories_scope_skips_other_stories_children(self):
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1", "stories": ["ENG-3"]}))
        self.assertEqual([i["id"] for i in fc.fc_linear.linear_sync_payload(self.proj)["issues"]], ["ENG-3"])

    def test_design_epic_tasks_are_read_with_the_features_tasks(self):
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1", "design_epic": "ENG-20"}))
        data = fc.fc_linear.linear_sync_payload(self.proj)
        self.assertEqual([i["id"] for i in data["issues"]], ["ENG-2", "ENG-4", "ENG-5", "ENG-6", "ENG-3", "ENG-21", "ENG-22", "ENG-23"])
        self.assertIn("4 task(s) synced", self.sync())
        self.assertEqual([t["linear"] for t in json.loads((self.proj / "results" / "tasks.json").read_text())["tasks"]],
                         ["ENG-23", "ENG-4", "ENG-5", "ENG-6"])

    def test_a_feature_under_the_design_epic_is_read_once(self):
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1", "design_epic": "ENG-30"}))
        ids = [i["id"] for i in fc.fc_linear.linear_sync_payload(self.proj)["issues"]]
        self.assertEqual(ids, ["ENG-2", "ENG-4", "ENG-5", "ENG-6", "ENG-3"])
        self.assertIn("3 task(s) synced", self.sync())

    def test_missing_feature_and_linear_failures_exit_and_store_nothing(self):
        self.assertIn("sync: Linear has no issue ENG-1", self.fails(lambda q, v: {"issue": None}))
        for err, first in ((RuntimeError("boom"), True), (OSError("boom"), False)):  # on the feature, or while paging its children
            def gql(q, v, err=err, first=first):
                if first or "children" in q:
                    raise err
                return self.gql(q, v)
            with self.subTest(err=repr(err)):
                self.assertIn(f"sync: Linear failed (boom); compose sync --stdin still works ({fc.fc_tasks.SYNC_SHAPE})", self.fails(gql))
        self.assertFalse((self.proj / "results" / "tasks.json").exists())

class BlockedByHelp(unittest.TestCase):
    def test_help_says_blocked_by_replaces_the_set_and_a_repeat_keeps_every_value(self):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["compose", "linear", "--help"]), redirect_stdout(out), self.assertRaises(SystemExit):
            fc.main()
        text = " ".join(out.getvalue().split())
        self.assertIn("WHOLE blocker set", text)
        self.assertIn("add a blocker and keep the rest", text)


class LinearErrors(unittest.TestCase):
    """linear_gql with urlopen faked: an HTTP error whose body holds Linear's `errors` gives the text a 200 reply gives."""
    def setUp(self):
        p = mock.patch.object(fc.fc_config, "LINEAR_KEY", KEY); p.start(); self.addCleanup(p.stop)

    def gql(self, reply):
        """urlopen raises `reply` when it is an exception, else answers with its bytes."""
        r = mock.MagicMock()
        r.__enter__.return_value = None if isinstance(reply, Exception) else io.BytesIO(reply)
        with mock.patch("urllib.request.urlopen", side_effect=reply if isinstance(reply, Exception) else None, return_value=r):
            return fc.fc_linear.linear_gql("query { viewer { id } }", {})

    def http(self, body, code=400):
        return urllib.error.HTTPError(fc.fc_linear.fc_linearapi.LINEAR_URL, code, "Bad Request", {}, io.BytesIO(body))

    def rejected(self, reply):
        with self.assertRaises(RuntimeError) as e:
            self.gql(reply)
        self.assertNotIn(KEY, str(e.exception))
        return str(e.exception)

    def test_an_http_error_with_json_errors_raises_linears_messages(self):
        self.assertEqual(self.rejected(self.http(b'{"errors": [{"message": "a"}, {"message": "b"}]}')), "a; b")

    def test_the_text_is_cut_to_300_and_is_what_a_200_reply_gives(self):
        cases = (([{"message": "x" * 200}, {"message": "y" * 200}], ("x" * 200 + "; " + "y" * 200)[:300]),
                 ([{"message": "Unknown field 'nope'"}, {"extensions": {}}], "Unknown field 'nope'; ?"))
        for errors, text in cases:
            with self.subTest(text=text[:20]):
                body = json.dumps({"errors": errors}).encode()
                self.assertEqual(self.rejected(self.http(body, 401)), text)
                self.assertEqual(self.rejected(body), text)

    def test_an_http_error_without_json_errors_is_raised_unchanged(self):
        for body, code in ((b"", 401), (b'{"data": null}', 400), (b'["errors"]', 400), (b"<html>no</html>", 404)):
            with self.subTest(body=body):
                err = self.http(body, code)
                with self.assertRaises(urllib.error.HTTPError) as e:
                    self.gql(err)
                self.assertIs(e.exception, err)
                self.assertNotIn(KEY, str(e.exception))

    def test_a_rate_limited_call_waits_as_long_as_linear_says_and_runs_again(self):
        limited = json.dumps({"errors": [{"message": "Rate limit exceeded", "extensions": {"code": "RATELIMITED"}}]}).encode()
        reset = str(int(time.time()) + 40)
        cases = (({"Retry-After": "7"}, 7), ({"X-RateLimit-Complexity-Reset": reset}, 40), ({"X-RateLimit-Complexity-Reset": reset + "000"}, 40), ({}, 10))
        for headers, wait in cases:
            with self.subTest(headers=headers):
                ok = mock.MagicMock(); ok.__enter__.return_value = io.BytesIO(b'{"data": {"viewer": {"id": "u1"}}}')
                err = urllib.error.HTTPError(fc.fc_linear.fc_linearapi.LINEAR_URL, 400, "Bad Request", headers, io.BytesIO(limited))
                with mock.patch("urllib.request.urlopen", side_effect=[err, ok]) as call, mock.patch("time.sleep") as nap, \
                        mock.patch("sys.stderr", io.StringIO()) as said:
                    self.assertEqual(fc.fc_linear.linear_gql("query { viewer { id } }", {}), {"viewer": {"id": "u1"}})
                self.assertEqual(call.call_count, 2)
                self.assertAlmostEqual(nap.call_args.args[0], wait, delta=2)
                self.assertIn(f"waiting {int(nap.call_args.args[0])}s", said.getvalue())

    def test_a_rate_limit_that_stays_or_names_a_wait_past_the_time_left_fails_with_the_time(self):
        body = json.dumps({"errors": [{"message": "Rate limit exceeded", "extensions": {"code": "RATELIMITED"}}]}).encode()
        for headers, tries in (({}, 4), ({"Retry-After": "250"}, 1)):  # the doubling pauses 10, 20, 40 fit in 120s, the 80 after them does not
            with self.subTest(headers=headers):
                errs = [urllib.error.HTTPError(fc.fc_linear.fc_linearapi.LINEAR_URL, 429, "Too Many Requests", headers, io.BytesIO(body)) for _ in range(tries)]
                now = [0.0]
                nap = lambda s: now.__setitem__(0, now[0] + s)
                with mock.patch("urllib.request.urlopen", side_effect=errs) as call, mock.patch("time.sleep", nap), mock.patch("time.monotonic", lambda: now[0]), \
                        mock.patch("sys.stderr", io.StringIO()):
                    with self.assertRaises(RuntimeError) as e:
                        fc.fc_linear.linear_gql("query { viewer { id } }", {})
                self.assertEqual(call.call_count, tries)
                self.assertLessEqual(now[0], fc.fc_linear.fc_linearapi.LINEAR_CALL_SECONDS)
                self.assertIn("Rate limit exceeded", str(e.exception)); self.assertIn("run it again then", str(e.exception))

    def reads(self, outcomes, query="query { viewer { id } }"):
        """linear_gql over `outcomes` (an exception is raised by urlopen, bytes are a 200 reply): (result or the error, urlopen calls, pauses, stderr)."""
        def answer(o):
            ok = mock.MagicMock()
            ok.__enter__.return_value = io.BytesIO(o)
            return ok
        seq = [o if isinstance(o, Exception) else answer(o) for o in outcomes]
        with mock.patch("urllib.request.urlopen", side_effect=seq) as call, mock.patch("time.sleep") as nap, mock.patch("sys.stderr", io.StringIO()) as said:
            try:
                got = fc.fc_linear.linear_gql(query, {})
            except Exception as e:  # noqa: BLE001
                got = e
        return got, call.call_count, [c.args[0] for c in nap.call_args_list], said.getvalue()

    GOOD = b'{"data": {"viewer": {"id": "u1"}}}'

    def test_a_read_that_times_out_once_is_run_again_and_the_job_goes_on(self):
        """#470: one `The read operation timed out` while verify recorded a route ended 17 minutes of verify with FAIL."""
        for blip in (socket.timeout("The read operation timed out"), urllib.error.URLError(socket.timeout("timed out")), ConnectionResetError("reset"),
                     http.client.RemoteDisconnected("closed"), self.http(b"<html>502 Bad Gateway</html>", 502)):
            with self.subTest(blip=type(blip).__name__):
                got, calls, pauses, said = self.reads([blip, self.GOOD])
                self.assertEqual((got, calls, pauses), ({"viewer": {"id": "u1"}}, 2, [2]))
                self.assertIn("no answer to a read", said)
                self.assertIn("retry 1 of 3", said)

    def test_a_read_nothing_answers_waits_longer_each_time_then_fails_naming_that_nothing_was_refused(self):
        got, calls, pauses, said = self.reads([socket.timeout("The read operation timed out")] * 4)
        self.assertEqual((calls, pauses), (4, [2, 5, 15]))
        self.assertIsInstance(got, fc.fc_linear.fc_linearapi.LinearNoAnswer)
        self.assertEqual(str(got), "Linear did not answer a read (The read operation timed out) after 4 tries")
        self.assertTrue(str(got).startswith(fc.fc_linear.fc_linearapi.NO_ANSWER))

    def test_a_write_that_timed_out_is_never_run_again_since_it_may_have_landed(self):
        got, calls, pauses, said = self.reads([socket.timeout("The read operation timed out"), self.GOOD], query="mutation { x }")
        self.assertEqual((type(got), calls, pauses), (socket.timeout, 1, []))

    def test_an_answer_that_refuses_the_call_is_not_run_again(self):
        got, calls, pauses, _ = self.reads([self.http(b'{"errors": [{"message": "no such field"}]}', 400), self.GOOD])
        self.assertEqual((str(got), calls, pauses), ("no such field", 1, []))
        got, calls, pauses, _ = self.reads([self.http(b"", 401), self.GOOD])
        self.assertEqual((type(got), calls, pauses), (urllib.error.HTTPError, 1, []))

    def test_the_retries_stay_inside_the_time_one_call_may_take(self):
        now = [0.0]
        nap = lambda s: now.__setitem__(0, now[0] + s)
        with mock.patch("urllib.request.urlopen", side_effect=[socket.timeout("slow")] * 4) as call, mock.patch("time.sleep", nap), mock.patch("time.monotonic", lambda: now[0]), \
                mock.patch.object(fc.fc_linear.fc_linearapi, "LINEAR_CALL_SECONDS", 8), mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(fc.fc_linear.fc_linearapi.LinearNoAnswer):
                fc.fc_linear.linear_gql("query { viewer { id } }", {})
        self.assertEqual(call.call_count, 3)  # the pauses 2 and 5 fit in 8 seconds, the 15 after them does not

    def test_a_reply_that_never_ends_fails_naming_the_time_instead_of_hanging(self):
        stuck = threading.Event()
        self.addCleanup(stuck.set)
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **kw: stuck.wait(30)), mock.patch.object(fc.fc_linear.fc_linearapi, "LINEAR_CALL_SECONDS", 0.2):
            with self.assertRaises(RuntimeError) as e:
                fc.fc_linear.linear_gql("mutation { x }", {})
        self.assertIn("Linear gave no answer within 0.2s", str(e.exception))
        self.assertIn("read the issue before repeating it", str(e.exception))

class LinearUrl(unittest.TestCase):
    DEFAULT = "https://api.linear.app/graphql"

    def setUp(self):
        p = mock.patch.object(fc.fc_config, "LINEAR_KEY", KEY); p.start(); self.addCleanup(p.stop)

    def url(self, **env):
        r = mock.MagicMock(); r.__enter__.return_value = io.BytesIO(b'{"data": {}}')
        with mock.patch.dict(os.environ, env), mock.patch("urllib.request.urlopen", return_value=r) as op:
            fc.fc_linear.linear_gql("query { viewer { id } }", {})
        return op.call_args.args[0].full_url

    def test_the_variable_is_read_on_every_call_and_the_constant_stays(self):
        with mock.patch.dict(os.environ, {"LINEAR_URL": "http://127.0.0.1:1/a"}):
            self.assertEqual(self.url(), "http://127.0.0.1:1/a")
            os.environ["LINEAR_URL"] = "http://127.0.0.1:2/b"
            self.assertEqual(self.url(), "http://127.0.0.1:2/b")
            del os.environ["LINEAR_URL"]
            self.assertEqual(self.url(), self.DEFAULT)
        self.assertEqual(fc.fc_linear.fc_linearapi.LINEAR_URL, self.DEFAULT)


class LinearPace(unittest.TestCase):
    """The fleet pace of Linear calls (fc_linearapi.linear_pace, learned from the reply headers): full speed while over a tenth of
    the hour's requests and complexity remain, then the refill rate (Linear's bucket refills continuously, so the reset header
    slides and is no deadline), and a reserve never spent."""
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        p = mock.patch.dict(os.environ, {"COMPOSE_CONFIG": str(self.home / ".compose" / "config.json")}); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(fc.fc_config, "LINEAR_KEY", KEY); p.start(); self.addCleanup(p.stop)
        self.api = fc.fc_linear.fc_linearapi
        self.pace = self.api.fc_pace
        self.reset = time.time() + 1800

    def headers(self, requests=2000, complexity=2500000, cost=150, reset=None):
        reset = str(int((reset or self.reset) * 1000))  # Linear's reset headers are epoch milliseconds
        return {"X-RateLimit-Requests-Limit": "2500", "X-RateLimit-Requests-Remaining": str(requests), "X-RateLimit-Requests-Reset": reset,
                "X-RateLimit-Complexity-Limit": "3000000", "X-RateLimit-Complexity-Remaining": str(complexity), "X-RateLimit-Complexity-Reset": reset,
                "X-Complexity": str(cost)}

    def policy(self, **kw):
        self.api._learn(self.headers(**kw))
        with self.pace.state("linear") as s:
            return self.api.linear_pace(dict(s), time.time())

    def test_nothing_learned_or_over_a_tenth_of_both_left_is_full_speed(self):
        self.assertEqual(self.api.linear_pace({}, time.time()), (0, self.api.LINEAR_PACE_FLOOR))
        self.assertEqual(self.policy(), (0, self.api.LINEAR_PACE_FLOOR))
        with self.pace.state("linear") as s:
            self.assertEqual({k: v for k, v in s.items() if not k.endswith("_reset")},
                             {"cost": 150, "requests_limit": 2500, "requests_left": 2000, "complexity_limit": 3000000, "complexity_left": 2500000})
            self.assertAlmostEqual(s["requests_reset"], self.reset, delta=1); self.assertAlmostEqual(s["complexity_reset"], self.reset, delta=1)

    def test_a_reset_an_hour_away_is_no_reason_to_slow_down_while_the_budget_is_not_nearly_spent(self):
        self.assertEqual(self.policy(requests=628, reset=time.time() + 3597), (0, self.api.LINEAR_PACE_FLOOR))  # the live headers that held a sync for 15 minutes
        self.assertEqual(self.policy(requests=1000, complexity=400000, cost=1000), (0, self.api.LINEAR_PACE_FLOOR))

    def test_a_tenth_of_the_requests_left_spaces_calls_at_the_refill_rate(self):
        not_before, spacing = self.policy(requests=200)
        self.assertEqual(not_before, 0)
        self.assertAlmostEqual(spacing, 3600 / 2500, delta=0.01)  # the bucket gives one request back every 1.44s

    def test_the_complexity_left_counts_in_calls_of_the_learned_cost(self):
        not_before, spacing = self.policy(complexity=200000, cost=1000)
        self.assertEqual(not_before, 0)
        self.assertAlmostEqual(spacing, 1000 * 3600 / 3000000, delta=0.01)  # 1.2s: the requests left would allow full speed

    def test_only_the_reserve_left_waits_for_the_bucket_to_give_one_call_back(self):
        not_before, spacing = self.policy(requests=50)
        self.assertAlmostEqual(not_before, time.time() + 3600 / 2500, delta=0.1)
        self.assertAlmostEqual(spacing, 3600 / 2500, delta=0.01)
        self.assertAlmostEqual(self.policy(complexity=60000)[0], time.time() + 150 * 3600 / 3000000, delta=0.1)

    def test_a_reset_that_has_passed_means_a_fresh_hour_at_full_speed(self):
        self.assertEqual(self.policy(requests=50, reset=time.time() - 1), (0, self.api.LINEAR_PACE_FLOOR))

    def test_headers_that_are_not_strings_teach_nothing(self):
        self.api._learn(mock.MagicMock())
        self.api._learn(None)
        self.assertFalse((self.home / ".compose" / "pace" / "linear.json").exists())

    def test_every_call_takes_its_turn_in_the_pace(self):
        os.environ.pop("COMPOSE_NO_PACE")  # the suite's switch: off here
        ok = mock.MagicMock(); ok.__enter__.return_value = io.BytesIO(b'{"data": {"viewer": {"id": "u1"}}}'); ok.headers = self.headers()
        ok.__enter__.return_value.seek(0)
        with mock.patch("urllib.request.urlopen", return_value=ok), mock.patch("time.sleep") as nap:
            fc.fc_linear.linear_gql("query { viewer { id } }", {})
            nap.assert_not_called()
            ok.__enter__.return_value = io.BytesIO(b'{"data": {"viewer": {"id": "u1"}}}')
            fc.fc_linear.linear_gql("query { viewer { id } }", {})
        self.assertAlmostEqual(nap.call_args.args[0], self.api.LINEAR_PACE_FLOOR, delta=0.05)

    def test_a_rate_limit_holds_every_process_as_long_as_linear_says(self):
        body = json.dumps({"errors": [{"message": "Rate limit exceeded", "extensions": {"code": "RATELIMITED"}}]}).encode()
        err = urllib.error.HTTPError(self.api.LINEAR_URL, 429, "Too Many Requests", {"Retry-After": "250"}, io.BytesIO(body))
        with mock.patch("urllib.request.urlopen", side_effect=[err]) as call, mock.patch("time.sleep") as nap:
            with self.assertRaises(RuntimeError) as e:
                fc.fc_linear.linear_gql("query { viewer { id } }", {})
        self.assertEqual(call.call_count, 1); nap.assert_not_called()
        self.assertEqual(str(e.exception), "Rate limit exceeded (Linear lets calls through again in about 4m; run it again then)")
        with self.pace.state("linear") as s:
            self.assertAlmostEqual(s["hold_until"], time.time() + 250, delta=1)
        os.environ.pop("COMPOSE_NO_PACE")
        with mock.patch("urllib.request.urlopen") as call, self.assertRaises(RuntimeError) as e:  # the next call, from any process, does not even try
            fc.fc_linear.linear_gql("query { viewer { id } }", {})
        call.assert_not_called()
        self.assertEqual(str(e.exception), "Linear lets calls through again in about 4m; run it again then")


class AnyProjectNotFound(unittest.TestCase):
    """#522: `comment` and `update` with --any-project reported `Entity not found: Issue` while the same call without it worked. Both
    forms send the same calls to Linear (the flag only skips the project lookup), so the answer is Linear's: the error says so, and which call."""
    URL = "https://linear.app/acme/project/shop-abc123"
    UUID = "0a1b2c3d-1111-2222-3333-444455556666"

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()).resolve()
        (self.repo / ".compose").mkdir()
        (self.repo / ".compose" / "linear.json").write_text(json.dumps({"project": self.URL, "team": "Engineering"}))
        (self.repo / "body.md").write_text("hello")
        self.sent, self.known, self.write_error, self.org = [], {"JOB-857"}, None, "acme"
        fc.fc_linear.fc_linearapi.CALLS.clear()
        for mod, name, value in ((fc.fc_config, "LINEAR_KEY", KEY), (fc.fc_config, "WORKSPACE", "jobscan"), (fc.fc_linear.fc_linearapi, "_linear_post", self.post),
                                 (fc.fc_linear.fc_linearapi.fc_pace, "wait", lambda *a, **k: None), (fc.fc_linear_cmd, "await_write", mock.Mock())):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)

    def post(self, query, variables, attempt):
        self.sent.append((" ".join(query.split())[:70], variables))
        if "viewer" in query:
            return {"viewer": {"organization": {"urlKey": self.org}}}
        if "projects(filter" in query:
            return {"projects": {"nodes": [{"id": "p1", "name": "Shop", "url": self.URL, "teams": {"nodes": [{"id": "t1", "name": "Engineering", "key": "JOB"}]}}]}}
        if query.lstrip().startswith("mutation"):
            if self.write_error:
                raise RuntimeError(self.write_error)
            return {"commentCreate": {"success": True}, "issueUpdate": {"success": True}}
        if variables["id"] not in self.known:
            raise RuntimeError("Entity not found: Issue")
        return {"issue": {"id": self.UUID, "identifier": variables["id"], "description": "", "project": {"id": "p1", "name": "Shop"}, "labels": {"nodes": []},
                          "team": {"name": "Engineering", "states": {"nodes": []}, "labels": {"nodes": []}}}}

    def run_verb(self, action, ident, **kw):
        a = SimpleNamespace(repo=str(self.repo), project=None, action=action, target=[ident], body=False, comments=False, json=False, append=False, description=False,
                            any_project=False, fresh=False, label=None, parent=None, search=None, state=None, title="T" if action == "update" else None, priority=None,
                            blocked_by=None, file=str(self.repo / "body.md") if action == "comment" else None, section=None, expect=None, create=None, into=None, add_label=None, skip_qa=False,
                            drop_label=None, add_blocked_by=None, drop_blocked_by=None, milestone=None, subsections=None, quote=None, assignee=None)
        for k, v in kw.items():
            setattr(a, k, v)
        del self.sent[:]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                fc.fc_linear_cmd.cmd_linear(a)
            except SystemExit as e:
                return str(e.code)
        return out.getvalue().strip()

    def test_the_flag_changes_only_the_project_lookup_never_the_issue_read_or_the_write(self):
        for action in ("comment", "update"):
            with self.subTest(action):
                self.assertEqual(self.run_verb(action, "JOB-857").split()[0], "commented" if action == "comment" else "updated")
                plain = list(self.sent)
                self.assertEqual(self.run_verb(action, "JOB-857", any_project=True).split()[0], "commented" if action == "comment" else "updated")
                self.assertEqual([c for c in plain if "projects(filter" not in c[0]], self.sent)
                self.assertEqual(len(plain), len(self.sent) + 1)
                self.assertEqual(self.sent[0][1], {"id": "JOB-857"})  # the identifier as typed; the write takes the UUID the read answered
                self.assertEqual(self.sent[1][1]["id"], self.UUID)

    def test_an_unknown_id_says_it_is_linears_answer_to_the_read_and_names_the_id_form_and_workspace(self):
        for action in ("comment", "update"):
            for flag in (False, True):
                with self.subTest(action=action, flag=flag):
                    msg = self.run_verb(action, "JOB-9", any_project=flag)
                    self.assertTrue(msg.startswith(f"linear {action}: Entity not found: Issue (Linear's own answer to the read of issue 'JOB-9', sent as an identifier "
                                                   "with the key of workspace 'jobscan'; that key cannot see an issue by that id"), msg)
                    self.assertEqual("--any-project only skips" in msg, flag)

    def test_an_unseen_issue_names_the_linear_workspace_of_the_key_against_the_one_of_the_repos_project(self):
        self.org = "other-co"  # the repo's project url is linear.app/acme/...
        msg = self.run_verb("comment", "JOB-9", any_project=True)
        self.assertIn("the key of workspace 'jobscan' is for the Linear workspace 'other-co', but this repo's Linear project is in 'acme': run `compose workspace <name>`", msg)
        self.org = "acme"
        self.assertIn("the key does reach this repo's Linear workspace 'acme', so the id is wrong", self.run_verb("update", "JOB-9"))

    def test_a_write_refused_after_a_good_read_says_the_issue_was_lost_between_the_two_calls(self):
        self.write_error = "Entity not found: Issue"
        msg = self.run_verb("comment", "JOB-857", any_project=True)
        self.assertIn(f"Linear's own answer to the commentCreate write for '{self.UUID}', sent as a UUID with the key of workspace 'jobscan'; "
                      "the issue was read as JOB-857 a moment before, so Linear lost it between the two calls", msg)
        self.assertIn("--any-project only skips", msg)

    def test_other_errors_are_left_as_they_were(self):
        self.write_error = "Argument Validation Error"
        self.assertEqual(self.run_verb("comment", "JOB-857"), "linear comment: Argument Validation Error")


if __name__ == "__main__":
    unittest.main()
