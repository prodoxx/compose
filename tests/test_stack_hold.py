import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, os, signal, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""

BIN = Path(__file__).resolve().parents[1] / "bin"
_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(BIN / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
H = sys.modules["fc_stackhold"]  # compose.py does not import it itself; the modules that hold the stack worktree do

# A second compose process: holds the project's stack worktree for as long as its stdin stays open, saying each step on stdout.
PEER = """
import sys
sys.path.insert(0, @BIN@)
sys.argv = ["compose", sys.argv[1]]
import fc_stackhold
fc_stackhold.HOLD_QUIET = 0.2
with fc_stackhold.stack_hold(@PROJ@, @DOING@):
    print("held", flush=True)
    if @HOLD@:
        sys.stdin.read()
print("released", flush=True)
"""


class StackHold(unittest.TestCase):
    """The stack worktree is one checkout every compose process in a project shares: two of them in it at once fail on git's
    index.lock or build a layer on the wrong base (#514). stack_hold is the flock that makes one wait for the other."""

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / "p"
        (self.proj / "results").mkdir(parents=True)
        self.peers = []
        self.addCleanup(self.reap)

    def reap(self):
        for p in self.peers:
            if p.poll() is None:
                p.kill()
            p.wait()
            for f in (p.stdin, p.stdout):
                f and f.close()

    def peer(self, command, doing, hold=True):
        """A compose process of `command` that holds the project's stack worktree `doing` something, until its stdin closes."""
        code = PEER
        for key, value in (("BIN", str(BIN)), ("PROJ", str(self.proj)), ("DOING", doing), ("HOLD", hold)):
            code = code.replace(f"@{key}@", repr(value))
        p = subprocess.Popen([sys.executable, "-c", code, command], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.peers.append(p)
        return p

    def line(self, p, within=20):
        """The next line the peer says; the test fails rather than hang when it says none."""
        box = []
        t = threading.Thread(target=lambda: box.append(p.stdout.readline()), daemon=True)
        t.start()
        t.join(within)
        self.assertTrue(box, "the peer said nothing")
        return box[0].strip()

    def test_a_second_process_waits_for_the_first_names_what_it_waits_for_and_goes_on_when_the_first_lets_go(self):
        a = self.peer("run", "registering the stack")
        self.assertEqual(self.line(a), "held")
        b = self.peer("stack", "preparing it", hold=False)
        said = self.line(b)  # B is blocked: its first line is the wait, not "held"
        self.assertIn("stack  wait  `compose run` (pid %d, since " % a.pid, said)
        self.assertIn("is registering the stack in the stack worktree of p; waiting for it", said)
        self.assertIsNone(b.poll())
        a.stdin.close()  # A is done
        self.assertEqual(self.line(a), "released")
        self.assertEqual(self.line(b), "held")
        self.assertEqual(b.wait(20), 0)

    def test_a_holder_that_dies_hands_the_worktree_over_without_anyone_clearing_a_file(self):
        a = self.peer("run", "registering the stack")
        self.assertEqual(self.line(a), "held")
        b = self.peer("stack", "preparing it", hold=False)
        self.assertIn("waiting for it", self.line(b))
        os.kill(a.pid, signal.SIGKILL)  # no cleanup runs
        self.assertEqual(self.line(b), "held")
        self.assertEqual(b.wait(20), 0)

    def test_one_process_holds_it_again_without_waiting_for_itself_in_any_thread_or_under_any_spelling_of_the_path(self):
        link = self.proj.parent / "link"
        link.symlink_to(self.proj)
        with H.stack_hold(self.proj, "outer"):
            with H.stack_hold(link, "inner"), H.stack_hold(str(self.proj), "again"):
                self.assertEqual(H.STACK_HOLDS[H.stack_lock_file(self.proj)][0], 3)
            seen = []
            def other():
                with H.stack_hold(self.proj, "thread"):
                    seen.append(1)
            t = threading.Thread(target=other, daemon=True)
            t.start()
            t.join(0.3)
            self.assertEqual(seen, [], "another thread of the process takes its turn after the holder, as STACK_LOCK always made it")
        t.join(5)
        self.assertEqual(seen, [1])
        self.assertEqual(H.STACK_HOLDS, {})

    def test_the_lock_is_free_again_after_the_last_hold_ends_even_when_the_block_raises(self):
        with self.assertRaises(ValueError):
            with H.stack_hold(self.proj, "x"):
                raise ValueError
        self.assertEqual(H.STACK_HOLDS, {})
        b = self.peer("stack", "preparing it", hold=False)
        self.assertEqual(self.line(b), "held")

    def test_what_changes_the_stack_worktree_runs_inside_the_hold(self):
        held = []
        def probe(*a, **kw):
            held.append(bool(H.STACK_HOLDS))
            return "stop here"
        with mock.patch.object(fc.fc_stack, "head_problem", probe), mock.patch.object(fc.fc_layers, "_linearize", probe):
            fc.fc_stack.register_stack(Path("/repo"), self.proj, "main")
            fc.fc_layers.linearize(Path("/repo"), self.proj, "main", Path("/wt"))
        self.assertEqual(held, [True, True])
        self.assertEqual(H.STACK_HOLDS, {})


if __name__ == "__main__":
    unittest.main()
