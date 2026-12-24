import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, io, json, os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_policy, fc_routectx, fc_routejev, fc_routerec  # noqa: E402

NOTE = "policies unavailable: no Linear key"


def task(ident, tid, **kv):
    desc = "## Acceptance criteria\n- works\n\n```compose\n" + "\n".join(f"{k}: {v}" for k, v in {"id": tid, "files": f"{tid}.py", "protected": f"test_{tid}.py", "test": "t", **kv}.items()) + "\n```\n"
    return {"id": ident, "title": "T", "description": desc, "status": "Todo", "blockedBy": []}


class Keyless(unittest.TestCase):
    def setUp(self):
        self.raw = Path(tempfile.mkdtemp())
        self.repo, self.proj = self.raw.resolve(), self.raw.resolve() / ".compose" / "p"
        self.proj.mkdir(parents=True)
        for name, text in (("linear.json", '{"feature": "ENG-1"}'), ("verify.json", '{"route_threshold": 0.7}')): (self.proj / name).write_text(text)
        issues = [task("ENG-3", "001", route="implement-then-test"), task("ENG-4", "002"), task("ENG-5", "003", kind="design")]
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": issues})
        self.files = {p: p.read_bytes() for p in self.proj.rglob("*") if p.is_file()}
        route = {"001": {"depth": "DEEP", "workflow": "implement-then-test"}, "002": {"depth": "STANDARD", "workflow": "test-first"}}
        for target, name, kw in [(fc.fc_core, "project_dir", {"return_value": self.proj}), (fc.fc_linear, "_linear_warned", {"new": []}), (fc.fc_linear, "linear_gql", {}),
                                 (fc_routectx, "dependency_context", {"return_value": {"callers": {}}}), (fc_routerec, "route_reason", {"side_effect": lambda r, s: f"why {s['tid']}; {r['note']}"}),
                                 (fc_routectx, "route_context", {"side_effect": lambda repo, proj, m, tasks, issues: {"tid": m["id"]}}), (fc_routectx, "context_hash", {"return_value": "h" * 16}),
                                 (fc_routejev, "decide", {"side_effect": lambda env, cfg, s, m, p, more: {**route[s["tid"]]}})]:
            setattr(self, name, mock.patch.object(target, name, **kw).start())
        self.addCleanup(mock.patch.stopall)

    def route(self, only=None):
        with mock.patch("sys.stdout", io.StringIO()) as out:
            fc.fc_route.cmd_route(SimpleNamespace(repo=str(self.raw), project="p", only=only, recalculate=False))
        return out.getvalue().splitlines()

    def test_prints_one_line_per_code_task_and_writes_nothing(self):
        self.assertIn("linear skipped:", (lines := self.route())[0])
        self.assertEqual(lines[1:], ["001 DEEP implement-then-test  why 001; " + NOTE, "002 STANDARD test-first  why 002; " + NOTE])
        tasks, issues = fc.fc_tasks.code_tasks(fc.fc_tasks.load_tasks(self.proj)), fc.fc_tasks.linear_cache(self.proj)["issues"]
        self.assertEqual([c.args for c in self.route_context.call_args_list], [(self.repo, self.proj, m, tasks, issues) for m in tasks])
        env, cfg, state, matched, plain, more = self.decide.call_args.args
        self.assertEqual((env["HOME"], cfg, state, matched, plain), (os.environ["HOME"], {"route_threshold": 0.7}, {"tid": "002"}, [], []))
        self.assertEqual((more(), self.dependency_context.call_args.args), ({"callers": {}}, (self.repo, tasks[1])))
        self.assertEqual((self.linear_gql.called, {p: p.read_bytes() for p in self.proj.rglob("*") if p.is_file()}), (False, self.files))

    def test_only_routes_the_named_tasks_and_returns_the_routes(self):
        self.assertEqual(self.route("002")[1:], ["002 STANDARD test-first  why 002; " + NOTE])
        routes, held = fc.fc_route.route_tasks(self.repo, self.proj, fc.fc_tasks.load_tasks(self.proj)[:1])
        self.assertEqual((list(routes), held, routes["001"]["note"], routes["001"]["reason"]), (["001"], {}, NOTE, "why 001; " + NOTE))
        with self.assertRaisesRegex(SystemExit, "^no tasks on Linear under this feature carry a compose block with ids 003,009$"):
            self.route("003,009")


