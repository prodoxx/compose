import hermetic  # first: no test sees the real home
import http.client, io, json, os, re, stat, subprocess, sys, tempfile, time, unittest, urllib.error, urllib.parse
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
sys.modules.pop("compose", None)  # another test file may have imported it against the fc_ modules just dropped
import compose as fc
import fc_steps, fc_auth, fc_checks, fc_textmodel

CLI = str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")
TOOLS = {"herdr": "0.9.3", "treehouse": "v3.1.2", "trail": "0.23.0", "gh": "gh version 2.94.0", "pi": "1.0.3", "claude": "2.1.301 (Claude Code)", "npx": "11.19.0", "bp": ""}
SKILLS = (".claude/skills/herdr/SKILL.md", ".claude/plugins/cache/official/superpowers/7.0.0/skills/writing-plans/SKILL.md", ".config/figma-context-mcp/.env",
          ".claude/plugins/cache/official/superpowers/7.0.0/skills/brainstorming/SKILL.md")


class Doctor(unittest.TestCase):
    """check_deps walks the setup steps table with its check: one MISSING line per row that is not ok, and only the required
    rows come back (those stop init)."""
    def setUp(self):
        self.bin = Path(tempfile.mkdtemp()) / "bin"
        self.bin.mkdir()
        self.home = Path(tempfile.mkdtemp())
        for tool, version in TOOLS.items():
            self.fake(tool, version)
        for s in SKILLS:
            (self.home / s).parent.mkdir(parents=True)
            (self.home / s).write_text("# skill")
        (self.home / ".claude.json").write_text(json.dumps({"mcpServers": {"framelink-figma": {"command": "npx"}}}))
        self.herdr_config('[ui.toast]\ndelivery = "off"\n\n[ui.sound]\nenabled = false\n')
        self.env = mock.patch.dict(os.environ, {"PATH": str(self.bin), "HOME": str(self.home)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def fake(self, tool, version, body=""):
        f = self.bin / tool
        f.write_text(f"#!/bin/sh\n{body}\necho '{version}'\n")
        f.chmod(stat.S_IRWXU)

    def herdr_config(self, text):
        (self.home / ".config" / "herdr").mkdir(parents=True, exist_ok=True)
        (self.home / ".config" / "herdr" / "config.toml").write_text(text)

    def deps(self, role=None):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            bad = fc.fc_init.check_deps(role)
        return bad, [l for l in out.getvalue().splitlines() if l.startswith("MISSING")]

    def rows(self, *names):  # the real rows by name, in table order
        return mock.patch.object(fc_steps, "STEPS", tuple(r for r in fc_steps.STEPS if r[0] in names))

    def test_rows_report_misses_floors_and_levels(self):
        fake = mock.patch.object(fc_steps, "STEPS", (
            ("herdr", "herdr", "see https://herdr.dev", "required", False, "run"),
            ("treehouse", "treehouse", "brew install treehouse", "default", False, "run"),
            ("gh stack", ["gh", "stack", "--version"], "gh extension install github/gh-stack", "required", False, "run"),
            ("herdr skill", SKILLS[0], "herdr --skill", "required", False, "run"),
            ("superpowers", ".claude/plugins/cache/*/superpowers/*/skills/writing-plans/SKILL.md", "claude plugin install superpowers", "default", True, "run"),
            ("framelink-figma", lambda c: ("framelink-figma" in fc_steps.user_mcp_servers(), ""), "claude mcp add x", "designer", True, "run")))
        with fake:
            self.assertEqual(self.deps(), ([], []))
            self.fake("herdr", "herdr 0.8.0")
            self.fake("treehouse", "v2.0.1")
            self.fake("gh", "gh version 2.94.0", body='[ "$1" = stack ] && exit 1')
            (self.home / SKILLS[0]).unlink()
            (self.home / SKILLS[1]).unlink()
            (self.home / ".claude.json").unlink()
            self.assertEqual(self.deps(), (["herdr", "gh stack", "herdr skill"], [
                "MISSING: herdr: 0.8.0 is older than 0.9.3 (install: see https://herdr.dev)",
                "MISSING: treehouse: 2.0.1 is older than 3.1.2 (install: brew install treehouse) - optional",
                "MISSING: gh stack (install: gh extension install github/gh-stack)",
                "MISSING: herdr skill (install: herdr --skill)",
                "MISSING: superpowers (install: claude plugin install superpowers) - optional"]))
            self.assertEqual(self.deps("designer"), (["framelink-figma"], ["MISSING: framelink-figma (install: claude mcp add x)"]))

    def test_dangling_owned_link(self):
        self.home = self.home.resolve()
        os.environ["HOME"] = str(self.home)
        link = self.home / ".local" / "bin" / "compose"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.home / "gone" / "compose")
        with self.rows("compose CLI link"):
            self.assertEqual(self.deps(), (["compose CLI link"], [
                f"MISSING: compose CLI link: dangling link {link} -> {self.home}/gone/compose (install: compose setup)"]))

    def test_key_rows_name_the_key_never_a_value(self):
        auth = self.home / ".config" / "compose" / "auth.json"
        auth.parent.mkdir(parents=True)
        auth.write_text(json.dumps({"workspaces": {"default": {"openrouter": "sk-or-test"}}}))
        (self.home / SKILLS[-1]).write_text("FIGMA_API_KEY=figd-test\n")
        out = io.StringIO()
        with mock.patch.object(fc.fc_config, "CONFIG_PATH", auth.parent / "config.json"), mock.patch.object(fc.fc_config, "AUTH_PATH", auth), \
             mock.patch.object(fc.fc_config, "ENV_FILE", auth.parent / ".env"), mock.patch.object(fc_steps, "FRAMELINK_ENV", self.home / SKILLS[-1]), \
             self.rows(*(r[0] for r in fc_steps.STEPS if r[5] == "key")), mock.patch("sys.stdout", out):
            bad = fc.fc_init.check_deps()
        self.assertEqual(("Linear key" in bad, "OpenRouter key" in bad, "framelink-figma token" in out.getvalue()), (True, False, False))
        self.assertEqual(len([l for l in out.getvalue().splitlines() if l.startswith("MISSING: Linear key") and "(install: " in l]), 1)
        self.assertFalse({"sk-or-test", "figd-test"} & set(re.findall(r"[\w-]+", out.getvalue())))

    def test_init_and_designer_start_stop_on_a_miss(self):
        (self.home / ".claude.json").unlink()
        repo = Path(tempfile.mkdtemp())  # not even a git repository: init must stop before it touches anything
        env = {**os.environ, "COMPOSE_NO_TREEHOUSE": "1"}
        r = subprocess.run([sys.executable, CLI, "init", "--project", "p", "--repo", str(repo)], capture_output=True, text=True, env=env)
        self.assertEqual((r.returncode, list(repo.iterdir())), (1, []))
        self.assertIn("init stopped", r.stderr)
        r = subprocess.run([sys.executable, CLI, "designer", "--project", "p", "--repo", str(repo)], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("MISSING: framelink-figma (", r.stdout)
        self.assertIn("designer stopped", r.stderr)


    GH_WARNING = "WARNING: gh is not logged in: compose bug reports are saved, not filed on GitHub (run: gh auth login)"
    BROWSER = "browser host: none (optional)"  # the optional line: printed after the warnings, before the problems
    RUNS = "runs: verify on this Mac, e2e on this Mac; hand tests on this Mac; local runs allow"  # printed right after it
    COMPACTION = "compaction: judged on, ceiling 150000"

    def doctor(self):
        """cmd_doctor in process over the rows the fakes stand for; returns (exit status, stdout lines)."""
        out, status = io.StringIO(), 0
        with mock.patch("sys.stdout", out), self.rows("gh", "gh stack", "claude"):
            try:
                fc.fc_init.cmd_doctor(None)
            except SystemExit as e:
                status = e.code
        return status, out.getvalue().splitlines()

    def test_doctor_says_which_machine_runs_verify_and_hand_tests_and_fails_on_what_deny_would_still_run_here(self):
        cfg = self.bin.parent / "where.json"
        with mock.patch.object(fc.fc_config, "CONFIG_PATH", cfg):
            cfg.write_text(json.dumps({"verify_host": "mini", "browser_host": "air", "local_runs": "deny"}))
            status, lines = self.doctor()
            self.assertEqual(status, 0)
            self.assertIn("runs: verify on mini (top level), e2e on mini; hand tests on air (top level); local runs deny (top level)", lines)
            cfg.write_text(json.dumps({"local_runs": "deny"}))
            status, lines = self.doctor()
            self.assertEqual(status, 1)
            self.assertIn("PROBLEM: runs: local_runs is deny and no verify_host is set, so verify's checks would run on this Mac", lines)

class DoctorNotes(unittest.TestCase):
    """Without claude, doctor names the rows that need it on one line under the Claude Code install line."""
    setUp, fake, herdr_config = Doctor.setUp, Doctor.fake, Doctor.herdr_config
    CURL = "curl -fsSL https://claude.ai/install.sh | bash"
    ROWS = (("claude", "claude", CURL, "required", False, "manual"), ("gh", "gh", "brew install gh", "required", False, "run"),
            ("herdr skill", lambda c: (False, ""), "claude plugin install a", "required", True, "run"),
            ("superpowers", lambda c: (False, ""), "claude plugin install b", "default", True, "run"),
            ("herdr claude integration", lambda c: (True, ""), "herdr integration install claude", "default", True, "run"),
            ("uv", lambda c: (False, ""), "brew install uv", "default", False, "run"))

    def doctor(self):
        out, code = io.StringIO(), 0
        with mock.patch.object(fc_steps, "STEPS", self.ROWS), mock.patch.object(fc_auth, "old_keys", return_value=[]):
            with mock.patch("sys.stdout", out):
                try:
                    fc.fc_init.cmd_doctor(None)
                except SystemExit as e:
                    code = e.code
            with mock.patch("sys.stdout", io.StringIO()):
                self.bad = fc.fc_init.check_deps()
        return code, out.getvalue().splitlines()

    def test_rows_waiting_on_claude_share_one_line(self):
        (self.bin / "claude").unlink()
        code, lines = self.doctor()
        missing = [l for l in lines if l.startswith("MISSING")]
        self.assertEqual((code, self.bad, len(missing)), (1, ["claude", "herdr skill"], 2))
        self.assertTrue(re.match(r"MISSING: claude\b", missing[0]) and self.CURL in missing[0] and missing[1].startswith("MISSING: uv"), missing)
        wait = [l for l in lines if l.startswith("waiting on Claude Code: ")]
        self.assertEqual(len(wait), 1, lines)
        self.assertGreater(lines.index(wait[0]), lines.index(missing[0]))
        self.assertEqual([n in wait[0] for n in ("herdr skill", "superpowers", "herdr claude integration", "uv", "gh")], [True, True, False, False, False])

class DoctorWarnings(unittest.TestCase):
    """doctor prints every line (gh, old keys, herdr config) before a required miss exits 1, and ends with one summary;
    loud herdr config is an optional row."""
    setUp, fake, herdr_config = Doctor.setUp, Doctor.fake, Doctor.herdr_config
    OK = (("gh", "gh", "brew install gh", "required", False, "run"), ("claude", "claude", "curl x", "required", False, "manual"))
    MISS = (("npx", "no-such-npx", "brew install node", "required", False, "run"),
            ("gh auth", lambda c: (False, "not logged in"), "compose setup", "required", False, "interactive"),
            ("uv", lambda c: (False, "not on PATH"), "brew install uv", "default", False, "run"))
    HERDR, READY = "MISSING: herdr config: {} (install: compose setup) - optional", "every step compose needs is ready"

    @staticmethod
    def line(name, shown):
        return f"WARNING: {name} in {shown} differs from the key auth.json holds, so it was kept: remove the one you do not want"

    def doctor(self, rows, keys=()):  # gh is logged out; a real "herdr config" row, if the table has one, stays
        self.fake("gh", "gh version 2.94.0", body='[ "$1 $2" = "auth status" ] && exit 1')
        rows += tuple(r for r in fc_steps.STEPS if r[0] == "herdr config")
        out, code = io.StringIO(), 0
        with mock.patch.object(fc_steps, "STEPS", rows), mock.patch.object(fc_auth, "old_keys", return_value=list(keys)), \
             mock.patch("sys.stdout", out):
            try:
                fc.fc_init.cmd_doctor(None)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue().splitlines()

    def test_repos_whose_folder_is_gone_are_dropped_and_named(self):
        live, root = Path(tempfile.mkdtemp()).resolve(), Path(tempfile.mkdtemp()).resolve()
        with mock.patch.object(fc.fc_config, "CONFIG_PATH", root / "config.json"), mock.patch.object(fc.fc_core, "main_checkout", lambda path: Path(path)):
            fc.fc_repos.record_path("acme/api", live)
            fc.fc_repos.record_path("acme/web", live / "gone")
            code, lines = self.doctor(self.OK)
            self.assertEqual(json.loads((root / "repos.json").read_text()), {"default": {"acme/api": str(live)}})
            self.assertEqual(self.doctor(self.OK)[1].count("repos: dropped acme/web (its folder is gone)"), 0)
        self.assertEqual((code, lines.count("repos: dropped acme/web (its folder is gone)"), [l for l in lines if "acme/api" in l]), (0, 1, []))

    def test_a_path_map_it_cannot_write_is_named_and_the_doctor_goes_on(self):
        with mock.patch.object(fc.fc_repos, "prune_paths", side_effect=PermissionError("denied")):
            code, lines = self.doctor(self.OK)
        self.assertEqual((code, [l for l in lines if l.startswith("repos:")]), (0, [f"repos: could not update {fc.fc_repos.PATHS_FILE()} (denied)"]))
        self.assertIn(self.READY, lines)

    def test_a_required_miss_still_prints_every_line_then_exits_1(self):
        self.herdr_config('[ui.toast]\ndelivery = "system"\n')
        keys = [("openrouter_api_key", self.home / "config.json"), ("TEXT_MODEL_API_KEY", self.home / ".env")]
        code, lines = self.doctor(self.OK + self.MISS, keys)
        self.assertEqual((code, lines[-1]), (1, "2 required steps missing: run compose setup"))
        for line in (Doctor.GH_WARNING, self.HERDR.format("ui.toast.delivery=system, ui.sound.enabled=true"),
                     "MISSING: gh auth: not logged in (install: compose setup)", "MISSING: uv: not on PATH (install: brew install uv) - optional"):
            self.assertIn(line, lines)
        self.assertEqual([l for l in lines if l.startswith("WARNING: herdr") or "every tool" in l], [])
        self.assertEqual([l for l in lines if "_API_KEY" in l or "_api_key" in l],
                         [self.line("openrouter_api_key", "~/config.json"), self.line("TEXT_MODEL_API_KEY", "~/.env")])

    def test_herdr_config_row_quiet_absent_and_sound_only(self):
        self.assertEqual(self.doctor(self.OK), (0, [Doctor.GH_WARNING, Doctor.BROWSER, Doctor.RUNS, Doctor.COMPACTION, self.READY]))  # quiet: no herdr line at all
        for text, loud in ((None, "ui.sound.enabled=true"), ('[ui.toast]\ndelivery = "off"\n[ui.sound]\nenabled = true\n', "ui.sound.enabled=true"),
                           ('[ui.toast]\ndelivery = "system"\n[ui.sound]\nenabled = false\n', "ui.toast.delivery=system")):
            with self.subTest(text=text):
                (self.home / ".config" / "herdr" / "config.toml").unlink(missing_ok=True)
                text and self.herdr_config(text)
                code, lines = self.doctor(self.OK)  # optional: exit 0, and the summary still says ready
                self.assertEqual((code, lines[-4:], sorted(lines[:-4])), (0, [Doctor.BROWSER, Doctor.RUNS, Doctor.COMPACTION, self.READY], sorted([Doctor.GH_WARNING, self.HERDR.format(loud)])))

class GotPastTheGate(Exception):
    """Raised by the faked `sh` of InitGate: init got as far as asking git for the first time."""


class InitGate(unittest.TestCase):
    """init stops only on a missing required tool row, one whose check is a command, a command list, or a file under home;
    a required row checked by a function prints its MISSING line and init goes on. doctor exits 1 on either."""
    fake = Doctor.fake
    SKILL = ".claude/skills/herdr/SKILL.md"
    TOOLS = (("npx", "npx", "brew install node", "required", False, "run"),
             ("gh stack", ["gh", "stack", "--version"], "gh extension install github/gh-stack", "required", False, "run"),
             ("herdr skill", SKILL, "herdr --skill", "required", False, "run"))
    NOT_TOOLS = tuple((n, lambda c: (False, ""), "compose setup", "required", False, m) for n, m in (
        ("gh auth", "interactive"), ("compose CLI link", "write"), ("~/.local/bin on PATH", "manual"), ("OpenRouter key", "key")))

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bin, self.home, self.repo = self.tmp / "bin", self.tmp / "home", self.tmp / "repo"
        for d in (self.bin, (self.home / self.SKILL).parent, self.repo):
            d.mkdir(parents=True)
        (self.home / self.SKILL).write_text("# skill")
        self.fake("npx", "11.19.0"), self.fake("gh", "gh version 2.94.0", body='[ "$1" = stack ] || exit 1')  # gh auth fails
        env = mock.patch.dict(os.environ, {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "HERDR_ENV": "",
                                           "COMPOSE_CONFIG": str(self.home / ".compose" / "config.json"), "COMPOSE_NO_TREEHOUSE": "1", "COMPOSE_NO_TRAIL": "1"})
        env.start(), self.addCleanup(env.stop)
        [os.environ.pop(k, None) for k in ("OPENROUTER_API_KEY", "TEXT_MODEL_API_KEY", "OPENCODE_CONFIG_CONTENT", "TYPESAFE_API_KEY")]
        real = fc.fc_core.sh
        def sh(cmd, *a, **kw):
            if cmd[0] == "git": raise GotPastTheGate
            return real(cmd, *a, **kw)
        self.git = mock.patch.object(fc.fc_core, "sh", side_effect=sh); self.sh = self.git.start(); self.addCleanup(self.git.stop)
        p = mock.patch.object(fc.fc_core, "all_projects", return_value={}); p.start(); self.addCleanup(p.stop)

    def run_cmd(self, cmd, rows):
        """(exit code or "past the gate" once init asks git for the first time, its output)."""
        out, code = io.StringIO(), 0
        a = mock.Mock(repo=str(self.repo), project="p", branch=None, here=False, after=None, key=None)
        with mock.patch.object(fc_steps, "STEPS", rows), mock.patch("sys.stdout", out):
            try:
                cmd(a)
            except SystemExit as e:
                code = e.code
            except GotPastTheGate:
                code = "past the gate"
        return code, out.getvalue()

    def assert_init(self, rows, stops):
        code, out = self.run_cmd(fc.fc_init.cmd_init, rows)
        self.assertEqual(("init stopped" in str(code), code == "past the gate"), (stops, not stops), out)
        if stops:  # before anything is created: no worktree, no branch, no git
            self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["bin", "home", "repo"])
            self.assertEqual([c.args[0] for c in self.sh.call_args_list if c.args[0][0] == "git"], [])
        self.assertEqual(self.run_cmd(fc.fc_init.cmd_doctor, rows)[0], 1)
        return out

    def test_required_rows_checked_by_a_function_never_stop_init(self):
        out = self.assert_init(self.TOOLS + self.NOT_TOOLS, stops=False)
        self.assertEqual([n for n, *_ in self.NOT_TOOLS if f"MISSING: {n} (" not in out], [])

    def test_each_kind_of_missing_tool_row_stops_init(self):
        for i, check in enumerate(("no-such-tool", ["gh", "no-such-extension"], ".claude/skills/none/SKILL.md")):
            with self.subTest(check=check):
                self.assert_init(self.TOOLS[:i] + ((self.TOOLS[i][0], check) + self.TOOLS[i][2:],) + self.TOOLS[i + 1:] + self.NOT_TOOLS, stops=True)


class Answer:
    """What urlopen returns: a context manager with a status and a JSON body."""
    def __init__(self, body, status=200): self.body, self.status = body, status
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self, *n): return json.dumps(self.body).encode()


