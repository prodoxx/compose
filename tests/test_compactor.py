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
import argparse, json, shutil, subprocess, tempfile, time

IDLE_BUFFER = ["  Next I write the tech doc.", "", "────────────", "❯", "────────────", "  Opus 5.5 | ctx: 7%"]
TYPING_BUFFER = ["  Next I write the tech doc.", "", "────────────", "❯ go ahead with the tech doc", "────────────", "  Opus 5.5 | ctx: 7%"]
SUGGESTION_BUFFER = ["  Next I write the tech doc.", "", "────────────", "❯ \x1b[0m\x1b[2mSkip the learning note\x1b[0m\r", "────────────", "  Opus 5.5 | ctx: 7%\r"]
BARE_RESET_BUFFER = ["  Next I write the tech doc.", "", "────────────", "❯ \x1b[2mSkip the learning note\x1b[m\r", "────────────"]
STYLED_TYPING_BUFFER = ["  Next I write the tech doc.", "", "────────────", "\x1b[1m❯\x1b[0m go \x1b[2mahead\x1b[22m with it\r", "────────────"]
ROWS = []
real_records = fc.fc_transcript.records


def rec(kind, **k):
    base = {"type": kind, "timestamp": k.pop("at", "2020-01-01T10:00:00.000Z"), "uuid": str(len(ROWS))}
    base.update(k); ROWS.append(base); return base


def write():
    path = Path(tempfile.mkdtemp()) / "s.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in ROWS))
    return path


def now_stamp():
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%03dZ" % int((t % 1) * 1000)


