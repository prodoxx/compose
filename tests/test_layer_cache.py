import hermetic  # first: no test sees the real home
import json, os, subprocess, tempfile, unittest
from pathlib import Path
from unittest import mock
from layers_kit import fc
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""
L = fc.fc_layers
C = L.fc_layercache


class Repo:
    """A repository as build_layers sees it: the commit HEAD stands on, the commits a pick made (each named by the commit it stands on and
    the one picked, so the same inputs give the same commit, as a pick keeping its commit's committer does), and the branches it moved.
    Compose runs no git in a test (tests/hermetic.py), so the picks and the questions about them land here."""
    def __init__(self):
        self.head, self.objects, self.picks, self.calls, self.branches, self.gone = "B0", {"B0"}, [], [], {}, set()

    def at(self, ref):
        return "B0" if ref in ("main", "trunk") else ref

    def sh(self, cmd, cwd=None, check=True, env=None, **kw):
        self.calls.append(cmd[1:])
        g, out, rc = cmd[1:], "", 0
        if g[:2] == ["rev-parse", "main"]:
            out = "B0"
        elif g[:2] == ["rev-parse", "HEAD"]:
            out = "\n".join([self.head, *(self.at(r) for r in g[2:])])
        elif g[0] == "checkout" and g[2] == "--detach":
            self.head = self.at(g[3])
        elif g[:3] == ["rev-list", "--no-walk", "--count"]:
            rc = 0 if all(c in self.objects - self.gone for c in g[3:]) else 128
        elif g[0] == "branch" and g[1] == "-f":
            self.branches[g[2]] = g[3]
        elif g[0] == "show":
            out = f"subject of {g[-1]}"
        return subprocess.CompletedProcess(cmd, rc, out + ("\n" if out else ""), "")

    def pick(self, wt, c, message=None):
        if c in self.already:
            return L.ALREADY
        self.head = f"{self.head}>{c}"
        self.objects.add(self.head)
        self.picks.append(c)

    already = ()


def tasks(n, changed=()):
    """n tasks of two commits and one budget's lines each (so a layer apiece); the commits of a task in `changed` are others."""
    return [{"name": f"{i:03d}", "key": f"{i:03d}", "commits": [f"c{i}{'x' if i in changed else ''}a", f"c{i}{'x' if i in changed else ''}b"], "lines": 300, "generated": {}}
            for i in range(1, n + 1)]