class Policies(unittest.TestCase):
    def setUp(self):
        self.raw = Path(tempfile.mkdtemp())
        self.repo, self.proj = self.raw.resolve(), self.raw.resolve() / ".compose" / "p"
        self.proj.mkdir(parents=True)
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        issues = [task("ENG-3", "001", files="bin/x.py"), task("ENG-4", "002", files="docs/y.md")]
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": issues})
        self.tasks = fc.fc_tasks.load_tasks(self.proj)
        self.pols = [{"name": n, "globs": g, "checks": []} for n, g in (("A", ["bin/*"]), ("B", []), ("C", ["docs/*"]), ("D", []))]
        for target, name, kw in [(fc.fc_core, "project_dir", {"return_value": self.proj}), (fc.fc_linear, "_linear_warned", {"new": []}),
                                 (fc_routectx, "route_context", {"return_value": {}}), (fc_routectx, "context_hash", {"return_value": "h" * 16}), (fc_routerec, "route_reason", {"side_effect": lambda r, s: "why; " + r["note"]}),
                                 (fc_routejev, "decide", {"side_effect": lambda *a: {"depth": "DEEP", "workflow": "test-first"}}),
                                 (fc_policy, "glob_matches", {"side_effect": lambda ps, files: [ps[0]] if files == ["bin/x.py"] else []}),
                                 (fc_policy, "read_policies", {"return_value": (self.pols, "a note")})]:
            setattr(self, name, mock.patch.object(target, name, **kw).start())
        self.addCleanup(mock.patch.stopall)

    def test_each_task_gets_its_matched_policies_and_every_plain_one_from_a_single_read(self):
        with mock.patch("sys.stdout", io.StringIO()):
            routes, held = fc.fc_route.route_tasks(self.repo, self.proj, self.tasks)
        self.assertEqual((self.read_policies.call_args_list, held), ([mock.call(self.repo)], {}))
        self.assertEqual([c.args for c in self.glob_matches.call_args_list], [(self.pols, ["bin/x.py"]), (self.pols, ["docs/y.md"])])
        self.assertEqual([c.args[3:5] for c in self.decide.call_args_list], [([self.pols[0]], [self.pols[1], self.pols[3]]), ([], [self.pols[1], self.pols[3]])])
        self.assertEqual((sorted(routes), routes["002"]["reason"]), (["001", "002"], "why; a note"))

    def test_unreadable_policies_hold_every_task_and_route_nothing(self):
        self.read_policies.side_effect = RuntimeError("policies unreadable: boom")
        with mock.patch("sys.stdout", io.StringIO()) as out, mock.patch.object(fc.fc_linear, "linear_ready", return_value=True):
            result = fc.fc_route.route_tasks(self.repo, self.proj, self.tasks)
        self.assertEqual((result, self.decide.called, out.getvalue()), (({}, {"001": "policies unreadable: boom", "002": "policies unreadable: boom"}), False, ""))

    def test_compose_no_policies_routes_without_recording_on_linear(self):
        self.read_policies.return_value = (self.pols, "policies skipped: COMPOSE_NO_POLICIES is set")
        with mock.patch.dict(os.environ, {"COMPOSE_NO_POLICIES": "1"}), mock.patch.object(fc.fc_config, "LINEAR_KEY", "lin_test"), mock.patch.object(fc.fc_linear, "linear_ready", return_value=True), \
                mock.patch.object(fc.fc_route, "record_route") as record, mock.patch.object(fc_routerec, "route_section", return_value="S"), mock.patch("sys.stdout", io.StringIO()):
            routes, held = fc.fc_route.route_tasks(self.repo, self.proj, self.tasks)
        self.assertEqual((sorted(routes), held, record.call_count), (["001", "002"], {}, 0))

    def test_compose_route_stops_on_unreadable_policies(self):
        self.read_policies.side_effect = RuntimeError("2 documents titled Verification policies: D1, D2")
        with mock.patch("sys.stdout", io.StringIO()), self.assertRaises(SystemExit) as stop:
            fc.fc_route.cmd_route(SimpleNamespace(repo=str(self.raw), project="p", only=None, recalculate=False))
        self.assertEqual((stop.exception.code, self.decide.called), ("route stopped: 2 documents titled Verification policies: D1, D2; nothing recorded", False))

