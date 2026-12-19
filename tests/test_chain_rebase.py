import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
L = fc.fc_layers


class Dag:
    """A repository as a commit graph that answers the git calls `_linearize` makes, and records its rebases. A commit named with a
    trailing ' is a copy of the one without: the same patch-id under another hash. Compose runs no git in a test (tests/hermetic.py)."""
    def __init__(self, commits, tips, reflog=None, conflicts=None):
        self.commits, self.tips, self.reflog, self.conflicts = commits, dict(tips), reflog or {}, conflicts or {}
        self.rebases, self.calls = [], []

    def anc(self, c):
        out, todo = set(), [self.tips.get(c, c)]
        while todo:
            x = todo.pop()
            if x not in out:
                out.add(x)
                todo += self.commits[x]
        return out

    def base(self, a, b):
        common = self.anc(a) & self.anc(b)
        return max(common, key=lambda c: len(self.anc(c))) if common else ""

    def sh(self, cmd, cwd=None, check=True, env=None, **kw):
        self.calls.append(cmd)
        out, rc = "", 0
        g = cmd[1:]
        if g[0] == "merge-base" and g[1] == "--is-ancestor":
            rc = 0 if self.tips.get(g[2], g[2]) in self.anc(g[3]) else 1
        elif g[0] == "merge-base":
            out = self.base(g[1], g[2])
        elif g[0] == "rev-parse":
            out = self.tips.get(g[1], g[1])
        elif g[0] == "for-each-ref":  # every branch and its tip
            out = "\n".join(f"{b} {t}" for b, t in self.tips.items())
        elif g[0] == "rev-list" and g[1] == "--count":
            a, _, b = g[2].partition("..")
            out = str(len(self.anc(b) - self.anc(a)))
        elif g[0] == "rev-list" and "--parents" in g:  # what a branch adds over the trunk, newest first
            out = "\n".join(" ".join([c, *self.commits[c]]) for c in sorted(self.anc(g[-2]) - self.anc(g[-1][1:]), key=lambda c: -len(self.anc(c))))
        elif g[0] == "rev-list":  # --no-merges up..b
            a, _, b = g[2].partition("..")
            out = "\n".join(sorted(self.anc(b) - self.anc(a)))
        elif g[0] == "cherry":
            base, b, up = g[1:4]
            theirs = {c.rstrip("'") for c in self.anc(base) - self.anc(b)}
            mine = sorted(self.anc(b) - self.anc(up), key=lambda c: len(self.anc(c)))
            out = "".join(("- " if c.rstrip("'") in theirs else "+ ") + c + "\n" for c in mine)
        elif g[0] == "rebase" and g[1] == "--abort":
            self.aborted = True
        elif g[0] == "rebase":
            onto, up = g[g.index("--onto") + 1:g.index("--onto") + 3]
            drop = (env or {}).get("COMPOSE_DROP", "").split()
            b = self.on
            self.rebases.append({"b": b, "onto": onto, "upstream": up, "drop": drop, "interactive": "-i" in g})
            if (b, onto) in self.conflicts:
                rc = 1
            else:
                prev = self.tips.get(onto, onto)
                for c in sorted(self.anc(b) - self.anc(up), key=lambda c: len(self.anc(c))):
                    if c not in drop:
                        self.commits[c + "*"] = [prev]
                        prev = c + "*"
                self.tips[b] = prev
        elif g[0] == "reset":
            self.rebases.append({"b": self.on, "reset": g[-1]})
            self.tips[self.on] = self.tips.get(g[-1], g[-1])
        elif g[0] == "checkout" and g[1] == "-q" and g[2] != "--detach":
            self.on = g[2]
        elif g[0] == "diff":
            out = " ".join(self.conflicts.get((self.on, self.rebases[-1]["onto"]), ()))
        elif g[0] == "log" and g[1] == "-g" and "--format=%gd %H" in g:  # the reflogs of the branches named, `<branch>@{n} <tip>`
            out = "\n".join(f"{b}@{{{i}}} {c}" for b in g[3:-1] for i, c in enumerate(self.reflog.get(b, [])))
        elif g[0] == "log" and g[1] == "-g":
            out = "\n".join(self.reflog.get(g[3], []))
        elif g[0] == "log":
            out = "abc1234 the layer's own change"
        return subprocess.CompletedProcess(cmd, rc, out + ("\n" if out else ""), "")


