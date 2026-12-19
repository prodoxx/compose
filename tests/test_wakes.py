import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, json, os, sys, tempfile, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)

QUIET = "event stall=quiet agent=hw-orchestrator nothing moved for 4m00.7s, last: teammate hw-orchestrator reported working at 00:35:01; team lead working, pending tasks 0, held 1, teammates working none"
SILENT = "event stall=silent agent=hw-builder herdr shows it working, with no report and no commit for 30m00.8s; read it: compose crew read --project <slug> --agent hw-builder --lines 60"
CLEARED = "event tell='load cleared: 1.0 on 8 cores, below 4.0'"
RELEASED = "event load=released avg=1.0 low=4.0"
NEEDS = "event crew=hw-builder state=needs-user message='NEB-4: push the stack? recommendation yes'"


def snap():
    return {"tasks": {"001": {"state": "pending", "attempts": 1, "cost": 0.0, "note": "", "linear": "", "title": "t"}}, "agents": {},
            "crew": {}, "run": False, "ended": None, "verify": None, "halt": None, "run_end": 0, "last": [0, ""]}


class RoutineLines(unittest.TestCase):
    """#542: only what needs an action wakes the engineering manager; the rest travels with the next wake."""
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "hw"

    def watch(self, batches, timeout=0.3, **kw):
        """The lines cmd_watch prints for a quiet (attention) watch that is handed `batches` of stall lines, one batch per look."""
        left = iter(batches)
        a = SimpleNamespace(repo=".", now=False, from_=None, timeout=timeout, interval=0.01, stall=10_000, rewake=False, settle=0, attention=True)
        out, env = [], {k: v for k, v in os.environ.items() if k != "COMPOSE_ROLE"}
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_watch, "watch_snapshot", lambda *a, **k: snap()), \
                mock.patch.object(fc.fc_watch, "watch_stalls", lambda *a, **k: next(left, [])), mock.patch.object(fc.fc_watch, "load_events", lambda *a: []), \
                mock.patch.object(fc.fc_watch, "watch_key", return_value="manager"), mock.patch.object(fc.fc_crew, "desktop_notify"), \
                mock.patch.object(fc.fc_wake, "STALL_HOLD", kw.get("stall_hold", 7200.0)), \
                mock.patch("builtins.print", out.append), mock.patch.dict(os.environ, env, clear=True):
            with contextlib.suppress(SystemExit):
                fc.fc_watch.cmd_watch(a)
        return [l.split("] ", 1)[1] for l in out]

    def test_a_quiet_or_silent_stall_load_cleared_or_released_never_wakes_alone(self):
        for line in (QUIET, SILENT, CLEARED, RELEASED):
            with self.subTest(line=line[:30]):
                self.assertTrue(fc.fc_watch.is_info(line) and not fc.fc_watch.URGENT.search(line))
                self.assertEqual([l for l in self.watch([[line]]) if "event timeout" not in l], [])

    def test_the_other_stalls_still_wake_at_once(self):
        for line in ("event stall=idle agent=hw-orchestrator x", "event stall=closable agent=hw-x x", "event stall=limit agent=hw-x x", "event stall=ended agent=hw-x x"):
            self.assertTrue(fc.fc_watch.URGENT.search(line) and not fc.fc_watch.is_info(line), line)

    def test_a_held_stall_travels_with_the_next_wake_that_needs_action(self):
        out = self.watch([[QUIET], [], [], [NEEDS]], timeout=5)
        self.assertEqual(out, [QUIET, NEEDS])

    def test_a_stall_that_goes_on_wakes_alone_after_the_stall_hold(self):
        self.assertEqual(self.watch([[QUIET]], timeout=5, stall_hold=0.05), [QUIET])


    def test_a_rewake_records_the_wake_with_its_session_and_project(self):
        a = SimpleNamespace(repo=".", now=False, from_=None, timeout=0, interval=0.01, stall=10_000, rewake=True, settle=0, session="s7", attention=True)
        out, env = [], {k: v for k, v in os.environ.items() if k != "COMPOSE_ROLE"}
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_watch, "watch_snapshot", lambda *a, **k: snap()), \
                mock.patch.object(fc.fc_watch, "watch_stalls", side_effect=[["event stall=closable agent=hw-x x"], []]), mock.patch.object(fc.fc_watch, "load_events", lambda *a: []), \
                mock.patch.object(fc.fc_watch, "watch_key", return_value="manager"), mock.patch.object(fc.fc_crew, "desktop_notify"), \
                mock.patch.object(fc.fc_wake, "log_path", return_value=self.proj.parent / "wakes.jsonl"), mock.patch.object(fc.fc_hooks, "wake_notes", return_value=[]), \
                mock.patch("builtins.print", lambda *a, **k: out.append(a[0])), mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(SystemExit) as raised:
                fc.fc_watch.cmd_watch(a, rewake=True)
            got = fc.fc_wake.read(0)
        self.assertEqual(raised.exception.code, 2)
        self.assertEqual([(r["kind"], r["session"], r["project"], r["lines"], r["role"]) for r in got], [("wake", "s7", "hw", 1, "manager")])