class Record(unittest.TestCase):
    READ = "query($id: String!) { issue(id: $id) { id description } }"
    UPDATE = "mutation($id: String!, $in: IssueUpdateInput!) { issueUpdate(id: $id, input: $in) { success } }"
    SECTION = "R test-first STANDARD h1 why"

    def setUp(self):
        self.repo, self.proj = (r := Path(tempfile.mkdtemp()).resolve()), r / ".compose" / "p"
        self.proj.mkdir(parents=True)
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [task("ENG-3", "001"), task("ENG-4", "002")]})
        self.proof = {"proof": "1 test"}
        self.tasks, self.hash, self.calls, self.cache = fc.fc_tasks.load_tasks(self.proj), "h1", [], self.proj / "results" / "tasks.json"
        self.gql = lambda q, v: (self.calls.append((q, v)), {"issue": {"id": "U-" + v["id"], "description": "live" if v["id"] == "ENG-3" else None}} if "issue(id" in q else {})[1]
        for target, name, kw in [(fc.fc_config, "LINEAR_KEY", {"new": "lin_test"}), (fc.fc_linear, "linear_gql", {"side_effect": self.gql}), (fc.fc_linear_cmd, "await_write", {}), (fc_routectx, "route_context", {"return_value": {}}),
                                 (fc_routectx, "context_hash", {"side_effect": lambda repo, m, pols: self.hash}), (fc_policy, "read_policies", {"return_value": ([], "")}), (fc_policy, "glob_matches", {"return_value": []}), (fc_routerec, "route_reason", {"return_value": "why"}),
                                 (fc_routerec, "parse_route", {"side_effect": lambda d: {**dict(zip(("workflow", "depth", "context hash", "reason"), d.split("\n")[0][2:].split(" ", 3))), **self.proof} if d.startswith("R ") else None}),
                                 (fc_routerec, "route_section", {"side_effect": lambda r: f"R {r['workflow']} {r['depth']} {r['hash']} {r['reason']}"}), (fc_routerec, "with_route", {"side_effect": lambda desc, sec: sec + "\n" + desc}),
                                 (fc_routejev, "decide", {"side_effect": lambda *a: {"workflow": "test-first", "depth": "STANDARD"}})]:
            setattr(self, name, mock.patch.object(target, name, **kw).start())
        self.addCleanup(mock.patch.stopall)

    def route(self, **kw):
        self.calls.clear()
        with mock.patch("sys.stdout", io.StringIO()) as out:
            return fc.fc_route.route_tasks(self.repo, self.proj, self.tasks, **kw), out.getvalue()

    def test_a_new_route_is_written_above_the_block_commented_and_cached(self):
        want, live = json.loads(self.cache.read_text()), {"ENG-3": "live", "ENG-4": ""}
        (_, held), _ = self.route()
        for ident, desc in live.items(): want["issues"][ident]["description"] = self.SECTION + "\n" + desc
        self.assertEqual([(q if "commentCreate" not in q else None, v) for q, v in self.calls], [c for ident, desc in live.items() for c in (
            (self.READ, {"id": ident}), (self.UPDATE, {"id": ident, "in": {"description": self.SECTION + "\n" + desc}}), (None, {"id": "U-" + ident, "b": self.SECTION}))])
        self.assertEqual((json.loads(self.cache.read_text()), held), (want, {}))

    def test_the_same_hash_reuses_the_recorded_route_without_a_call_or_a_write(self):
        self.route()
        saved = self.cache.read_bytes()
        self.decide.reset_mock()
        (routes, _), out = self.route()
        self.assertEqual((self.decide.called, self.calls, self.cache.read_bytes()), (False, [], saved))
        self.assertEqual(out.splitlines(), ["001 STANDARD test-first  reused why", "002 STANDARD test-first  reused why"])
        self.assertEqual(routes["002"], {"workflow": "test-first", "depth": "STANDARD", "reason": "why", "hash": "h1", "proofs": ["test"]})

    def test_a_route_recorded_before_labels_is_decided_again(self):
        self.route()
        self.decide.reset_mock()
        self.proof = {}
        self.assertNotIn("reused", self.route()[1])
        self.assertEqual(self.decide.call_count, 2)

    def test_a_recorded_whole_fallback_is_decided_again_and_a_route_jev_decided_is_reused(self):
        self.route_reason.return_value = "fallback STANDARD test-first: confidence below 0.6 after a retry with dependency analysis"
        self.route()
        self.decide.reset_mock()
        _, out = self.route()
        self.assertEqual((self.decide.call_count, "reused" in out), (2, False))
        self.route_reason.return_value = "Jev: depth STANDARD fallback (confidence 0.40), workflow test-first from its protected test"
        self.route()
        self.decide.reset_mock()
        _, out = self.route()
        self.assertEqual((self.decide.called, out.count("reused")), (False, 2))

    def test_recalculate_or_a_changed_hash_decides_and_records_again(self):
        self.route()
        for hash_, kw in (("h1", {"recalculate": True}), ("h2", {})):
            with self.subTest(hash=hash_):
                self.decide.reset_mock()
                self.hash = hash_
                _, out = self.route(**kw)
                self.assertEqual((self.decide.call_count, len(self.calls), "reused" in out), (2, 6, False))

    def test_a_record_that_raises_is_said_and_the_tasks_stay_routed(self):
        saved = self.cache.read_bytes()
        self.linear_gql.side_effect = lambda q, v: 1 / 0 if "issueUpdate" in q else self.gql(q, v)
        (routes, _), out = self.route()
        self.assertEqual((sorted(routes), self.cache.read_bytes()), (["001", "002"], saved))
        self.assertTrue(all(f"linear {i}: route not recorded (division by zero)" in out for i in ("ENG-3", "ENG-4")))

    def test_a_task_without_a_linear_id_is_routed_and_not_recorded(self):
        self.tasks = [{k: v for k, v in self.tasks[0].items() if k != "linear"}]
        (routes, _), _ = self.route()
        self.assertEqual((sorted(routes), self.linear_gql.called), (["001"], False))

