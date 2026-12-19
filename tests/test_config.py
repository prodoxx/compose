import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, os, sys, unittest
from pathlib import Path
from unittest import mock
# tests/test_modules.py fails a test file without the next line
os.environ["HERDR_ENV"] = ""
_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_config


class CompactConfig(unittest.TestCase):
    def setUp(self):
        saved = dict(vars(fc_config)); self.addCleanup(lambda: vars(fc_config).update(saved))

    def apply(self, compact):
        with mock.patch.object(fc_config, "read_config", return_value={"compact": compact}): fc_config.apply_config(move=False)

    def test_compact_keys_are_checked(self):
        for compact, msg in (({"minimum": 0}, "compact.minimum must be a whole number of 1 or more, not 0"),
                             ({"idle_seconds": -1}, "compact.idle_seconds must be a whole number of 0 or more, not -1"),
                             ({"minimum": True}, "compact.minimum must be a whole number of 1 or more, not True"),  # a bool is not a whole number
                             ({"judged": "no"}, "compact.judged must be true or false, not 'no'")):
            with self.assertRaises(SystemExit) as c: self.apply(compact)
            self.assertEqual(c.exception.code, f"{fc_config.CONFIG_PATH}: {msg}")
        self.apply({"ceiling": 180000})
        self.assertEqual(fc_config.COMPACT, {**fc_config.COMPACT_DEFAULTS, "ceiling": 180000})

    def test_the_restart_point_is_a_whole_number_and_zero_turns_it_off(self):  # #634
        self.assertEqual(fc_config.COMPACT_DEFAULTS["restart"], 120000)
        for bad in (-1, 1.5, "120k"):
            with self.assertRaises(SystemExit) as c: self.apply({"restart": bad})
            self.assertEqual(c.exception.code, f"{fc_config.CONFIG_PATH}: compact.restart must be a whole number of 0 or more, not {bad!r}")
        self.apply({"restart": 0})
        self.assertEqual(fc_config.COMPACT["restart"], 0)

    def test_the_ceiling_is_not_below_the_minimum(self):
        with self.assertRaises(SystemExit) as c: self.apply({"minimum": 90000, "ceiling": 80000})
        self.assertEqual(c.exception.code, f"{fc_config.CONFIG_PATH}: compact.ceiling must not be below compact.minimum")
        self.apply({"minimum": 90000, "ceiling": 90000})
        self.assertEqual((fc_config.COMPACT["minimum"], fc_config.COMPACT["ceiling"]), (90000, 90000))

    def test_compact_is_an_object_of_known_settings(self):
        for compact, msg in (([1], "compact must be an object of settings, not [1]"),
                             ("off", "compact must be an object of settings, not 'off'"),
                             ({"idle": 60}, "compact has no setting 'idle': it takes judged, minimum, budget, ceiling, idle_seconds, cooldown, restart")):
            with self.assertRaises(SystemExit) as c: self.apply(compact)
            self.assertEqual(c.exception.code, f"{fc_config.CONFIG_PATH}: {msg}")

    def test_the_env_var_turns_everything_off(self):
        with mock.patch.dict(os.environ, {"COMPOSE_NO_COMPACT": "1"}): self.assertEqual(fc_config.compact_off(), "COMPOSE_NO_COMPACT is set")
        with mock.patch.dict(os.environ, {"COMPOSE_NO_COMPACT": ""}): self.assertIsNone(fc_config.compact_off())


