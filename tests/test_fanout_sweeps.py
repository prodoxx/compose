import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, shutil, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_accept, fc_evidence, fc_fanout, fc_ledger, fc_prrisk, fc_reroute, fc_route, fc_tasks  # noqa: E402

BODY = "## Goal\ng\n\n## Acceptance criteria\n* alpha\n* beta\n"
PAGE = {"issue": {"comments": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}}}


class Meeting:
    """A fake of a slow call: it counts how many callers are inside it at once, and holds each until `want` of them have met there
    (or half a second passed, so a loop that never goes wide still ends, with `most` at 1)."""
    def __init__(self, want, wait=0.5):
        self.want, self.wait, self.inside, self.most, self.lock, self.met, self.threads = want, wait, 0, 0, threading.Lock(), threading.Event(), set()

    def __call__(self):
        with self.lock:
            self.inside += 1
            self.most = max(self.most, self.inside)
            self.threads.add(threading.current_thread())
            if self.inside >= self.want:
                self.met.set()
        self.met.wait(self.wait)
        with self.lock:
            self.inside -= 1


def setUpModule():
    patch = mock.patch.object(fc.fc_worktree, "task_prefix", lambda repo, proj: "t/")  # the one git fact every branch name needs
    patch.start(); unittest.addModuleCleanup(patch.stop)


def wide(n):
    return mock.patch.object(fc_fanout, "WIDTH", n)


