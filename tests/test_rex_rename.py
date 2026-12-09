import hermetic  # first: no test sees the real home
import json, os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from tests.test_trail_setup import fc  # noqa: F401
import fc_rex, fc_host, fc_fleet  # noqa: E402
os.environ["HERDR_ENV"] = ""

# #527: a teammate of any launch path may rename the project's Rex session (Rex's SessionStart hook asks every Claude Code session to
# name its session after its task). compose names it back on every call that starts, polls or watches work in the project, not only
# when something looks the space up.

PROJECT = "cart"
BLOCKS = [{"block_id": "block:fix", "label": "cart-fix-1 · fix panel", "flavor": "com.superlogical.terminal.shell", "window_id": "window:1"}]


class StatefulRex:
    """A fake `rex` with a session list that `session rename` changes, as the real one does."""
    def __init__(self):
        self.sessions = {}
        self.calls = []

    def __call__(self, argv, **kw):
        a = list(argv[1:])
        self.calls.append(a)
        out = "{}"
        if a[:1] == ["new"]:  # the project's own session, made by compose
            self.sessions["session:A"] = a[1]
            out = json.dumps({"session_id": "session:A"})
        elif a[:1] == ["ls"]:
            out = json.dumps({"sessions": [{"session_id": k, "label": v} for k, v in self.sessions.items()]})
        elif a[:2] == ["session", "inspect"]:
            out = json.dumps({"label": self.sessions.get(a[2])})
        elif a[:2] == ["session", "rename"]:
            self.sessions[a[2]] = a[3]
        elif a[:2] == ["block", "ls"]:
            out = json.dumps({"blocks": BLOCKS})
        elif a[:2] == ["block", "call"]:
            out = json.dumps({"records": [{"state": "working", "app": "pi"}]})
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    def renames(self):
        return [c for c in self.calls if c[:2] == ["session", "rename"]]


class RenameIsUndone(unittest.TestCase):
    def setUp(self):
        self.rex = StatefulRex()
        self.wt = Path(tempfile.mkdtemp())
        self.proj = self.wt / ".compose" / PROJECT
        self.proj.mkdir(parents=True)
        for p in (mock.patch.object(fc_rex.subprocess, "run", self.rex), mock.patch.object(fc_host, "rex_bin", return_value="/bin/rex"),
                  mock.patch.dict(os.environ, {"COMPOSE_HOST": "rex", "REX_SESSION": "", "REX_BLOCK": ""})):
            p.start()
            self.addCleanup(p.stop)
        self.guard = mock.patch.object(fc_rex, "GUARD_EVERY", 0, create=True)
        self.guard.start()
        self.addCleanup(self.guard.stop)
        if hasattr(fc_rex, "WATCHED"):
            fc_rex.WATCHED.clear()
            self.addCleanup(fc_rex.WATCHED.clear)
        self.assertEqual(fc_rex.space(PROJECT, self.wt), "session:A")  # run, verify and crew start find the project's session first
        self.rex.calls.clear()

    def test_a_fixers_rename_is_undone_by_the_runs_next_poll(self):
        self.rex.sessions["session:A"] = "cart-fix-panel"  # the fixer's SessionStart hook named the session after its task
        fc_rex.agents()  # the run's poll of its agents, with no lookup of the space
        self.assertEqual(self.rex.sessions["session:A"], PROJECT)

    def test_reading_one_agents_status_undoes_it_too(self):
        self.rex.sessions["session:A"] = "cart-fix-panel"
        fc_rex.status("block:fix")
        self.assertEqual(self.rex.sessions["session:A"], PROJECT)

    def test_a_watch_in_a_new_process_undoes_it(self):
        if hasattr(fc_rex, "WATCHED"):
            fc_rex.WATCHED.clear()  # a `compose watch` process has looked nothing up yet
        self.rex.sessions["session:A"] = "cart-fix-panel"
        fc_fleet.agent_list(self.proj)  # what the watch's snapshot asks
        self.assertEqual(self.rex.sessions["session:A"], PROJECT)

    def test_a_session_that_still_bears_the_projects_name_is_left_alone(self):
        self.rex.sessions["session:A"] = "dtt › cart"
        fc_rex.agents()
        self.assertEqual(self.rex.renames(), [])

    def test_the_check_is_throttled_and_never_renames_an_unanswered_session(self):
        with mock.patch.object(fc_rex, "GUARD_EVERY", 3600):
            fc_rex.agents()  # the first call of the window checks
            self.rex.sessions["session:A"] = "cart-fix-panel"
            fc_rex.agents()
            self.assertEqual(self.rex.sessions["session:A"], "cart-fix-panel")
        self.rex.sessions.pop("session:A")  # the session was closed: inspect answers no label, nothing is renamed
        fc_rex.agents()
        self.assertEqual(self.rex.renames(), [])


class FakeBackend:
    TEAMMATE_RULE = fc_rex.TEAMMATE_RULE

    def __init__(self):
        self.argv = None

    def start(self, space, label, cwd, env, name, argv, join=False, title=None, background=False, labels=None):
        self.argv = argv
        return {"tab": "window:1", "pane": "block:1"}

    def agent(self, ref):
        return None

    def wait(self, *a, **k):
        return None

    def pane_label(self, *a, **k):
        pass


class ImplementerRule(unittest.TestCase):
    def test_an_implementer_in_rex_is_told_not_to_rename_the_session(self):
        b = FakeBackend()
        with mock.patch.object(fc_fleet, "backend", return_value=b):
            fc_fleet.start_implementer("/p/cart", "session:A", "/w", {}, "cart-001", "001 T", ["--session-id", "sid"], "x/y")
        self.assertEqual(b.argv[0], "pi")
        self.assertIn("never rename the Rex session", b.argv[b.argv.index("--append-system-prompt") + 1])

    def test_a_host_without_the_rule_adds_no_flag(self):
        b = FakeBackend()
        b.TEAMMATE_RULE = ""
        with mock.patch.object(fc_fleet, "backend", return_value=b):
            fc_fleet.start_implementer("/p/cart", "s", "/w", {}, "cart-001", "001 T", ["--x"], "x/y")
        self.assertEqual(b.argv, ["pi", "--x"])


if __name__ == "__main__":
    unittest.main()
