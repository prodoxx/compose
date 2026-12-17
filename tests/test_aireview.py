import hermetic  # first: no test sees the real home
import json, os, subprocess, tempfile, time, unittest
from pathlib import Path
from unittest import mock
from layers_kit import fc
os.environ["HERDR_ENV"] = ""
A = fc.fc_stack.fc_aireview


def graphql(*logins):
    """What `gh api graphql` returns for the review authors of the last PRs."""
    return json.dumps({"data": {"repository": {"pullRequests": {"nodes": [{"reviews": {"nodes": [{"author": {"login": l} if l else None} for l in logins]}}]}}}})


class AiReview(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp())
        self.calls, self.said, self.out, self.rc = [], [], graphql("greptile-apps", "reggie", None), 0
        self.run = lambda cmd, cwd, **kw: (self.calls.append(cmd), subprocess.CompletedProcess(cmd, self.rc, self.out, "refused" if self.rc else ""))[1]
        for p in (mock.patch.object(A.fc_core, "sh", self.run), mock.patch.object(A.fc_core, "say", self.said.append)):
            p.start(); self.addCleanup(p.stop)

    def config(self, cfg):
        (self.proj / "verify.json").write_text(json.dumps(cfg))

    def test_a_bot_login_is_known_with_or_without_its_bot_suffix(self):
        self.assertEqual(A.bot("greptile-apps[bot]"), "greptile-apps")
        self.assertEqual(A.bot("Copilot"), "copilot")
        self.assertIsNone(A.bot("dependabot[bot]"))
        self.assertIsNone(A.bot("reggie"))

    def test_ai_reviewers_in_verify_json_win_and_a_human_is_dropped(self):
        self.config({"ai_reviewers": ["greptile-apps", "reggie"]})
        self.assertEqual(A.reviewers(Path("."), self.proj), ["greptile-apps"])
        self.assertTrue(any("reggie" in s for s in self.said))
        self.assertEqual(self.calls, [])

    def test_detect_keeps_the_known_bots_among_the_review_authors_in_one_call(self):
        self.assertEqual(A.detect(Path(".")), ["greptile-apps"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][:3], ["gh", "api", "graphql"])

    def test_a_detection_is_kept_for_a_day(self):
        self.assertEqual(A.reviewers(Path("."), self.proj), ["greptile-apps"])
        self.assertEqual(A.reviewers(Path("."), self.proj), ["greptile-apps"])
        self.assertEqual(len(self.calls), 1)
        f = self.proj / "results" / "ai-reviewers.json"
        old = time.time() - 86401
        os.utime(f, (old, old))
        A.reviewers(Path("."), self.proj)
        self.assertEqual(len(self.calls), 2)

    def test_a_null_node_in_the_answer_is_skipped_and_one_that_is_not_the_shape_finds_none(self):
        self.out = json.dumps({"data": {"repository": {"pullRequests": {"nodes": [None, {"reviews": None}, {"reviews": {"nodes": [None, {"author": None}, {"author": {"login": "coderabbitai"}}]}}]}}}})
        self.assertEqual(A.detect(Path(".")), ["coderabbitai"])
        self.out = json.dumps({"data": {"repository": {"pullRequests": {"nodes": 5}}}})
        self.assertEqual(A.detect(Path(".")), [])

    def test_a_kept_file_that_is_not_a_list_is_detected_again(self):
        f = self.proj / "results" / "ai-reviewers.json"
        f.parent.mkdir()
        for text in ('{"a": 1}', '"copilot"', "7", "[1, null]"):
            f.write_text(text)
            self.assertEqual(A.reviewers(Path("."), self.proj), ["greptile-apps"], text)

    def test_a_cache_that_cannot_be_written_still_gives_the_detection(self):
        with mock.patch.object(A.fc_core, "atomic_write", side_effect=OSError("disk full")):
            self.assertEqual(A.reviewers(Path("."), self.proj), ["greptile-apps"])

    def test_request_never_raises(self):
        self.config({"ai_reviewers": ["copilot"]})
        with mock.patch.object(A.fc_core, "sh", side_effect=OSError("no gh")):
            A.request(Path("."), [7], self.proj)
        self.assertEqual(len(self.said), 1)

    def test_a_failed_detection_finds_none_and_is_not_kept(self):
        self.rc = 1
        self.assertEqual(A.reviewers(Path("."), self.proj), [])
        self.assertFalse((self.proj / "results" / "ai-reviewers.json").exists())

    def test_copilot_is_requested_when_named_or_tried_once_on_a_repo_that_never_used_it(self):
        edit = lambda n: ["gh", "pr", "edit", str(n), "--add-reviewer", "@copilot"]
        self.config({"ai_reviewers": ["copilot-pull-request-reviewer"]})
        A.request(Path("."), [7], self.proj)
        self.assertEqual(self.calls, [edit(7)])
        self.calls.clear()
        self.config({"ai_reviewers": ["greptile-apps"]})  # named reviewers without Copilot: never asked
        A.request(Path("."), [7], self.proj)
        self.assertEqual(self.calls, [])
        (self.proj / "verify.json").unlink()  # detection finds only greptile: Copilot is tried on the first PR, and accepted it reviews the rest
        A.request(Path("."), [7, 8], self.proj)
        self.assertEqual(self.calls[1:], [edit(7), edit(8)])
        self.assertEqual(A.reviewers(Path("."), self.proj), ["greptile-apps", "copilot-pull-request-reviewer", "copilot"])
        self.calls.clear()
        A.request(Path("."), [9], self.proj)
        self.assertEqual(self.calls, [edit(9)])

    def test_a_refused_copilot_trial_is_not_tried_again_for_a_day(self):
        self.rc = 0
        A.reviewers(Path("."), self.proj)  # the detection is kept
        self.calls.clear()
        self.rc = 1
        A.request(Path("."), [7, 8], self.proj)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.said), 1)
        A.request(Path("."), [9], self.proj)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(A.reviewers(Path("."), self.proj), ["greptile-apps"])
        old = time.time() - 86401
        os.utime(self.proj / "results" / "copilot.json", (old, old))
        A.request(Path("."), [9], self.proj)
        self.assertEqual(len(self.calls), 2)

    def test_a_refused_request_says_one_line_and_is_not_an_error(self):
        self.config({"ai_reviewers": ["copilot"]})
        self.rc = 1
        A.request(Path("."), [7, 8], self.proj)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.said), 2)


if __name__ == "__main__":
    unittest.main()