class CatchUpWide(unittest.TestCase):
    """A verify's route catch-up works on its width of tasks at once (each task its own issue), and one at a time everywhere else."""
    COUNT = 12

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.repo, True)
        self.proj = self.repo / ".compose" / "p"; (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1"}))
        self.ids = [f"{n:03d}" for n in range(1, self.COUNT + 1)]
        self.tasks = [{"id": t, "linear": f"XX-{t}"} for t in self.ids]
        for t in self.ids:
            (self.proj / "results" / f"{t}.json").write_text(json.dumps({"id": t, "status": "passed"}))
        self.reads, self.said, self.lock = [], [], threading.Lock()

    def gql(self, query, variables):
        with self.lock:
            self.reads.append(variables["id"])
        time.sleep(0.01)  # long enough for every thread of the sweep to ask for the feature's comments while the first reads them
        return PAGE

    def sweep(self, reassess, kinds=("diff",)):
        with mock.patch.object(fc.fc_config, "LINEAR_KEY", "lin_test"), mock.patch.object(fc.fc_linear, "linear_gql", self.gql), mock.patch.object(fc.fc_core, "say", self.said.append), \
                mock.patch.object(fc_reroute, "layer_base", return_value="main"), mock.patch.object(fc_reroute, "diff_signals", return_value={"outside": []}), \
                mock.patch.object(fc_reroute, "reassess", side_effect=reassess) as re, mock.patch.object(fc_reroute, "ledger_triggers", return_value=[]), \
                mock.patch.object(fc_ledger, "run_id", side_effect=lambda proj, t: f"run-{t}"):
            return fc_reroute.catch_up(self.repo, self.proj, self.tasks, self.ids, "main", kinds), re

    def test_a_width_of_4_reassesses_4_tasks_at_once_and_every_task_once(self):
        meet = Meeting(4)
        with wide(4):
            got, re = self.sweep(lambda *a: meet())
        self.assertEqual((got, meet.most), ({}, 4))
        self.assertEqual(sorted(c.args[2]["id"] for c in re.call_args_list), self.ids)

    def test_a_width_of_1_reassesses_one_at_a_time_in_order_on_the_callers_thread(self):
        meet = Meeting(2, 0.01)
        got, re = self.sweep(lambda *a: meet())
        self.assertEqual((got, meet.most, meet.threads), ({}, 1, {threading.current_thread()}))
        self.assertEqual([c.args[2]["id"] for c in re.call_args_list], self.ids)

    def test_the_routes_not_recorded_come_back_by_task_in_the_stacks_order_whichever_failed_first(self):
        def reassess(repo, proj, meta, *a):
            if meta["id"] in ("002", "009"):
                time.sleep(0.05 if meta["id"] == "002" else 0)
                raise RuntimeError(f"Linear: down for {meta['id']}")
        with wide(6):
            got, _ = self.sweep(reassess)
        self.assertEqual(list(got.items()), [("002", "Linear: down for 002"), ("009", "Linear: down for 009")])

    def test_a_payment_required_from_one_task_reaches_the_caller_once_the_others_have_ended(self):
        mine, done = fc.fc_models.PaymentRequired("typesafe", "top up"), []
        def reassess(repo, proj, meta, *a):
            if meta["id"] == "003":
                raise mine
            time.sleep(0.02)
            done.append(meta["id"])
        with wide(4), self.assertRaises(fc.fc_models.PaymentRequired) as e:
            self.sweep(reassess)
        self.assertIs(e.exception, mine)
        self.assertEqual(sorted(done), [t for t in self.ids if t != "003"])

    def test_a_wide_sweep_still_reads_each_issue_once_the_feature_once_for_every_task(self):
        with wide(6):
            self.sweep(lambda *a: None, ("diff", "scope", "failed tests", "invalid evidence", "unmet requirements"))
        self.assertEqual(sorted(self.reads), sorted(["ENG-1"] + [f"XX-{t}" for t in self.ids]))

    def test_a_wide_sweep_says_where_it_is_once_per_ten_tasks(self):
        with wide(5):
            self.sweep(lambda *a: None)
        self.assertEqual(self.said, [f"reroute  checking {self.COUNT} task(s) on Linear for routes to record", "reroute  10 of 12 tasks"])


class SufficiencyWide(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "feat"; (self.proj / "results").mkdir(parents=True)
        self.repo, self.said, self.meet = Path(tempfile.mkdtemp()), [], Meeting(3)
        self.ids = [f"03{n}" for n in range(1, 7)]
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"tasks": [{"id": t, "title": "t", "linear": f"ENG-{t}", "kind": "code", "files": ["a.py"], "protected": [], "test": "t", "body": BODY}
                                                                                 for t in self.ids]}))
        def ask(env, cfg, state, questions, label):
            self.meet()
            return {"answers": {n: {"choice": "proven", "probabilities": {"proven": 1}} if q["type"] == "choice" else {"noul": 1} for n, q in questions.items()}}
        def rows(proj, issue, feature, tid):
            if tid == "034":
                raise RuntimeError("Linear: down")
            time.sleep(0.03 if tid == "031" else 0)  # the first task answers last
            return []
        for mod, name, kw in ((fc.fc_config, "ENV_FILE", {"new": self.proj / "none.env"}), (fc.fc_models, "jev_ask", {"side_effect": ask}), (fc_evidence, "task_rows", {"side_effect": rows}),
                              (fc_ledger, "counted", {"side_effect": lambda *a: a[-1]}), (fc_ledger, "record_task", {"return_value": True}), (fc_ledger, "run_id", {"return_value": "r1"}),
                              (fc.fc_core, "say", {"new": self.said.append}), (fc.fc_core, "sh", {"return_value": subprocess.CompletedProcess([], 0, "a" * 40 + "\n", "")})):
            p = mock.patch.object(mod, name, **kw); setattr(self, name, p.start()); self.addCleanup(p.stop)

    def lines(self):
        return [f"jev    sufficiency {t}: " + ("not judged (Linear: down)" if t == "034" else "0 proven, 2 unproven, 0 contradicted") for t in self.ids]  # no row to cite: unproven

    def test_a_width_of_3_judges_3_tasks_at_once_and_says_and_returns_them_in_the_tasks_order(self):
        with wide(3):
            events = fc_accept.jev_sufficiency({}, self.proj, self.repo)
        self.assertEqual(self.meet.most, 3)
        self.assertEqual(self.said, self.lines())
        self.assertEqual([e["task_ids"] for e in events], [[t] for t in self.ids if t != "034" for _ in range(2)])
        self.assertEqual(sorted(c.args[2]["id"] for c in self.record_task.call_args_list), [t for t in self.ids if t != "034"])

    def test_a_width_of_1_judges_one_at_a_time_and_says_each_line_as_its_task_ends(self):
        when, self.meet = [], Meeting(2, 0.01)
        self.record_task.side_effect = lambda repo, proj, meta, events: when.append(list(self.said)) or True
        events = fc_accept.jev_sufficiency({}, self.proj, self.repo)
        self.assertEqual((self.meet.most, self.said, len(events)), (1, self.lines(), 10))
        self.assertEqual([len(said) for said in when], [0, 1, 2, 4, 5])  # every earlier task's line is out before the next task is recorded