class StoryProof(unittest.TestCase):
    """Two stories against a fake Linear that keeps each description; only ENG-2 is the parent of the task that is routed."""
    STORY = "## Acceptance criteria\n\n- AC1: Given a card\n- AC2: Given a job\n"

    def setUp(self):
        self.repo, self.proj = (r := Path(tempfile.mkdtemp()).resolve()), r / ".compose" / "p"
        self.proj.mkdir(parents=True)
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        story = lambda i: {"id": i, "title": "S", "description": self.STORY, "status": "Todo", "blockedBy": []}
        issues = [story("ENG-2"), {**task("ENG-3", "001"), "parentId": "ENG-2"}, story("ENG-5"), {**task("ENG-6", "002"), "parentId": "ENG-5"}]
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": issues})
        self.live, self.updates, self.fallback = {i["id"]: i["description"] for i in issues}, [], False
        for target, name, kw in [(fc.fc_config, "LINEAR_KEY", {"new": "lin_test"}), (fc.fc_linear, "linear_gql", {"side_effect": self.gql}), (fc.fc_linear, "linear_comment", {}),
                                 (fc_policy, "read_policies", {"return_value": ([], "")}), (fc_routectx, "context_hash", {"return_value": "h"}), (fc_routejev, "decide", {"side_effect": lambda *a: {
                                     "workflow": "test-first", "proofs": ["test"], "depth": "STANDARD", "decided_by": "rule", "confidence": None, "answers": {}, "retry": None, "fallback": None, "floor": [], "checks": []}}),
                                 (fc_routejev, "story_labels", {"side_effect": lambda env, cfg, criteria, browser: (["hand", "auto", "hand"][:len(criteria)], self.fallback)})]:
            setattr(self, name, mock.patch.object(target, name, **kw).start())
        self.addCleanup(mock.patch.stopall)

    def gql(self, query, variables):
        if "issueUpdate" in query:
            self.updates.append(variables["id"])
            self.live[variables["id"]] = variables["in"]["description"]
        return {"issue": {"id": "U", "description": self.live[variables["id"]]}}

    def route(self, **kw):
        self.updates.clear(), self.story_labels.reset_mock(), self.linear_comment.reset_mock()
        with mock.patch("sys.stdout", io.StringIO()) as out:
            fc.fc_route.route_tasks(self.repo, self.proj, [m for m in fc.fc_tasks.load_tasks(self.proj) if m["id"] == "001"], **kw)
        return out.getvalue().splitlines()

    def test_the_story_of_a_routed_task_is_labelled_once_and_again_only_on_recalculate(self):
        self.assertIn("story ENG-2 AC1 hand, AC2 auto", self.route())
        self.assertEqual((self.updates, self.linear_comment.call_count), (["ENG-3", "ENG-2"], 1))
        for desc in (self.live["ENG-2"], fc.fc_tasks.linear_cache(self.proj)["issues"]["ENG-2"]["description"]):
            self.assertEqual(fc_routerec.story_proofs(desc), {1: "hand", 2: "auto"})
        self.route()
        self.assertEqual((self.updates, self.story_labels.called), ([], False))
        self.route(recalculate=True)
        self.assertEqual((self.updates, self.story_labels.call_count), (["ENG-3", "ENG-2"], 1))

    def test_a_story_with_a_new_criterion_is_labelled_again(self):
        self.route()
        self.live["ENG-2"] = self.live["ENG-2"].replace("- AC2: Given a job", "- AC2: Given a job\n- AC3: Given a list")
        fc.fc_tasks.set_cached_description(self.proj, "ENG-2", self.live["ENG-2"])
        self.route()
        self.assertEqual((self.updates, fc_routerec.story_proofs(self.live["ENG-2"])), (["ENG-2"], {1: "hand", 2: "auto", 3: "hand"}))

    def test_a_story_labelled_by_the_fallback_is_asked_again_until_the_judge_answers(self):
        self.fallback = True
        self.route()
        self.fallback = False
        for asked in (1, 0):
            self.route()
            self.assertEqual(self.story_labels.call_count, asked)
        self.assertNotIn("decided by", self.live["ENG-2"])

    def test_no_story_is_labelled_without_a_linear_key_or_policies(self):
        for patch in (mock.patch.object(fc.fc_config, "LINEAR_KEY", ""), mock.patch.dict(os.environ, {"COMPOSE_NO_POLICIES": "1"})):
            with patch:
                self.route()
            self.assertEqual((self.updates, self.story_labels.called), ([], False))