class Chain(unittest.TestCase):
    def linearize(self, dag, chain, replaced=(), **kw):
        said = []
        with mock.patch.object(L, "chain_order", return_value=chain), mock.patch.object(L.fc_worktree, "task_prefix", return_value="p-"), \
             mock.patch.object(L.fc_worktree, "replaced_tips", return_value=list(replaced)), mock.patch.object(L.fc_core, "sh", dag.sh), \
             mock.patch.object(L.fc_core, "say", said.append):
            self.addCleanup(setattr, L, "STACK_STOP", "")
            return L._linearize(Path("."), Path("p"), "main", Path("."), **kw), said

    def test_a_layer_cut_from_the_same_parent_as_the_one_below_it_replays_only_its_own_commit(self):
        """#472: 308 and 309 sit on the layer 307, which `through` leaves out of the chain; the old base is 307's tip, not the trunk's."""
        dag = Dag({"T": [], "L1": ["T"], "L2": ["L1"], "P": ["L2"], "B1": ["P"], "B2": ["P"]},
                  {"main": "T", "l1": "L1", "l2": "L2", "l3": "P", "b1": "B1", "b2": "B2"}, reflog={"main": ["T"]})
        linear, _ = self.linearize(dag, ["l1", "l2", "l3", "b1", "b2"], through=["b1", "b2"])
        self.assertEqual(linear, ["b1", "b2"])
        self.assertEqual([(r["b"], r["onto"], r["upstream"]) for r in dag.rebases], [("b2", "b1", "P")])  # not the trunk's T: that replays L1, L2 and P

    def test_a_layer_whose_trunk_was_rewritten_still_starts_above_the_trunks_old_tip(self):
        """The shared commit of prev and the layer is older than the trunk's old tip: the old tip stays the deeper base."""
        dag = Dag({"R": [], "OLD": ["R"], "NEW": ["R"], "A": ["OLD"]}, {"main": "NEW", "a": "A"}, reflog={"main": ["NEW", "OLD"]})
        linear, _ = self.linearize(dag, ["a"])
        self.assertEqual((linear, [(r["onto"], r["upstream"]) for r in dag.rebases]), (["a"], [("main", "OLD")]))

    def test_commits_the_base_holds_under_other_hashes_are_dropped_from_the_replay(self):
        """#450: the layer carries copies of the lower layers' commits; git compares them with the upstream side only, so they are dropped here."""
        dag = Dag({"T": [], "c1": ["T"], "c2": ["c1"], "c3": ["c2"], "c1'": ["T"], "c2'": ["c1'"], "c3'": ["c2'"], "D": ["c3'"]},
                  {"main": "T", "p3": "c3", "d": "D"})
        linear, _ = self.linearize(dag, ["p3", "d"])
        (r,) = [r for r in dag.rebases if r["b"] == "d"]
        self.assertEqual((linear, r["onto"], r["upstream"], r["interactive"], sorted(r["drop"])), (["p3", "d"], "p3", "T", True, ["c1'", "c2'", "c3'"]))
        self.assertEqual([c for c in dag.commits if c.endswith("*")], ["D*"])  # only the layer's own commit went onto p3

    def test_a_layer_with_nothing_of_its_own_becomes_the_layer_below(self):
        dag = Dag({"T": [], "c1": ["T"], "c1'": ["T"]}, {"main": "T", "p1": "c1", "d": "c1'"})
        linear, _ = self.linearize(dag, ["p1", "d"])
        self.assertEqual((linear, dag.rebases, dag.tips["d"]), (["p1", "d"], [{"b": "d", "reset": "p1"}], "c1"))

    def test_a_layer_with_no_copies_is_rebased_the_plain_way(self):
        dag = Dag({"T": [], "c1": ["T"], "d1": ["T"]}, {"main": "T", "p1": "c1", "d": "d1"})
        self.linearize(dag, ["p1", "d"])
        self.assertEqual([(r["onto"], r["upstream"], r["interactive"], r["drop"]) for r in dag.rebases], [("p1", "T", False, [])])

    def test_each_layer_above_a_change_costs_the_same_however_long_the_chain_is(self):
        """#584: each layer asked git about every layer below it, so a fix low in a chain of some hundred tasks took over half an hour to submit."""
        def asked(n):
            commits = {"T": [], "c0": ["T"], "fix": ["c0"], **{f"c{i}": [f"c{i - 1}"] for i in range(1, n)}}
            dag = Dag(commits, {"main": "T", "p0": "fix", **{f"p{i}": f"c{i}" for i in range(1, n)}}, reflog={"p0": ["fix", "c0"]})
            chain = [f"p{i}" for i in range(n)]
            self.assertEqual(self.linearize(dag, chain)[0], chain)
            self.assertEqual([r["upstream"] for r in dag.rebases], [f"c{i}" for i in range(n - 1)])  # each replays only its own commit
            return len(dag.calls)
        self.assertEqual(asked(21) - asked(11), asked(31) - asked(21))

    def test_a_chain_nothing_changed_in_costs_one_question_a_branch_and_reads_no_reflog_of_them(self):
        """#584: each branch also read its tip and its reflog, though nothing above it asked; now only a branch that is rebased has its reflog read."""
        def asked(n):
            commits = {"T": [], **{f"c{i}": [f"c{i - 1}" if i else "T"] for i in range(n)}}
            dag = Dag(commits, {"main": "T", **{f"p{i}": f"c{i}" for i in range(n)}}, reflog={"main": ["T"]})
            chain = [f"p{i}" for i in range(n)]
            self.assertEqual(self.linearize(dag, chain)[0], chain)
            self.assertEqual(dag.rebases, [])
            return dag.calls
        small, large = asked(11), asked(21)
        self.assertEqual(len(large) - len(small), 10)
        self.assertEqual([c for c in large if c[1:3] == ["log", "-g"]], [["git", "log", "-g", "--format=%H", "main", "--"]])  # the trunk's, once

    def test_the_todo_editor_removes_only_the_picks_of_the_dropped_commits(self):
        todo = Path(tempfile.mkdtemp()) / "todo"
        todo.write_text("pick 1111111 Add the arm catalog\npick 2222222 the layer's own\npick 3333333 Another copy\n# Rebase\n")
        env = {**os.environ, "COMPOSE_DROP": "1111111aaaa 3333333bbbb"}
        subprocess.run([sys.executable, "-c", L.DROP_PICKS, str(todo)], env=env, check=True)
        self.assertEqual(todo.read_text(), "pick 2222222 the layer's own\n# Rebase\n")

    def test_a_stop_names_the_commit_and_says_which_copies_the_hand_fix_drops(self):
        dag = Dag({"T": [], "c1": ["T"], "c1'": ["T"], "D": ["c1'"]}, {"main": "T", "p1": "c1", "d": "D"}, conflicts={("d", "p1"): ["a.py"]})
        linear, said = self.linearize(dag, ["p1", "d"])
        self.assertEqual(linear, ["p1"])
        self.assertEqual(L.STACK_STOP, "d conflicts when rebased onto p1 in a.py (at abc1234 the layer's own change); the layers below it are kept. Resolve by hand: "
                                       "git checkout d && git rebase -i --onto p1 T (the commit it shares with p1) (drop c1', which p1 holds already), then re-run")
        self.assertEqual(said, ["stack  STOP  " + L.STACK_STOP])

    def test_a_layer_standing_on_one_this_run_builds_again_waits_for_it_and_is_rebased_onto_the_new_one(self):
        """#453: 002 is set aside for its redo; 003 carries its old commits and needs its code, so it is no stop, and the next pass moves it onto the new 002."""
        dag = Dag({"T": [], "A1": ["T"], "A2": ["A1"], "A3": ["A2"]}, {"main": "T", "b1": "A1", "b3": "A3"}, conflicts={("b3", "b1"): ["chain.py"]})
        replaced = [("b2", "A2")]
        linear, said = self.linearize(dag, ["b1", "b3"], replaced, rebuild=["b2"])
        self.assertEqual((linear, L.STACK_STOP, dag.tips["b3"]), (["b1"], "", "A3"))  # 003 stays as it was
        self.assertEqual(said, ["stack  wait  b3 stands on b2, which this run builds again; it is rebased onto the new layer then"])
        linear, _ = self.linearize(dag, ["b1", "b3"], replaced)  # without `rebuild` a conflict is a stop, as before
        self.assertEqual(linear, ["b1"])
        self.assertIn("b3 conflicts when rebased onto b1", L.STACK_STOP)
        dag.commits["N2"], dag.tips["b2"], dag.conflicts = ["A1"], "N2", {}  # the redo built 002 again, on 001
        linear, said = self.linearize(dag, ["b1", "b2", "b3"], replaced)
        self.assertEqual((linear, L.STACK_STOP, said), (["b1", "b2", "b3"], "", []))
        (r,) = [r for r in dag.rebases if r["b"] == "b3" and r["onto"] == "b2"]
        self.assertEqual(r["upstream"], "A2")  # only 003's own commit goes onto the new 002

    def test_a_kept_layer_keeps_its_commit_when_a_layer_this_run_builds_again_was_set_aside_at_its_tip(self):
        """#605: 004 added nothing of its own, so its branch stood at 003's tip; the redo of 002 and 004 set that tip aside as 004's old tip, and 003 lost its only commit."""
        dag = Dag({"T": [], "A2": ["T"], "A3": ["A2"]}, {"main": "T", "b3": "A3"})
        replaced = [("b2", "A2"), ("b4", "A3")]
        linear, _ = self.linearize(dag, ["b3"], replaced, rebuild=["b2", "b4"])
        self.assertEqual((linear, [(r["b"], r["onto"], r["upstream"]) for r in dag.rebases]), (["b3"], [("b3", "main", "A2")]))  # only 003's own commit moves
        self.assertEqual(dag.commits[dag.tips["b3"]], ["T"])
        self.assertEqual(dag.tips["b3"], "A3*")

    def test_a_layer_that_does_not_stand_on_a_rebuilt_one_still_stops_the_chain(self):
        dag = Dag({"T": [], "A1": ["T"], "X": ["T"]}, {"main": "T", "b1": "A1", "b4": "X"}, conflicts={("b4", "b1"): ["x.py"]})
        linear, _ = self.linearize(dag, ["b1", "b4"], [("b2", "A9")], rebuild=["b2"])
        self.assertEqual(linear, ["b1"])
        self.assertIn("b4 conflicts when rebased onto b1 in x.py", L.STACK_STOP)

    def test_a_layer_that_needs_a_rebase_while_another_worktree_holds_it_stops_the_chain_and_names_that_worktree(self):
        """#524: git refuses to check the layer out in the stack worktree, which was a traceback."""
        dag = Dag({"T": [], "A1": ["T"], "X": ["T"]}, {"main": "T", "b1": "A1", "b2": "X"})
        with mock.patch.object(L.fc_worktree, "branch_holder", side_effect=lambda repo, b, wt: "/scratch" if b == "b2" else ""):
            linear, said = self.linearize(dag, ["b1", "b2"])
        self.assertEqual(linear, ["b1"])
        self.assertEqual(L.STACK_STOP, "b2 needs a rebase onto b1, and branch b2 is checked out at /scratch; free it "
                                       "(git -C /scratch checkout --detach, or git worktree remove /scratch); then re-run")
        self.assertEqual(said, ["stack  STOP  " + L.STACK_STOP])
        self.assertEqual(dag.rebases, [])
        self.assertNotIn(["git", "checkout", "-q", "b2"], dag.calls)


