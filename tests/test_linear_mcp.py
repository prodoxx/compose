import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, io, json, os, re, tempfile, unittest
from pathlib import Path
from unittest import mock
import sys
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_linearws  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
# every tool the Linear connector had in the last 30 days of sessions, with what it is told to run instead
USED = {"get_issue": "compose linear get", "list_issues": "compose linear list", "save_issue": "compose linear update", "whoami": "compose linear whoami",
        "list_projects": "compose linear projects", "list_comments": "compose linear get ENG-7 --comments", "save_comment": "compose linear comment", "list_documents": "compose linear doc",
        "list_users": "compose linear users", "delete_comment": "compose linear delete-comment", "list_teams": "compose linear teams", "list_milestones": "compose linear milestones", "list_issue_statuses": "compose linear states",
        "get_document": "compose linear doc get", "get_project": "compose linear projects", "extract_images": "compose linear download", "get_attachment": "compose linear attachments"}


class Hook(unittest.TestCase):
    """fc_hooks.linear_decision and the PreToolUse hook around it: a Linear MCP tool is denied, naming its `compose linear` equivalent, wherever the
    workspace has a Linear key, in a session of any role or none."""
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.config, self.auth = self.dir / "config.json", self.dir / "auth.json"
        for mod, name, value in ((fc.fc_config, "CONFIG_PATH", self.config), (fc.fc_config, "AUTH_PATH", self.auth)):
            p = mock.patch.object(mod, name, value); p.start(); self.addCleanup(p.stop)
        env = mock.patch.dict(os.environ); env.start(); self.addCleanup(env.stop)
        os.environ.pop("COMPOSE_ALLOW_LINEAR_MCP", None)
        self.keys({"default": {"openrouter": "or-key", "linear": "lin-key"}})

    def keys(self, workspaces, active=None):
        self.auth.write_text(json.dumps({"workspaces": workspaces}))
        self.config.write_text(json.dumps({"workspace": active} if active else {}))

    def decide(self, tool, **ti):
        return fc.fc_hooks.linear_decision(tool, ti)

    def test_every_tool_of_every_linear_server_is_denied_naming_its_equivalent(self):
        for server in ("claude_ai_Linear", "linear", "plugin_linear_linear", "Linear"):
            for name, use in USED.items():
                why = self.decide(f"mcp__{server}__{name}", id="ENG-7")
                self.assertTrue(why and why.startswith("compose: this machine's Linear work goes through `compose linear`, never the Linear MCP"), (server, name, why))
                self.assertIn(use, why, (server, name))
                self.assertIn(f"`{name}`", why)

    def test_the_call_s_own_id_goes_into_the_command_else_a_placeholder(self):
        self.assertIn("compose linear get JOB-9 --body --comments", self.decide("mcp__claude_ai_Linear__get_issue", id="JOB-9"))
        self.assertIn("compose linear get <id> --body --comments", self.decide("mcp__claude_ai_Linear__get_issue"))
        self.assertIn("compose linear get ENG-3 --comments", self.decide("mcp__claude_ai_Linear__list_comments", issueId="ENG-3"))
        self.assertIn("compose linear get <id>", self.decide("mcp__claude_ai_Linear__get_issue", id="x; rm -rf /"))  # an id that is no id is never put in a command

    def test_other_names_for_a_tool_and_a_tool_with_no_verb_get_a_reason_too(self):
        self.assertIn("compose linear create", self.decide("mcp__linear__create_issue"))
        self.assertIn("compose linear list", self.decide("mcp__linear__list_my_issues"))
        why = self.decide("mcp__claude_ai_Linear__save_milestone")
        self.assertIn("compose linear has no verb for `save_milestone`", why)
        self.assertIn("compose linear --help", why)
        self.assertNotIn("--any-project", why)

    def test_every_command_a_reason_names_is_a_verb_compose_linear_has(self):
        known = {"get", "list", "create", "update", "comment", "cancel", "labels", "project", "repos", "doc", "next-task-id", *fc_linearws.VERBS}
        for name, use in fc.fc_hooks.LINEAR_USE.items():
            for verb in re.findall(r"compose linear ([a-z][\w-]*)", use):
                self.assertIn(verb, known, (name, use))
        for name in (*fc.fc_hooks.LINEAR_SAME.values(), *USED):
            self.assertIn(name, fc.fc_hooks.LINEAR_USE)

    def test_nothing_else_is_denied(self):
        for tool in ("Read", "Bash", "mcp__plugin_figma_figma__use_figma", "mcp__framelink-figma__get_figma_data", "mcp__claude_ai_Notion__notion-fetch",
                     "mcp__other__linear_get_issue", "mcp__claude_ai_Linear", "mcp__", "", None):
            self.assertIsNone(self.decide(tool), tool)

    def test_a_workspace_without_a_linear_key_is_never_denied(self):
        self.keys({"default": {"openrouter": "or-key"}})
        self.assertIsNone(self.decide("mcp__claude_ai_Linear__get_issue"))
        self.auth.unlink()
        self.assertIsNone(self.decide("mcp__claude_ai_Linear__get_issue"))
        self.config.unlink()
        self.assertIsNone(self.decide("mcp__claude_ai_Linear__get_issue"))
        self.keys({"default": {"linear": "lin-key"}}, active="other")  # the workspace `other` is the active one: its own key, else default's
        self.assertIsNotNone(self.decide("mcp__claude_ai_Linear__get_issue"))
        self.keys({"default": {}, "other": {"linear": "lin-key"}}, active="work")
        self.assertIsNone(self.decide("mcp__claude_ai_Linear__get_issue"))  # the key belongs to another workspace
        self.keys({"default": {}, "work": {"linear": "lin-key"}}, active="work")
        self.assertIsNotNone(self.decide("mcp__claude_ai_Linear__get_issue"))

    def test_unreadable_files_allow_and_never_raise(self):
        for broken in ("{not json", "[]", '"x"'):
            self.config.write_text(broken)
            self.assertIsNone(self.decide("mcp__claude_ai_Linear__get_issue"), broken)
        self.config.write_text("{}")
        self.auth.write_text("{not json")
        self.assertIsNone(self.decide("mcp__claude_ai_Linear__get_issue"))

    def test_the_product_owner_can_allow_the_connector_in_the_session_s_environment(self):
        os.environ["COMPOSE_ALLOW_LINEAR_MCP"] = "1"
        self.assertIsNone(self.decide("mcp__claude_ai_Linear__get_issue"))

    def guard(self, tool, role=None, **ti):
        env = {"COMPOSE_ROLE": role} if role else {}
        out = io.StringIO()
        ev = json.dumps({"tool_name": tool, "cwd": str(self.dir), "tool_input": ti})
        with mock.patch.dict(os.environ, env), mock.patch.object(sys, "stdin", io.StringIO(ev)), mock.patch.object(sys, "stdout", out):
            if not role:
                os.environ.pop("COMPOSE_ROLE", None)
            fc.fc_hooks.cmd_guard(None)
        return json.loads(out.getvalue())["hookSpecificOutput"] if out.getvalue() else None

    def test_the_hook_denies_the_tool_call_for_a_session_of_any_role_or_none(self):
        for role in (None, "orchestrator", "planner", "crew", "implementer"):
            out = self.guard("mcp__claude_ai_Linear__list_issues", role, query="x")
            self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"), role)
            self.assertIn("compose linear list", out["permissionDecisionReason"])
        self.assertIsNone(self.guard("Read", None, file_path=str(self.dir / "x")))
        self.keys({"default": {"openrouter": "or-key"}})
        self.assertIsNone(self.guard("mcp__claude_ai_Linear__list_issues", None))

    def test_the_plugin_routes_linear_tools_to_the_guard(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
        routed = lambda tool: [h["hooks"][0]["command"] for h in hooks if re.search(h["matcher"], tool)]
        for tool in [f"mcp__{s}__{n}" for s in ("claude_ai_Linear", "linear", "plugin_linear_linear", "Linear") for n in (*USED, "save_milestone")]:
            self.assertTrue(any(c.endswith('compose" guard') for c in routed(tool)), tool)
        for tool in ("mcp__claude_ai_Notion__notion-fetch", "mcp__framelink-figma__get_figma_data", "Read"):
            self.assertEqual(routed(tool), [], tool)


if __name__ == "__main__":
    unittest.main()