class RunRoutes(unittest.TestCase):
    def setUp(self):
        self.repo, self.proj = (r := Path(tempfile.mkdtemp()).resolve()), r / ".compose" / "p"
        self.proj.mkdir(parents=True)
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        issues = [{**task(f"ENG-{n}", f"00{n}"), "blockedBy": [{"id": "ENG-90", "status": "In Progress"}] if n == 1 else []} for n in (1, 2, 3)]
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": issues})
        for n in (1, 2, 3): (self.repo / f"test_00{n}.py").write_text("")
        cache = json.loads((self.proj / "results" / "tasks.json").read_text())
        del cache["tasks"][2]["waits_on"]  # a sync older than the key
        (self.proj / "results" / "tasks.json").write_text(json.dumps(cache))
        self.calls, self.a = mock.Mock(), SimpleNamespace(repo=str(self.repo), project="p", only=None, redo=False, no_stack=False)
        for target, name, kw in [(fc.fc_core, "project_dir", {"return_value": self.proj}), (fc.fc_core, "sh", {"return_value": SimpleNamespace(returncode=1, stdout="")}),
                                 (fc.fc_run, "run_tasks", {}), (fc.fc_route, "route_tasks", {"return_value": ({}, {})})]:
            setattr(self, name, mock.patch.object(target, name, **kw).start())
            if name.endswith("_tasks"): self.calls.attach_mock(getattr(self, name), name)
        self.addCleanup(mock.patch.stopall)

    def test_routes_once_before_dispatching_the_same_tasks_and_changes_nothing_else(self):
        fc.fc_run.cmd_run(self.a)
        self.assertEqual([c[0] for c in self.calls.mock_calls], ["route_tasks", "run_tasks"])
        self.assertEqual(self.run_tasks.call_args.args, (self.repo, self.proj, self.route_tasks.call_args.args[2], self.a))
        self.assertEqual((self.route_tasks.call_args.args[:2], [m["id"] for m in self.run_tasks.call_args.args[2]]), ((self.repo, self.proj), ["001", "002", "003"]))
        self.assertEqual([m["waits_on"] for m in self.run_tasks.call_args.args[2][:2]], [["ENG-90 (In Progress)"], []])
        self.assertNotIn("waits_on", self.run_tasks.call_args.args[2][2])

    def test_a_held_task_waits_on_the_route_after_its_blockers_and_the_others_are_untouched(self):
        self.route_tasks.return_value = ({}, {"001": "boom", "003": "bang"})
        fc.fc_run.cmd_run(self.a)
        tasks = self.run_tasks.call_args.args[2]
        self.assertEqual([m.get("waits_on") for m in tasks], [["ENG-90 (In Progress)", "the route (boom)"], [], ["the route (bang)"]])
        self.assertEqual(fc.fc_tasks.waiting(tasks)["001"]["reason"], "waits on ENG-90 (In Progress), the route (boom)")

    def test_a_run_with_nothing_to_dispatch_does_not_route(self):
        with mock.patch.object(fc.fc_tasks, "task_finished", return_value="its result passed"):
            fc.fc_run.cmd_run(self.a)
        with self.assertRaises(SystemExit):
            fc.fc_run.cmd_run(SimpleNamespace(**{**vars(self.a), "only": "009"}))
        self.assertEqual((self.route_tasks.called, self.run_tasks.called), (False, False))

    def test_a_route_that_raises_propagates_and_nothing_is_dispatched(self):
        self.route_tasks.side_effect = fc.fc_models.PaymentRequired("p", "top up")
        with self.assertRaises(fc.fc_models.PaymentRequired):
            fc.fc_run.cmd_run(self.a)
        self.assertFalse(self.run_tasks.called)


