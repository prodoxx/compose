import hermetic  # first: no test sees the real home
import os, shutil, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fc_core, fc_installs, fc_sidetrees
os.environ["HERDR_ENV"] = ""


class CachesLeftByAnotherTree(unittest.TestCase):
    """A worktree that moves from tree to tree (the layer gate, verify) keeps its ignored node_modules, whose tool caches are another
    tree's results. Git is faked: it lists the ignored directories and records the moves; the files are real."""
    def setUp(self):
        self.wt = Path(tempfile.mkdtemp()).resolve()
        self.ignored, self.ran = ["node_modules/"], []
        nm = self.wt / "node_modules"
        (nm / "vitest").mkdir(parents=True)
        (nm / "vitest" / "index.js").write_text("x")
        for c in (".vite", ".vitest-cache", ".cache"):
            (nm / c).mkdir()
            (nm / c / "result.json").write_text("lower layer")
        patch = mock.patch.object(fc_core, "sh", self.sh)
        patch.start(); self.addCleanup(patch.stop)

    def sh(self, cmd, cwd=None, **kw):
        self.ran.append(cmd[1])
        return SimpleNamespace(stdout="\n".join(self.ignored) if cmd[1] == "ls-files" else "", stderr="", returncode=0)

    def test_side_worktree_move_clears_caches_and_keeps_the_install(self):
        fc_sidetrees.at(self.wt, "rev")
        nm = self.wt / "node_modules"
        self.assertEqual([c for c in (".vite", ".vitest-cache", ".cache") if (nm / c).exists()], [])
        self.assertEqual((nm / "vitest" / "index.js").read_text(), "x")
        self.assertEqual(self.ran[:2], ["checkout", "clean"])

    def test_a_linked_install_is_shared_and_stays_untouched(self):
        shared = Path(tempfile.mkdtemp()).resolve()
        (shared / ".vite").mkdir()
        shutil.rmtree(self.wt / "node_modules")
        (self.wt / "node_modules").symlink_to(shared)
        fc_installs.clear_caches(self.wt)
        self.assertTrue((shared / ".vite").is_dir())

    def test_a_nested_install_is_cleared_too(self):
        self.ignored = ["client/node_modules/"]
        nested = self.wt / "client" / "node_modules" / ".cache"
        nested.mkdir(parents=True)
        fc_installs.clear_caches(self.wt)
        self.assertFalse(nested.exists())
        self.assertTrue((self.wt / "node_modules" / ".vite").exists())  # not listed as ignored here, so not this call's