class Gate(unittest.TestCase):
    def test_the_input_line_is_read_from_the_last_prompt_mark(self):
        self.assertEqual(fc.fc_compactor.input_line(IDLE_BUFFER), "")
        self.assertEqual(fc.fc_compactor.input_line(TYPING_BUFFER), "go ahead with the tech doc")
        self.assertIsNone(fc.fc_compactor.input_line(["no prompt here"]))

    def test_an_echoed_prompt_above_the_input_line_does_not_count(self):
        self.assertEqual(fc.fc_compactor.input_line(["❯ the earlier prompt", "  reply", "❯", "  status"]), "")
        self.assertEqual(fc.fc_compactor.input_line(["❯", "  reply", "> typing", "  status"]), "typing")

    def test_a_dim_suggested_prompt_in_the_input_line_is_not_typed_text(self):
        self.assertEqual(fc.fc_compactor.plain_lines("\n".join(SUGGESTION_BUFFER))[3], "❯ ")
        self.assertEqual(fc.fc_compactor.plain_lines("\n".join(STYLED_TYPING_BUFFER))[3], "❯ go  with it")
        self.assertEqual(fc.fc_compactor.plain_lines("\n".join(BARE_RESET_BUFFER))[3], "❯ ")  # `\x1b[m` resets as `\x1b[0m` does
        with mock.patch.object(fc.fc_herdr, "herdr", lambda *a, **k: {"agent": {"agent_status": "idle"}}), \
                mock.patch.object(fc.fc_herdr, "herdr_text", lambda *a, **k: "\n".join(SUGGESTION_BUFFER)):
            self.assertTrue(fc.fc_compactor.pane_quiet("w1:p2"))
        with mock.patch.object(fc.fc_herdr, "herdr", lambda *a, **k: {"agent": {"agent_status": "idle"}}), \
                mock.patch.object(fc.fc_herdr, "herdr_text", lambda *a, **k: "\n".join(STYLED_TYPING_BUFFER)):
            self.assertFalse(fc.fc_compactor.pane_quiet("w1:p2"))

    def test_pane_input_reads_the_visible_rows_with_styling(self):
        seen = []
        with mock.patch.object(fc.fc_herdr, "herdr_text", lambda *a, **k: seen.append(a) or "\n".join(IDLE_BUFFER)):
            self.assertEqual(fc.fc_compactor.pane_input("w1:p2"), "")
        self.assertEqual(seen, [("agent", "read", "w1:p2", "--source", "visible", "--format", "ansi", "--lines", "12")])

    def test_pane_status_reads_the_agent_record_herdr_answers_with(self):
        record = {"agent": {"agent_status": "done", "pane_id": "w1:p2", "name": "lead"}, "type": "agent_info"}
        with mock.patch.object(fc.fc_herdr, "herdr", lambda *a, **k: record):
            self.assertEqual(fc.fc_compactor.pane_status("w1:p2"), "done")
        with mock.patch.object(fc.fc_herdr, "herdr", lambda *a, **k: {"agent_status": "done"}):
            self.assertIsNone(fc.fc_compactor.pane_status("w1:p2"))  # the status is never at the top level
        with mock.patch.object(fc.fc_herdr, "herdr", lambda *a, **k: None):
            self.assertIsNone(fc.fc_compactor.pane_status("w1:p2"))

    def test_text_waiting_in_the_input_line_is_not_quiet(self):
        with mock.patch.object(fc.fc_herdr, "herdr", lambda *a, **k: {"agent": {"agent_status": "idle"}}), \
                mock.patch.object(fc.fc_herdr, "herdr_text", lambda *a, **k: "\n".join(TYPING_BUFFER)):
            self.assertFalse(fc.fc_compactor.pane_quiet("w1:p2"))
        with mock.patch.object(fc.fc_herdr, "herdr", lambda *a, **k: {"agent": {"agent_status": "idle"}}), \
                mock.patch.object(fc.fc_herdr, "herdr_text", lambda *a, **k: "\n".join(IDLE_BUFFER)):
            self.assertTrue(fc.fc_compactor.pane_quiet("w1:p2"))
        with mock.patch.object(fc.fc_herdr, "herdr", lambda *a, **k: {"agent": {"agent_status": "working"}}), \
                mock.patch.object(fc.fc_herdr, "herdr_text", lambda *a, **k: "\n".join(IDLE_BUFFER)):
            self.assertFalse(fc.fc_compactor.pane_quiet("w1:p2"))
        with mock.patch.object(fc.fc_herdr, "herdr", lambda *a, **k: None), mock.patch.object(fc.fc_herdr, "herdr_text", lambda *a, **k: ""):
            self.assertFalse(fc.fc_compactor.pane_quiet("w1:p2"))

    def test_the_handoff_prompts_name_each_roles_sections(self):
        p = fc.fc_compactor
        self.assertIn("`## Decisions`", p.HANDOFF_PROMPTS["manager"])
        self.assertIn("`## Pending go's`", p.HANDOFF_PROMPTS["lead"])
        self.assertTrue(p.HANDOFF_PROMPTS["lead"].startswith("compose: before a compaction, bring your handoff at {path}"))
        for prompt in p.HANDOFF_PROMPTS.values():  # the handoff holds only what no file holds, short enough to read back cheaply
            self.assertIn("under 600 words", prompt)
            self.assertIn("do not already hold", prompt)
            self.assertNotIn("3,000", prompt)