class Preflight(unittest.TestCase):
    """The checks run and verify make before any work, and doctor reports: every problem at once with its fix."""
    fake, herdr_config = Doctor.fake, Doctor.herdr_config

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.dirty = []  # what `git status` would show of the user's: fc_worktree.dirty_paths
        Doctor.setUp(self)
        os.environ.pop("COMPOSE_NO_PREFLIGHT", None)  # hermetic sets it; restored with the rest of the environment
        for p in (mock.patch.object(fc.fc_config, "OPENROUTER_KEY", "or-key"), mock.patch.object(fc.fc_config, "LINEAR_KEY", "lin-key"),
                  mock.patch.object(fc.fc_config, "WORKSPACE", "work"), mock.patch.object(fc_checks, "machine_warnings", return_value=[]),
                  mock.patch.object(fc_checks, "battery_report", return_value=""),
                  mock.patch.object(fc.fc_worktree, "dirty_paths", side_effect=lambda repo: list(self.dirty))):  # never the real battery: on battery it stops a start
            p.start(); self.addCleanup(p.stop)
        self.requests = []

    def serve(self, **answers):
        """urlopen answering by host: an Answer, an exception, or a status number for an HTTP error."""
        def urlopen(req, timeout=None):
            self.requests.append(req)
            what = answers[urllib.parse.urlparse(req.full_url).hostname.split(".")[-2]]
            if isinstance(what, int):
                raise urllib.error.HTTPError(req.full_url, what, "no", {}, None)
            if isinstance(what, Exception):
                raise what
            return what
        return mock.patch("urllib.request.urlopen", urlopen)

    def test_a_key_its_service_rejects_is_a_problem_with_the_fix_and_credit_used_up_is_one_too(self):
        with self.serve(openrouter=401, linear=400):
            problems, warnings = fc.fc_init.key_problems()
        self.assertEqual(warnings, [])
        self.assertEqual(problems, [
            "the OpenRouter key is rejected (HTTP 401): get a new key at openrouter.ai/keys, then: pbpaste | compose workspace key work",
            "the Linear key is rejected (HTTP 400): get a new key at linear.app/settings/api, then: pbpaste | compose workspace key work --linear"])
        auth = {r.full_url.split("/")[2]: r.get_header("Authorization") for r in self.requests}
        self.assertEqual(auth, {"openrouter.ai": "Bearer or-key", "api.linear.app": "lin-key"})  # Linear takes the bare key
        with self.serve(openrouter=Answer({"data": {"limit_remaining": 0}}), linear=Answer({"data": {"viewer": {"id": "u"}}})):
            self.assertEqual(fc.fc_init.key_problems(), (["the OpenRouter key has no credit left: raise its limit or add credit at openrouter.ai/settings/credits"], []))
        with self.serve(openrouter=Answer({"data": {"limit_remaining": None}}), linear=Answer({})):  # no limit set
            self.assertEqual(fc.fc_init.key_problems(), ([], []))

    def test_a_gone_fast_text_model_is_a_problem_with_the_fix(self):
        err = fc_textmodel.TextModelError("the fast text model x/y is not available (HTTP 404: gone): set TEXT_MODEL in ~/.compose/.env")
        with mock.patch.object(fc_textmodel, "check", side_effect=err), self.serve(openrouter=Answer({"data": {"limit_remaining": None}}), linear=Answer({})):
            problems, _ = fc.fc_init.start_problems(self.repo, tree=False)
        self.assertEqual(problems, [str(err)])
        with mock.patch.object(fc_textmodel, "check") as check, self.serve(openrouter=Answer({"data": {"limit_remaining": None}}), linear=Answer({})):
            self.assertEqual(fc.fc_init.start_problems(self.repo, tree=False)[0], [])
        check.assert_called_once()

    def test_a_service_that_does_not_answer_is_a_warning_never_a_verdict(self):
        with self.serve(openrouter=urllib.error.URLError("offline"), linear=503):
            problems, warnings = fc.fc_init.key_problems()
        self.assertEqual(problems, [])
        self.assertEqual(warnings, ["WARNING: could not check the OpenRouter key (no answer): the work may stop later if it is bad",
                                    "WARNING: could not check the Linear key (HTTP 503): the work may stop later if it is bad"])

    def test_unset_keys_and_the_opt_out_make_no_call(self):
        with self.serve() as urlopen:
            with mock.patch.object(fc.fc_config, "OPENROUTER_KEY", None), mock.patch.object(fc.fc_config, "LINEAR_KEY", ""):
                self.assertEqual(fc.fc_init.key_problems(), ([], []))
            with mock.patch.dict(os.environ, {"COMPOSE_NO_PREFLIGHT": "1"}):
                self.assertEqual(fc.fc_init.key_problems(), ([], []))
        self.assertEqual(self.requests, [])

    def stop(self, **kw):
        say = []
        with mock.patch.object(fc.fc_core, "say", say.append), self.assertRaises(SystemExit) as e:
            fc.fc_init.start_checks(self.repo, **kw)
        return str(e.exception), say

    def test_run_reports_the_dirty_tree_the_bad_key_and_the_logged_out_gh_all_at_once(self):
        self.dirty = ["new_test.py"]
        self.fake("gh", "gh version 2.94.0", body='[ "$1 $2" = "auth status" ] && exit 1')
        with self.serve(openrouter=401, linear=Answer({})):
            msg, say = self.stop(hint="commit the tests first so worktrees include them")
        self.assertEqual(msg.splitlines()[0], "preflight stopped, nothing was cloned or run. Fix all 3 of these, then run again:")
        self.assertEqual(msg.splitlines()[1:], [
            "  repo has uncommitted changes (new_test.py); commit the tests first so worktrees include them",
            "  the OpenRouter key is rejected (HTTP 401): get a new key at openrouter.ai/keys, then: pbpaste | compose workspace key work",
            "  gh is not logged in, so the stack cannot be submitted: gh auth login (or run with --no-stack)"])

    def test_no_stack_skips_gh_and_verify_skips_the_tree_and_a_clean_start_goes_on_with_its_warnings(self):
        self.dirty = ["new_test.py"]
        self.fake("gh", "gh version 2.94.0", body="exit 1")
        with self.serve(openrouter=Answer({}), linear=Answer({})):
            fc.fc_init.start_checks(self.repo, stack=False, tree=False)  # nothing to stop on
            with mock.patch.object(fc_checks, "machine_warnings", return_value=["WARNING: the Mac is on battery"]), \
                 mock.patch.object(fc.fc_core, "say") as say:
                fc.fc_init.start_checks(self.repo, stack=False, tree=False)
            say.assert_called_once_with("WARNING: the Mac is on battery")
            msg, _ = self.stop(stack=False)
        self.assertEqual(msg.splitlines()[0], "preflight stopped, nothing was cloned or run. Fix this, then run again:")
        self.assertIn("uncommitted changes (new_test.py); commit or discard them", msg)

    def test_a_mac_on_battery_stops_the_start_with_the_fix_unless_forced_and_doctor_only_warns(self):
        self.fake("gh", "gh version 2.94.0")
        low = "the Mac is on battery at 6%: it can die before the work ends; plug it in, or run again with --force to start anyway; `compose watch` says `event power=ac` once it is plugged in"
        with self.serve(openrouter=Answer({}), linear=Answer({})), mock.patch.object(fc_checks, "battery_report", return_value="Now drawing from 'Battery Power'\n 6%; discharging"):
            msg, _ = self.stop()
            self.assertEqual(msg.splitlines()[1:], ["  " + low])
            fc.fc_init.start_checks(self.repo, force=True)
            problems, _ = fc.fc_init.start_problems(self.repo)
        self.assertEqual(problems, [])  # doctor reports the machine as a warning: only a start refuses

    def project(self, database=None):
        proj = self.repo / ".compose" / "p"
        proj.mkdir(parents=True, exist_ok=True)
        cfg = {"checks": [], "branch": "compose/p", **({"database": database} if database is not None else {})}
        (proj / "verify.json").write_text(json.dumps(cfg))
        return proj

    def test_the_first_start_records_the_database_targets_and_prints_the_checklist(self):
        self.fake("gh", "gh version 2.94.0")
        (self.repo / ".env").write_text("DATABASE_URL=postgresql://u:p@localhost:5433/dtt\n")
        proj, say = self.project(), []
        env_files = mock.patch.object(fc.fc_worktree, "env_files", return_value=[".env"]); env_files.start(); self.addCleanup(env_files.stop)  # git-ignored, as in a real project
        with self.serve(openrouter=Answer({}), linear=Answer({})), mock.patch.object(fc.fc_core, "say", say.append), \
                mock.patch.object(fc_checks, "battery_report", return_value="Now drawing from 'AC Power'\n 90%; charged"), mock.patch.object(fc_checks.platform, "system", return_value="Linux"), mock.patch.dict(os.environ, {"COMPOSE_NO_AWAKE": ""}):
            fc.fc_init.start_checks(self.repo, proj=proj)
        self.assertEqual(json.loads((proj / "verify.json").read_text())["database"], {".env DATABASE_URL": "localhost:5433/dtt"})
        self.assertEqual(say, ["startup  power: AC 90%", "startup  docker: not installed", "startup  database: .env DATABASE_URL -> localhost:5433/dtt",
                               "startup  sleep: no caffeinate here; keep the machine from sleeping yourself"])
        (self.repo / ".env").write_text("DATABASE_URL=postgresql://u:p@localhost:5432/website\n")  # the target moved under the project
        with self.serve(openrouter=Answer({}), linear=Answer({})):
            msg, _ = self.stop(proj=proj)
            problems, _ = fc.fc_init.start_problems(self.repo, proj=proj)  # doctor --project names it too
        self.assertEqual(msg.splitlines()[1:], ["  database target changed: .env DATABASE_URL points at localhost:5432/website, the project started on localhost:5433/dtt; "
                                                "confirm the change with the user, then set `database` {\".env DATABASE_URL\": \"localhost:5432/website\"} in verify.json (or restore the env file)"])
        self.assertEqual(len(problems), 1)
        with self.serve(openrouter=Answer({}), linear=Answer({})):
            problems, _ = fc.fc_init.start_problems(self.repo)  # without the project there is no record to hold it to
        self.assertEqual(problems, [])

    def test_the_opt_out_keeps_only_the_tree_check(self):
        self.dirty = ["new_test.py"]
        self.fake("gh", "gh version 2.94.0", body="exit 1")
        with mock.patch.dict(os.environ, {"COMPOSE_NO_PREFLIGHT": "1"}), mock.patch.object(fc_checks, "machine_warnings", side_effect=AssertionError):
            msg, _ = self.stop()
        self.assertEqual(msg.splitlines()[1:], ["  repo has uncommitted changes (new_test.py); commit or discard them"])

    def test_run_resume_and_verify_hold_the_mac_awake_and_verify_leaves_the_tree_to_itself(self):
        stop = RuntimeError("stop here")
        with mock.patch.object(fc.fc_proc, "keep_awake") as awake, mock.patch.object(fc.fc_run, "preflight", side_effect=stop), \
             mock.patch.object(fc.fc_tasks, "load_tasks", side_effect=stop), mock.patch.object(fc.fc_init, "start_checks") as checks, \
             mock.patch.object(fc.fc_core, "project_dir", return_value=self.repo / ".compose" / "p"), \
             mock.patch.object(fc.fc_linear, "refresh_tasks"):  # no Linear here: the tasks stand as stored
            with self.assertRaises(RuntimeError):
                fc.fc_run.run_tasks(self.repo, self.repo, [{"model": "m"}], None)
            self.assertEqual(awake.call_count, 1)
            with self.assertRaises(RuntimeError):
                fc.fc_verify.cmd_verify(type("A", (), {"repo": str(self.repo), "project": "p", "skip_review": True, "fix": 0})())
            self.assertEqual(awake.call_count, 2)
            checks.assert_called_once_with(self.repo, stack=False, tree=False, force=False, proj=self.repo / ".compose" / "p")  # verify tolerates a dirty tree and submits nothing
            with self.assertRaises(RuntimeError):
                fc.fc_run.cmd_run(type("A", (), {"repo": str(self.repo), "project": "p", "only": None, "no_stack": True})())
            checks.assert_called_with(self.repo, False, hint="commit the tests first so worktrees include them", force=False, proj=self.repo / ".compose" / "p")  # --no-stack: gh need not be logged in
            with self.assertRaises(RuntimeError):
                fc.fc_run.cmd_run(type("A", (), {"repo": str(self.repo), "project": "p", "only": None, "no_stack": True, "force": True})())
            checks.assert_called_with(self.repo, False, hint="commit the tests first so worktrees include them", force=True, proj=self.repo / ".compose" / "p")  # --force starts on battery

    def doctor(self, args, rows=()):
        out, code = io.StringIO(), 0
        with mock.patch.object(fc_steps, "STEPS", rows), mock.patch("sys.stdout", out):
            try:
                fc.fc_init.cmd_doctor(args)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue().splitlines()

    def test_doctor_prints_each_problem_and_exits_1_and_otherwise_stays_ready(self):
        self.dirty = ["new_test.py"]
        args = type("A", (), {"repo": str(self.repo), "project": "p"})
        self.fake("gh", "gh version 2.94.0")
        found = {"p": (self.repo, self.repo / ".compose" / "p")}
        with mock.patch.object(fc.fc_core, "all_projects", return_value=found), mock.patch.object(fc_checks, "machine_warnings", return_value=["WARNING: load average 51 on 8 cores"]):
            with self.serve(openrouter=401, linear=Answer({})):
                code, lines = self.doctor(args)
            self.assertEqual((code, lines), (1, [
                "WARNING: load average 51 on 8 cores",
                Doctor.BROWSER, Doctor.RUNS,  # before the problems, and not one of them
                "PROBLEM: repo has uncommitted changes (new_test.py); commit or discard them",
                "PROBLEM: the OpenRouter key is rejected (HTTP 401): get a new key at openrouter.ai/keys, then: pbpaste | compose workspace key work",
                "2 problems to fix before work starts"]))
            self.dirty = []
            with self.serve(openrouter=Answer({}), linear=Answer({})):
                self.assertEqual(self.doctor(args), (0, ["WARNING: load average 51 on 8 cores", Doctor.BROWSER, Doctor.RUNS, Doctor.COMPACTION, "every step compose needs is ready"]))
        with mock.patch.object(fc.fc_core, "all_projects", return_value={}), self.serve(openrouter=Answer({}), linear=Answer({})):
            code, lines = self.doctor(args)
            self.assertEqual(code, 1)
            self.assertTrue(lines[2].startswith(f"PROBLEM: no project 'p' in {self.repo}"), lines)
        with self.serve(openrouter=Answer({}), linear=Answer({})):  # no project named: no tree to check
            self.assertEqual(self.doctor(None), (0, [Doctor.BROWSER, Doctor.RUNS, Doctor.COMPACTION, "every step compose needs is ready"]))


