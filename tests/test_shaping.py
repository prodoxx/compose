"""Shaping (sections/0b.md) is the superpowers:brainstorming skill itself, so setup requires it."""
import hermetic  # first: no test sees the real home
import os
import sys
import unittest
from pathlib import Path
os.environ["HERDR_ENV"] = ""

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import fc_steps  # noqa: E402


class ShapingIsTheBrainstormingSkill(unittest.TestCase):
    def test_setup_requires_the_skill_for_claude_code(self):
        row = next(r for r in fc_steps.STEPS if r[0] == "superpowers")
        self.assertEqual((row[1], row[3]), (".claude/plugins/cache/*/superpowers/*/skills/brainstorming/SKILL.md", "required"))
        self.assertIn("superpowers", fc_steps.CLAUDE_ONLY)


if __name__ == "__main__":
    unittest.main()