class WakeCount(unittest.TestCase):
    """#542: each wake is recorded, and the Stop hook of the turn it starts says whether the turn acted on it."""
    WOKE = {"type": "user", "uuid": "w1", "message": {"role": "user", "content": [{"type": "text", "text": f"<system-reminder>{fc.fc_watch.WOKE}\n[10:00:00] {RELEASED}</system-reminder>"}]}}

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "t.jsonl"
        patch = mock.patch.object(fc.fc_wake, "log_path", return_value=self.dir / "wakes.jsonl")
        patch.start()
        self.addCleanup(patch.stop)
        self.pane = f"pane-{self.dir.name}"  # the judge's per-pane memory is on disk: no two tests share a pane

    def transcript(self, *rows):
        self.path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    @staticmethod
    def tool(name, **inp):
        return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "x", "name": name, "input": inp}]}}

    TEXT = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Nothing new."}]}}

    def judged(self, *after, pane=""):
        self.transcript({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}}, self.WOKE, *after)
        return fc.fc_wake.judge(self.path, pane or self.pane, "s1", "manager")

    def test_a_turn_that_ran_a_command_acted_on_the_wake(self):
        self.assertIs(self.judged(self.tool("Bash", command='compose crew prompt --project hw --role orchestrator "go"'), self.TEXT), True)

    def test_a_text_only_turn_and_a_turn_that_only_looked_did_not(self):
        self.assertIs(self.judged(self.TEXT), False)
        self.assertIs(self.judged(self.tool("Read", file_path="/x"), self.tool("Bash", command="compose status --repo . --digest"), self.TEXT, pane=self.pane + "2"), False)
        self.assertIs(self.judged(self.tool("Bash", command="compose waiting --footer"), self.tool("Grep", pattern="x"), self.TEXT, pane=self.pane + "3"), False)

    def test_a_wake_is_judged_once_and_a_transcript_with_no_wake_not_at_all(self):
        self.assertIs(self.judged(self.TEXT), False)
        self.assertIsNone(fc.fc_wake.judge(self.path, self.pane, "s1", "manager"))  # the same wake at the next Stop
        self.transcript(self.TEXT)
        self.assertIsNone(fc.fc_wake.judge(self.path, self.pane + "9", "s1", "manager"))
        self.assertIsNone(fc.fc_wake.judge(None, self.pane + "9", "s1", "manager"))

    def test_an_assistant_quoting_the_wake_text_is_not_a_wake(self):
        quote = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": fc.fc_watch.WOKE}]}}
        self.assertIs(self.judged(self.tool("Bash", command="compose run --project hw"), quote), True)

    def test_status_counts_wakes_per_session_and_how_many_were_acted_on(self):
        for _ in range(3):
            fc.fc_wake.record("s1", "hw", 1)
        fc.fc_wake.record("s2", "other", 1)
        self.judged(self.tool("Bash", command="compose run --project hw"))
        self.judged(self.TEXT, pane=self.pane + "2")
        got = fc.fc_wake.lines({"hw"})
        self.assertEqual(len(got), 1, got)
        self.assertIn("manager s1: 3 in 24h, 1 acted on, 1 with no action, 1 not judged yet", got[0])
        self.assertEqual(fc.fc_wake.lines({"nothing"}), [])

    def test_a_wake_of_the_watch_is_recorded_and_the_count_never_stops_a_wake(self):
        fc.fc_wake.record("s1", "hw", 2)
        with mock.patch("os.open", side_effect=OSError):
            fc.fc_wake.record("s1", "hw", 2)
        self.assertEqual([r["lines"] for r in fc.fc_wake.read(0)], [2])


if __name__ == "__main__":
    unittest.main()