class LayerCache(unittest.TestCase):
    def setUp(self):
        self.proj, self.repo, self.said = Path(tempfile.mkdtemp()), Repo(), []
        self.addCleanup(C._info.clear)

    def build(self, units):
        r = self.repo
        with mock.patch.object(L, "review_units", return_value=units), mock.patch.object(L, "cherry_pick_same", r.pick), mock.patch.object(L.fc_core, "sh", r.sh), \
             mock.patch.object(L.fc_core, "say", self.said.append), mock.patch.object(L, "layer_message", return_value=None), mock.patch.object(L, "layer_prefix", return_value="p-"), \
             mock.patch.object(L.fc_core, "project_config", return_value={"layer_prefix": "p-"}), mock.patch.object(L.fc_core, "commit_convention", return_value=None), \
             mock.patch.object(L, "differing_files", return_value=[]), mock.patch.object(L.fc_tasks, "load_tasks", return_value=[]), mock.patch.object(L, "layer_branches", return_value=[]):
            return L.build_layers(Path("."), self.proj, "main", "trunk", ["p-001"], Path("."), 300)

    def rebuilt(self, units):
        """(layers, the commits picked, the branches) of a build."""
        r = self.repo
        r.picks.clear()
        layers = self.build(units)
        return layers, list(r.picks), dict(r.branches)

    def test_a_stack_built_again_from_the_same_commits_picks_nothing_and_is_the_same_stack(self):
        first = self.rebuilt(tasks(6))
        again = self.rebuilt(tasks(6))
        self.assertEqual(len(first[1]), 12)
        self.assertEqual((again[0], again[1], again[2]), (first[0], [], first[2]))

    def test_a_stack_from_the_cache_is_byte_for_byte_the_one_built_without_it(self):
        self.rebuilt(tasks(6))
        cached = self.rebuilt(tasks(6, changed=(4,)))  # layers 1-3 from the cache, 4-6 picked again
        (self.proj / "layer-cache.json").unlink()
        fresh = self.rebuilt(tasks(6, changed=(4,)))
        self.assertEqual(cached[0], fresh[0])
        self.assertEqual(cached[2], fresh[2])
        self.assertEqual(cached[1], ["c4xa", "c4xb", "c5a", "c5b", "c6a", "c6b"])

    def test_a_change_costs_its_layer_and_the_ones_above_it_and_nothing_below(self):
        self.rebuilt(tasks(8))
        self.assertEqual(self.rebuilt(tasks(8, changed=(8,)))[1], ["c8xa", "c8xb"])  # the top layer alone
        self.assertEqual(self.rebuilt(tasks(8, changed=(8, 3)))[1], [c for i in range(3, 9) for c in (f"c{i}{'x' if i in (3, 8) else ''}a", f"c{i}{'x' if i in (3, 8) else ''}b")])

    def test_a_fix_high_in_the_stack_asks_git_the_same_however_many_layers_are_below_it(self):
        def asked(n):
            self.setUp()
            self.rebuilt(tasks(n))
            self.repo.calls.clear()
            picks = self.rebuilt(tasks(n, changed=(n,)))[1]
            return picks, len(self.repo.calls)
        (p10, c10), (p20, c20), (p30, c30) = asked(10), asked(20), asked(30)
        self.assertEqual((p10, p20, p30), (["c10xa", "c10xb"], ["c20xa", "c20xb"], ["c30xa", "c30xb"]))
        self.assertEqual(c20 - c10, c30 - c20)  # one question to check each layer below is still there, nothing more
        self.assertLessEqual(c30 - c20, 10 * 2)  # a layer below costs one check that its commits are there, and one move of its branch

    def test_a_layer_whose_commits_git_collected_is_built_again(self):
        first = self.rebuilt(tasks(3))
        self.repo.gone.add(first[0][1]["commits"][0])
        again = self.rebuilt(tasks(3))
        self.assertEqual(again[1], ["c2a", "c2b"])  # layer 2; the same commits again, so the one above it stands as it did
        self.assertEqual(again[0], first[0])

    def test_a_message_chosen_since_builds_the_layers_again(self):
        self.rebuilt(tasks(2))
        (self.proj / "rewords.json").write_text(json.dumps({"k": {"message": "Add it", "was": "x"}}))
        self.assertEqual(self.rebuilt(tasks(2))[1], ["c1a", "c1b", "c2a", "c2b"])

    def test_a_stack_built_by_other_code_is_not_trusted(self):
        self.rebuilt(tasks(2))
        with mock.patch.object(C, "digest", return_value="another version of compose"):
            self.assertEqual(self.rebuilt(tasks(2))[1], ["c1a", "c1b", "c2a", "c2b"])

    def test_a_reused_layer_tells_the_log_again_what_its_build_told(self):
        self.repo.already = ("c1a",)
        self.rebuilt(tasks(1))
        first = list(self.said)
        self.said.clear()
        self.assertEqual(self.rebuilt(tasks(1))[1], [])
        self.assertEqual(self.said, first)
        self.assertIn("stack  note  c1a 'subject of c1a' is on layer 1's base already; left out of the layer", first)

    def test_a_layer_that_adds_nothing_is_still_no_layer_when_it_comes_from_the_cache(self):
        self.repo.already = ("c1a", "c1b")
        self.assertEqual(self.rebuilt(tasks(1))[0], [])
        self.assertEqual(self.rebuilt(tasks(1))[0], [])
        self.assertEqual(self.said.count("stack  note  001 adds nothing over the layers below, so it gets no layer"), 2)