class Typist(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, d)
        self.clock = 0.0
        self.prompts, self.statuses, self.tell_returns = [], [], True
        self.owner_types_after_handoff = self.compose_types_after_handoff = self.owner_types_after_compact = False
        self.compact_lands, self.landed = True, False
        self.boundary_meta = {"trigger": "manual", "preTokens": 90000, "postTokens": 30000, "durationMs": 9000}
        self.records_calls = self.handoff_at = self.records_at_handoff = None
        self.records_calls = 0
        ROWS.clear()
        rec("user", message={"role": "user", "content": "go"}, origin={"kind": "human"})
        self.transcript = write()
        for target, name, val in ((fc.fc_config, "CONFIG_PATH", d / "config.json"), (fc.fc_config, "COMPACT", {**fc.fc_config.COMPACT_DEFAULTS, "idle_seconds": 0}),
                                  (fc.fc_herdr, "herdr", self.herdr), (fc.fc_herdr, "herdr_text", lambda *a, **k: "\n".join(IDLE_BUFFER)),
                                  (fc.fc_manager, "tell", self.tell), (time, "sleep", self.sleep), (time, "monotonic", lambda: self.clock),
                                  (fc.fc_transcript, "records", self.counted_records)):
            p = mock.patch.object(target, name, val); p.start(); self.addCleanup(p.stop)
        self.handoff = d / "handoff.md"

    def counted_records(self, path):
        self.records_calls += 1
        return real_records(path)

    def sleep(self, seconds):
        self.clock += seconds  # the waits run on a clock only sleep moves

    def herdr(self, *args, **k):
        if args[:2] != ("agent", "get"):
            return None
        return {"agent": {"agent_status": self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]}, "type": "agent_info"}

    def append_row(self, row):
        with open(self.transcript, "a") as f:
            f.write(json.dumps(row) + "\n")

    def tell(self, pane, text):
        if not self.tell_returns:
            return False
        self.prompts.append(text)
        if text.startswith("compose: before a compaction"):
            self.handoff_at, self.records_at_handoff = self.clock, self.records_calls
            if self.owner_types_after_handoff:
                self.append_row({"type": "user", "timestamp": now_stamp(), "uuid": "o1", "origin": {"kind": "human"}, "message": {"role": "user", "content": "wait, not now"}})
            if self.compose_types_after_handoff:
                fc.fc_compactlog.typed(pane, "compose typed this")
                self.append_row({"type": "user", "timestamp": now_stamp(), "uuid": "c1", "origin": {"kind": "human"}, "message": {"role": "user", "content": "compose typed this"}})
        elif text.startswith("/compact") and self.compact_lands:
            self.append_row({"type": "system", "subtype": "compact_boundary", "timestamp": now_stamp(), "uuid": "b1",
                             "compactMetadata": self.boundary_meta})
            self.landed = True
            if self.owner_types_after_compact:
                self.append_row({"type": "user", "timestamp": now_stamp(), "uuid": "o2", "origin": {"kind": "human"}, "message": {"role": "user", "content": "where were we?"}})
        return True

    def steps(self):
        return [(r["step"], r.get("outcome")) for r in fc.fc_compactlog.read() if r["kind"] == "step"]

    def run_compactor(self, mode="judged", statuses=("idle",), role="manager"):
        self.statuses = list(statuses)
        fc.fc_compactor.cmd_compactor(argparse.Namespace(pane="w1:p2", role=role, transcript=str(self.transcript), mode=mode, handoff=str(self.handoff), repo="."))

    def test_a_judged_compaction_types_the_handoff_the_compact_then_the_resume(self):
        self.run_compactor(mode="judged", statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        self.assertEqual([p.split()[0] for p in self.prompts], ["compose:", "/compact", "compose:"])
        for p in self.prompts:
            self.assertIn(str(self.handoff), p)
        last = next(r for r in reversed(fc.fc_compactlog.read()) if r["kind"] == "compaction")
        self.assertEqual((last["kind"], last["trigger"], last["outcome"], last["post"]), ("compaction", "compose", "done", 30000))
        self.assertEqual((last["pre"], last["duration_ms"]), (90000, 9000))
        self.assertEqual(last["transcript"], str(self.transcript))
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))
        self.assertEqual(fc.fc_compactlog.pane_state("w1:p2")["baseline"], 30000)

    def test_a_compaction_resets_the_failure_count_and_drops_the_retry_time(self):
        fc.fc_compactlog.save_pane_state("w1:p2", {"baseline": 5, "failures": 3, "retry_after": 99, "last_asked_at": 7})
        self.run_compactor(statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        self.assertEqual(fc.fc_compactlog.pane_state("w1:p2"), {"baseline": 30000, "failures": 0, "last_asked_at": 7})

    def test_the_lead_is_asked_for_its_own_sections(self):
        self.run_compactor(role="lead", statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        self.assertIn("`## Holds`", self.prompts[0])
        self.assertIn("for your project", self.prompts[2])

    def test_the_resume_prompt_starts_the_session_from_its_handoff_and_is_logged_as_typed(self):
        self.run_compactor(statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        resume = self.prompts[2]
        self.assertTrue(resume.startswith("compose: your context was compacted"))
        self.assertIn("for each project you hold", resume)
        self.assertIn("say nothing to the product owner unless something waits on them", resume)
        self.assertEqual(self.steps()[-1], ("resume", "sent"))
        self.assertTrue(fc.fc_compactlog.was_typed("w1:p2", resume, None))
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_no_resume_when_the_owner_prompted_after_the_compaction(self):
        self.owner_types_after_compact = True
        self.run_compactor(statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        self.assertEqual(len(self.prompts), 2)
        self.assertEqual(self.steps()[-1], ("resume", "owner-typing"))
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_no_resume_when_the_pane_stays_busy_after_the_compaction(self):
        quiet = fc.fc_compactor.pane_quiet
        with mock.patch.object(fc.fc_compactor, "pane_quiet", lambda pane: not self.landed and quiet(pane)):
            self.run_compactor(statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        self.assertEqual(len(self.prompts), 2)
        self.assertEqual(self.steps()[-1], ("resume", "not-quiet"))
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_a_refused_resume_is_logged_and_releases_the_pane(self):
        told = []
        def tell(pane, text):
            told.append(text)
            if text.startswith("compose: your context was compacted"):
                return False
            return self.tell(pane, text)
        with mock.patch.object(fc.fc_manager, "tell", tell):
            self.run_compactor(statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        self.assertEqual(len(told), 3)
        self.assertEqual(self.steps()[-1], ("resume", "refused"))
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_an_owner_prompt_after_the_handoff_stops_before_the_compact(self):
        self.owner_types_after_handoff = True
        self.run_compactor(mode="judged", statuses=["idle", "idle", "working", "idle", "idle"])
        self.assertEqual(len(self.prompts), 1)
        last = fc.fc_compactlog.read()[-1]
        self.assertEqual((last["outcome"], last["trigger"]), ("aborted-owner-typing", "compose"))
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_a_prompt_compose_typed_itself_does_not_count_as_the_owner(self):
        self.compose_types_after_handoff = True  # the fake appends an owner-looking record whose text was logged with typed()
        self.run_compactor(mode="judged", statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        self.assertEqual(len(self.prompts), 3)

    def test_a_ceiling_compaction_waits_only_seconds(self):
        with mock.patch.object(fc.fc_config, "COMPACT", {**fc.fc_config.COMPACT_DEFAULTS, "idle_seconds": 9999}):
            self.run_compactor(mode="ceiling", statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        self.assertEqual(len(self.prompts), 3)
        self.assertEqual(next(r for r in reversed(fc.fc_compactlog.read()) if r["kind"] == "compaction")["trigger"], "ceiling")
        self.assertGreaterEqual(self.clock, 5)
        self.assertLess(self.clock, 120)

    def test_a_ceiling_hold_is_about_five_seconds_whatever_the_idle_window(self):
        with mock.patch.object(fc.fc_config, "COMPACT", {**fc.fc_config.COMPACT_DEFAULTS, "idle_seconds": 9999}):
            self.run_compactor(mode="ceiling", statuses=["idle"])
        self.assertGreaterEqual(self.handoff_at, 5)
        self.assertLess(self.handoff_at, 10)

    def test_the_quiet_must_hold_for_the_whole_idle_window(self):
        with mock.patch.object(fc.fc_config, "COMPACT", {**fc.fc_config.COMPACT_DEFAULTS, "idle_seconds": 6}):
            self.run_compactor(statuses=["idle"])
        self.assertGreaterEqual(self.handoff_at, 6)
        self.assertLess(self.handoff_at, 10)

    def test_a_busy_stretch_pauses_the_quiet_clock_instead_of_restarting_it(self):
        with mock.patch.object(fc.fc_config, "COMPACT", {**fc.fc_config.COMPACT_DEFAULTS, "idle_seconds": 6}):
            # quiet 0-4 (4 s), a wake keeps it busy at 6, quiet again from 8: the 2 s from 8 to 10 complete the 6, so it acts at 10, not 14
            self.run_compactor(statuses=["idle", "idle", "idle", "working", "idle", "idle", "working", "idle"])
        self.assertGreaterEqual(self.handoff_at, 10)
        self.assertLess(self.handoff_at, 14)
        self.assertEqual(len(self.prompts), 3)

    def owner_types_at(self, clock, text="one more thing", typed_by_compose=False, statuses=("idle",)):
        """Run the compactor with a 6 s idle window while a user record lands in the transcript at `clock`; compose logs it as its own when asked."""
        base = time.time()
        orig_sleep = self.sleep
        def sleep(seconds):
            orig_sleep(seconds)
            if self.clock == clock:
                if typed_by_compose:
                    fc.fc_compactlog.typed("w1:p2", text)
                self.append_row({"type": "user", "timestamp": now_stamp(), "uuid": "o1", "origin": {"kind": "human"}, "message": {"role": "user", "content": text}})
        with mock.patch.object(time, "time", lambda: base + self.clock), mock.patch.object(time, "sleep", sleep), \
                mock.patch.object(fc.fc_config, "COMPACT", {**fc.fc_config.COMPACT_DEFAULTS, "idle_seconds": 6}):
            self.run_compactor(statuses=statuses)

    def test_an_owner_prompt_inside_the_window_disarms_the_run(self):
        self.owner_types_at(2)
        self.assertEqual(self.prompts, [])
        last = fc.fc_compactlog.read()[-1]
        self.assertEqual((last["kind"], last["outcome"], last["trigger"], last["role"]), ("compaction", "disarmed-owner-typing", "compose", "manager"))
        self.assertEqual(last["transcript"], str(self.transcript))
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))  # the next Stop judges again
        self.assertLess(self.clock, 6)

    def test_an_owner_prompt_while_the_pane_is_busy_disarms_before_it_settles(self):
        self.owner_types_at(2, statuses=["working"])  # the pane never goes quiet: the prompt alone ends the run, and the marker is gone before its Stop
        self.assertEqual(fc.fc_compactlog.read()[-1]["outcome"], "disarmed-owner-typing")
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))
        self.assertLess(self.clock, 10)

    def test_a_prompt_compose_typed_inside_the_window_does_not_disarm(self):
        self.owner_types_at(2, text="compose: a teammate reported", typed_by_compose=True)
        self.assertEqual(len(self.prompts), 3)
        self.assertEqual(next(r for r in reversed(fc.fc_compactlog.read()) if r["kind"] == "compaction")["outcome"], "done")

    def test_the_transcript_is_read_again_only_when_it_changed(self):
        with mock.patch.object(fc.fc_config, "COMPACT", {**fc.fc_config.COMPACT_DEFAULTS, "idle_seconds": 6}):
            self.run_compactor(statuses=["idle"])
        self.assertEqual(self.records_at_handoff, 1)  # four quiet polls, one read

    def test_the_marker_is_refreshed_through_a_long_idle_gate(self):
        base = time.time()
        seen = []
        orig_sleep = self.sleep
        def sleep(seconds):
            orig_sleep(seconds)
            seen.append((self.clock, fc.fc_compactlog.inflight("w1:p2")))
        with mock.patch.object(time, "time", lambda: base + self.clock), mock.patch.object(time, "sleep", sleep):
            self.run_compactor(statuses=["working"])
        late = [marker for clock, marker in seen if 900 <= clock < 1800]
        self.assertTrue(late)
        self.assertTrue(all(m is not None for m in late))
        self.assertGreater(max(m["at"] for m in late), base + 1700)

    def test_a_boundary_without_post_tokens_keeps_the_old_baseline(self):
        self.boundary_meta = {"trigger": "manual", "preTokens": 90000}
        fc.fc_compactlog.save_pane_state("w1:p2", {"baseline": 5, "failures": 2})
        self.run_compactor(statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        self.assertEqual(next(r for r in reversed(fc.fc_compactlog.read()) if r["kind"] == "compaction")["outcome"], "done")
        self.assertEqual(fc.fc_compactlog.pane_state("w1:p2"), {"baseline": 5, "failures": 0})

    def test_an_unknown_role_leaves_another_compactors_marker_alone(self):
        fc.fc_compactlog.set_inflight("w1:p2", "compact", 1234, "judged")
        self.run_compactor(role="nobody")
        self.assertEqual(fc.fc_compactlog.read()[-1]["outcome"], "unknown-role")
        self.assertEqual(fc.fc_compactlog.inflight("w1:p2")["pid"], 1234)
        self.assertEqual(self.prompts, [])

    def test_an_unknown_role_releases_the_marker_the_hook_set_for_it(self):
        fc.fc_compactlog.set_inflight("w1:p2", "idle", os.getpid(), "judged")
        self.run_compactor(role="nobody")
        self.assertEqual(fc.fc_compactlog.read()[-1]["outcome"], "unknown-role")
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_a_refused_prompt_clears_the_marker(self):
        self.tell_returns = False
        self.run_compactor(mode="judged", statuses=["idle", "idle"])
        self.assertEqual(fc.fc_compactlog.read()[-1]["outcome"], "refused")
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_a_pane_that_never_goes_quiet_ends_in_gave_up(self):
        self.run_compactor(statuses=["working"])
        self.assertEqual(self.prompts, [])
        last = fc.fc_compactlog.read()[-1]
        self.assertEqual((last["kind"], last["step"], last["outcome"]), ("step", "idle", "gave-up"))
        self.assertGreaterEqual(self.clock, 1800)
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_a_pane_that_blocks_after_the_handoff_is_left_alone(self):
        self.run_compactor(statuses=["idle", "idle", "blocked"])
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(fc.fc_compactlog.read()[-1]["outcome"], "not-settled")
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_a_compact_that_never_lands_is_a_timeout_and_keeps_the_baseline(self):
        self.compact_lands = False
        fc.fc_compactlog.save_pane_state("w1:p2", {"baseline": 5})
        self.run_compactor(statuses=["idle", "idle", "working", "idle", "idle", "idle"])
        last = fc.fc_compactlog.read()[-1]
        self.assertEqual((last["kind"], last["outcome"], last["post"]), ("compaction", "timeout", None))
        self.assertEqual(fc.fc_compactlog.pane_state("w1:p2")["baseline"], 5)
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_an_unexpected_error_is_logged_and_never_raised(self):
        with mock.patch.object(fc.fc_compactor, "wait_quiet", side_effect=RuntimeError("boom")):
            self.run_compactor()
        last = fc.fc_compactlog.read()[-1]
        self.assertEqual((last["kind"], last["outcome"], last["error"]), ("step", "error", "RuntimeError"))
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def lead_restart(self, returncode=0, stderr="", statuses=("idle", "idle", "working", "idle", "idle", "idle"), closes=False):
        """Run the compactor of a lead over the restart point; the restart exits `returncode`, and `closes` takes the lead's pane down with it."""
        self.statuses, gone = list(statuses), []
        def run(*a, **k):
            gone.append(closes)
            return subprocess.CompletedProcess([], returncode, "", stderr)
        status = fc.fc_compactor.pane_status
        with mock.patch.dict(os.environ, {"COMPOSE_PROJECT": "hw"}), mock.patch.object(fc.fc_compactor.subprocess, "run", side_effect=run) as run, \
                mock.patch.object(fc.fc_compactor, "pane_status", lambda pane: None if any(gone) else status(pane)):
            fc.fc_compactor.cmd_compactor(argparse.Namespace(pane="w1:p2", role="lead", transcript=str(self.transcript), mode="judged", handoff=str(self.handoff), repo="/wt", restart=True))
        return run

    def test_a_lead_over_the_restart_point_is_replaced_after_its_handoff_and_not_compacted(self):  # #634
        run = self.lead_restart()
        argv = run.call_args.args[0]
        self.assertEqual(argv[2:], ["crew", "restart", "--repo", "/wt", "--project", "hw", "--role", "orchestrator", "--context"])
        self.assertEqual(len(self.prompts), 1)  # the handoff prompt only: no /compact, no resume
        self.assertTrue(self.prompts[0].startswith("compose: before a compaction"))
        self.assertEqual(self.steps()[-2:], [("restart", None), ("restart", "restarted")])
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_a_refused_restart_falls_back_to_the_compaction(self):
        run = self.lead_restart(returncode=1, stderr="shop-orchestrator was not restarted: wrote its handoff before its last story began")
        self.assertEqual(run.call_count, 1)
        self.assertEqual(len(self.prompts), 3)
        self.assertTrue(self.prompts[1].startswith("/compact"))
        self.assertEqual([s for s in self.steps() if s[0] == "restart"], [("restart", None), ("restart", "refused")])
        self.assertIn("handoff", next(r for r in fc.fc_compactlog.read() if r.get("outcome") == "refused")["error"])

    def test_a_restart_that_took_the_pane_down_without_a_fresh_lead_ends_the_run(self):
        self.lead_restart(returncode=1, stderr="closed but its fresh replacement did not start", closes=True)
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.steps()[-1], ("restart", "restart-failed"))
        self.assertIsNone(fc.fc_compactlog.inflight("w1:p2"))

    def test_start_passes_restart_to_the_subcommand_only_when_asked(self):
        with mock.patch.object(fc.fc_compactor.subprocess, "Popen") as popen:
            popen.return_value.pid = 1
            fc.fc_compactor.start("w1:p2", "lead", Path("/t.jsonl"), "judged", Path("/h.md"), "/repo")
            self.assertNotIn("--restart", popen.call_args.args[0])
            fc.fc_compactor.start("w1:p2", "lead", Path("/t.jsonl"), "judged", Path("/h.md"), "/repo", restart=True)
            self.assertIn("--restart", popen.call_args.args[0])

    def test_start_detaches_the_subcommand(self):
        with mock.patch.object(fc.fc_compactor.subprocess, "Popen") as popen:
            popen.return_value.pid = 4242
            pid = fc.fc_compactor.start("w1:p2", "manager", Path("/t.jsonl"), "judged", Path("/h.md"), "/repo")
        self.assertEqual(pid, 4242)
        args, kw = popen.call_args
        argv = args[0]
        self.assertEqual((argv[0], argv[2], argv[3:5]), (sys.executable, "compactor", ["--repo", "/repo"]))
        self.assertTrue(argv[1].endswith("compose.py"))
        self.assertEqual(argv[argv.index("--mode") + 1], "judged")
        self.assertTrue(kw["start_new_session"])
        self.assertEqual((kw["stdin"], kw["stdout"], kw["stderr"]), (subprocess.DEVNULL,) * 3)


class Watching(unittest.TestCase):
    def test_a_transcript_is_parsed_again_only_after_it_grew(self):
        path = Path(tempfile.mkdtemp()) / "s.jsonl"
        path.write_text(json.dumps({"type": "user"}) + "\n")
        calls = []
        def counted(p):
            calls.append(p); return real_records(p)
        with mock.patch.object(fc.fc_transcript, "records", counted):
            w = fc.fc_compactor.Watched(path)
            self.assertEqual((len(w.rows()), len(w.rows())), (1, 1))
            self.assertEqual(len(calls), 1)
            with open(path, "a") as f:
                f.write(json.dumps({"type": "user"}) + "\n")
            self.assertEqual(len(w.rows()), 2)
            self.assertEqual(len(calls), 2)
            path.unlink()
            self.assertEqual(w.rows(), [])  # a failed stat reads again
            self.assertEqual(len(calls), 3)


class Registered(unittest.TestCase):
    def test_the_subcommand_takes_its_flags(self):
        p = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "bin" / "compose.py"), "compactor", "--help"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0)
        for flag in ("--pane", "--role", "--transcript", "--mode", "--handoff"):
            self.assertIn(flag, p.stdout)


if __name__ == "__main__":
    unittest.main()
