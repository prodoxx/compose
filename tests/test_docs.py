import hermetic  # first: no test sees the real home
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
os.environ["HERDR_ENV"] = ""

ROOT = Path(__file__).resolve().parents[1]
UNDOCUMENTED = {"review", "cost", "models", "reenter"}  # subcommands docs/cli.md has no row for yet


def shipped():
    return [ROOT / "SKILL.md", ROOT / "README.md", *sorted((ROOT / "sections").glob("*.md")), *sorted((ROOT / "commands").glob("*.md")), *sorted((ROOT / "docs").glob("*.md"))]


class Docs(unittest.TestCase):
    def test_no_shipped_markdown_has_an_em_dash(self):
        self.assertEqual([str(p.relative_to(ROOT)) for p in shipped() if "—" in p.read_text()], [])

    def test_every_subcommand_has_a_cli_row(self):
        rows = [l.split("|")[1] for l in (ROOT / "docs" / "cli.md").read_text().splitlines() if l.startswith("| `")]
        out = subprocess.run([sys.executable, str(ROOT / "bin" / "compose"), "--help"], capture_output=True, text=True, check=True).stdout
        names = re.findall(r"(?m)^    ([a-z][a-z-]*)(?: |$)", out.split("<command>\n", 1)[1])
        self.assertGreater(len(names), 30)
        self.assertEqual([c for c in names if c not in UNDOCUMENTED and not any(re.search(r"[\\|` ]%s[\\|` ]" % re.escape(c), f" {r} ") for r in rows)], [])

    def test_relative_markdown_links_resolve(self):
        bad = []
        for p in shipped():
            for target in re.findall(r"\]\(([^)\s#<]+)(?:#[^)]*)?\)", p.read_text()):
                if not re.match(r"[a-z]+:", target) and not (p.parent / target).exists():
                    bad.append(f"{p.relative_to(ROOT)} -> {target}")
        self.assertEqual(bad, [])

    def test_the_manager_loop_never_tells_the_manager_to_start_a_watch(self):
        text = (ROOT / "sections" / "0h.md").read_text()
        self.assertNotIn("start `watch` again", text)
        self.assertIn("the Stop hook (`compose rewake`) parks", text)
        for f in ("sections/0f.md", "sections/0k.md", "commands/planner.md", "commands/designer.md"):
            self.assertNotRegex((ROOT / f).read_text(), r"start (that project's |a )?`compose watch", f)

    def test_the_manager_ends_on_the_waiting_footer(self):
        text = (ROOT / "sections" / "0h.md").read_text()
        self.assertIn("end your message with those lines unchanged", text)
        self.assertIn("compose ack", text)
        self.assertIn("A report you relay to the product owner is at most six lines, the point first; the footer does not count, and an answer to their own "
                      "question, or a digest they asked for, is as long as it needs.\n", text)
        self.assertIn('no "still working" or "waiting on you" repeats in your own words; the footer below is the one repeat.\n', text)
        self.assertIn("The prompt hook and each wake of the parked watch hand you its footer", text)
        self.assertIn("If you ran `compose decide`, `compose ack`, `compose waiting no`, a push or `compose resume`, or cleared an agent's prompt in this turn, run `compose waiting --footer` "
                      "again and end with what it prints (nothing printed means no footer).", text)
        self.assertNotIn("per-task table, `verify` stage lines", (ROOT / "SKILL.md").read_text())

    def test_the_docs_name_the_repo_field_and_the_repos_verb(self):
        for path, needle in (("docs/tasks.md", "repo: "), ("docs/cli.md", "repos [--add"), ("sections/2.md", "`repo:`"),
                             ("sections/0f.md", "factory=spans"), ("SKILL.md", "## Repos"), ("docs/workspaces.md", "repos.json")):
            self.assertIn(needle, (ROOT / path).read_text(), path)

    def test_the_docs_describe_early_push_and_the_review_watcher(self):
        for path, needles in (("docs/cli.md", ("`early_push`", "`ai_reviewers`", "`reviews`")), ("docs/verify.md", ("`early_push`", "`ai_reviewers`")),
                              ("sections/5.md", ("early_push", "compose reviews")), ("SKILL.md", ("early_push", "compose reviews"))):
            text = (ROOT / path).read_text()
            for needle in needles:
                self.assertIn(needle, text, path)

    def test_no_shipped_text_says_compose_opens_draft_prs_or_that_a_submit_waits_for_a_say_so_it_has_not_got(self):
        for p in (ROOT / "sections").glob("*.md"):
            self.assertNotRegex(p.read_text(), r"(?i)draft PR|as drafts", p.name)
        self.assertNotRegex((ROOT / "README.md").read_text(), r"(?i)draft pull request")
        self.assertNotIn("as draft PRs", (ROOT / "SKILL.md").read_text())


if __name__ == "__main__":
    unittest.main()
