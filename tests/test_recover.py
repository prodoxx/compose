import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)


class Lost(unittest.TestCase):
    """#563: a project moved to a machine without results/<id>.json. Tasks 001 and 002 (002 stacked on 001) are built: their branches exist and
    Linear has them In Review. 003 is Todo with no branch, 004 is In Review but its branch is merged."""
    def sh(self, cmd, cwd=None, *a, check=True, **k):
        """git over `self.history` ({branch: commits oldest first}, `main` the trunk): the questions the board, the stack and the restore ask."""
        verb, args = cmd[1], [x for x in cmd[2:] if x not in ("--verify", "-q")]
        out = ""
        if verb == "for-each-ref" and any(x.startswith("--no-merged") for x in args):
            out = "".join(f"refs/heads/{b}\n" for b in self.history if b.startswith("task-") and self.history[b][-1] not in self.history["main"])
        elif verb == "for-each-ref" and any(x.startswith("--merged") for x in args):
            out = "".join(f"refs/heads/{b}\n" for b in self.history if b.startswith("task-") and self.history[b][-1] in self.history["main"])
        elif verb == "for-each-ref":
            out = "".join(f"refs/heads/{b}\n" for b in self.history if b.startswith("task-") or b == "main")
        elif verb == "rev-parse":
            ref = args[-1].split("^")[0]
            out = self.history[ref][-1] if ref in self.history else self.history["main"][-1] if ref == "HEAD" else ""
        elif verb == "rev-list":
            tip, below = args[-2], args[-1].lstrip("^")
            out = "\n".join(c for c in reversed(self.history[tip]) if c not in self.history["main"][:self.history["main"].index(below) + 1])  # `below` is main's tip commit
        return subprocess.CompletedProcess(cmd, 1 if verb == "rev-parse" and not out else 0, out, "")

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.history = {"main": ["m1", "d1"], "task-001": ["m1", "c1"], "task-002": ["m1", "c1", "c2"], "task-004": ["m1", "d1"]}  # 004 is merged into main
        patch = mock.patch.object(fc.fc_core, "sh", self.sh); patch.start(); self.addCleanup(patch.stop)
        patch = mock.patch.object(fc.fc_worktree, "heads", lambda repo: set(self.history)); patch.start(); self.addCleanup(patch.stop)
        self.proj = self.repo / ".compose" / "shop"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "verify.json").write_text(json.dumps({"task_prefix": "task-"}))
        states = {"001": "In Review", "002": "In Review", "003": "Todo", "004": "In Review"}
        tasks = [{"id": t, "linear": f"NEB-{t}", "title": f"task {t}", "linear_state": s, "after": "001" if t == "002" else "", "waits_on": []} for t, s in states.items()]
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {"id": "NEB-1", "title": "Shop", "description": ""}, "tasks": tasks, "issues": {}}))

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["compose", *argv, "--repo", str(self.repo), "--project", "shop"]), mock.patch.object(fc.fc_config, "apply_config", return_value="default"), \
                mock.patch.object(fc.fc_linear, "linear_event") as event, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            fc.main()
        self.assertEqual(event.call_args_list, [])  # nothing is written to Linear
        return out.getvalue(), err.getvalue()

    def result(self, tid):
        f = self.proj / "results" / f"{tid}.json"
        return json.loads(f.read_text()) if f.exists() else None

    def test_status_shows_the_built_tasks_as_passed_and_restores_their_results(self):
        out, err = self.main("status")
        rows = {l.split()[0]: l for l in out.splitlines() if l.split() and l.split()[0] in ("001", "002", "003", "004")}
        self.assertIn("passed", rows["001"]); self.assertIn("passed", rows["002"])
        self.assertIn("pending", rows["003"])
        self.assertNotIn("passed", rows["004"])
        self.assertIn("restored the result of 2 built task(s)", err)
        self.assertEqual((self.result("001")["status"], self.result("001")["base"]), ("passed", "HEAD"))
        self.assertEqual((self.result("002")["status"], self.result("002")["base"]), ("passed", "task-001"))
        self.assertEqual((self.result("003"), self.result("004")), (None, None))  # not built / merged: nothing to restore

    def test_run_and_resume_would_not_build_them_again_and_the_stack_knows_each_base(self):
        self.main("status")
        proj = self.proj
        todo = [m["id"] for m in fc.fc_tasks.load_tasks(proj) if not fc.fc_tasks.task_finished(proj, m)]
        self.assertEqual(todo, ["003", "004"])  # 004's branch is merged and it is In Review: it needs a result no more than before, and a rebuild is not this fix
        self.assertEqual(fc.fc_worktree.task_branches(self.repo, proj), {"task-001": None, "task-002": "task-001"})
        self.assertEqual(fc.fc_worktree.stack_order(self.repo, proj), ["task-001", "task-002"])

    def test_a_result_a_run_wrote_is_never_replaced_and_a_live_run_is_left_alone(self):
        (self.proj / "results" / "001.json").write_text(json.dumps({"status": "failed"}))
        self.main("status")
        self.assertEqual(self.result("001"), {"status": "failed"})
        (self.proj / "results" / "002.json").unlink()
        (self.proj / "results" / "run.json").write_text(json.dumps({"pid": os.getpid(), "tasks": ["002"], "started_at": "2026-12-13 10:00:00"}))
        self.main("status")
        self.assertIsNone(self.result("002"))

    def test_a_task_not_in_review_on_linear_is_not_restored(self):
        data = json.loads((self.proj / "results" / "tasks.json").read_text())
        data["tasks"][0]["linear_state"] = "In Progress"
        (self.proj / "results" / "tasks.json").write_text(json.dumps(data))
        self.main("status")
        self.assertIsNone(self.result("001"))
        self.assertEqual(self.result("002")["base"], "task-001")  # its branch still sits on the one below, restored or not


if __name__ == "__main__":
    unittest.main()