class RecordAgainstLinear(unittest.TestCase):
    """record_route against a fake Linear that keeps the description it was given, as `reroute` meets it (#485: a task ended with 2 or 3
    compose blocks after a reroute). Linear can serve the body from before a write for a few reads; `stale` is how many."""
    BLOCK = "```compose\nid: 001\nfiles: a.py\nprotected: test_a.py\ntest: t\nroute: check-only\n```"
    BODY = "## Goal\n\ng\n\n## Constraints\n\nc\n\n## Interfaces\n\nNone.\n\n" + BLOCK + "\n"

    def setUp(self):
        self.repo, self.proj = (r := Path(tempfile.mkdtemp()).resolve()), r / ".compose" / "p"
        self.proj.mkdir(parents=True)
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        fc.fc_tasks.sync_tasks(self.proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": [{**task("ENG-3", "001"), "description": self.BODY}]})
        self.meta, self.now, self.old, self.stale, self.pending = fc.fc_tasks.load_tasks(self.proj)[0], self.BODY, self.BODY, 0, 0
        self.addCleanup(mock.patch.stopall)
        for target, name, kw in [(fc.fc_config, "LINEAR_KEY", {"new": "lin_test"}), (fc.fc_linear, "linear_gql", {"side_effect": self.gql}),
                                 (fc.fc_linear, "linear_comment", {}), (fc.fc_linear_cmd.time, "sleep", {})]:
            mock.patch.object(target, name, **kw).start()

    def gql(self, query, variables):
        if "issueUpdate" in query:
            self.old, self.now, self.pending = self.now, variables["in"]["description"], self.stale  # the old body is served for `stale` more reads
            return {"issueUpdate": {"success": True}}
        if self.pending:
            self.pending -= 1
            return {"issue": {"id": "U", "description": self.old}}
        return {"issue": {"id": "U", "description": self.now}}

    def read(self):
        return fc.fc_linear.linear_gql("query { issue(id: $id) { id description } }", {"id": "ENG-3"})["issue"]["description"]

    def reroute(self, n):
        fc.fc_route.record_route(self.proj, self.meta, f"## Route\n\n* workflow: test-first\n* depth: DEEP\n* context hash: h{n}\n* rerouted: diff (run r{n})")

    def test_reroutes_replace_the_route_and_leave_the_one_block_alone(self):
        for n in (1, 2, 3):
            self.reroute(n)
        self.assertEqual((self.now.count("```compose"), self.now.count("## Route")), (1, 1))
        self.assertTrue(self.now.endswith("* rerouted: diff (run r3)\n\n" + self.BLOCK + "\n"), self.now)

    def test_the_body_is_read_and_written_under_the_issues_lock(self):
        # #616: a locked `compose linear update` read between this read and this write would be put back
        held = []
        class Lock:
            def __init__(self, ident): self.ident = ident
            def __enter__(self): held.append(self.ident)
            def __exit__(self, *a): held.append(None)
        with mock.patch.object(fc.fc_route.fc_linearlock, "issue_lock", Lock), mock.patch.object(fc.fc_linear_cmd, "await_write"), mock.patch.object(fc.fc_linear, "linear_gql", side_effect=lambda q, v: held.append(q[:5]) or {"issue": {"id": "U", "description": ""}}):
            self.reroute(1)
        self.assertEqual(held[:2], ["ENG-3", "query"])
        self.assertLess(held.index("mutat"), held.index(None))

    def test_a_write_is_read_back_before_record_route_returns(self):
        # the next writer reads the body and writes all of it: from the old text it would put the whole body, block included, back as it was
        self.stale = 3
        self.reroute(1)
        self.assertIn("rerouted: diff (run r1)", self.read())
