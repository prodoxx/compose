import hermetic  # first: no test sees the real home
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fc_config, fc_fanout


class Width(unittest.TestCase):
    def test_the_flag_wins_then_verify_json_then_the_configs_verify_parallel_then_its_parallel_then_the_default(self):
        with mock.patch.object(fc_config, "VERIFY_PARALLEL", 5), mock.patch.object(fc_config, "PARALLEL", 20):
            self.assertEqual(fc_fanout.width({"verify_parallel": 3}, 2), 2)
            self.assertEqual(fc_fanout.width({"verify_parallel": 3}), 3)
            self.assertEqual(fc_fanout.width({}), 5)
        with mock.patch.object(fc_config, "VERIFY_PARALLEL", None), mock.patch.object(fc_config, "PARALLEL", 20):
            self.assertEqual(fc_fanout.width(), 20)
        with mock.patch.object(fc_config, "VERIFY_PARALLEL", None), mock.patch.object(fc_config, "PARALLEL", None):
            self.assertEqual(fc_fanout.width(), fc_fanout.DEFAULT_WIDTH)

    def test_a_width_that_is_no_whole_number_of_1_or_more_is_refused(self):
        for bad in (0, -1, "4", 2.0, True):
            with self.subTest(bad), self.assertRaises(SystemExit):
                fc_fanout.width({"verify_parallel": bad})

    def test_widen_sets_the_width_every_fan_out_reads(self):
        with mock.patch.object(fc_fanout, "WIDTH", 1):
            self.assertEqual(fc_fanout.widen({"verify_parallel": 7}), 7)
            self.assertEqual(fc_fanout.WIDTH, 7)


class Each(unittest.TestCase):
    def test_a_width_of_1_is_the_plain_loop_on_the_callers_thread(self):
        seen = []
        out = fc_fanout.each(lambda i: seen.append((i, threading.current_thread())) or i * 2, [1, 2, 3], 1)
        self.assertEqual(out, [2, 4, 6])
        self.assertEqual(seen, [(i, threading.current_thread()) for i in (1, 2, 3)])

    def test_it_runs_up_to_the_width_at_once_and_keeps_the_items_order(self):
        live, most, lock = 0, 0, threading.Lock()

        def work(i):
            nonlocal live, most
            with lock:
                live += 1
                most = max(most, live)
            time.sleep(0.05 if i % 2 else 0.01)
            with lock:
                live -= 1
            return i

        self.assertEqual(fc_fanout.each(work, range(8), 3), list(range(8)))
        self.assertEqual(most, 3)

    def test_it_reads_the_width_a_command_set_when_none_is_given(self):
        threads = set()
        gate = threading.Barrier(2, timeout=5)
        with mock.patch.object(fc_fanout, "WIDTH", 2):
            fc_fanout.each(lambda i: (gate.wait(), threads.add(threading.current_thread())), [1, 2])
        self.assertEqual(len(threads), 2)

    def test_every_item_runs_when_one_raises_and_the_first_in_order_is_raised(self):
        ran = []

        def work(i):
            ran.append(i)
            if i in (1, 3):
                raise ValueError(i)

        with self.assertRaises(ValueError) as e:
            fc_fanout.each(work, range(5), 4)
        self.assertEqual((sorted(ran), e.exception.args), ([0, 1, 2, 3, 4], (1,)))

    def test_a_sys_exit_in_one_reaches_the_caller(self):
        with self.assertRaises(SystemExit):
            fc_fanout.each(lambda i: sys.exit(3) if i else None, range(3), 3)


if __name__ == "__main__":
    unittest.main()
