import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)

MAP = """## Destination

A shop.

## Decisions so far

- D1: one store (product owner, 2026-10-20; said: "one")

## Not yet specified

## Out of scope

- payments v2
"""
TECH = "\n## Tech doc\n\nhttps://linear.app/doc/tech-doc\n"
SAID = "looks good to me"


class FakeLinear:
    """Linear's issues by identifier: each holds its own description, so a go recorded on one story is read from that story."""
    def __init__(self, bodies):
        self.bodies = dict(bodies)

    def gql(self, query, variables):
        if "issueUpdate" in query:
            self.bodies[variables["id"].removeprefix("uuid-")] = variables["in"]["description"]
            return {"issueUpdate": {"success": True}}
        if "children" in query:
            return {"issue": {"children": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
        ident = variables["id"].removeprefix("uuid-")
        return {"issue": {"id": f"uuid-{ident}", "identifier": ident, "description": self.bodies.get(ident, MAP)}}


def task(tid, issue):
    return {"id": tid, "linear": issue, "title": f"task {tid}", "linear_state": "Todo", "after": "", "waits_on": []}


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.proj = self.root / ".compose" / "shop"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text(json.dumps({"feature": "NEB-1"}))

    def decide(self, *new, quote=SAID, ruling=False, issue=None):
        a = SimpleNamespace(repo=str(self.root), project="shop", answers=[], quote=quote, accept_all=False, issue=issue, change=None,
                            new=list(new), replaces=None, closes=[], drop=[], ruling=ruling)
        out = io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_linear, "linear_gql", self.linear.gql), \
                mock.patch.object(fc.fc_linear_cmd, "SETTLE_SECONDS", 0), contextlib.redirect_stdout(out):
            fc.fc_decide.cmd_decide(a)
        return out.getvalue()

    def gos(self):
        return fc.fc_buildgos.build_gos(self.proj)


class BuildGo(Base):
    """A design the product owner approved is not a go to build, and a go is for the issue they were asked about: a feature with two
    stories (NEB-2 and NEB-3), each with a task, is not built on a go for one story."""
    def setUp(self):
        super().setUp()
        self.sync()
        self.linear = FakeLinear({"NEB-1": MAP, "NEB-2": MAP, "NEB-3": MAP})
        self.factory = {"dispatched": {}}

    def sync(self, tasks=None):
        """results/tasks.json as `compose sync` left it: the feature, stories NEB-2 and NEB-3 under it, a task under each."""
        issues = {"NEB-2": {"title": "Story A", "description": "", "status": "Todo", "parentId": "NEB-1"},
                  "NEB-3": {"title": "Story B", "description": "", "status": "Todo", "parentId": "NEB-1"},
                  "NEB-4": {"title": "task 001", "description": "", "status": "Todo", "parentId": "NEB-2"},
                  "NEB-5": {"title": "task 002", "description": "", "status": "Todo", "parentId": "NEB-3"}}
        (self.proj / "results" / "tasks.json").write_text(json.dumps({
            "synced_at": "2026-12-02 09:00:00", "feature": {"id": "NEB-1", "title": "Shop", "description": ""},
            "tasks": tasks or [task("001", "NEB-4"), task("002", "NEB-5")], "elsewhere": [], "issues": issues}))

    def main(self, *argv):
        """`compose <argv>` as the product owner's agent types it; returns the commands that would have started implementers."""
        started = []
        with mock.patch.object(sys, "argv", ["compose", *argv, "--repo", str(self.root), "--project", "shop"]), \
                mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), \
                mock.patch.object(fc.fc_factorystate, "load_state", return_value=self.factory), \
                mock.patch.object(fc.fc_config, "apply_config", return_value="default"), mock.patch.object(fc.fc_update, "hold"), \
                mock.patch.object(fc.fc_pin, "pin"), mock.patch.object(fc.fc_proc, "restore_sigint"), \
                mock.patch.object(fc.fc_detach, "detaches", return_value=False), \
                mock.patch.object(fc.fc_run, "cmd_run", lambda a: started.append("run")), mock.patch.object(fc.fc_run, "cmd_resume", lambda a: started.append("resume")), \
                mock.patch.object(fc.fc_run, "joins_live_run", return_value=False):
            fc.main()
        return started

    def refused(self, *argv):
        with self.assertRaises(SystemExit) as cm:
            self.main(*argv)
        return str(cm.exception)

    def go(self, issue="NEB-1", said="yes, start building it"):
        return self.decide(f"build go for {issue}: build it now", quote=said, issue=issue)

    def test_a_design_approval_does_not_start_the_run(self):
        self.decide("the design is approved")
        msg = self.refused("run")
        self.assertIn("has not given the go to build", msg)
        self.assertIn('compose decide --project shop --issue NEB-2 --new "build go for NEB-2:', msg)

    def test_a_go_for_one_story_does_not_cover_the_other_story_and_a_go_for_the_feature_covers_both(self):
        self.go("NEB-2")
        self.assertEqual(self.main("run", "--only", "001"), ["run"])
        msg = self.refused("run")
        self.assertIn('NEB-3 "Story B" (task 002)', msg)
        self.assertNotIn("NEB-2", msg)
        self.assertIn('compose decide --project shop --issue NEB-3 --new "build go for NEB-3:', msg)
        self.assertIn('--issue NEB-1 --new "build go for NEB-1:', msg)  # the feature's go is offered too: it covers every story
        self.assertIn("NEB-3", self.refused("run", "--only", "002"))
        self.go("NEB-1")
        self.assertEqual(self.main("run"), ["run"])
        self.assertEqual(self.main("resume"), ["resume"])

    def test_a_go_for_each_story_in_turn_covers_the_whole_run(self):
        self.go("NEB-2")
        self.go("NEB-3")
        self.assertEqual(self.main("run"), ["run"])
        self.assertEqual(set(self.gos()), {"NEB-2", "NEB-3"})

    def sync_under_epic(self, parent="NEB-0"):
        """The sync of a feature that sits under epic NEB-0, as `compose sync` stores it: story NEB-2, its task 001 (NEB-4)."""
        body = "brief\n\n```compose\nid: 001\ntest: t\n```"
        feature = {"id": "NEB-1", "title": "Shop", "description": "", **({"parentId": parent} if parent else {})}
        fc.fc_tasks.sync_tasks(self.proj, {"feature": feature, "issues": [
            {"id": "NEB-2", "title": "Story A", "description": "", "status": "Todo", "parentId": "NEB-1"},
            {"id": "NEB-4", "title": "task 001", "description": body, "status": "Todo", "parentId": "NEB-2"}]})

    def test_a_go_on_the_epic_the_feature_sits_under_covers_its_stories_and_tasks(self):
        """#535: the stored feature lost its parent, so the chain ended at the feature and a go on the epic was never read."""
        self.sync_under_epic()
        self.assertEqual(fc.fc_tasks.linear_cache(self.proj)["feature"]["parentId"], "NEB-0")
        self.assertIn("NEB-1", self.refused("run"))
        self.go("NEB-0")
        self.assertEqual(self.main("run"), ["run"])
        self.assertEqual(self.main("run", "--only", "001"), ["run"])

    def test_a_sync_that_does_not_know_the_epic_still_asks_for_a_go(self):
        self.sync_under_epic(parent=None)
        self.assertNotIn("parentId", fc.fc_tasks.linear_cache(self.proj)["feature"])
        self.go("NEB-0")
        self.assertIn("has not given the go to build", self.refused("run"))

    def test_a_go_for_a_task_covers_that_task_only(self):
        self.go("NEB-4")
        self.assertEqual(self.main("run", "--only", "001"), ["run"])
        self.assertIn("NEB-3", self.refused("run"))

    def test_a_task_directly_under_the_feature_is_asked_by_its_own_id(self):
        self.sync(tasks=[task("001", "NEB-4"), task("003", "NEB-6")])
        msg = self.refused("run")
        self.assertIn("NEB-2", msg)
        self.assertIn("--issue NEB-6", msg)

    def test_a_recorded_go_lands_on_the_issue_in_their_words(self):
        self.decide("the design is approved")
        out = self.go("NEB-2")
        self.assertIn("build go recorded for NEB-2", out)
        self.assertRegex(self.linear.bodies["NEB-2"], r'D\d+: build go for NEB-2: build it now \(product owner, [\d-]+; said: "yes, start building it"\)')
        self.assertEqual(self.gos()["NEB-2"]["quote"], "yes, start building it")

    def test_the_go_line_must_name_the_issue_it_is_recorded_on(self):
        for text in ("build go for the shop: now", "build go for NEB-3: now", "build go: now"):
            with self.assertRaisesRegex(SystemExit, "a build go is for one issue and names it"):
                self.decide(text, issue="NEB-2")
        self.assertEqual(self.gos(), {})

    def test_the_first_shape_of_the_file_reads_as_a_go_on_the_feature(self):
        (self.proj / "results" / "build-go.json").write_text(json.dumps(
            {"issue": "NEB-1", "decision": "build go for NEB-1: x", "quote": "go", "at": "2026-12-01 10:00:00"}))
        self.assertEqual(list(self.gos()), ["NEB-1"])
        self.assertEqual(self.main("run"), ["run"])
        self.go("NEB-2")  # a new go keeps the old one
        self.assertEqual(set(self.gos()), {"NEB-1", "NEB-2"})

    def test_a_tasks_cache_that_knows_no_parents_asks_for_the_task_or_the_feature(self):
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {"id": "NEB-1", "title": "Shop"}, "tasks": [task("001", "NEB-4")]}))
        self.assertIn("--issue NEB-4", self.refused("run"))
        self.go("NEB-1")
        self.assertEqual(self.main("run"), ["run"])

    def test_the_go_is_the_product_owners_words_never_a_ruling_or_a_decision_without_a_quote(self):
        for kw in ({"quote": None}, {"quote": None, "ruling": True}):
            with self.assertRaisesRegex(SystemExit, "only with the product owner's words|only ever the product owner's own words"):
                self.decide("build go for NEB-1: now", **kw)
        self.assertEqual(self.gos(), {})
        self.refused("run")

    def test_only_a_line_that_starts_with_build_go_is_a_go(self):
        self.decide("the design is approved", quote="build it, looks good")
        self.decide("we build go-karts in v2", quote="ok")
        self.assertEqual(self.gos(), {})

    def synced(self, body, issue="NEB-1"):
        """The last sync as a machine that came without results/ has it: Linear's description of `issue`, and no build-go.json."""
        cache = json.loads((self.proj / "results" / "tasks.json").read_text())
        (cache["feature"] if issue == "NEB-1" else cache["issues"][issue])["description"] = body
        (self.proj / "results" / "tasks.json").write_text(json.dumps(cache))
        (self.proj / "results" / "build-go.json").unlink(missing_ok=True)

    def test_a_go_on_linear_still_starts_the_run_after_results_is_lost(self):
        """#566: the file is gone and the product owner's go is on the feature, as the sync holds it."""
        self.go("NEB-1", said="go ahead and build it once planned")
        self.synced(self.linear.bodies["NEB-1"])
        self.assertEqual(self.gos()["NEB-1"]["quote"], "go ahead and build it once planned")
        self.assertEqual(self.gos()["NEB-1"]["decision"], "build go for NEB-1: build it now")
        self.assertEqual(self.main("run"), ["run"])
        self.assertEqual(self.main("resume"), ["resume"])

    def test_a_go_on_a_story_read_from_linear_covers_that_story_only(self):
        self.go("NEB-2")
        self.synced(self.linear.bodies["NEB-2"], "NEB-2")
        self.assertEqual(set(self.gos()), {"NEB-2"})
        self.assertEqual(self.main("run", "--only", "001"), ["run"])
        self.assertIn("NEB-3", self.refused("run"))

    def test_only_the_product_owners_live_go_on_its_own_issue_is_read_back(self):
        line = lambda text, tag: f"## Decisions so far\n\n- {text} {tag}\n"
        owner = '(product owner, 2026-12-09; said: "go")'
        for body in (line("D4: build go for NEB-1: now", "(yolo recommendation, unconfirmed, 2026-12-09)"),  # not their words
                     line("D4: build go for NEB-1: now", "(compose ruling, unconfirmed, 2026-12-09)"),
                     line("D4: build go for NEB-3: now", owner),  # names another issue than the one it sits on
                     line("D4: ~~build go for NEB-1: now~~", "(retracted 2026-12-10: it was a crew prompt)"),  # struck: retracted
                     line("~~D4: build go for NEB-1: now~~", f"{owner} (replaced by D5)"),
                     line("D4: we build go-karts", owner)):
            self.synced(body)
            self.assertEqual(self.gos(), {}, body)
            self.assertIn("has not given the go to build", self.refused("run"))

    def test_a_go_taken_back_stays_taken_back_when_the_last_sync_still_has_the_line(self):
        self.go("NEB-1")
        cache = json.loads((self.proj / "results" / "tasks.json").read_text())
        cache["feature"]["description"] = self.linear.bodies["NEB-1"]  # the sync from before the retraction
        (self.proj / "results" / "tasks.json").write_text(json.dumps(cache))
        a = SimpleNamespace(repo=str(self.root), project="shop", answers=[], quote=None, accept_all=False, issue=None, change=None, new=[], replaces=None,
                            closes=[], drop=[], ruling=False, retract="D2", reason="that was a prompt")
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_linear, "linear_gql", self.linear.gql), \
                mock.patch.object(fc.fc_linear_cmd, "SETTLE_SECONDS", 0), contextlib.redirect_stdout(io.StringIO()):
            fc.fc_decide.cmd_decide(a)
        self.assertEqual(self.gos(), {})
        self.assertIn("has not given the go to build", self.refused("run"))

    def test_away_yolo_night_and_the_factory_start_without_a_go(self):
        for mode in ("away", "yolo", "night"):
            (self.proj / "results" / "yolo.json").write_text(json.dumps({"mode": mode, "since": "2026-12-02 09:00:00", "decisions": []}))
            self.assertEqual(self.main("run"), ["run"], mode)
        (self.proj / "results" / "yolo.json").unlink()
        self.refused("run")
        self.factory["dispatched"] = {"NEB-5": {"feature": "NEB-1", "project": "shop"}}
        self.assertEqual(self.main("run"), ["run"])
        self.factory["dispatched"] = {"NEB-5": {"feature": "NEB-2", "project": "other"}}
        self.refused("run")

    def test_planning_commands_are_not_held_by_the_gate(self):
        self.decide("the design is approved")
        ran = []
        with mock.patch.object(fc.fc_buildgo, "require", side_effect=AssertionError("gated")), mock.patch.object(fc.fc_spec, "cmd_spec_check", lambda a: ran.append(1)), \
                mock.patch.object(sys, "argv", ["compose", "spec-check", "--repo", str(self.root), "--project", "shop"]), \
                mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_config, "apply_config", return_value="default"):
            fc.main()
        self.assertEqual(ran, [1])