class FactoryConfig(unittest.TestCase):
    def setUp(self):
        saved = dict(vars(fc_config)); self.addCleanup(lambda: vars(fc_config).update(saved))  # apply_config sets module globals

    def apply(self, factory):
        with mock.patch.object(fc_config, "read_config", return_value={"factory": factory}): fc_config.apply_config(move=False)

    def test_factory_keys_must_be_whole_numbers(self):
        for factory, msg in (({"day_tickets": 0}, "factory.day_tickets must be a whole number of 1 or more, not 0"),
                             ({"turn_seconds": 5}, "factory.turn_seconds must be a whole number of 10 or more, not 5"),
                             ({"offer_snooze_minutes": 0}, "factory.offer_snooze_minutes must be a whole number of 1 or more, not 0")):
            with self.assertRaises(SystemExit) as c: self.apply(factory)
            self.assertEqual(c.exception.code, f"{fc_config.CONFIG_PATH}: {msg}")
        self.apply({"day_tickets": 3})
        self.assertEqual(fc_config.FACTORY, {**fc_config.FACTORY_DEFAULTS, "day_tickets": 3})

    def test_factory_labels_take_one_name_or_a_list_of_names(self):
        self.apply({"labels": " bug "}); self.assertEqual(fc_config.FACTORY["labels"], ["bug"])
        self.apply({"labels": ["bug", "qa finds"]}); self.assertEqual(fc_config.FACTORY["labels"], ["bug", "qa finds"])
        for bad in (["bug", ""], [3], {"bug": True}):
            with self.assertRaises(SystemExit) as c: self.apply({"labels": bad})
            self.assertEqual(c.exception.code, f"{fc_config.CONFIG_PATH}: factory.labels must be a label name or a list of label names, not {bad!r}")

    def test_factory_order_is_oldest_or_newest(self):
        self.apply({}); self.assertEqual(fc_config.FACTORY["order"], "oldest")
        self.apply({"order": "newest"}); self.assertEqual(fc_config.FACTORY["order"], "newest")
        with self.assertRaises(SystemExit) as c: self.apply({"order": "last"})
        self.assertEqual(c.exception.code, f'{fc_config.CONFIG_PATH}: factory.order must be "oldest" or "newest", not \'last\'')

    def test_a_workspace_sets_its_own_factory_labels(self):
        cfg = {"workspace": "work", "factory": {"day_tickets": 4}, "workspaces": {"work": {"factory": {"labels": ["bug"]}}}}
        with mock.patch.object(fc_config, "read_config", return_value=cfg): fc_config.apply_config(move=False)
        self.assertEqual((fc_config.FACTORY["labels"], fc_config.FACTORY["day_tickets"]), (["bug"], 4))

    def test_models_review_takes_an_id_or_a_model_with_an_effort(self):  # 606: the object went out as the model id
        def review(value):
            with mock.patch.object(fc_config, "read_config", return_value={"models": {"review": value}}): fc_config.apply_config(move=False)
            return fc_config.REVIEW_MODEL, fc_config.REVIEW_EFFORT
        self.assertEqual(review({"model": "claude:claude-opus-5-5", "effort": "high"}), ("claude:claude-opus-5-5", "high"))
        self.assertEqual((review("openai/gpt-oss-120b"), review(None)), (("openai/gpt-oss-120b", None), (None, None)))
        for bad, msg in (({"effort": "high"}, "models.review must be a model id, {\"model\": ..., \"effort\": ...}, or null, not {'effort': 'high'}"),
                         ({"model": "openai/gpt-oss-120b", "effort": "high"}, "models.review takes an effort only with a claude: model id, not 'openai/gpt-oss-120b'"),
                         ({"model": "claude:claude-opus-5-5", "effort": "huge"}, "models.review effort must be low, medium, high, xhigh, max for claude:claude-opus-5-5, not 'huge'")):
            with self.assertRaises(SystemExit) as c: review(bad)
            self.assertEqual(c.exception.code, f"{fc_config.CONFIG_PATH}: {msg}")

    def test_a_claude_review_runs_at_its_effort(self):
        import fc_models
        with mock.patch.object(fc_config, "REVIEW_MODEL", "claude:claude-opus-5-5"), mock.patch.object(fc_config, "REVIEW_EFFORT", "high"), \
             mock.patch.object(fc_models.fc_claude, "claude_json", return_value='{"ok": 1}') as cj:
            self.assertEqual(fc_models.fast_json({"TEXT_MODEL": "claude:claude-opus-5-5"}, "s", "u"), {"ok": 1})
            fc_models.fast_json({"TEXT_MODEL": "claude:claude-haiku-5-5"}, "s", "u")
        self.assertEqual([c.kwargs["effort"] for c in cj.call_args_list], ["high", None])

    def test_night_keys_are_checked(self):
        for factory, msg in (({"night_until": "7am"}, "factory.night_until must be HH:MM, not '7am'"),
                             ({"night_budget": -1}, "factory.night_budget must be a number of dollars, 0 or more, not -1"),
                             ({"night_tickets": 0}, "factory.night_tickets must be a whole number of 1 or more, not 0"),
                             ({"prep_ahead": -1}, "factory.prep_ahead must be a whole number of 0 or more, not -1")):
            with self.assertRaises(SystemExit) as c: self.apply(factory)
            self.assertEqual(c.exception.code, f"{fc_config.CONFIG_PATH}: {msg}")


class ScratchRefusal(unittest.TestCase):
    """The commands that need the real workspace stop on a scratch config (a compose under `compose timed`) with one line."""
    def refuse(self, config, cmd, action=None):
        with mock.patch.object(fc_config, "CONFIG_PATH", Path(config)):
            try:
                fc_config.refuse_scratch(cmd, action)
            except SystemExit as e:
                return e.code

    def test_a_scratch_config_refuses_every_command_that_needs_the_workspace_naming_timed(self):
        scratch = fc_config.fc_core.scratch_config()
        for cmd in ("run", "resume", "verify", "review", "bench", "triage", "stack", "land", "clean", "testcrews", "designcrews"):
            self.assertEqual(self.refuse(scratch, cmd), f"compose {cmd} needs the active workspace, but runs on a scratch config with no "
                             "workspace and no keys, as every command under `compose timed` does: run compose's own commands directly")
        self.assertIn("compose crew start needs the active workspace", self.refuse(scratch, "crew", "start"))
        self.assertIn("compose crew restart needs the active workspace", self.refuse(scratch, "crew", "restart"))

    def test_a_scratch_config_keeps_the_harmless_commands_and_actions_working(self):
        scratch = fc_config.fc_core.scratch_config()
        for cmd, action in (("workspace", None), ("status", None), ("projects", None), ("cost", None), ("show", None), ("tasks", None),
                            ("crew", "list"), ("crew", "read"), ("crew", "stop"), ("sync", None), ("linear", "get")):
            self.assertIsNone(self.refuse(scratch, cmd, action), (cmd, action))

    def test_the_real_config_refuses_nothing(self):
        real = Path(hermetic.mkdtemp(prefix="compose-home-")) / "config.json"
        for cmd in fc_config.NEEDS_WORKSPACE:
            self.assertIsNone(self.refuse(real, cmd, "start"), cmd)


if __name__ == "__main__":
    unittest.main()
