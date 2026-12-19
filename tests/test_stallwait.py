import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)

T0 = 1_800_000_000.0
ORCH = "hw-orchestrator"
clock = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
BLOCKED = "stuck: the owner has not answered the push question"
ASK = "NEB-4: force-push the rebased stack? recommendation yes"


class WaitOnTheOwner(unittest.TestCase):
    """A team lead that only waits on the owner is not woken by stall alerts, whatever its own reports and compose's list rewrites do (#530):
    the real watch_snapshot, watch_stalls, watch_filter and waiting list on a virtual clock, as the lead re-reports after every wake."""
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.repo, self.proj = root, root / "hw"
        (self.proj / "results" / "crew").mkdir(parents=True)
        row = {"id": "001", "state": "held", "attempts": 0, "cost": 0.0, "note": "", "linear": None, "title": "t"}
        for p in (mock.patch.object(fc.fc_status, "board", return_value={"rows": [row]}), mock.patch("fc_tasks.push_stance", return_value="ask"),
                  mock.patch.object(fc.fc_watch.fc_stall, "last_commit", return_value=0)):
            p.start()
            self.addCleanup(p.stop)

    def report(self, t, state, message):
        with open(self.proj / "results" / "crew" / f"{ORCH}.status", "a") as f:
            f.write(json.dumps({"at": clock(t), "state": state, "message": message}) + "\n")

    def sync(self, t):
        """compose rewrites the waiting list a few seconds after a report, as the watch does on a wake."""
        fc.fc_waiting.sync(self.proj, probe=False)
        if (f := self.proj / "results" / "waiting.json").exists():  # a report that waits on nobody opens no item
            os.utime(f, (t, t))

    def wakes(self, state, message, hours=3, again=True):
        """[(seconds, stall)] the team lead's own watch passes over `hours` of silence after one report; `again`: the lead reports the same
        again right after each wake, and the list is rewritten 7 seconds after every report."""
        agents = lambda records: {"agents": [{"name": ORCH, "agent_status": "working"}]}
        self.report(T0, state, message)
        woken, rewrite = [], T0 + 7
        for t in (T0 + s for s in range(5, int(hours * 3600), 5)):
            if rewrite and t >= rewrite:
                self.sync(rewrite)
                rewrite = None
            with mock.patch.object(fc.fc_watch.time, "time", return_value=t):
                snap = fc.fc_watch.watch_snapshot(self.repo, self.proj, agents)
            ev = fc.fc_watch.watch_filter(fc.fc_watch.watch_stalls(self.proj, snap, 240, now_s=t), "hw", [ORCH])
            if ev:
                woken.append((int(t - T0), ev[0].split(";")[0]))
                if again:
                    self.report(t + 5, state, message)
                    rewrite = t + 12
        return woken

    def test_a_blocked_report_with_an_open_item_holds_every_stall_alert(self):
        self.assertEqual(self.wakes("blocked", BLOCKED), [])

    def test_a_needs_user_with_nothing_else_to_start_holds_it_too(self):
        self.assertEqual(self.wakes("needs-user", ASK + "; parallel: started nothing new; can start now nothing"), [])

    def test_a_needs_user_with_work_to_start_keeps_alerting(self):
        self.assertTrue(self.wakes("needs-user", ASK + "; parallel: started 005; can start now the web app project", hours=1, again=False))

    def test_a_working_team_lead_that_goes_silent_still_alerts(self):
        self.assertTrue(self.wakes("working", "run started; parallel: none because the run is the work", hours=1, again=False))

    def test_a_rewrite_of_the_waiting_list_is_not_activity(self):
        self.report(T0, "working", "run started; parallel: none because the run is the work")
        self.sync(T0 + 500)
        snap = fc.fc_watch.watch_snapshot(self.repo, self.proj, lambda records: {"agents": []})
        self.assertEqual(snap["last"], [fc.fc_core.report_time(clock(T0)), f"teammate {ORCH} reported working"])

    def test_silent_skips_a_blocked_report_only_while_its_item_is_open(self):
        self.report(T0, "blocked", BLOCKED)
        snap = {"agents": {ORCH: "working"}, "crew": {ORCH: fc.fc_crew.crew_reports(self.proj, ORCH)}}
        seen = {ORCH: ["working", T0]}
        stalls = lambda: fc.fc_watch.fc_stall.silent_stalls(self.proj, snap, seen, T0 + 3600)
        self.assertEqual(len(stalls()), 1)  # no item yet: a blocked teammate herdr shows working is stuck
        self.sync(T0 + 7)
        self.assertEqual(stalls(), [])
        self.report(T0 + 30, "working", "answered; parallel: none because the run is the work")
        snap["crew"][ORCH] = fc.fc_crew.crew_reports(self.proj, ORCH)
        self.assertEqual(len(stalls()), 1)

    def test_something_that_moves_after_the_blocked_report_arms_the_quiet_alert_again(self):
        agents = lambda records: {"agents": [{"name": ORCH, "agent_status": "working"}]}
        self.report(T0, "blocked", BLOCKED)
        self.sync(T0 + 7)
        self.assertEqual(fc.fc_watch.watch_stalls(self.proj, fc.fc_watch.watch_snapshot(self.repo, self.proj, agents), 240, now_s=T0 + 900), [])
        with open(self.proj / "results" / "crew" / "hw-builder.status", "w") as f:  # a teammate reports: the project moved
            f.write(json.dumps({"at": clock(T0 + 1000), "state": "working", "message": "going"}) + "\n")
        ev = fc.fc_watch.watch_stalls(self.proj, fc.fc_watch.watch_snapshot(self.repo, self.proj, agents), 240, now_s=T0 + 1300)
        self.assertEqual(len(ev), 1, ev)
        self.assertIn("stall=quiet agent=hw-orchestrator", ev[0])

    def open_ask(self):
        fc.fc_waiting.open_item(self.proj, "answer", "ask:hw-planner:1", "NEB-4: which auth? recommendation Clerk", ids=["Q1"], issue="NEB-4")

    def test_a_working_lead_with_only_an_open_owner_question_left_is_not_woken_overnight(self):
        """#542: its last report is a `working` that names work to start, but the run is over, nothing is pending and only the owner's answer is open."""
        self.open_ask()
        self.assertEqual(self.wakes("working", "answer relayed; parallel: started nothing new", hours=4, again=False), [])

    def test_the_same_lead_with_no_open_owner_question_still_alerts(self):
        self.assertTrue(self.wakes("working", "answer relayed; parallel: started nothing new", hours=1, again=False))

    def test_a_pending_task_keeps_alerting_whatever_waits_on_the_owner(self):
        self.open_ask()
        row = {"id": "002", "state": "pending", "attempts": 0, "cost": 0.0, "note": "", "linear": None, "title": "t"}
        with mock.patch.object(fc.fc_status, "board", return_value={"rows": [row]}):
            self.assertTrue(self.wakes("working", "run started; parallel: started 002", hours=1, again=False))