class OneRead(unittest.TestCase):
    """Every commit's facts come from one `git log`, and what is built from them is what the commit's own git calls give."""
    LOG = ("\x01" + "a" * 40 + "\x1fDev <d@x> 2026-01-01T00:00:00+00:00\x1fCom\x1fc@x\x1f2026-01-02T00:00:00+00:00\x1fAdd the thing\n\nWith a body.\n\x02\n\n"
           "3\t1\tsrc/a.py\n0\t5\told name.py\n-\t-\tlogo.png\n delete mode 100644 old name.py\n"
           "\x01" + "b" * 40 + "\x1fDev <d@x> 2026-01-03T00:00:00+00:00\x1fCom\x1fc@x\x1f2026-01-04T00:00:00+00:00\x1fFix it\x02\n")

    def setUp(self):
        C._info.clear(); L._facts.clear()
        self.addCleanup(C._info.clear); self.addCleanup(L._facts.clear)
        self.asked = []

    def sh(self, out):
        def sh(cmd, cwd=None, check=True, env=None, **kw):
            self.asked.append(cmd[1:])
            return subprocess.CompletedProcess(cmd, 0, out, "")
        return sh

    def test_one_log_primes_every_commit_and_the_facts_need_no_more_git(self):
        with mock.patch.object(C.fc_core, "sh", self.sh(self.LOG)):
            C.prime(Path("."), "^main", "top")
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.asked[0][:2], ["log", "--no-merges"])
        with mock.patch.object(L.fc_core, "sh", side_effect=AssertionError("asked git")):
            self.assertEqual(L.commit_facts(Path("."), "a" * 40), (["src/a.py", "old name.py", "logo.png"], 4 + 1, {}))
            key = L.fc_layerapply.commit_key(Path("."), "a" * 40)
            self.assertEqual(L.layer_message(Path("."), Path(tempfile.mkdtemp()), "a" * 40), None)
        self.assertEqual(C.info("b" * 40)["committer"], ("Com", "c@x", "2026-01-04T00:00:00+00:00"))
        self.assertEqual(len(key), 16)

    def test_a_commit_primed_has_the_key_and_message_that_its_own_git_calls_give(self):
        c = "a" * 40
        answers = {"--name-only": "src/a.py\nold name.py\nlogo.png\n", "%an <%ae> %aI": "Dev <d@x> 2026-01-01T00:00:00+00:00\n", "%B": "Add the thing\n\nWith a body.\n"}
        def sh(cmd, cwd=None, check=True, env=None, **kw):
            return subprocess.CompletedProcess(cmd, 0, next(v for k, v in answers.items() if k in " ".join(cmd)), "")
        with mock.patch.object(L.fc_layerapply.fc_core, "sh", sh):
            asked_git = L.fc_layerapply.commit_key(Path("."), c)
        with mock.patch.object(C.fc_core, "sh", self.sh(self.LOG)):
            C.prime(Path("."), "top")
        self.assertEqual(L.fc_layerapply.commit_key(Path("."), c), asked_git)
        self.assertEqual(C.info(c)["message"], answers["%B"].strip())

    def test_a_line_of_commits_is_cut_at_each_branch_tip_with_one_call(self):
        for c in "123":
            C._info[c] = {}
        def sh(cmd, cwd=None, check=True, env=None, **kw):
            self.asked.append(cmd[1:])
            return subprocess.CompletedProcess(cmd, 0, "3 2\n2 1\n1 T\n", "")
        with mock.patch.object(C.fc_core, "sh", sh):
            self.assertEqual(C.segments(Path("."), "main", ["a", "b"], {"a": "1", "b": "3"}), [["1"], ["2", "3"]])
            self.assertEqual(C.segments(Path("."), "main", ["a", "b", "c"], {"a": "1", "b": "1", "c": "3"}), [["1"], [], ["2", "3"]])  # b adds nothing over a
        self.assertEqual(len(self.asked), 2)

    def test_commits_that_are_no_single_line_are_left_to_git(self):
        for c in "1234":
            C._info[c] = {}
        for rows, tips in (("3 1 2\n1 T\n2 T\n", {"a": "1", "b": "3"}),  # a merge
                           ("3 2\n2 1\n1 T\n", {"a": "3", "b": "1"}),  # b below a
                           ("3 2\n2 1\n1 T\n", {"a": "1", "b": "9"}),  # a tip off the line
                           ("3 2\n2 1\n1 T\n", {"a": "1"})):  # a branch with no tip
            with mock.patch.object(C.fc_core, "sh", self.sh(rows)):
                self.assertIsNone(C.segments(Path("."), "main", ["a", "b"], tips))
        C._info.pop("2")
        with mock.patch.object(C.fc_core, "sh", self.sh("3 2\n2 1\n1 T\n")):  # a commit that was not primed
            self.assertIsNone(C.segments(Path("."), "main", ["a", "b"], {"a": "1", "b": "3"}))


if __name__ == "__main__":
    unittest.main()
