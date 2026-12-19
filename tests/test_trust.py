import hermetic  # first: no test sees the real home
import argparse, contextlib, io, os, shutil, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fc_trust  # noqa: E402


class Trust(unittest.TestCase):
    """A plain folder with one project: the log lands in its `.compose/trust.jsonl`, and gh is faked."""
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.proj = self.repo / ".compose" / "p"
        (self.proj / "results").mkdir(parents=True)
        self.files = [{"path": "src/panel/App.vue", "additions": 5, "deletions": 0}]
        self.risk = "## Risk Assessment\n✅ Low: small"
        f = mock.patch.object(fc_trust, "fetch", lambda repo, numbers: [{"number": n, "body": self.risk, "createdAt": "2026-01-01T00:00:00Z", "files": self.files} for n in numbers])
        f.start(); self.addCleanup(f.stop)
        self.pr = 0

    def stack(self, found="nothing", work="ui", **kw):
        self.pr += 1
        return fc_trust.record_stack(self.repo, self.proj, [self.pr], found, work=work, **kw)

    def cmd(self, *words, check=None, project=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fc_trust.cmd_trust(argparse.Namespace(repo=str(self.repo), project=project, words=list(words), check=check))
        return out.getvalue()

    def test_it_lives_beside_linear_json_and_one_entry_holds_project_prs_risk_work_finding_and_wait(self):
        started = fc_trust.seconds("2026-01-01T02:00:00Z")  # two hours after the PR opened
        e = fc_trust.record_stack(self.repo, self.proj, [7, 8], "the Allow step was redundant", started)
        self.assertEqual(fc_trust.path(self.repo), self.repo / ".compose" / "trust.jsonl")
        self.assertEqual((e["project"], e["prs"], e["risk"], e["work"], e["found"], e["asked"], e["wait_hours"]), ("p", [7, 8], "low", "ui", "the Allow step was redundant", True, 2.0))
        self.assertEqual(fc_trust.read(self.repo)[0]["prs"], [7, 8])

    def test_a_stack_is_logged_once_and_a_merged_one_clean_finds_is_logged_unasked(self):
        self.assertIsNotNone(self.stack())
        self.assertIsNone(fc_trust.record_stack(self.repo, self.proj, [1], "nothing"))
        (self.proj / "results" / "prs.json").write_text('{"compose/p-layer-01": 1, "compose/p-layer-02": 2}')
        e = fc_trust.record_merged(self.repo, self.proj, ["compose/p-layer-01", "compose/p-layer-02"])
        self.assertEqual((e["prs"], e["asked"], e["found"], e["source"], e["wait_hours"]), ([2], False, "nothing", "clean", None))
        self.assertIsNone(fc_trust.record_merged(self.repo, self.proj, ["compose/p-layer-01", "compose/p-layer-02"]))

    def test_the_answer_defaults_to_nothing_without_a_terminal_and_never_blocks(self):
        with mock.patch("sys.stdin.isatty", return_value=False), mock.patch("builtins.input", side_effect=AssertionError("asked")):
            self.assertEqual(fc_trust.answer(None), "nothing")
        self.assertEqual((fc_trust.answer("  None "), fc_trust.answer(""), fc_trust.answer(" a bug ")), ("nothing", "nothing", "a bug"))
        with mock.patch("sys.stdin.isatty", return_value=True), mock.patch("builtins.input", return_value="a card was empty"):
            self.assertEqual(fc_trust.answer(None), "a card was empty")
        with mock.patch("sys.stdin.isatty", return_value=True), mock.patch("builtins.input", side_effect=EOFError):
            self.assertEqual(fc_trust.answer(None), "nothing")

    def test_the_kind_of_work_is_the_one_with_the_most_changed_lines_and_tests_only_when_alone(self):
        w = lambda *fs: fc_trust.work_kind([{"path": p, "additions": n, "deletions": 0} for p, n in fs])
        self.assertEqual(w(("src/api/boards.py", 30), ("src/ui/Card.tsx", 5), ("tests/test_boards.py", 200)), "server")
        self.assertEqual(w(("tests/test_a.py", 5)), "tests")
        self.assertEqual(w(("README.md", 5), ("docs/cli.md", 5)), "docs")
        self.assertEqual(w(("lib/thing.py", 5)), "code")
        self.assertEqual(w(("workers/sync.py", 5)), "worker")
        self.assertEqual(fc_trust.work_kind([]), "code")

    def test_the_risk_is_the_highest_level_of_the_stacks_prs_and_empty_when_none_was_judged(self):
        self.assertEqual((fc_trust.risk_level("## Why\nx\n\n## Risk Assessment\n🚨 High: auth"), fc_trust.risk_level("## Why\nx")), ("high", ""))
        self.risk = "no assessment"
        self.assertEqual(self.stack()["risk"], "")

    def test_ten_asked_stacks_in_a_row_with_no_finding_suggest_a_move_down_and_a_finding_starts_the_count_again(self):
        for _ in range(9):
            self.stack()
        self.assertIn("keep the tier: 9 of 10", self.cmd())
        self.stack()
        self.assertIn("move down a tier: 10 stacks in a row", self.cmd())
        self.stack("a redundant step")
        out = self.cmd()
        self.assertIn("keep the tier: 0 of 10", out)
        self.assertRegex(out, r"ui\s+11\s+1\s+0")

    def test_stacks_nobody_was_asked_about_neither_count_toward_a_move_down_nor_break_the_run(self):
        for _ in range(10):
            fc_trust.record_stack(self.repo, self.proj, [self.pr + 1], work="ui", source="clean"); self.pr += 1
        out = self.cmd()
        self.assertIn("no stack was asked", out)
        self.assertIn("(10 not asked)", out)

    def test_an_escape_links_to_its_stack_suggests_a_move_up_and_names_the_check(self):
        for _ in range(3):
            self.stack()
        self.stack(work="server")
        out = self.cmd("escape", "2", "the empty card shipped", check="empty-state-card")
        self.assertIn("trust  escape recorded on PR #2 (ui, p)", out)
        rep = self.cmd()
        self.assertRegex(rep, r"ui\s+3\s+0\s+1")
        self.assertIn("move up a tier: an escape (PR #2: the empty card shipped); the verify check that would have caught it: empty-state-card", rep)
        self.assertIn("keep the tier: 1 of 10", rep.split("server")[1])
        for _ in range(10):
            self.stack()
        self.assertIn("move down a tier", self.cmd().split("ui")[1].split("\n")[0])

    def test_an_escape_with_no_check_says_how_to_name_one_and_a_pr_with_no_entry_is_refused(self):
        self.stack()
        self.cmd("escape", "1", "a crash")
        self.assertIn('name the verify check that would have caught it (`compose trust escape 1 "<what>" --check <name>`)', self.cmd())
        for words in (("escape", "99", "x"), ("escape", "1"), ("found", "x", "y"), ("mend", "1", "y")):
            with self.subTest(words), self.assertRaises(SystemExit) as c:
                self.cmd(*words)
            self.assertTrue(str(c.exception.code).startswith(("trust  no stack entry holds PR #99", "usage:")))

    def test_a_later_finding_on_a_stack_counts_as_a_finding_and_a_project_filter_leaves_other_projects_out(self):
        self.stack()
        self.cmd("found", "#1", "a button did nothing")
        self.assertRegex(self.cmd(), r"ui\s+1\s+1\s+0")
        other = self.repo / ".compose" / "q"
        fc_trust.record_stack(self.repo, other, [50], "nothing", work="docs")
        self.assertIn("docs", self.cmd())
        self.assertNotIn("docs", self.cmd(project="p"))

    def test_an_empty_log_says_what_writes_one_and_the_report_says_it_only_suggests(self):
        self.assertIn("none:", self.cmd())
        self.stack()
        self.assertIn("compose never changes a tier itself", self.cmd())
