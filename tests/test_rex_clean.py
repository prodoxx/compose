import hermetic  # first: no test sees the real home
import json, os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from tests.test_trail_setup import fc  # noqa: F401
import fc_core, fc_rex, fc_host, fc_fleet, fc_clean  # noqa: E402
os.environ["HERDR_ENV"] = ""

# #549: `compose clean --project <slug>` took the Rex session its kept id named for the project's and killed it, also when that was
# the session the engineering managers of several projects live in (and the pane clean ran in). It closes the project's own windows
# and kills a session only when compose made it for the project and nothing else lives in it.

SHELL = "com.superlogical.terminal.shell"


class StatefulRex:
    """A fake `rex` that keeps sessions, blocks and windows, and changes them as the real one does on rename, window close and kill."""
    def __init__(self, sessions, blocks, cwds=None):
        self.sessions, self.blocks, self.calls, self.cwds = dict(sessions), list(blocks), [], dict(cwds or {})  # cwds: block id -> the folder its program runs in

    def __call__(self, argv, **kw):
        a = list(argv[1:])
        self.calls.append(a)
        out = "{}"
        if a[:1] == ["ls"]:
            out = json.dumps({"sessions": [{"session_id": k, "label": v} for k, v in self.sessions.items()]})
        elif a[:2] == ["session", "inspect"]:
            out = json.dumps({"label": self.sessions.get(a[2])})
        elif a[:2] == ["session", "rename"]:
            self.sessions[a[2]] = a[3]
        elif a[:2] == ["block", "ls"]:
            out = json.dumps({"blocks": [{"block_id": b, "label": lab, "flavor": SHELL, "window_id": w} for s, b, lab, w in self.blocks if s == a[a.index("-s") + 1]]})
        elif a[:2] == ["window", "ls"]:
            seen = {}
            for s, b, lab, w in self.blocks:
                if s == a[a.index("-s") + 1]:
                    seen.setdefault(w, {"window_id": w, "label": lab.split(" · ")[0]})
            out = json.dumps({"windows": list(seen.values())})
        elif a[:2] == ["window", "close"]:
            self.blocks = [x for x in self.blocks if x[3] != a[2]]
        elif a[:3] == ["block", "call", "-b"] and a[4:5] == ["process"]:
            out = json.dumps({"foreground": {"cwd": self.cwds[a[3]]}} if a[3] in self.cwds else {})
        elif a[:2] == ["block", "inspect"]:
            out = json.dumps({"session_id": next((s for s, b, *_ in self.blocks if b == a[2]), None)})
        elif a[:1] == ["kill"]:
            self.sessions.pop(a[1], None)
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    def argv(self, *prefix):
        return [c for c in self.calls if c[:len(prefix)] == list(prefix)]


class CleanClosesOnlyTheProjects(unittest.TestCase):
    def setUp(self):
        self.wt = Path(tempfile.mkdtemp())
        self.proj = self.wt / ".compose" / "shop"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "results" / "crew").mkdir()
        self.env = mock.patch.dict(os.environ, {"COMPOSE_HOST": "rex", "REX_SESSION": "", "REX_BLOCK": "block:me"})
        self.env.start()
        self.addCleanup(self.env.stop)
        fc_rex.WATCHED.clear()
        self.addCleanup(fc_rex.WATCHED.clear)
        self.guard = mock.patch.object(fc_rex, "GUARD_EVERY", 0)
        self.guard.start()
        self.addCleanup(self.guard.stop)
        self.host = mock.patch.object(fc_host, "rex_bin", return_value="/bin/rex")
        self.host.start()
        self.addCleanup(self.host.stop)

    def clean(self, rex):
        with mock.patch.object(fc_rex.subprocess, "run", rex), mock.patch("builtins.print"):
            fc_clean.close_space(self.proj, "shop", False)

    def keep(self, session, made):
        fc_rex.remember("shop", self.wt, session, "shop", made=made)

    def test_the_shared_manager_session_is_neither_killed_nor_renamed_and_only_the_projects_window_closes(self):
        # the session the managers of two projects run in carries the slug as its label; the kept id names it
        rex = StatefulRex({"session:M": "shop"}, [("session:M", "block:me", "manager: shop", "window:me"), ("session:M", "block:o", "manager: other", "window:o"),
                                                 ("session:M", "block:t", "shop-001 · 001 Parse", "window:t")])
        self.keep("session:M", made=False)
        self.clean(rex)
        self.assertEqual(rex.argv("kill"), [])
        self.assertEqual(rex.argv("session", "rename"), [])
        self.assertEqual(rex.argv("window", "close"), [["window", "close", "window:t"]])

    def test_a_session_made_for_the_project_with_nothing_else_in_it_is_killed(self):
        rex = StatefulRex({"session:P": "shop", "session:M": "mgr"}, [("session:M", "block:me", "manager: shop", "window:me"),
                                                                       ("session:P", "block:s", "shell", "window:s"), ("session:P", "block:t", "shop-001 · 001 Parse", "window:t")])
        self.keep("session:P", made=True)
        self.clean(rex)
        self.assertEqual(rex.argv("kill"), [["kill", "session:P"]])
        self.assertEqual(list(rex.sessions), ["session:M"])

    def test_a_made_session_holding_a_manager_pane_or_the_pane_clean_runs_in_is_not_killed_and_those_windows_stay(self):
        for held in ("manager: other", "shell"):
            rex = StatefulRex({"session:P": "shop"}, [("session:P", "block:me" if held == "shell" else "block:o", held, "window:x"),
                                                     ("session:P", "block:t", "shop-001 · 001 Parse", "window:t")])
            self.keep("session:P", made=True)
            self.clean(rex)
            self.assertEqual(rex.argv("kill"), [], held)
            self.assertEqual(rex.argv("window", "close"), [["window", "close", "window:t"]], held)

    def test_a_made_session_holding_another_projects_agent_is_not_killed(self):
        rex = StatefulRex({"session:P": "shop"}, [("session:P", "block:o", "other-001 · 001 X", "window:o"), ("session:P", "block:t", "shop-001 · 001 Parse", "window:t")])
        self.keep("session:P", made=True)
        self.clean(rex)
        self.assertEqual((rex.argv("kill"), rex.argv("window", "close")), ([], [["window", "close", "window:t"]]))

    def test_a_record_from_before_the_flag_never_kills(self):
        (self.proj / "results" / "rex.json").write_text(json.dumps({"session": "session:P", "label": "shop"}))
        rex = StatefulRex({"session:P": "shop"}, [("session:P", "block:s", "shell", "window:s")])
        self.clean(rex)
        self.assertEqual(rex.argv("kill"), [])

    def test_only_a_session_compose_made_is_named_back(self):
        rex = StatefulRex({"session:M": "shop-architect"}, [])
        self.keep("session:M", made=False)
        with mock.patch.object(fc_rex.subprocess, "run", rex):
            self.assertEqual(fc_rex.find_space("shop", self.wt), "session:M")
            fc_rex.agents()
        self.assertEqual(rex.argv("session", "rename"), [])
        self.keep("session:M", made=True)
        with mock.patch.object(fc_rex.subprocess, "run", rex):
            fc_rex.find_space("shop", self.wt)
        self.assertEqual(rex.sessions["session:M"], "shop")


