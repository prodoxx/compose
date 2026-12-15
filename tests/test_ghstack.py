import hermetic  # first: no test sees the real home
import json, os, subprocess, tempfile, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""
from layers_kit import fc
G = fc.fc_stack.fc_ghstack


class GitHub:
    """The PRs and stacks GitHub holds, behind a fake gh. `prs`: {branch: (number, state)}; `stacks`: {stack number: [branch, ...]}."""
    def __init__(self, prs, stacks, merged=(), refuse=False):
        self.prs, self.stacks, self.merged, self.refuse, self.unstacked = prs, stacks, merged, refuse, []

    def run(self, cmd, **kw):
        rc, out = 0, ""
        if cmd[1:3] == ["pr", "view"]:
            rc = 0 if cmd[3] in self.prs else 1
            out = "" if rc else json.dumps(dict(zip(("number", "state"), self.prs[cmd[3]])))
        elif cmd[1] == "api":
            n = int(cmd[2].rpartition("=")[2])
            out = json.dumps([{"number": k, "pull_requests": [{"number": self.prs[b][0], "head": {"ref": b}, "merged_at": "now" if b in self.merged else None} for b in bs]}
                              for k, bs in self.stacks.items() if n in [self.prs[b][0] for b in bs]])
        elif cmd[1:3] == ["stack", "unstack"]:
            rc = 1 if self.refuse else 0
            self.unstacked.append(cmd[3])
        return subprocess.CompletedProcess(cmd, rc, out, "refused" if rc else "")


class Restack(unittest.TestCase):
    """#591: `gh stack submit` cannot drop a layer from a stack GitHub holds, and left the layer above on the dropped one's branch."""
    PRS = {"p-layer-01": (1, "OPEN"), "p-layer-02": (2, "OPEN"), "p-layer-03": (3, "OPEN"), "other": (9, "OPEN")}

    def restack(self, gh, stack):
        self.said = []
        with mock.patch.object(G.subprocess, "run", gh.run), mock.patch.object(G.fc_core, "say", self.said.append):
            return G.restack(Path("."), stack, "p-")

    def test_a_stack_that_holds_a_dropped_layer_or_another_order_is_taken_apart_before_the_submit(self):
        for stack in (["p-layer-01", "p-layer-03"], ["p-layer-02", "p-layer-01", "p-layer-03"]):
            gh = GitHub(self.PRS, {7: ["p-layer-01", "p-layer-02", "p-layer-03"]})
            self.assertEqual((self.restack(gh, stack), gh.unstacked), ("", ["7"]))

    def test_a_stack_that_only_grows_is_whole_or_has_landed_layers_is_left_as_it_is(self):
        for held, merged in ((["p-layer-01", "p-layer-02"], ()), (["p-layer-01", "p-layer-02", "p-layer-03"], ())):
            gh = GitHub(self.PRS, {7: held}, merged)
            self.assertEqual((self.restack(gh, ["p-layer-01", "p-layer-02", "p-layer-03", "p-layer-04"]), gh.unstacked), ("", []))
        gh = GitHub(self.PRS, {7: ["p-layer-01", "p-layer-02"]}, merged=["p-layer-01"])
        self.assertEqual((self.restack(gh, ["p-layer-02", "p-layer-03"]), gh.unstacked), ("", []))

    def test_a_stack_with_a_pr_of_somebody_else_is_never_taken_apart_and_a_refusal_stops(self):
        gh = GitHub(self.PRS, {7: ["p-layer-01", "p-layer-02", "other"]})
        self.assertIn("#9 (other)", self.restack(gh, ["p-layer-01"]))
        self.assertEqual(gh.unstacked, [])
        self.assertIn("refused", self.restack(GitHub(self.PRS, {7: ["p-layer-01", "p-layer-02"]}, refuse=True), ["p-layer-01"]))

    def test_a_submitted_pr_on_anything_but_the_layer_below_it_is_named(self):
        stack = ["p-layer-01", "p-layer-03"]
        self.assertEqual(G.wrong_bases({"p-layer-01": (1, "main"), "p-layer-03": (3, "p-layer-01")}, stack, "main"), "")
        self.assertIn("PR #3 (p-layer-03) is on p-layer-02, not on p-layer-01", G.wrong_bases({"p-layer-01": (1, "main"), "p-layer-03": (3, "p-layer-02")}, stack, "main"))

    def test_a_dropped_layer_is_named_while_its_pr_is_open(self):
        said = []
        with mock.patch.object(G.subprocess, "run", GitHub({"a": (4, "OPEN"), "b": (5, "CLOSED")}, {}).run), mock.patch.object(G.fc_core, "say", said.append):
            G.say_dropped(Path("."), ["a", "b", "never-submitted"])
        self.assertEqual((len(said), "gh pr close 4" in said[0]), (1, True))

    def test_only_the_branches_gh_stack_holds_here_are_asked_about_and_all_of_them_without_its_file(self):
        """#584: `gh stack view` ran once for each task branch of the chain."""
        common = Path(tempfile.mkdtemp()).resolve()
        with mock.patch.object(G.fc_core, "checkout", return_value=fc.fc_core.Checkout((common, common / "wt", common))):
            self.assertEqual(G.tracked(Path("."), ["p-1", "p-layer-1"]), ["p-1", "p-layer-1"])
            (common / "gh-stack").write_text(json.dumps({"stacks": [{"branches": [{"branch": "p-layer-1"}, {"branch": "p-10"}]}]}))
            self.assertEqual(G.tracked(Path("."), ["p-1", "p-layer-1"]), ["p-layer-1"])


if __name__ == "__main__":
    unittest.main()