class AlreadyApplied(unittest.TestCase):
    """A commit whose change the layer holds already is left out of it; git stops on such a pick with nothing in conflict (#472)."""
    def pick(self, conflicted, clean_tree):
        calls = []
        def sh(cmd, cwd=None, check=True, env=None, **kw):
            calls.append(cmd[1:])
            out, rc = "", 0
            if cmd[1] == "show":
                out = "t\nt@t\n2030-01-01T00:00:00+00:00\n"
            elif cmd[1] == "cherry-pick" and "--abort" not in cmd:
                rc = 1
            elif cmd[1] == "diff" and "--name-only" in cmd:
                out = "a.py\n" if conflicted else ""
            elif cmd[1] == "diff" and "--quiet" in cmd:
                rc = 0 if clean_tree else 1
            return subprocess.CompletedProcess(cmd, rc, out, "")
        with mock.patch.object(fc.fc_layers.fc_core, "sh", sh):
            return fc.fc_layers.cherry_pick_same(Path("."), "abc"), calls

    def test_a_pick_that_becomes_empty_says_the_change_is_already_there_and_a_real_conflict_still_names_its_files(self):
        self.assertEqual(self.pick(False, True)[0], fc.fc_layers.ALREADY)
        self.assertEqual(self.pick(True, False)[0], ["a.py"])
        self.assertEqual(self.pick(False, False)[0], ["no file git names"])  # no file, but the tree changed: a failure git does not explain (#624: with git's words when it has any)
        self.assertEqual(fc.fc_layers.no_file_named(subprocess.CompletedProcess([], 1, "", "error: The following untracked working tree files\nwould be overwritten: a.ts")),
                         "no file git names (git said: error: The following untracked working tree files would be overwritten: a.ts)")
        self.assertEqual(self.pick(False, True)[1][-1], ["cherry-pick", "--abort"])
        self.assertEqual(fc.fc_layers.no_file_named(subprocess.CompletedProcess([], 1, "", "error: Your local changes would be overwritten"), ["gen.ts", "f"]),
                         "no file git names (git said: error: Your local changes would be overwritten); the worktree holds uncommitted gen.ts, f, which a pick will not go over: commit or remove them, then re-run")

    def test_a_pick_refused_over_a_file_left_in_the_worktree_names_that_file(self):
        """#624: `conflicts with main in no file git names` was a stack worktree holding a file the pick would overwrite."""
        def sh(cmd, cwd=None, check=True, env=None, **kw):
            out, rc = "", 0
            if cmd[1] == "show":
                out = "t\nt@t\n2030-01-01T00:00:00+00:00\n"
            elif cmd[1] == "cherry-pick" and "--abort" not in cmd:
                rc = 1
            elif cmd[1] == "diff" and "--quiet" in cmd:
                rc = 1
            elif cmd[1] == "status":
                out = "?? dist/gen.ts\n M f\n"
            return subprocess.CompletedProcess(cmd, rc, out, "Aborting" if cmd[1] == "cherry-pick" else "")
        with mock.patch.object(fc.fc_layers.fc_core, "sh", sh):
            got = fc.fc_layers.cherry_pick_same(Path("."), "abc")
        self.assertEqual(got, ["no file git names (git said: Aborting); the worktree holds uncommitted dist/gen.ts, f, which a pick will not go over: commit or remove them, then re-run"])

    def test_a_layer_leaves_out_a_commit_the_base_holds_and_a_layer_left_empty_is_not_one(self):
        L = fc.fc_layers
        units = [{"name": "001", "key": "001", "commits": ["t1", "c1"], "lines": 3, "generated": {}}]
        placed = []
        def pick(wt, c, message=None):
            placed.append(c)
            return L.ALREADY if c == "t1" else None
        said, same = [], []
        def sh(cmd, cwd=None, check=True, env=None, **kw):
            out = {"rev-parse": "H\n", "show": "the subject\n"}.get(cmd[1], "")
            if cmd[1] == "rev-parse" and len(cmd) == 4:  # HEAD and the layer below
                out = "H\nH\n" if same else "H\nB\n"
            return subprocess.CompletedProcess(cmd, 0, out, "")
        def build():
            return L.build_layers(Path("."), Path(tempfile.mkdtemp()), "main", "trunk", ["p-001"], Path("."), 300)
        with mock.patch.object(L, "review_units", return_value=units), mock.patch.object(L, "cherry_pick_same", pick), mock.patch.object(L.fc_core, "sh", sh), \
             mock.patch.object(L.fc_core, "say", said.append), mock.patch.object(L, "layer_message", return_value=None), mock.patch.object(L, "layer_prefix", return_value="p-"), \
             mock.patch.object(L.fc_core, "project_config", return_value={"layer_prefix": "p-"}), mock.patch.object(L.fc_core, "commit_convention", return_value=None), \
             mock.patch.object(L, "differing_files", return_value=[]), mock.patch.object(L.fc_tasks, "load_tasks", return_value=[]), mock.patch.object(L, "layer_branches", return_value=[]):
            layers = build()
            self.assertEqual(placed, ["t1", "c1"])
            self.assertEqual([l["commits"] for l in layers], [["H"]])  # c1 is the layer's only commit
            self.assertEqual([l["base"] for l in layers], ["main"])  # cut on the ref build_layers was given (#498: risk reads its diff from it)
            self.assertEqual(said, ["stack  note  t1 'the subject' is on layer 1's base already; left out of the layer"])
            units[0]["commits"], same[:] = ["t1"], [1]  # nothing of its own and the tree is the layer below: the base holds it all
            self.assertEqual(build(), [])
            units[0]["commits"] = []  # a task that changed nothing gets no layer either (#582)
            self.assertEqual(build(), [])