class AcceptanceWide(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "feat"; (self.proj / "results").mkdir(parents=True)
        self.repo, self.meet = Path(tempfile.mkdtemp()), Meeting(3)
        self.ids = [f"03{n}" for n in range(1, 6)]
        tasks = [{"id": t, "title": f"task {t}", "linear": f"ENG-{t}", "kind": "code", "files": [f"{t}.py"], "protected": [], "test": "t",
                  "body": BODY if t != "033" else "## Goal\nno criteria\n"} for t in self.ids]
        tasks[3]["files"] = ["absent.py"]  # 034 has no code at all: its rows are made without a call
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"tasks": tasks}))
        self.diff = "".join(f"diff --git a/{t}.py b/{t}.py\n+code_of_{t} = 1\n" for t in self.ids)
        def ask(env, cfg, state, questions, label):
            self.meet()
            time.sleep(0.03 if state["task"] == "task 031" else 0)
            return {"model": "m-" + state["task"][-3:], "answers": {n: {"choice": "MET", "probabilities": {"MET": 0.9, "NOT_MET": 0.1}} for n in questions}}
        for mod, name, kw in ((fc.fc_config, "ENV_FILE", {"new": self.proj / "none.env"}), (fc.fc_models, "jev_ask", {"side_effect": ask}), (fc.fc_core, "say", {}),
                              (fc.fc_models, "reask_criterion", {}), (fc_accept, "proven_by_test", {})):  # no test proves the task without code: its rows stay UNCLEAR
            p = mock.patch.object(mod, name, **kw); p.start(); self.addCleanup(p.stop)

    def judge(self):
        return fc_accept.jev_acceptance({}, self.proj, self.diff)

    def test_a_width_of_3_asks_about_3_tasks_at_once_and_keeps_the_rows_in_the_tasks_order(self):
        with wide(3):
            acc = self.judge()
        self.assertEqual(self.meet.most, 3)
        self.assertEqual([(r["task"], r["criterion"], r["choice"]) for r in acc["criteria"]],
                         [(t, c, "UNCLEAR" if t == "034" else "MET") for t in ("031", "032", "034", "035") for c in ("alpha", "beta")])
        self.assertEqual(acc["model"], "m-035")  # the last task's, as when they were asked one by one

    def test_a_width_of_1_gives_the_same_rows_one_task_at_a_time(self):
        with wide(3):
            want = self.judge()
        self.meet = Meeting(2, 0.01)
        got = self.judge()
        self.assertEqual((self.meet.most, got), (1, want))