class TechDocApproval(Base):
    """The go waits for the tech doc: building without the product owner's approval of the tech doc is the complaint."""
    def setUp(self):
        super().setUp()
        self.linear = FakeLinear({"NEB-1": MAP, "NEB-2": MAP + TECH})

    def test_a_go_is_refused_while_the_issues_tech_doc_is_unapproved_and_names_it(self):
        with self.assertRaises(SystemExit) as cm:
            self.decide("build go for NEB-2: build it", issue="NEB-2")
        self.assertIn("the tech doc on NEB-2 is not approved", str(cm.exception))
        self.assertIn('--issue NEB-2 --new "the tech doc on NEB-2 is approved"', str(cm.exception))
        self.assertEqual(self.gos(), {})
        self.assertNotIn("build go", self.linear.bodies["NEB-2"])

    def test_the_same_message_that_approves_the_tech_doc_gives_the_go(self):
        out = self.decide("the tech doc on NEB-2 is approved", "build go for NEB-2: build it", issue="NEB-2", quote=["the tech doc is good, build it"] * 2)  # one message, said for each of the two lines
        self.assertIn("build go recorded for NEB-2", out)
        self.assertIn("the tech doc on NEB-2 is approved", self.linear.bodies["NEB-2"])
        self.assertIn("NEB-2", self.gos())

    def test_an_approval_recorded_earlier_lets_the_go_through(self):
        self.decide("the tech doc on NEB-2 is approved", issue="NEB-2", quote="the tech doc is approved")
        self.decide("build go for NEB-2: build it", issue="NEB-2")
        self.assertIn("NEB-2", self.gos())

    def test_a_go_on_the_feature_waits_for_the_tech_doc_of_a_story_under_it(self):
        (self.proj / "results" / "tasks.json").write_text(json.dumps({
            "feature": {"id": "NEB-1", "title": "Shop", "description": ""}, "tasks": [],
            "issues": {"NEB-2": {"title": "Story A", "description": MAP + TECH, "status": "Todo", "parentId": "NEB-1"}}}))
        with self.assertRaisesRegex(SystemExit, "the tech doc on NEB-2 is not approved"):
            self.decide("build go for NEB-1: build it all", issue="NEB-1")
        self.assertEqual(self.gos(), {})