class LayerNames(unittest.TestCase):
    def test_two_new_layers_above_a_recorded_one_get_two_names(self):  # #624: both were named layer-03, so the second was cut over the first
        L = fc.fc_layers
        proj = Path(tempfile.mkdtemp())
        (proj / "layers.json").write_text('{"p-layer-02": ["001"]}')
        units = [{"name": t, "key": t, "commits": [f"c{t}"], "lines": 300, "generated": {}} for t in ("001", "002", "003")]
        def sh(cmd, cwd=None, check=True, env=None, **kw):
            out = "H\nB\n" if cmd[1] == "rev-parse" and len(cmd) == 4 else "H\n" if cmd[1] == "rev-parse" else ""
            return subprocess.CompletedProcess(cmd, 0, out, "")
        with mock.patch.object(L, "review_units", return_value=units), mock.patch.object(L, "cherry_pick_same", lambda *a: None), mock.patch.object(L.fc_core, "sh", sh), \
             mock.patch.object(L.fc_core, "say"), mock.patch.object(L, "layer_message", return_value=None), mock.patch.object(L, "layer_prefix", return_value="p-"), \
             mock.patch.object(L.fc_core, "project_config", return_value={"layer_prefix": "p-"}), mock.patch.object(L.fc_core, "commit_convention", return_value=None), \
             mock.patch.object(L, "differing_files", return_value=[]), mock.patch.object(L.fc_tasks, "load_tasks", return_value=[]), mock.patch.object(L, "layer_branches", return_value=[]):
            layers = L.build_layers(Path("."), proj, "main", "trunk", ["p-001"], Path("."), 300)
        self.assertEqual([l["branch"] for l in layers], ["p-layer-02", "p-layer-03", "p-layer-04"])