class AnotherReposProjectWithTheSameSlugIsLeftAlone(unittest.TestCase):
    """#554: two projects `shop` in two repos. The session labelled `shop` is the other repo's: it holds that project's manager,
    orchestrator and planner, whose names carry the same slug. Cleaning or abandoning this repo's `shop` must not find it, close its
    windows or take it for its own."""
    def setUp(self):
        self.mine, self.theirs = (Path(tempfile.mkdtemp()).resolve() for _ in range(2))
        repos = (self.mine, self.theirs)  # the folders stand for two repos: what git would say of a folder is the repo it sits in
        m = mock.patch.object(fc_core, "main_checkout", lambda p: next((r for r in repos if r in (Path(p).resolve(), *Path(p).resolve().parents)), Path(p).resolve()))
        m.start()
        self.addCleanup(m.stop)
        self.proj = self.mine / ".compose" / "shop"
        (self.proj / "results").mkdir(parents=True)
        self.env = mock.patch.dict(os.environ, {"COMPOSE_HOST": "rex", "REX_SESSION": "", "REX_BLOCK": "block:me"})
        self.env.start()
        self.addCleanup(self.env.stop)
        fc_rex.WATCHED.clear()
        self.addCleanup(fc_rex.WATCHED.clear)
        for n, v in (("GUARD_EVERY", 0), ("SPACES", {})):
            if hasattr(fc_rex, n):
                m = mock.patch.object(fc_rex, n, v)
                m.start()
                self.addCleanup(m.stop)
        self.host = mock.patch.object(fc_host, "rex_bin", return_value="/bin/rex")
        self.host.start()
        self.addCleanup(self.host.stop)
        self.other = [("session:S", "block:m", "manager: shop", "window:m"), ("session:S", "block:o", "shop-orchestrator · orchestrator · working", "window:o"),
                      ("session:S", "block:p", "shop-planner · planner · working", "window:p")]
        self.cwds = {"block:m": str(self.theirs), "block:o": str(self.theirs), "block:p": str(self.theirs / ".compose" / "shop")}

    def run_rex(self, rex, fn):
        with mock.patch.object(fc_rex.subprocess, "run", rex), mock.patch("builtins.print"):
            return fn()

    def test_abandoning_an_empty_project_closes_nothing_of_the_other_repos_project(self):
        rex = StatefulRex({"session:S": "shop"}, self.other, self.cwds)
        self.run_rex(rex, lambda: fc_clean.close_space(self.proj, "shop", True))
        self.assertEqual((rex.argv("window", "close"), rex.argv("kill"), rex.argv("block", "close")), ([], [], []))
        self.assertEqual(fc_rex.kept_session("shop", self.mine), {})

    def test_the_other_repos_session_is_not_the_projects_space(self):
        rex = StatefulRex({"session:S": "shop"}, self.other, self.cwds)
        self.assertIsNone(self.run_rex(rex, lambda: fc_rex.find_space("shop", self.mine)))

    def test_a_session_labelled_for_the_project_whose_blocks_run_in_its_repo_is_still_found(self):
        mine = [("session:M", "block:m", "manager: shop", "window:m")]
        rex = StatefulRex({"session:M": "managers › shop"}, mine, {"block:m": str(self.mine)})
        self.assertEqual(self.run_rex(rex, lambda: fc_rex.find_space("shop", self.mine)), "session:M")

    def test_a_session_labelled_for_the_project_that_says_nothing_of_its_folder_is_not_taken(self):
        rex = StatefulRex({"session:M": "shop"}, [("session:M", "block:m", "manager: shop", "window:m")])
        self.assertIsNone(self.run_rex(rex, lambda: fc_rex.find_space("shop", self.mine)))


if __name__ == "__main__":
    unittest.main()
