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


class Ports(unittest.TestCase):
    """Each command a task's test or a check runs gets ports of its own, so parallel tasks never meet on a fixed one (a DynamoDB Local on 8100)."""
    NAMES = ("TASK_PORT", "TASK_CLIENT_PORT", "TASK_DB_PORT")

    def test_a_command_run_by_timed_sees_three_ports_no_other_command_gets(self):
        seen = []
        for _ in range(4):
            r = fc.fc_implement.timed("echo $TASK_PORT $TASK_CLIENT_PORT $TASK_DB_PORT", os.getcwd(), 10)
            seen += r.stdout.split()
        self.assertEqual(len(seen), 12)
        self.assertTrue(all(p.isdigit() and 1024 < int(p) < 65536 for p in seen))
        self.assertEqual(len(set(seen)), 12)

    def test_a_port_the_caller_pins_wins_over_the_fresh_one(self):
        r = fc.fc_implement.timed("echo $TASK_PORT $TASK_DB_PORT", os.getcwd(), 10, env={**os.environ, "TASK_PORT": "9999"})
        port, db = r.stdout.split()
        self.assertEqual(port, "9999")
        self.assertTrue(db.isdigit() and db != "9999")

    def test_threads_asking_at_once_never_get_the_same_port(self):
        # free_port binds and releases, so the same port may come back to the next asker: fresh_port keeps what it gave out
        with mock.patch.object(fc.fc_core, "free_port", side_effect=[7001, 7001, 7002, 7002, 7002, 7003]):
            taken = set()
            self.assertEqual([fc.fc_core.fresh_port(taken) for _ in range(3)], [7001, 7002, 7003])

    def test_run_ports_names_the_three_variables(self):
        self.assertEqual(sorted(fc.fc_core.run_ports()), sorted(self.NAMES))


if __name__ == "__main__":
    unittest.main()