class SetAside(unittest.TestCase):
    """replace_branch sets a task branch aside for its rebuild; restore_branch puts it back when the rebuild never started."""
    def sh(self, cmd, cwd=None, check=True, **kw):
        self.calls.append(cmd[1:])
        out = self.branches.get(cmd[-1], "") if cmd[1] == "rev-parse" else ""
        return subprocess.CompletedProcess(cmd, 0 if out or cmd[1] != "rev-parse" else 1, out + "\n", "")

    def setUp(self):
        self.calls, self.branches = [], {"fast/p/001": "abc"}
        for p in (mock.patch.object(fc.fc_core, "sh", self.sh), mock.patch.object(fc.fc_worktree, "task_prefix", return_value="fast/p/")):
            p.start(); self.addCleanup(p.stop)
        self.proj = Path("/x/p")

    def test_replace_branch_returns_the_old_tip_and_restore_branch_puts_it_back(self):
        self.assertEqual(fc.fc_worktree.replace_branch(Path("."), self.proj, "fast/p/001"), "abc")
        self.assertEqual(self.calls[1:], [["update-ref", "refs/compose/replaced/p/001/abc", "abc"], ["branch", "-D", "fast/p/001"]])
        self.calls.clear(); self.branches.clear()  # the branch is gone now
        self.assertTrue(fc.fc_layers.restore_branch(Path("."), self.proj, "fast/p/001", "abc"))
        self.assertEqual(self.calls[1:], [["branch", "fast/p/001", "abc"], ["update-ref", "-d", "refs/compose/replaced/p/001/abc"]])

    def test_restore_branch_leaves_a_branch_that_exists_again_and_a_task_that_had_none(self):
        self.assertFalse(fc.fc_layers.restore_branch(Path("."), self.proj, "fast/p/001", "abc"))  # rebuilt meanwhile
        self.assertFalse(fc.fc_layers.restore_branch(Path("."), self.proj, "fast/p/002", ""))  # never had a branch
        self.assertEqual([c for c in self.calls if c[0] in ("branch", "update-ref")], [])
        self.branches.clear()
        self.assertEqual(fc.fc_worktree.replace_branch(Path("."), self.proj, "fast/p/009"), "")