class RiskWide(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()).resolve() / "p"; (self.proj / "results").mkdir(parents=True)
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": [], "issues": {}}))
        self.layers = [{"branch": f"compose/p-layer-{n:02d}", "tasks": [f"{n:03d}"],
                        "base": f"compose/p-layer-{n - 1:02d}" if n > 1 else "main"} for n in range(1, 7)]
        self.names, self.said, self.meet = [f"{n:03d}" for n in range(1, 7)], [], Meeting(3)
        def sh(cmd, *a, **k):
            if cmd[:2] == ["git", "rev-parse"]:
                return subprocess.CompletedProcess(cmd, 0, "tree-of-" + cmd[-1] + "\n", "")
            return subprocess.CompletedProcess(cmd, 0, "" if cmd[-1].endswith("layer-04") else f"diff --git a/f b/f\n+++ b/f\n+{cmd[-1]}\n", "")
        def fast_object(env, system, user, shape, key, **kw):
            self.meet()
            layer = int(user.rsplit("layer-", 1)[1][:2])
            time.sleep(0.03 if layer == 1 else 0)  # the bottom layer answers last
            if layer == 5:
                raise RuntimeError("model down")
            return {"risk_level": "low", "risk_rationale": f"layer {layer} is small"}
        for p in (mock.patch.object(fc.fc_core, "sh", sh), mock.patch.object(fc.fc_core, "say", self.said.append),
                  mock.patch.object(fc.fc_models, "fast_object", fast_object), mock.patch.object(fc.fc_models, "fast_env", return_value={})):
            p.start(); self.addCleanup(p.stop)

    def assess(self):
        return fc_prrisk.assess("/repo", self.proj, self.layers, self.names, [])

    def lines(self):
        return [f"risk   low     layer {n} of 6 (compose/p-layer-{n:02d})  layer {n} is small" if n != 5 else
                "risk   not assessed  layer 5 of 6 (compose/p-layer-05): RuntimeError: model down" for n in (1, 2, 3, 5, 6)]

    def test_a_width_of_3_judges_3_layers_at_once_each_against_the_layer_below_it_and_says_them_bottom_first(self):
        with wide(3):
            out = self.assess()
        self.assertEqual(self.meet.most, 3)
        self.assertEqual(self.said, self.lines())
        self.assertEqual(list(out), ["001", "002", "003", "006"])
        self.assertEqual(out["003"]["diff"], fc_prrisk.diff_key("diff --git a/f b/f\n+++ b/f\n+compose/p-layer-02...compose/p-layer-03\n"))  # its own diff, from the layer below
        self.assertEqual(json.loads((self.proj / "results" / "risk.json").read_text()), out)

    def test_a_width_of_1_judges_one_layer_at_a_time_and_says_each_as_it_is_judged(self):
        with wide(3):
            want = self.assess()
        self.said.clear()
        heard = []
        with mock.patch.object(fc.fc_models, "fast_object", side_effect=lambda env, system, user, *a, **kw: heard.append(len(self.said)) or {"risk_level": "low", "risk_rationale": "small"}):
            (self.proj / "results" / "risk.json").unlink()
            out = self.assess()
        self.assertEqual((list(out), heard), ([n for n in self.names if n != "004"], [0, 1, 2, 3, 4]))  # each layer's line is out before the next is asked about
        self.assertEqual(list(want), ["001", "002", "003", "006"])


