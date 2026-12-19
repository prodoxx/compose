import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
# tests/test_modules.py fails a test file without the next line
os.environ["HERDR_ENV"] = ""
_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_config, fc_where  # noqa: E402


class Where(unittest.TestCase):
    def setUp(self):
        self.cfg = Path(tempfile.mkdtemp()) / "config.json"
        self.proj = Path(tempfile.mkdtemp()) / "demo"
        self.proj.mkdir()
        for p in (mock.patch.object(fc_config, "CONFIG_PATH", self.cfg), mock.patch.dict(os.environ, clear=False)):
            p.start(); self.addCleanup(p.stop)
        for var in ("BP_HOST", "BP_LOCAL_RUNS"):
            os.environ.pop(var, None)

    def config(self, doc, project=None):
        self.cfg.write_text(json.dumps(doc))
        if project is not None:
            (self.proj / "verify.json").write_text(json.dumps(project))

    def test_nothing_set_is_this_mac_and_local_runs_allowed(self):
        w = fc_where.resolve(self.proj)
        self.assertEqual((w.browser_host, w.verify_host, w.verify_e2e_on, w.local_runs), (None, None, "local", "allow"))
        self.assertEqual(fc_where.bp_env(self.proj), {})
        self.assertEqual(fc_where.line(w), "verify on this Mac, e2e on this Mac; hand tests on this Mac; local runs allow")

    def test_the_most_specific_level_wins_and_says_where_each_came_from(self):
        self.config({"browser_host": "air", "verify_host": "mini", "local_runs": "deny", "workspace": "work",
                     "workspaces": {"work": {"browser_host": "studio", "local_runs": "allow"}}}, {"browser_host": "pro"})
        w = fc_where.resolve(self.proj)
        self.assertEqual((w.browser_host, w.verify_host, w.local_runs), ("pro", "mini", "allow"))
        self.assertEqual(w.source, {"browser_host": "project demo", "verify_host": "top level", "verify_e2e_on": "default", "local_runs": "workspace work"})
        self.assertEqual(fc_where.resolve().browser_host, "studio")  # no project: the workspace's
        self.assertEqual(fc_where.line(w), "verify on mini (top level), e2e on mini; hand tests on pro (project demo); local runs allow (workspace work)")

    def test_a_project_can_turn_a_host_off_with_null_or_empty(self):
        for off in (None, ""):
            self.config({"browser_host": "air"}, {"browser_host": off})
            w = fc_where.resolve(self.proj)
            self.assertIsNone(w.browser_host)
            self.assertEqual(fc_where.bp_env(self.proj), {"BP_HOST": ""})  # an explicit none reaches bp, over the top level's host

    def test_the_environment_beats_every_level_as_it_does_for_bp(self):
        self.config({"browser_host": "air", "local_runs": "deny"}, {"browser_host": "pro"})
        with mock.patch.dict(os.environ, {"BP_HOST": "me@mini", "BP_LOCAL_RUNS": "allow"}):
            w = fc_where.resolve(self.proj)
            self.assertEqual((w.browser_host, w.local_runs), ("me@mini", "allow"))
        with mock.patch.dict(os.environ, {"BP_HOST": ""}):
            self.assertIsNone(fc_where.resolve(self.proj).browser_host)

    def test_verify_e2e_on_defaults_to_the_verify_host_when_there_is_one(self):
        self.config({"verify_host": "mini"})
        w = fc_where.resolve(self.proj)
        self.assertEqual((w.verify_e2e_on, w.e2e_runner, w.e2e_browser), ("verify_host", "mini", None))
        self.config({"verify_host": "mini", "browser_host": "air", "verify_e2e_on": "browser_host"})
        w = fc_where.resolve(self.proj)
        self.assertEqual((w.e2e_runner, w.e2e_browser), ("mini", "air"))
        self.config({"verify_host": "mini", "verify_e2e_on": "local"})
        w = fc_where.resolve(self.proj)
        self.assertEqual((w.e2e_runner, w.e2e_browser), (None, None))

    def test_a_value_that_cannot_be_used_stops_naming_its_level(self):
        for doc, project, text in (({"verify_host": "-oProxyCommand=x"}, {}, "verify_host '-oProxyCommand=x' (top level)"),
                                   ({}, {"browser_host": 5}, "browser_host 5 (project demo)"),
                                   ({"local_runs": "maybe"}, {}, "local_runs 'maybe' (top level) must be one of: allow, deny"),
                                   ({"workspace": "w", "workspaces": {"w": {"verify_e2e_on": "cloud"}}}, {}, "verify_e2e_on 'cloud' (workspace w) must be one of: browser_host, verify_host, local")):
            self.config(doc, project)
            with self.subTest(text), self.assertRaises(SystemExit) as c:
                fc_where.resolve(self.proj)
            self.assertIn(text, str(c.exception))

    def test_bp_env_hands_bp_what_is_set_and_never_guesses_when_a_value_is_bad(self):
        self.config({"browser_host": "air", "local_runs": "deny"})
        self.assertEqual(fc_where.bp_env(), {"BP_HOST": "air", "BP_LOCAL_RUNS": "deny"})
        self.config({"local_runs": "maybe"})
        self.assertEqual(fc_where.bp_env(), {})
        with mock.patch.dict(os.environ, {"BP_HOST": "pro"}):
            self.assertEqual(fc_where.bp_env(), {"BP_HOST": "pro"})

    def test_deny_names_everything_that_would_still_run_on_this_mac(self):
        self.config({"local_runs": "deny"})
        said = fc_where.conflicts(fc_where.resolve(self.proj))
        self.assertEqual(len(said), 3)
        self.assertTrue(any("no verify_host" in s for s in said) and any("hand test" in s for s in said) and any("e2e stage" in s for s in said))
        self.config({"local_runs": "deny", "verify_host": "mini", "browser_host": "air"})
        self.assertEqual(fc_where.conflicts(fc_where.resolve(self.proj)), [])
        self.config({"local_runs": "deny", "verify_host": "mini", "browser_host": "air", "verify_e2e_on": "local"})
        self.assertEqual(len(fc_where.conflicts(fc_where.resolve(self.proj))), 1)
        self.config({"verify_e2e_on": "verify_host"})  # wrong even when local runs are allowed
        self.assertIn("no verify_host", fc_where.conflicts(fc_where.resolve(self.proj))[0])
        self.config({"verify_e2e_on": "browser_host"})
        self.assertIn("no browser_host", fc_where.conflicts(fc_where.resolve(self.proj))[0])

    def test_a_projects_choice_reaches_the_implementers_and_teammates_it_starts(self):
        self.config({"browser_host": "air"}, {"browser_host": "pro", "local_runs": "deny"})
        want = {"BP_HOST": "pro", "BP_LOCAL_RUNS": "deny"}
        self.assertEqual(fc_where.bp_env(self.proj), want)
        with mock.patch.object(fc.fc_models, "pi_turn", return_value=("s", "", 0, {})) as pi:
            fc.fc_implement.implementer(str(self.proj), "pi:x/y", "hi", task={"proj": self.proj})
        self.assertEqual(pi.call_args.kwargs["proj"], self.proj)  # pi_turn builds its env from it
        with mock.patch.object(fc.fc_models.fc_proc, "run", return_value=mock.Mock(stdout="", stderr="", returncode=0)) as run, \
                mock.patch.object(fc.fc_models, "pi_agent_dir", return_value="/x"), mock.patch.object(fc.fc_models, "pi_turn_state", return_value=None):
            try:
                fc.fc_models.pi_turn(str(self.proj), "x/y", "hi", proj=self.proj)
            except Exception:  # noqa: BLE001  only the env it passed on is looked at
                pass
        self.assertEqual({k: v for k, v in run.call_args.kwargs["env"].items() if k in want}, want)


if __name__ == "__main__":
    unittest.main()
