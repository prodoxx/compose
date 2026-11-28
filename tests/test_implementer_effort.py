import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
# tests/test_modules.py fails a test file without the next line
os.environ["HERDR_ENV"] = ""
_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_config, fc_harness, fc_implement, fc_models, fc_proc

PI = "pi:openrouter-fast/z-ai/glm-5.3-flash@preset/glm-5-3-flash-fast"


class EffortConfig(unittest.TestCase):
    """models.implementer, fallback and fix take {"model", "effort"} like a crew entry, and each model's effort is checked."""
    def setUp(self):
        saved = dict(vars(fc_config)); self.addCleanup(lambda: vars(fc_config).update(saved))
        env = dict(os.environ); self.addCleanup(lambda: (os.environ.clear(), os.environ.update(env)))

    def apply(self, models):
        with mock.patch.object(fc_config, "read_config", return_value={"models": models}): fc_config.apply_config(move=False)

    def test_an_entry_names_the_model_and_its_effort(self):
        self.apply({"implementer": {"model": "claude:claude-sonnet-5-5", "effort": "high"}, "fallback": {"model": PI, "effort": "medium"},
                    "fix": {"model": "codex:gpt-6-sol", "effort": "xhigh"}})
        self.assertEqual((fc_config.DEFAULT_MODEL, fc_config.FALLBACK_MODEL, os.environ["COMPOSE_FIX_MODEL"]), ("claude:claude-sonnet-5-5", PI, "codex:gpt-6-sol"))
        self.assertEqual([fc_config.effort_for(m) for m in ("claude:claude-sonnet-5-5", PI, "codex:gpt-6-sol")], ["high", "medium", "xhigh"])

    def test_a_plain_id_keeps_the_harness_default_and_tiers_give_theirs(self):
        self.apply({"implementer": PI})
        self.assertEqual(fc_config.DEFAULT_MODEL, PI)
        self.assertIsNone(fc_config.effort_for(PI))
        self.assertEqual(fc_config.effort_for("claude:claude-opus-5-5"), "high")  # the default frontier tier's entry
        self.apply({"implementer": {"model": "claude:claude-opus-5-5", "effort": "low"}})
        self.assertEqual(fc_config.effort_for("claude:claude-opus-5-5"), "low")  # the implementer's own entry wins over its tier's

    def test_an_effort_its_harness_does_not_take_stops_the_config(self):
        for models, msg in (({"implementer": {"model": "claude:claude-sonnet-5-5", "effort": "minimal"}},
                             "models.implementer effort must be low, medium, high, xhigh, max for claude:claude-sonnet-5-5, not 'minimal'"),
                            ({"fallback": {"model": "codex", "effort": "max"}}, "models.fallback effort must be none, minimal, low, medium, high, xhigh for codex, not 'max'"),
                            ({"fix": {"model": "openrouter/x", "effort": ""}}, "models.fix effort must be a non-empty string for openrouter/x, not ''"),
                            ({"implementer": {"effort": "high"}}, "models.implementer must be a model id or {\"model\": ..., \"effort\": ...}, not {'effort': 'high'}"),
                            ({"tiers": {"cheap": [{"model": PI, "effort": "huge"}]}},
                             f"models.tiers.cheap {PI} effort must be off, minimal, low, medium, high, xhigh, max for {PI}, not 'huge'")):
            with self.assertRaises(SystemExit) as c: self.apply(models)
            self.assertEqual(c.exception.code, f"{fc_config.CONFIG_PATH}: {msg}")
        self.apply({"implementer": {"model": "openrouter/x", "effort": "max"}})  # OpenCode's variants are its provider's own names
        self.assertEqual(fc_config.effort_for("openrouter/x"), "max")

    def test_a_codex_stand_in_keeps_the_implementer_effort(self):
        block = fc_config._stand_in_block({"models": {"implementer": {"model": "claude:claude-sonnet-5-5", "effort": "high"}}}, "codex")
        self.assertEqual(block["models"]["implementer"], {"model": "codex", "effort": "high"})


class EffortReachesTheHarness(unittest.TestCase):
    """Each harness gets the configured effort in its own flag; none set leaves pi at low thinking and the others at their default."""
    def setUp(self):
        p = mock.patch.object(fc_config, "EFFORTS", {}); p.start(); self.addCleanup(p.stop)
        self.run = mock.Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
        p = mock.patch.object(fc_proc, "run", self.run); p.start(); self.addCleanup(p.stop)
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.wt = Path(d.name) / "wt"; self.wt.mkdir()

    def argv(self, model, effort=None):
        fc_config.EFFORTS.clear()
        if effort:
            fc_config.EFFORTS[model] = effort
        self.run.reset_mock()
        try:
            fc_implement.implementer(str(self.wt), model, "do it")
        except Exception:  # an empty reply raises after the command ran; the argv is what is checked
            pass
        return [str(a) for a in self.run.call_args.args[0]]

    def flag(self, argv, name):
        return argv[argv.index(name) + 1] if name in argv else None

    def test_claude_takes_effort(self):
        self.assertEqual(self.flag(self.argv("claude:claude-sonnet-5-5", "high"), "--effort"), "high")
        self.assertIsNone(self.flag(self.argv("claude:claude-sonnet-5-5"), "--effort"))

    def test_pi_takes_thinking_and_keeps_low_by_default(self):
        self.assertEqual(self.flag(self.argv(PI, "high"), "--thinking"), "high")
        self.assertEqual(self.flag(self.argv(PI), "--thinking"), "low")

    def test_opencode_takes_variant(self):
        self.assertEqual(self.flag(self.argv("openrouter/openai/gpt-oss-120b", "high"), "--variant"), "high")
        self.assertIsNone(self.flag(self.argv("openrouter/openai/gpt-oss-120b"), "--variant"))

    def test_codex_takes_model_reasoning_effort(self):
        self.assertIn('model_reasoning_effort="high"', self.argv("codex:gpt-6-sol", "high"))
        self.assertFalse(any(a.startswith("model_reasoning_effort") for a in self.argv("codex:gpt-6-sol")))

    def test_herdr_pi_starts_at_the_effort(self):
        started = mock.Mock(side_effect=RuntimeError("stop after the launch line"))
        task = {"meta": {"id": "T1"}, "proj": Path("/tmp/proj"), "space": "s"}
        with mock.patch.object(fc_implement.fc_fleet, "start_implementer", started), self.assertRaises(RuntimeError):
            fc_implement.herdr_pi(str(self.wt), PI[3:], "do it", None, task, effort="medium")
        args = started.call_args.args[6]
        self.assertEqual(args[args.index("--thinking") + 1], "medium")


if __name__ == "__main__":
    unittest.main()
