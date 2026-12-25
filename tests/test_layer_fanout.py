import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, json, os, sys, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)

BASE = "basecommit"


class LayersSideBySide(unittest.TestCase):
    """layer_refusals with git and the checks faked, on real threads: `at` is the commit each worktree stands on, `runs` every check
    that ran (where, on which commit, the command as it ran, when), `results` what a command prints on a commit."""
    def setUp(self):
        root = Path(tempfile.mkdtemp()).resolve()
        self.repo, self.wt, self.sides = root / "repo", root / "wt", [root / f"side-{n}" for n in range(1, 6)]
        self.proj = self.repo / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "verify.json").write_text(json.dumps({"checks": [f"probe {self.repo}/x"]}))
        self.cmd = f"probe {self.wt}/x"  # the check as the CLI's worktree has it: what lines, refusals and records name
        self.layers = [{"branch": f"compose/p-layer-0{i}", "tested": []} for i in (1, 2, 3)]
        self.at, self.runs, self.results, self.said, self.leased, self.lock = {}, [], {}, [], [], threading.Lock()
        self.pause = 0.3  # long enough that checks side by side overlap, and two layers reach the base together
        for target, name, fake in ((fc.fc_core, "sh", self.sh), (fc.fc_core, "say", self.said.append), (fc.fc_core, "main_checkout", lambda r: r),
                                   (fc.fc_stack, "layer_base", lambda *a: "main"), (fc.fc_layergate, "run_check", self.run_check), (fc.fc_layergate, "ready", lambda *a, **k: None),
                                   (fc.fc_layergate, "layer_commands", lambda proj, l, checks, top: list(checks)), (fc.fc_gate, "touches", lambda *a: lambda t: False),
                                   (fc.fc_green, "tree_of", lambda repo, tip: f"tree-{tip}"), (fc.fc_layergate.fc_sidetrees, "lease", self.lease), (fc.fc_layergate.fc_sidetrees, "at", self.stand)):
            patch = mock.patch.object(target, name, fake)
            patch.start(); self.addCleanup(patch.stop)

    def sh(self, cmd, cwd=None, **kw):
        if cmd[1] == "checkout":
            self.stand(cwd, cmd[-1])
        return SimpleNamespace(stdout={"rev-parse": f"tip-{cmd[-1]}", "merge-base": BASE}.get(cmd[1], ""), stderr="", returncode=0)

    def stand(self, wt, rev):
        self.at[str(wt)] = rev.removeprefix("tip-compose/p-")
        return wt

    def lease(self, repo, proj, at, n):
        self.leased.append(n)
        return self.sides[:n]

    def run_check(self, wt, c):
        start, at = time.time(), self.at[str(wt)]
        time.sleep(self.pause)
        with self.lock:
            self.runs.append({"wt": Path(wt), "at": at, "cmd": c, "start": start, "end": time.time()})
        return self.results.get(at, (0, ""))

    def gate(self, width, **kw):
        with mock.patch.object(fc.fc_layergate.fc_fanout, "WIDTH", width):
            return fc.fc_layergate.layer_refusals(self.repo, self.proj, self.layers, "compose/p", self.wt, **kw)

    def layer_numbers(self):
        """The layer each said line is about, in the order said."""
        return [int(l.split("layer ")[1][0]) for l in self.said if " of 3 (compose/p-layer-0" in l]

    def test_at_a_width_above_1_the_layers_are_checked_at_the_same_time_each_in_a_worktree_of_its_own(self):
        self.assertEqual(self.gate(3), [])
        self.assertEqual(self.leased, [2])  # the CLI's worktree is the first of the three
        self.assertEqual(sorted(r["at"] for r in self.runs), ["layer-01", "layer-02", "layer-03"])  # each layer on its own tree
        self.assertEqual({r["wt"] for r in self.runs}, {self.wt, *self.sides[:2]})
        for r in self.runs:  # the path the check names is moved to the worktree its layer stands in
            self.assertEqual(r["cmd"], f"probe {r['wt']}/x")
        self.assertLess(max(r["start"] for r in self.runs), min(r["end"] for r in self.runs))  # all three ran at once
        self.assertEqual(sum(l.startswith("layers start 3 layer(s), 3 with a command to run, 3 at a time, each in a worktree of its own") for l in self.said), 1)
        self.assertEqual(self.layer_numbers(), [1, 1, 2, 2, 3, 3])  # a layer's scope line and its check line together, bottom up
        self.assertEqual(sum(f"  {self.cmd}" in l and "layers ok  " in l for l in self.said), 3)  # the lines name the check as written
        self.assertTrue(self.said[-1].startswith("layers ok    3 layer(s)"))
        kept = json.loads((self.proj / "results" / "layer-checks.json").read_text())
        self.assertEqual(sorted(kept), [l["branch"] for l in self.layers])  # every layer's pass is kept, none lost to another's write
        self.assertEqual([fc.fc_green.taken(self.proj, f"tree-tip-{l['branch']}", self.cmd) is not None for l in self.layers], [True] * 3)

    def test_the_width_caps_how_many_run_at_once_and_a_dry_pool_gives_what_it_has(self):
        self.assertEqual(self.gate(2), [])
        self.assertEqual(self.leased, [1])
        self.assertEqual(len({r["wt"] for r in self.runs}), 2)
        self.assertEqual(sorted(r["at"] for r in self.runs), ["layer-01", "layer-02", "layer-03"])
        del self.runs[:]
        self.sides = self.sides[:1]  # the pool has one slot left
        self.assertEqual(self.gate(5, fresh=True), [])
        self.assertEqual({r["wt"] for r in self.runs}, {self.wt, self.sides[0]})
        self.assertEqual(sum("3 with a command to run, 2 at a time" in l for l in self.said), 2)

    def test_a_failing_layer_does_not_stop_the_others_and_the_refusals_and_lines_come_in_layer_order(self):
        self.results["layer-02"] = self.results["layer-01"] = (1, "boom")
        refusals = self.gate(3)
        self.assertEqual([r.split(" fails")[0] for r in refusals], ["layer 1 of 3 (compose/p-layer-01)", "layer 2 of 3 (compose/p-layer-02)"])
        self.assertIn(f"fails `{self.cmd}` on its own tree", refusals[1])  # the command as written, wherever the layer ran
        self.assertEqual(sorted(r["at"] for r in self.runs), ["layer-01", "layer-02", "layer-03"])
        self.assertEqual(self.layer_numbers(), [1, 1, 2, 2, 3, 3])
        self.assertEqual(self.said[-1], "layers FAIL  2 of 3 layer(s) fail on their own tree")
        self.assertTrue(all(fc.fc_layergate.NEEDS_ABOVE in r for r in refusals))  # written once every layer is done: the top went green beside them

    def test_a_layer_already_green_or_unchanged_is_not_checked_out_and_takes_no_worktree(self):
        fc.fc_green.record(self.proj, "tree-tip-compose/p-layer-03", self.cmd, 0)
        self.assertEqual(self.gate(6), [])
        self.assertEqual(self.leased, [1])  # two layers have a command to run: one worktree beside the CLI's
        self.assertEqual(sorted(r["at"] for r in self.runs), ["layer-01", "layer-02"])
        self.assertNotIn("layer-03", self.at.values())
        self.assertEqual(sum("not rerun" in l and "layer 3 of 3" in l for l in self.said), 1)
        del self.said[:], self.leased[:]
        self.assertEqual(self.gate(6), [])
        self.assertEqual((len(self.runs), self.leased), (2, []))  # nothing to run, nothing leased
        self.assertEqual(sum("own diff unchanged since its checks passed" in l for l in self.said), 2)  # the top takes no memo, its green tree is why it does not run
        self.assertEqual(sum("not rerun" in l and "layer 3 of 3" in l for l in self.said), 1)
        self.assertFalse(any("layers start" in l for l in self.said))

    def test_layers_that_fail_the_same_command_run_it_on_the_base_once(self):
        for at in ("layer-01", "layer-02", "layer-03", BASE):
            self.results[at] = (1, "FAIL: t_old")  # red on the base too, in a test the stack does not touch: accepted
        self.assertEqual(self.gate(3), [])
        self.assertEqual(sorted(r["at"] for r in self.runs), sorted([BASE, "layer-01", "layer-02", "layer-03"]))
        [on_base] = [r for r in self.runs if r["at"] == BASE]
        self.assertEqual(on_base["cmd"], f"probe {on_base['wt']}/x")
        self.assertEqual(sum("fails on the base" in l and "accepted: t_old" in l for l in self.said), 3)
        self.assertIn("3 failing test(s) already red on the base accepted", self.said[-1])
        self.assertEqual(self.layer_numbers(), sorted(self.layer_numbers()))

    def test_with_a_width_of_1_or_no_side_worktree_it_is_the_one_loop_in_the_clis_worktree(self):
        self.pause = 0.05  # one after the other: nothing has to overlap
        for width, sides in ((1, self.sides), (3, [])):
            self.sides, self.runs[:], self.said[:] = sides, [], []
            self.assertEqual(self.gate(width, fresh=True), [])
            self.assertEqual({r["wt"] for r in self.runs}, {self.wt})
            self.assertEqual([r["at"] for r in self.runs], ["layer-01", "layer-02", "layer-03"])  # bottom up, one after the other
            self.assertTrue(all(a["end"] <= b["start"] for a, b in zip(self.runs, self.runs[1:])))
            self.assertEqual({r["cmd"] for r in self.runs}, {self.cmd})
            self.assertFalse(any("layers start" in l for l in self.said))
        self.assertEqual(self.leased, [2])  # a width of 1 never asks for a worktree

    def test_an_install_that_fails_ends_the_gate_with_one_install_refusal_and_layers_not_started_are_not_checked(self):
        def ready(repo, wt, cfg):
            if self.at[str(wt)] != "layer-01":
                raise fc.fc_layergate.InstallFailed("lockfile out of step")
        self.results["layer-01"] = (1, "boom")
        self.layers += [{"branch": f"compose/p-layer-0{i}", "tested": []} for i in (4, 5, 6)]
        with mock.patch.object(fc.fc_layergate, "ready", ready):
            refusals = self.gate(2)
        self.assertEqual(len(refusals), 2)  # the layer refused below it, then the install, named once
        self.assertIn("layer 1 of 6 (compose/p-layer-01) fails", refusals[0])
        self.assertIn("layer 2 of 6 (compose/p-layer-02): install failed", refusals[1])
        self.assertEqual([r["at"] for r in self.runs], ["layer-01"])
        self.assertNotIn("layer-06", self.at.values())
        self.assertFalse(any("layer(s) fail on their own tree" in l or l.startswith("layers ok    6") for l in self.said))


class SubmitGate(unittest.TestCase):
    def test_a_submit_checks_its_layers_as_wide_as_a_verify_works_and_hands_the_side_worktrees_back(self):
        proj = Path(tempfile.mkdtemp()).resolve()
        (proj / "verify.json").write_text(json.dumps({"verify_parallel": 4}))
        seen = []
        with mock.patch.object(fc.fc_layergate, "layer_checks", side_effect=lambda *a: seen.append(fc.fc_layergate.fc_fanout.WIDTH) or "layer 1 fails"), \
                mock.patch.object(fc.fc_layergate.fc_sidetrees, "release") as release, mock.patch.object(fc.fc_layergate.fc_fanout, "WIDTH", 1), \
                mock.patch.object(fc.fc_ship, "unproven", return_value=([], [])), mock.patch.object(fc.fc_ship.fc_layers, "stack_top", return_value="topsha"):
            self.assertEqual(fc.fc_ship.layer_gate(SimpleNamespace(update=False, fresh=False), Path("/repo"), proj, [{"branch": "top"}], "compose/p", Path("/wt")), "layer 1 fails")
        self.assertEqual(seen, [4])
        release.assert_called_once_with(Path("/repo"), proj)


if __name__ == "__main__":
    unittest.main()
