import hermetic  # first: no test sees the real home
import os, subprocess, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""
from layers_kit import fc


class GitUpkeep(unittest.TestCase):
    """#590: git's detached auto maintenance held MERGE_RR.lock while compose's next git command in the same worktree needed it."""
    def ran(self, cmd):
        with mock.patch.object(fc.fc_core.subprocess, "run", return_value=subprocess.CompletedProcess(cmd, 0, "", "")) as run:
            fc.fc_core.sh(cmd, Path("."))
        return run.call_args.args[0]

    def test_git_finishes_its_upkeep_before_it_returns_and_other_commands_run_as_they_are(self):
        self.assertEqual(self.ran(["git", "commit", "-q"]), ["git", "-c", "maintenance.autoDetach=false", "commit", "-q"])
        self.assertEqual((self.ran(["gh", "pr", "list"]), self.ran("git status")), (["gh", "pr", "list"], "git status"))


if __name__ == "__main__":
    unittest.main()
