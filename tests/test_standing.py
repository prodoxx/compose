import hermetic  # first: no test sees the real home
import contextlib, io, json, os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import importlib.machinery, importlib.util, sys
os.environ["HERDR_ENV"] = ""
_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_openstacks, fc_standing


class Standing(unittest.TestCase):
    """Standing permissions and review policy (#544): project verify.json over the workspace over the config's top level, read on every call."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "hw"
        (self.proj / "results").mkdir(parents=True)
        self.cfg = {}
        patch = mock.patch.object(fc.fc_config, "read_config", lambda: self.cfg); patch.start(); self.addCleanup(patch.stop)

    def verify(self, **kw):
        (self.proj / "verify.json").write_text(json.dumps(kw))

    def test_nothing_set_is_everything_off_and_pr_ready_as_compose_always_did(self):
        self.assertEqual([fc_standing.get(k, self.proj) for k in fc.fc_core.STANDING_KEYS],
                         [(False, "default"), (False, "default"), (True, "default"), (False, "default"), ("off", "default"), (None, "default")])
        self.assertEqual(fc_standing.lines(self.proj)[0][:8], "none set")
        self.assertEqual(fc_standing.event(self.proj), [])

    def test_the_most_specific_level_wins_and_says_where_it_came_from(self):
        self.cfg = {"workspace": "work", "push_stack": True, "land": "low", "max_open_stacks": 5,
                    "workspaces": {"work": {"push_stack": False, "land": "low,medium"}}}
        self.verify(land="off")
        got = lambda k: fc_standing.get(k, self.proj)
        self.assertEqual(got("land"), ("off", "project verify.json"))
        self.assertEqual(got("push_stack"), (False, "workspace work"))
        self.assertEqual(got("max_open_stacks"), (5, "config top level"))
        self.assertEqual(fc_standing.get("land", None), ("low,medium", "workspace work"))  # no project: the factory's view
        self.verify(push_stack=True, land="low, medium", max_open_stacks=None)  # null is a set value: no limit
        self.assertEqual((got("push_stack"), got("land"), got("max_open_stacks")),
                         ((True, "project verify.json"), ("low,medium", "project verify.json"), (None, "project verify.json")))
        self.assertEqual(fc_standing.land_levels(self.proj), {"low", "medium"})

    def test_the_default_workspace_and_a_workspace_the_config_does_not_hold_read_the_top_level(self):
        self.cfg = {"force_push_stack": True, "workspaces": {"work": {"pr_ready": False}}}
        self.assertEqual(fc_standing.get("force_push_stack", self.proj), (True, "config top level"))
        self.assertEqual(fc_standing.get("pr_ready", self.proj), (True, "default"))
        self.cfg["workspace"] = "work"
        self.assertEqual(fc_standing.get("pr_ready", self.proj), (False, "workspace work"))

    def test_a_value_that_is_not_one_is_the_default_never_the_next_level(self):
        self.cfg = {"push_stack": True}
        for bad in ("true", 1, None, "yes"):
            self.verify(push_stack=bad)
            v, where = fc_standing.get("push_stack", self.proj)
            self.assertFalse(v, bad)
            self.assertIn("must be true or false, ignored", where)
        self.verify(land="all", max_open_stacks=0)
        self.assertEqual(fc_standing.get("land", self.proj)[0], "off")
        self.assertIsNone(fc_standing.get("max_open_stacks", self.proj)[0])
        (self.proj / "verify.json").write_text("not json")  # a file that does not read is an empty level
        self.assertEqual(fc_standing.get("push_stack", self.proj), (True, "config top level"))

    def test_apply_config_refuses_a_bad_value_naming_the_key(self):
        saved = dict(vars(fc.fc_config)); self.addCleanup(lambda: vars(fc.fc_config).update(saved))
        for key, bad, words in (("push_stack", "yes", "must be true or false"), ("land", "high", 'must be "off"'), ("max_open_stacks", 0, "must be a whole number of 1")):
            self.cfg = {"workspace": "w", "workspaces": {"w": {key: bad}}}
            with self.subTest(key), self.assertRaises(SystemExit) as e:
                fc.fc_config.apply_config(move=False)
            self.assertIn(f"{key} {words}", str(e.exception))
        self.cfg = {"push_stack": True, "land": "low,medium", "max_open_stacks": 3, "pr_ready": False}
        fc.fc_config.apply_config(move=False)

    def test_push_stack_and_force_push_stack_are_the_standing_go_for_the_push_and_the_force_push(self):
        t = fc.fc_tasks
        self.assertFalse(t.submit_after_verify(self.proj))
        self.cfg = {"push_stack": True}
        self.assertTrue(t.submit_after_verify(self.proj))
        self.assertFalse(t.force_push(self.proj))
        self.assertEqual(t.push_stance(self.proj), "auto")
        self.assertEqual(t.verify_submit(self.proj, True), "running")
        self.cfg = {"workspace": "w", "workspaces": {"w": {"force_push_stack": True}}}
        self.assertTrue(t.force_push(self.proj))
        self.assertTrue(t.submit_after_verify(self.proj))
        self.assertIn("force_push_stack", t.standing_push(self.proj))
        self.verify(submit_after_verify=False)  # an explicit no in the project keeps the stack local, as it always did
        self.assertFalse(t.submit_after_verify(self.proj))
        self.assertTrue(t.force_push(self.proj))
        self.verify(force_push=True)  # the older verify.json key still reads as force_push_stack
        self.cfg = {}
        self.assertTrue(t.force_push(self.proj))

    def test_a_config_read_on_every_call_never_loses_the_go(self):
        self.cfg = {"push_stack": True}
        self.assertTrue(fc_standing.on("push_stack", self.proj))
        self.cfg = {}  # edited away: gone at once, nothing is held in memory
        self.assertFalse(fc_standing.on("push_stack", self.proj))

    def test_status_and_the_watch_name_each_policy_and_its_source(self):
        self.cfg = {"workspace": "w", "workspaces": {"w": {"land": "low"}}}
        self.verify(force_push_stack=True)
        out = "\n".join(fc_standing.lines(self.proj))
        self.assertIn("force_push_stack: true (project verify.json)", out)
        self.assertIn("land: low (workspace w)", out)
        self.assertTrue(fc_standing.event(self.proj)[0].startswith("event standing_policies "))
        fc.fc_core.atomic_write(self.proj / "results" / "land-policy.json", json.dumps({"at": "2026-12-19 10:00:00", "land": "low"}))
        self.assertIn("last landed by the land policy (low): 2026-12-19 10:00:00", fc_standing.lines(self.proj))


class Land(unittest.TestCase):
    """`compose land --policy`: merges only a stack whose every open PR has passing checks, no unresolved review thread and a risk the policy allows."""
    BODY = "## Why\nx\n\n## Risk Assessment\n{}\n\n## Tickets\n"

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.proj = self.repo / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "verify.json").write_text(json.dumps({"land": "low"}))
        self.risk, self.checks, self.threads, self.landed, self.said = {1: "✅ Low: ok"}, {1: "pass"}, {1: []}, [], []
        a = SimpleNamespace(repo=str(self.repo), project="p", policy=True, wait=False, yes=False)
        self.a = a
        gh = lambda args, cwd: SimpleNamespace(returncode=0, stdout=json.dumps({"body": self.BODY.format(self.risk[int(args[2])])}), stderr="")
        for patch in (mock.patch.object(fc.fc_ship, "gh", gh), mock.patch.object(fc.fc_core, "project_dir", lambda a: self.proj), mock.patch.object(fc.fc_ghevidence, "placements", lambda proj: [(n, f"b{n}", [], False) for n in self.threads]),
                      mock.patch.object(fc.fc_reviews, "threads", lambda repo, nums: {n: self.threads[n] for n in nums if n in self.threads}),
                      mock.patch.object(fc.fc_ship, "required_checks", lambda n, cwd, required=True: self.checks[n]),
                      mock.patch.object(fc.fc_ship, "cmd_land", lambda b: self.landed.append(b.yes)),
                      mock.patch.object(fc.fc_core, "say", self.said.append)):
            patch.start(); self.addCleanup(patch.stop)

    def run_land(self):
        fc.fc_autoland.cmd_land(self.a)
        return "\n".join(self.said)

    def test_a_low_risk_stack_with_green_checks_and_no_open_thread_lands_and_says_so(self):
        self.run_land()
        self.assertEqual(self.landed, [True])
        self.assertIn("LANDED", "\n".join(self.said))
        self.assertIn("last landed by the land policy (low)", fc_standing.lines(self.proj)[-1])

    def test_each_condition_alone_holds_it_back(self):
        for name, change, words in (("risk", lambda: self.risk.update({1: "⚠️ Medium: x"}), "says medium"), ("unjudged", lambda: self.risk.update({1: ""}), "says nothing"),
                                    ("checks", lambda: self.checks.update({1: "pending"}), "checks pending"), ("no checks", lambda: self.checks.update({1: "none"}), "report none"),
                                    ("thread", lambda: self.threads.update({1: [{"resolved": True}, {"resolved": False}]}), "1 review thread(s) unresolved")):
            with self.subTest(name):
                self.setUp(); change()
                self.assertIn(words, self.run_land())
                self.assertEqual(self.landed, [])

    def test_medium_lands_only_under_low_medium_and_a_policy_off_lands_nothing(self):
        self.risk[1] = "⚠️ Medium: x"
        (self.proj / "verify.json").write_text(json.dumps({"land": "low,medium"}))
        self.run_land()
        self.assertEqual(self.landed, [True])
        self.landed.clear()
        (self.proj / "verify.json").write_text(json.dumps({"land": "off"}))
        self.assertIn("off", self.run_land())
        self.assertEqual(self.landed, [])

    def test_every_open_layer_must_qualify(self):
        self.risk[2], self.checks[2], self.threads[2] = "✅ Low: ok", "fail: build", []
        self.run_land()
        self.assertEqual(self.landed, [])

    def test_nothing_open_is_nothing_to_land(self):
        self.threads.clear()
        self.assertIn("merged or closed", self.run_land())
        self.assertEqual(self.landed, [])

    def test_without_policy_it_is_the_plain_land(self):
        self.a.policy = False
        self.run_land()
        self.assertEqual(self.landed, [False])


class MaxOpenStacks(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.projects = {}
        for n, numbers in (("a", {"l1": 1}), ("b", {"l1": 2, "l2": 3}), ("c", {})):
            proj = self.repo / ".compose" / n
            (proj / "results").mkdir(parents=True)
            (proj / "results" / "prs.json").write_text(json.dumps(numbers))
            self.projects[n] = (self.repo, proj)
        self.states = {1: "merged", 2: "merged", 3: "open"}
        self.cfg = {"max_open_stacks": 2}
        for patch in (mock.patch.object(fc.fc_core, "all_projects", lambda repo: self.projects), mock.patch.object(fc.fc_repos, "repo_name", lambda repo: "o/r"),
                      mock.patch.object(fc.fc_fleetview, "gh_states", lambda gh, nums: {n: {"state": self.states[n]} for n in nums if n in self.states}),
                      mock.patch.object(fc.fc_config, "read_config", lambda: self.cfg)):
            patch.start(); self.addCleanup(patch.stop)

    def test_a_stack_with_a_PR_that_is_not_merged_counts_and_one_with_none_does_not(self):
        self.assertEqual(fc_openstacks.open_stacks(self.repo), 1)
        self.states[1] = "open"
        self.assertEqual(fc_openstacks.open_stacks(self.repo), 2)
        del self.states[1]  # gh cannot say: counted as open
        self.assertEqual(fc_openstacks.open_stacks(self.repo), 2)

    def test_the_factory_holds_new_features_at_the_limit_and_says_so_once(self):
        state, out = {"said": {}}, []
        self.assertFalse(fc_openstacks.hold(self.repo, state, out))
        self.states[1] = "open"
        self.assertTrue(fc_openstacks.hold(self.repo, state, out))
        self.assertTrue(fc_openstacks.hold(self.repo, state, out))
        self.assertEqual(len(out), 1)
        self.assertIn("event factory=held max_open_stacks=2 open=2", out[0])
        self.cfg = {}  # no limit: never held
        self.assertFalse(fc_openstacks.hold(self.repo, state, out))


if __name__ == "__main__":
    unittest.main()