class Json(unittest.TestCase):
    """`doctor --json`: the facts the app's setup screen reads."""
    setUp, fake, herdr_config, serve = Preflight.setUp, Doctor.fake, Doctor.herdr_config, Preflight.serve

    def cli(self):
        """(the real command's parsed stdout, its raw stdout): its own process, so apply_config and main() are the real ones."""
        env = {**os.environ, "COMPOSE_CONFIG": str(self.home / ".compose" / "config.json"), "COMPOSE_NO_PREFLIGHT": "1"}
        r = subprocess.run([sys.executable, CLI, "doctor", "--json"], capture_output=True, text=True, env=env, cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout), r.stdout

    def test_json_has_a_row_per_step_and_exits_0_with_a_required_one_missing(self):
        def hangs(co): raise subprocess.TimeoutExpired("x", 20)
        rows = (("git", "no-such-git", "xcode-select --install", "required", False, "manual"), ("slow", hangs, "x", "default", False, "run"),
                ("OpenRouter key", lambda co: (False, "no openrouter key"), "y", "designer", False, "key"))
        with mock.patch.object(fc_steps, "STEPS", rows), mock.patch.object(fc.fc_config, "PROVIDERS", {"here": {"base_url": "http://localhost:1"}}), \
                self.serve(openrouter=Answer({}), linear=Answer({})), mock.patch("sys.stdout", io.StringIO()) as out:
            fc.fc_ready.cmd_doctor(type("A", (), {"json": True}))
        steps = {r["name"]: (r["level"], r["ok"], r["detail"], r["by"]) for r in json.loads(out.getvalue())["steps"]}
        self.assertEqual(list(steps), ["git", "slow", "OpenRouter key", "herdr config", "shell startup"])  # no local provider
        self.assertEqual([steps[n] for n in list(steps)[:3]], [("required", False, "", "you"), ("optional", False, "did not answer", "setup"),
                                                               ("designer", False, "", "setup")])

    def test_json_says_ok_rejected_no_credit_missing_and_unchecked_keys_apart(self):
        def states(**answers):
            with self.serve(**answers):
                return {k: v[0] for k, v in fc.fc_init.key_states().items()}
        self.assertEqual(states(openrouter=Answer({}), linear=401), {"openrouter": "ok", "linear": "rejected"})
        self.assertEqual(states(openrouter=Answer({"data": {"limit_remaining": 0}}), linear=urllib.error.URLError("offline")),
                         {"openrouter": "no_credit", "linear": "unchecked"})
        with mock.patch.object(fc.fc_config, "OPENROUTER_KEY", None), mock.patch.dict(os.environ, {"COMPOSE_NO_PREFLIGHT": "1"}):
            self.assertEqual(states(), {"openrouter": "missing", "linear": "unchecked"})

    def test_a_reply_cut_off_or_of_another_shape_is_unchecked(self):
        for reply in (http.client.IncompleteRead(b"{"), Answer({"data": [1]}), Answer({"data": {"limit_remaining": "0"}})):
            with self.serve(openrouter=reply, linear=Answer([])):
                self.assertEqual({v[0] for v in fc.fc_init.key_states().values()}, {"unchecked"})

    def test_json_names_the_tailnet_and_browser_host_and_an_agent_that_does_not_answer(self):
        self.fake("tailscale", "")  # on PATH; its answer is stood in for, as bp host's is
        status = {"BackendState": "Running", "Peer": {"k": {"OS": "macOS", "DNSName": "studio.net.", "Online": True}}}
        self.fake("codex", "", body="exec /bin/sleep 5")
        self.fake("claude", "Usage: claude [options] [prompt]", body='[ "$*" = "auth --help" ] || echo paid >> "$HOME/paid"')  # no `auth`
        with mock.patch.object(fc.fc_config, "read_config", return_value={"browser_host": "air"}), mock.patch.object(fc.fc_ready, "SIGN_IN_LIMIT", 2), \
                mock.patch.object(fc.fc_browser, "tailscale_status", return_value=status), mock.patch.object(fc.fc_browser, "host_state", return_value=(0, "", "")), \
                mock.patch.object(fc_steps, "STEPS", ()), self.serve(openrouter=Answer({}), linear=Answer({})):
            out = fc.fc_ready.report()
        self.assertEqual((out["tailscale"], out["browser_host"]), ({"state": "on", "macs": [{"name": "studio", "online": True}]}, {"machine": "air", "state": "ok"}))
        self.assertEqual([a["signed_in"] for a in out["agents"]], [None, None, False])
        self.assertFalse((self.home / "paid").exists())
        for body, signed_in in (('echo "Not logged in" >&2; exit 1', False), ('echo "error: unrecognized subcommand" >&2; exit 2', None)):
            self.fake("codex", "", body=body)
            self.assertIs(fc.fc_ready.codex_signed_in(), signed_in)
        with mock.patch.object(fc_checks.fc_core, "DEADLINE", time.monotonic() + 30):  # gh auth status calls an unchecked token invalid
            self.fake("gh", "", body='[ "$1" = api ] && echo "gh: Bad credentials (HTTP 401)" >&2; exit 1')
            self.assertFalse(fc_checks.gh_authed())
            self.fake("gh", "", body='[ "$1" = api ] && echo "error connecting to api.github.com" >&2; exit 1')
            self.assertRaises(RuntimeError, fc_checks.gh_authed)

    def test_json_ends_in_time_with_a_check_stuck_and_a_command_hung(self):
        self.fake("gh", "", body='[ "$1" = warm ] && exit 0; echo $$ > "$HOME/pid"; exec /bin/sleep 20')
        subprocess.run([str(self.bin / "gh"), "warm"])  # macOS scans a new executable on its first run, which can outlast the limit
        code = f"""import sys, threading; sys.path.insert(0, {str(Path(CLI).parent)!r}); sys.argv = ["compose", "doctor", "--json"]
import compose, fc_ready, fc_steps
fc_ready.LIMIT = 2
fc_steps.STEPS = (("stuck", lambda co: threading.Event().wait(), "x", "required", False, "run"),
                  ("gh auth", lambda co: (fc_steps.fc_checks.gh_authed(), ""), "y", "required", False, "run"))
compose.main()"""
        began = time.monotonic()
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=15, cwd=self.repo,
                           env={**os.environ, "COMPOSE_NO_PREFLIGHT": "1"})
        self.assertLess(time.monotonic() - began, 10, r.stderr)
        self.assertEqual([(s["ok"], s["detail"]) for s in json.loads(r.stdout)["steps"][:2]], [(False, "did not answer")] * 2)
        with self.assertRaises(ProcessLookupError):  # signal 0 only asks: the hung command did not outlive the report
            os.kill(int((self.home / "pid").read_text()), 0)

    def test_json_is_the_only_output_and_names_no_account(self):
        self.fake("codex", "Logged in as someone@example.com")
        self.fake("claude", '{"loggedIn": true, "email": "someone@example.com"}', body='[ "$*" = "auth --help" ] && { echo "Usage: claude auth [options]"; exit 0; }')
        out, raw = self.cli()
        self.assertNotIn("someone@example.com", raw)
        self.assertEqual([(a["id"], a["installed"], a["signed_in"]) for a in out["agents"]],
                         [("claude", True, True), ("codex", True, True), ("pi", True, False)])

    def test_json_writes_nothing(self):
        compose = self.home / ".compose"
        compose.mkdir()
        (compose / "config.json").write_text(json.dumps({"openrouter_api_key": "sk-or-old-key"}))  # plain doctor moves it
        (compose / "repos.json").write_text(json.dumps({"default": {"acme/web": str(self.home / "gone")}}))  # and drops this
        files = lambda: {str(f): f.read_bytes() for f in self.home.rglob("*") if f.is_file()}
        before = files()
        self.cli()
        self.assertEqual(files(), before)


if __name__ == "__main__":
    unittest.main()
