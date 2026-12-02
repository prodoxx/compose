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
SAID = "looks good to me"


class FakeLinear:
    def __init__(self, body):
        self.body = body

    def gql(self, query, variables):
        if "issueUpdate" in query:
            self.body = variables["in"]["description"]
            return {"issueUpdate": {"success": True}}
        if "children" in query:
            return {"issue": {"children": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
        return {"issue": {"id": "uuid-1", "identifier": "NEB-1", "description": self.body}}


class BuildGo(unittest.TestCase):
    """A design the product owner approved is not a go to build (the bug: the team lead ran `compose run` on "looks good to me")."""
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.proj = self.root / ".compose" / "shop"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text(json.dumps({"feature": "NEB-1"}))
        self.linear = FakeLinear(MAP)
        self.factory = {"dispatched": {}}

    def decide(self, *new, quote=SAID, ruling=False):
        a = SimpleNamespace(repo=str(self.root), project="shop", answers=[], quote=quote, accept_all=False, issue=None, change=None,
                            new=list(new), replaces=None, closes=[], drop=[], ruling=ruling)
        out = io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_linear, "linear_gql", self.linear.gql), \
                mock.patch.object(fc.fc_linear_cmd, "SETTLE_SECONDS", 0), contextlib.redirect_stdout(out):
            fc.fc_decide.cmd_decide(a)
        return out.getvalue()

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

    def test_a_design_approval_does_not_start_the_run(self):
        self.decide("the design is approved")
        with self.assertRaises(SystemExit) as cm:
            self.main("run")
        self.assertIn("has not given the go to build NEB-1", str(cm.exception))
        self.assertIn('compose decide --project shop --new "build go for NEB-1:', str(cm.exception))

    def go(self):
        return self.decide("build go for NEB-1: build the shop now", quote="yes, start building it")

    def test_a_recorded_build_go_lets_run_and_resume_start_and_lands_on_the_map_in_their_words(self):
        self.decide("the design is approved")
        out = self.go()
        self.assertIn("build go recorded for shop", out)
        self.assertRegex(self.linear.body, r'D\d+: build go for NEB-1: build the shop now \(product owner, [\d-]+; said: "yes, start building it"\)')
        self.assertEqual(self.main("run"), ["run"])
        self.assertEqual(self.main("resume"), ["resume"])

    def test_the_go_is_the_product_owners_words_never_a_ruling_or_a_decision_without_a_quote(self):
        for kw in ({"quote": None}, {"quote": None, "ruling": True}):
            with self.assertRaisesRegex(SystemExit, "only with the product owner's words|only ever the product owner's own words"):
                self.decide("build go for NEB-1: now", **kw)
        self.assertIsNone(fc.fc_tasks.build_go(self.proj))
        with self.assertRaises(SystemExit):
            self.main("run")

    def test_only_a_line_that_starts_with_build_go_is_a_go(self):
        self.decide("the design is approved", quote="build it, looks good")
        self.decide("we build go-karts in v2", quote="ok")
        self.assertIsNone(fc.fc_tasks.build_go(self.proj))

    def test_away_yolo_night_and_the_factory_start_without_a_go(self):
        for mode in ("away", "yolo", "night"):
            (self.proj / "results" / "yolo.json").write_text(json.dumps({"mode": mode, "since": "2026-12-02 09:00:00", "decisions": []}))
            self.assertEqual(self.main("run"), ["run"], mode)
        (self.proj / "results" / "yolo.json").unlink()
        with self.assertRaises(SystemExit):
            self.main("run")
        self.factory["dispatched"] = {"NEB-5": {"feature": "NEB-1", "project": "shop"}}
        self.assertEqual(self.main("run"), ["run"])
        self.factory["dispatched"] = {"NEB-5": {"feature": "NEB-2", "project": "other"}}
        with self.assertRaises(SystemExit):
            self.main("run")

    def test_planning_commands_are_not_held_by_the_gate(self):
        self.decide("the design is approved")
        ran = []
        with mock.patch.object(fc.fc_buildgo, "require", side_effect=AssertionError("gated")), mock.patch.object(fc.fc_spec, "cmd_spec_check", lambda a: ran.append(1)), \
                mock.patch.object(sys, "argv", ["compose", "spec-check", "--repo", str(self.root), "--project", "shop"]), \
                mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_config, "apply_config", return_value="default"):
            fc.main()
        self.assertEqual(ran, [1])