class TrunkBehind(unittest.TestCase):
    """#500: the stack was rebased onto a new base by hand and the project branch (the trunk) was left on the old one."""
    TIP = "1700000000\tdev@example.com\tAdd the profile endpoint"

    def sh(self, cmd, cwd=None, check=True, **kw):
        self.calls.append(cmd[1:])
        out, rc = "", 0
        if cmd[1] == "log" and cmd[2] == "-1":
            out = f"old1\t{self.TIP}"
        elif cmd[1] == "log":
            out = "\n".join(self.held)
        elif cmd[1] == "merge-base":
            out = "oldbase"
        elif cmd[1] == "rev-list":  # `--count oldbase..<c>`: the commits over what the trunk and its copy share
            out = str(self.trunk_over if cmd[-1].endswith("..compose/b") else self.copy_over)
        elif cmd[1] == "reset":
            rc = self.reset_rc
        return subprocess.CompletedProcess(cmd, rc, out + "\n", "")

    def setUp(self):
        self.calls, self.held, self.reset_rc, self.said, self.trunk_over, self.copy_over = [], [], 0, [], 1, 4
        for p in (mock.patch.object(fc.fc_core, "sh", self.sh), mock.patch.object(fc.fc_core, "say", self.said.append),
                  mock.patch.object(fc.fc_core, "current_branch", return_value="compose/b"),
                  mock.patch.object(L, "chain_order", return_value=["compose/b-001"]), mock.patch.object(fc.fc_run.fc_drift, "layer_edits", return_value="")):
            p.start(); self.addCleanup(p.stop)

    def test_the_copy_of_the_trunks_tip_in_a_layer_is_found_by_its_author_date_and_subject(self):
        self.held = ["new9\t1700000099\tdev@example.com\tThe layer's own change", f"new1\t{self.TIP}"]
        self.assertEqual(L.trunk_copy(Path("."), Path("p"), "compose/b"), "new1")
        self.assertIn(["log", "--format=%H%x09%at%x09%ae%x09%s", "compose/b-001", "--not", "compose/b"], self.calls)

    def test_layers_that_stand_on_the_trunk_hold_no_copy_of_its_tip(self):
        self.held = ["new9\t1700000099\tdev@example.com\tThe layer's own change", "new8\t1700000000\tdev@example.com\tAnother subject"]
        self.assertEqual(L.trunk_copy(Path("."), Path("p"), "compose/b"), "")
        self.held = []
        self.assertEqual(L.trunk_copy(Path("."), Path("p"), "compose/b"), "")

    def test_a_project_with_no_layer_asks_git_nothing(self):
        with mock.patch.object(L, "chain_order", return_value=[]):
            self.assertEqual(L.trunk_copy(Path("."), Path("p"), "compose/b"), "")
        self.assertEqual(self.calls, [])

    def test_run_moves_the_project_branch_onto_the_copy_and_says_so(self):
        self.held = [f"newcopy1234\t{self.TIP}"]
        fc.fc_run.move_behind_stack(Path("/w"), Path("p"))
        self.assertIn(["reset", "-q", "--keep", "newcopy1234"], self.calls)
        (line,) = self.said
        self.assertTrue(line.startswith("moved      compose/b onto newcopy12"), line)

    def test_a_copy_that_is_older_than_the_trunk_is_never_moved_to(self):
        """#540: the layers were rebased and the project branch set onto them; the task branches still hold an older copy of its tip."""
        self.held, self.trunk_over, self.copy_over = [f"oldcopy\t{self.TIP}"], 4, 1
        self.assertEqual(L.trunk_copy(Path("."), Path("p"), "compose/b"), "")
        self.assertEqual(L.tip_copy(Path("."), Path("p"), "compose/b"), ("oldcopy", False))
        with self.assertRaises(SystemExit) as stop:
            fc.fc_run.move_behind_stack(Path("/w"), Path("p"))
        self.assertIn("compose/b stands on a newer base than the task branches", str(stop.exception))
        self.assertIn("`compose stack --adopt`", str(stop.exception))
        self.assertIn("nothing was cloned or run", str(stop.exception))
        self.assertEqual([c for c in self.calls if c[0] == "reset"], [])

    def test_a_copy_level_with_the_trunk_is_not_moved_to_either(self):
        self.held, self.trunk_over, self.copy_over = [f"samecopy\t{self.TIP}"], 2, 2
        self.assertEqual(L.trunk_copy(Path("."), Path("p"), "compose/b"), "")

    def test_run_stops_on_a_layer_changed_outside_compose_before_it_clones_anything(self):
        with mock.patch.object(fc.fc_run.fc_drift, "layer_edits", return_value="layer 1 (x) was rewritten since compose built it"):
            with self.assertRaises(SystemExit) as stop:
                fc.fc_run.move_behind_stack(Path("/w"), Path("p"))
        self.assertEqual(str(stop.exception), "preflight stopped; nothing was cloned or run. layer 1 (x) was rewritten since compose built it")

    def test_run_leaves_a_project_branch_the_layers_stand_on(self):
        fc.fc_run.move_behind_stack(Path("/w"), Path("p"))
        self.assertEqual(([c for c in self.calls if c[0] == "reset"], self.said), ([], []))

    def test_run_stops_with_the_command_when_git_will_not_move_the_branch(self):
        self.held, self.reset_rc = [f"newcopy1234\t{self.TIP}"], 1
        with self.assertRaises(SystemExit) as stop:
            fc.fc_run.move_behind_stack(Path("/w"), Path("p"))
        self.assertIn("nothing was cloned or run", str(stop.exception))
        self.assertIn("git -C /w reset --keep newcopy1234", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
