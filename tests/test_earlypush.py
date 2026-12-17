import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_earlypush


class Pusher(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "p"
        self.proj.mkdir()
        self.said = []
        for patch in (mock.patch.object(fc_earlypush.fc_core, "say", side_effect=self.said.append),
                      mock.patch.object(fc_earlypush.fc_ship, "report_stop")):
            m = patch.start(); self.addCleanup(patch.stop)
        self.report_stop = fc_earlypush.fc_ship.report_stop

    def config(self, **cfg): (self.proj / "verify.json").write_text(json.dumps(cfg))

    def pusher(self): return fc_earlypush.Pusher(Path("/r"), self.proj, "main")

    def test_off_pushes_nothing_and_says_so_once(self):
        self.config()
        with mock.patch.object(fc_earlypush.fc_ship, "submit_quietly") as submit:
            p = self.pusher(); p.passed(); p.passed(); p.close()
        submit.assert_not_called()
        self.assertEqual(sum("early push is off" in l for l in self.said), 1)

    def test_on_submits_with_update_after_a_pass(self):
        self.config(early_push=True)
        with mock.patch.object(fc_earlypush.fc_ship, "submit_quietly", return_value="") as submit:
            p = self.pusher(); p.passed(); p.close()
        ns = submit.call_args.args[0]
        self.assertTrue(ns.submit and ns.update)
        self.assertFalse(getattr(ns, "overwrite", False))
        self.assertEqual((ns.repo, ns.trunk, ns.project), (Path("/r"), "main", self.proj.name))

    def test_passes_while_a_push_runs_make_one_more_push(self):
        self.config(early_push=True)
        started, release = threading.Event(), threading.Event()
        def submit(ns):
            started.set()
            release.wait(10)
            return ""
        with mock.patch.object(fc_earlypush.fc_ship, "submit_quietly", side_effect=submit) as m:
            p = self.pusher(); p.passed()
            self.assertTrue(started.wait(10))
            p.passed(); p.passed(); p.passed()
            release.set(); p.close()
        self.assertEqual(m.call_count, 2)

    def test_a_stopped_push_is_reported_and_the_next_pass_tries_again(self):
        self.config(early_push=True)
        with mock.patch.object(fc_earlypush.fc_ship, "submit_quietly", side_effect=["layer 2 changed", ""]) as m:
            p = self.pusher(); p.passed()
            for _ in range(500):
                if self.report_stop.called: break
                time.sleep(0.01)
            p.passed(); p.close()
        self.report_stop.assert_called_once()
        self.assertEqual(self.report_stop.call_args.args[3], "layer 2 changed")
        self.assertEqual(m.call_count, 2)

    def passes(self, p, m, n):
        """One pass, then wait for the n-th submit to have been called and the worker to be idle again."""
        p.passed()
        for _ in range(1000):
            if m.call_count == n and not p.busy(): return
            time.sleep(0.01)
        self.fail(f"submit was not called {n} times")

    def test_reviews_start_once_after_the_first_push_that_went_through(self):
        self.config(early_push=True)
        reviews = mock.Mock()
        with mock.patch.object(fc_earlypush.fc_ship, "submit_quietly", side_effect=["stopped", "", ""]) as m, \
                mock.patch.object(fc_earlypush, "fc_reviews", reviews):
            p = self.pusher()
            for n in (1, 2, 3): self.passes(p, m, n)
            p.close()
        reviews.start.assert_called_once_with(Path("/r"), self.proj)

    def test_a_crash_in_the_stop_report_or_in_reviews_start_leaves_the_worker_pushing(self):
        self.config(early_push=True)
        reviews = mock.Mock()
        reviews.start.side_effect = [RuntimeError("boom"), None]
        self.report_stop.side_effect = RuntimeError("report broke")
        with mock.patch.object(fc_earlypush.fc_ship, "submit_quietly", side_effect=["stopped", "", "", ""]) as m, \
                mock.patch.object(fc_earlypush, "fc_reviews", reviews):
            p = self.pusher()
            for n in (1, 2, 3, 4): self.passes(p, m, n)
            p.close()
        self.assertEqual(m.call_count, 4)
        self.assertEqual(reviews.start.call_count, 2)  # the one that raised is tried again, the one that worked is not
        self.assertTrue(any("early push crashed" in l for l in self.said))

    def test_a_submit_that_raises_is_reported_and_the_worker_survives(self):
        self.config(early_push=True)
        with mock.patch.object(fc_earlypush.fc_ship, "submit_quietly", side_effect=[ValueError("bad"), ""]) as m:
            p = self.pusher()
            for n in (1, 2): self.passes(p, m, n)
            p.close()
        self.report_stop.assert_called_once()
        self.assertIn("ValueError: bad", self.report_stop.call_args.args[3])


class SubmitQuietlyReadsItsStopInsideTheHold(unittest.TestCase):
    def test_a_thread_clearing_the_stop_after_the_hold_cannot_change_the_reason(self):
        fc_ship, held = fc_earlypush.fc_ship, []
        class Hold:
            def __enter__(self): held.append(True)
            def __exit__(self, *a):
                held.clear()
                fc_ship.fc_layers.STACK_STOP = ""  # what another thread's linearize does the moment the hold is free
        def stack(ns):
            self.assertTrue(held)
            fc_ship.fc_layers.STACK_STOP = "layer 2 changed"
            raise SystemExit(1)
        with mock.patch.object(fc_ship.fc_core, "project_dir", return_value=Path("/p")), \
                mock.patch.object(fc_ship.fc_stackhold, "stack_hold", return_value=Hold()), mock.patch.object(fc_ship, "cmd_stack", side_effect=stack):
            self.assertEqual(fc_ship.submit_quietly(object()), "layer 2 changed")


if __name__ == "__main__":
    unittest.main()