class SharedState(unittest.TestCase):
    """What a wide sweep's threads write together: nothing one of them writes is lost to another."""
    THREADS, EACH = 16, 6

    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / "feat"; (self.proj / "results").mkdir(parents=True)

    def hammer(self, work):
        start, errors = threading.Barrier(self.THREADS), []
        def run(n):
            start.wait()
            try:
                for i in range(self.EACH):
                    work(n, i)
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        threads = [threading.Thread(target=run, args=(n,)) for n in range(self.THREADS)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(errors, [])

    def test_every_task_given_a_run_id_at_once_keeps_it(self):
        got = {}
        self.hammer(lambda n, i: got.__setitem__(f"{n}-{i}", fc_ledger.run_id(self.proj, f"{n}-{i}")))
        self.assertEqual(json.loads((self.proj / "results" / "runs.json").read_text()), got)
        self.assertEqual(len(got), self.THREADS * self.EACH)

    def test_every_route_recorded_at_once_is_in_the_stored_tasks(self):
        issues = [f"ENG-{n}-{i}" for n in range(self.THREADS) for i in range(self.EACH)]
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": [], "issues": {i: {"description": "old"} for i in issues}}))
        self.hammer(lambda n, i: fc_tasks.set_cached_description(self.proj, f"ENG-{n}-{i}", f"new {n}-{i}"))
        self.assertEqual(fc_tasks.linear_cache(self.proj)["issues"], {i: {"description": "new " + i[4:]} for i in issues})

    def test_record_route_puts_the_new_description_in_the_stored_tasks(self):
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"feature": {}, "tasks": [], "issues": {"ENG-4": {"description": "Build it.", "status": "Todo"}}}))
        held = {"description": "Build it."}
        def gql(query, variables):
            if query.lstrip().startswith("mutation"):
                held["description"] = variables["in"]["description"]
            return {"issue": {"id": "uuid-4", **held}, "issueUpdate": {"success": True}}
        with mock.patch.object(fc.fc_linear, "linear_gql", gql), mock.patch.object(fc.fc_linear, "linear_comment"):
            fc_route.record_route(self.proj, {"id": "031", "linear": "ENG-4"}, "## Route\n\n* depth: DEEP\n")
        self.assertEqual(fc_tasks.linear_cache(self.proj)["issues"]["ENG-4"], {"description": held["description"], "status": "Todo"})
        self.assertIn("* depth: DEEP", held["description"])

    def test_rows_linear_did_not_take_from_many_issues_at_once_all_stay_unsaved_and_all_land_on_the_next_try(self):
        row = lambda n, i: {"event_id": f"e{n}-{i}", "phase": "review", "source": "verify"}
        down = mock.patch.object(fc.fc_linear, "linear_comment", side_effect=RuntimeError("down"))
        with mock.patch.object(fc.fc_linear, "linear_ready", return_value=True), mock.patch.object(fc.fc_linear, "linear_issue", side_effect=lambda i: {"id": i}), \
                mock.patch.object(fc_ledger, "landed", return_value=set()), mock.patch.object(fc_ledger.time, "sleep"), mock.patch.object(fc.fc_core, "say"), \
                mock.patch.object(fc_ledger, "UNSAVED", []), mock.patch.object(fc_ledger, "SAVED", set()):
            with down:
                self.hammer(lambda n, i: fc_ledger.add_row(None, f"ENG-{n}", [row(n, i)]))
            self.assertEqual(sorted(r["event_id"] for r in fc_ledger.unsaved()), sorted(f"e{n}-{i}" for n in range(self.THREADS) for i in range(self.EACH)))
            with mock.patch.object(fc.fc_linear, "linear_comment") as sent:
                self.hammer(lambda n, i: fc_ledger.add_row(None, f"ENG-{n}", []))
            self.assertEqual((fc_ledger.unsaved(), sent.call_count, len(fc_ledger.SAVED)), ([], self.THREADS, self.THREADS * self.EACH))

    def test_one_issue_asked_for_by_many_threads_of_a_sweep_is_read_once_and_a_failed_read_is_read_again(self):
        reads, fail = [], [True]
        def gql(query, variables):
            reads.append(variables["id"])
            time.sleep(0.02)
            if fail[0]:
                raise RuntimeError("Linear: down")
            return PAGE
        got = []
        def ask(n, i):
            try:
                got.append(fc_evidence.comments("ENG-1"))
            except RuntimeError:
                got.append("down")
        with mock.patch.object(fc.fc_linear, "linear_gql", gql), fc_evidence.remembered():
            try:
                fc_evidence.comments("ENG-1")
            except RuntimeError:
                pass
            fail[0] = False
            self.hammer(ask)
        self.assertEqual((reads, set(map(str, got))), (["ENG-1", "ENG-1"], {"[]"}))
        self.assertEqual((fc_evidence._MEMO, fc_evidence._GATES), ({}, {}))


if __name__ == "__main__":
    unittest.main()
