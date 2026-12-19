import hermetic  # first: no test sees the real home
import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fc_core, fc_herdr, fc_linear, fc_message, fc_repos, fc_repolist, fc_trailpack, fc_worktree, fc_groundsrc as gs, fc_ground as g  # noqa: E402

DESC = "## Intent\nShip the widget export.\n\n## Notes\n### Codebase brief\nThe export lives in `src/a.ts`.\n"

def item(kind, ident, state_type="unstarted", **kw):
    base = {"kind": kind, "id": ident, "title": f"{ident} widget export", "url": f"https://x/{ident}", "state": state_type, "state_type": state_type, "project": "P" if kind == "issue" else None,
            "repo": None, "text": "widget export", "files": [], "links": [], "labels": [], "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z",
            "archived": False, "read_at": "2026-12-14T00:00:00+00:00"}
    return {**base, **kw}

PACK = "1. ats-sites.ts · file [symbol]\n2. b.ts · file\n\n" + fc_trailpack.LEARNED + "\nfrom a learning (a.md)\nJOB-3 was judged stale\n"

FEATURE = item("issue", "JOB-1", "started", title="Widget export", text=DESC)

def issue_item(ident):
    return FEATURE if ident == "JOB-1" else None

class Ground(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.proj = self.tmp / "wt" / ".compose" / "feat"
        self.proj.mkdir(parents=True)
        self.repo = self.tmp / "wt"
        for p in (mock.patch("time.time", return_value=1797206400.0),  # 2026-12-14, when the items were read: a started one goes stale by its age
                  mock.patch.object(gs, "issue_item", side_effect=issue_item), mock.patch.object(fc_worktree, "default_branch", return_value="main"),
                  mock.patch.object(fc_repolist, "known", return_value=fc_repos.Known("o/r", [("o/r", "")], {"o/r": str(self.repo)}))):
            p.start()
            self.addCleanup(p.stop)

    def build(self, items, failures=()):
        with mock.patch.object(gs, "gather", return_value=(items, list(failures))) as gather:
            return g.build(self.proj, self.repo, "JOB-1"), gather

    def test_build_writes_index_left_out_and_findings_under_results(self):
        pr = item("pr", "PR#5", "open", files=["src/a.ts"], text="JOB-2")
        index, gather = self.build([FEATURE, item("issue", "JOB-2"), item("issue", "JOB-3", "canceled"), pr])
        d = self.proj / "results" / "ground" / "JOB-1"
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["findings.jsonl", "index.json", "left-out.jsonl"])
        self.assertEqual(json.loads((d / "index.json").read_text())["feature"], "JOB-1")
        self.assertEqual(sorted(i["id"] for i in index["items"]), ["JOB-1", "JOB-2", "PR#5"])
        left = [json.loads(l) for l in (d / "left-out.jsonl").read_text().splitlines()]
        self.assertEqual([(r["id"], r["why"]) for r in left], [("JOB-3", "canceled")])
        self.assertEqual(gather.call_args[0][0], "P")
        self.assertIn({"from": "JOB-2", "to": "PR#5", "why": "names"}, index["edges"])

    def test_build_replaces_only_its_own_feature(self):
        other = self.proj / "results" / "ground" / "JOB-9"
        other.mkdir(parents=True)
        (other / "index.json").write_text("{}")
        self.build([FEATURE])
        self.build([FEATURE])
        self.assertEqual((other / "index.json").read_text(), "{}")

    def test_a_repo_not_checked_out_is_left_out_and_the_build_goes_on(self):
        with mock.patch.object(fc_repolist, "known", return_value=fc_repos.Known("o/r", [("o/r", ""), ("o/far", "")], {"o/r": str(self.repo)})):
            index, gather = self.build([FEATURE])
        self.assertEqual(gather.call_args[0][1], {"o/r": str(self.repo), "o/far": None})
        left = [json.loads(l) for l in (self.proj / "results/ground/JOB-1/left-out.jsonl").read_text().splitlines()]
        self.assertIn({"id": "o/far", "kind": "branch", "why": "repo not checked out here"}, left)

    def test_a_canceled_parent_shows_as_a_finding_on_the_kept_child(self):
        parent = item("issue", "JOB-8", "canceled")
        child = item("issue", "JOB-2", "started", parent="JOB-8", links=["JOB-8"], updated_at="2026-12-13T00:00:00Z")
        self.build([FEATURE, parent, child])
        found = [json.loads(l) for l in (self.proj / "results/ground/JOB-1/findings.jsonl").read_text().splitlines()]
        self.assertEqual([(f["kind"], f["subject"]) for f in found], [("stale", "JOB-2")])

    def decisions(self, text):
        return [item("issue", "JOB-2", title="notes", text="## Decisions so far\n- ~~D1: store in S3~~" + text),
                item("issue", "JOB-3", title="notes", text="## Decisions so far\n- D3: store on disk, replaces D1" + text, links=["JOB-2"]),
                item("issue", "JOB-5", title="notes", text="## Decisions so far\n- D1: store in S3" + text)]

    def conflicts(self):
        return [json.loads(l)["kind"] for l in (self.proj / "results/ground/JOB-1/findings.jsonl").read_text().splitlines()]

    def test_a_decision_conflict_between_kept_items_stays(self):
        self.build([FEATURE, *self.decisions("\nwidget export")])
        self.assertEqual(self.conflicts(), ["conflict"])

    def test_a_decision_conflict_whose_items_were_left_out_is_dropped(self):
        self.build([FEATURE, *self.decisions("")])  # no key term in them: all three are left out
        self.assertEqual(self.conflicts(), [])

    def test_a_decision_conflict_with_one_item_left_out_is_dropped(self):
        a, b, c = self.decisions("\nwidget export")
        self.build([FEATURE, a, b, {**c, "text": c["text"].replace("widget export", ""), "title": "other"}])
        self.assertEqual(self.conflicts(), [])

    def test_brief_is_at_most_40_lines_and_counts_the_rest(self):
        items = [FEATURE] + [item("issue", f"JOB-{n}", links=["JOB-1"]) for n in range(2, 302)]
        index, _ = self.build(items)
        out = g.brief(index, [], 0, "")
        lines = out.splitlines()
        self.assertLessEqual(len(lines), 40)
        self.assertRegex(lines[0], r"Related open work \(\+\d+ more\)")
        self.assertTrue(lines[-1].startswith("left out: 0 items (results/ground/JOB-1/left-out.jsonl)"))

    def test_brief_sections_in_order(self):
        items = [item("issue", "JOB-2"), item("issue", "JOB-3", "completed", text="## Decisions so far\n- use cursor paging"), item("pr", "PR#5", "open"),
                 item("branch", "feat", "unmerged"), item("doc", "d1", title="PRD", state="", state_type="")]
        index = {"feature": "JOB-1", "built_at": "t", "items": items, "edges": [], "failures": []}
        fnd = [{"kind": "stale", "subject": "JOB-2", "evidence": ["parent canceled"], "links": ["https://x/JOB-2"], "recommendation": "Cancel JOB-2."}]
        out = g.brief(index, fnd, 4, "alpha\nbeta")
        heads = [l for l in out.splitlines() if not l.startswith(("-", " ", "hint:", "left out:"))]
        self.assertEqual(heads, ["Related open work", "Done work and the decisions it shipped", "Work in flight on the same files", "Documents that bind the feature",
                                 "Stale or conflicting", "Hints from past sessions"])
        self.assertIn("use cursor paging", out)
        self.assertIn("Cancel JOB-2.", out)
        self.assertIn("https://x/JOB-2", out)

    def test_brief_and_ask_list_the_strongest_first(self):
        feat = item("issue", "JOB-1", "started", title="Resume picker upload", text="## Intent\nPick a resume.\n")
        two = item("issue", "JOB-2", title="resume picker", text="", updated_at="2026-12-13T00:00:00Z")
        three = item("issue", "JOB-3", title="resume picker upload", text="", updated_at="2026-01-01T00:00:00Z")
        linked = item("issue", "JOB-4", title="other resume", text="", links=["JOB-1"], updated_at="2025-01-01T00:00:00Z")
        with mock.patch.object(gs, "issue_item", return_value=feat):
            index, _ = self.build([feat, two, three, linked])
        self.assertEqual([l.split()[1] for l in g.brief(index, [], 0, "").splitlines() if l.startswith("- ")], ["JOB-4", "JOB-3", "JOB-2"])
        self.assertEqual([l.split()[1] for l in g.ask(self.proj, self.repo, "JOB-1", "resume") if not l.startswith(" ")], ["JOB-1", "JOB-4", "JOB-3", "JOB-2"])

    def test_brief_names_a_failed_source_first(self):
        index = {"feature": "JOB-1", "built_at": "t", "items": [], "edges": [], "failures": ["github o/r: boom"]}
        self.assertIn("github o/r", g.brief(index, [], 0, "").splitlines()[0])

    def test_hints_are_marked(self):
        index = {"feature": "JOB-1", "built_at": "t", "items": [], "edges": [], "failures": []}
        self.assertIn("hint: JOB-3 was judged stale", g.brief(index, [], 0, "JOB-3 was judged stale").splitlines())

    def test_ask_matches_and_rebuilds_when_missing(self):
        pr = item("pr", "PR#5", "open", files=["src/a.ts"], text="JOB-2")
        issue = item("issue", "JOB-2", files=["src/a.ts"])
        with mock.patch.object(g, "build", wraps=g.build) as build, mock.patch.object(gs, "gather", return_value=([FEATURE, issue, pr], [])):
            lines = g.ask(self.proj, self.repo, "JOB-1", "src/a.ts")
        self.assertEqual(build.call_count, 1)
        self.assertEqual([l for l in lines if not l.startswith(" ")], [f"issue JOB-1 started Widget export https://x/JOB-1 (read 2026-12-14T00:00:00+00:00)",  # its codebase brief names the file
                                                                       f"issue JOB-2 unstarted JOB-2 widget export https://x/JOB-2 (read 2026-12-14T00:00:00+00:00)",
                                                                       "pr PR#5 open PR#5 widget export https://x/PR#5 (read 2026-12-14T00:00:00+00:00)"])
        self.assertIn("  -> PR#5 names", lines)

    def test_ask_matches_an_item_holding_every_word_of_the_query_in_any_order(self):
        one = item("issue", "JOB-2", title="Pick a file", text="The Upload button opens the RESUME picker.", links=["JOB-1"])
        two = item("issue", "JOB-3", title="Resume picker", files=["src/upload.ts"], text="", links=["JOB-1"])
        half = item("issue", "JOB-4", title="Resume parser", text="", links=["JOB-1"])
        self.build([FEATURE, one, two, half])
        found = lambda q: sorted(l.split()[1] for l in g.ask(self.proj, self.repo, "JOB-1", q) if not l.startswith(" "))
        self.assertEqual(found("resume picker upload"), ["JOB-2", "JOB-3"])
        self.assertEqual(found("Upload Resume"), ["JOB-2", "JOB-3"])

    def test_ask_fetches_an_unknown_id(self):
        self.build([FEATURE])
        late = item("issue", "JOB-77", "canceled")
        with mock.patch.object(gs, "issue_item", return_value=late) as read:
            lines = g.ask(self.proj, self.repo, "JOB-1", "JOB-77")
        self.assertEqual(read.call_count, 1)
        self.assertTrue(lines[0].startswith("issue JOB-77 canceled"))
        self.assertIn("JOB-77", [i["id"] for i in json.loads((self.proj / "results/ground/JOB-1/index.json").read_text())["items"]])

    def test_ask_fetches_a_pr_by_number_and_a_document_by_title(self):
        self.build([FEATURE])
        with mock.patch.object(gs, "pull_request", return_value=item("pr", "PR#9", "merged")) as one:
            self.assertTrue(g.ask(self.proj, self.repo, "JOB-1", "PR#9")[0].startswith("pr PR#9 merged"))
        self.assertEqual(one.call_args[0][2], 9)
        with mock.patch.object(gs, "documents", return_value=[item("doc", "d1", title="Pricing", state="", state_type="")]):
            self.assertTrue(g.ask(self.proj, self.repo, "JOB-1", "Pricing")[0].startswith("doc d1"))

    def test_build_pages_through_hundreds_of_issues_and_survives_gh_missing(self):
        nodes = [{"identifier": f"JOB-{n}", "title": "widget export", "description": "", "url": "u", "archivedAt": None, "createdAt": "2026-01-01T00:00:00Z", "updatedAt": "2026-12-01T00:00:00Z",
                  "state": {"name": "Todo", "type": "unstarted"}, "labels": {"nodes": []}, "parent": {"identifier": "JOB-1"}, "project": {"id": "P"}, "relations": {"nodes": []}} for n in range(2, 302)]
        def gql(q, v):
            if "searchDocuments" in q or "documents" in q: return {"project": {"documents": {"pageInfo": {"hasNextPage": False}, "nodes": []}}, "searchDocuments": {"nodes": []}}
            at = int(v["after"] or 0)
            return {"issues": {"pageInfo": {"hasNextPage": at + 50 < len(nodes), "endCursor": str(at + 50)}, "nodes": nodes[at:at + 50]}}
        with mock.patch.object(fc_linear, "linear_gql", side_effect=gql), mock.patch.object(fc_core, "sh", side_effect=OSError("gh: not found")):
            index = g.build(self.proj, self.repo, "JOB-1")
        self.assertEqual(len(index["items"]), 300)
        self.assertEqual(index["failures"], ["github o/r: gh: not found", "git o/r: gh: not found"])
        self.assertLessEqual(len(g.brief(index, [], 0, "").splitlines()), 40)

    def test_linear_down_for_the_feature_is_the_one_fatal_case(self):
        with mock.patch.object(gs, "issue_item", side_effect=RuntimeError("503")), self.assertRaises(SystemExit) as e:
            g.build(self.proj, self.repo, "JOB-1")
        self.assertIn("Linear is not reachable", str(e.exception))

    def test_a_feature_linear_does_not_have_is_not_found(self):
        for fail in (mock.patch.object(gs, "issue_item", return_value=None), mock.patch.object(gs, "issue_item", side_effect=RuntimeError("Entity not found: Issue"))):
            with fail, self.assertRaises(SystemExit) as e:
                g.build(self.proj, self.repo, "NEB-884")
            self.assertEqual(str(e.exception), "compose ground: feature NEB-884 not found in Linear")
        for down in ("404 Not Found from proxy", "trail: command not found"):
            with mock.patch.object(gs, "issue_item", side_effect=RuntimeError(down)), self.assertRaises(SystemExit) as e:
                g.build(self.proj, self.repo, "NEB-884")
            self.assertIn("Linear is not reachable", str(e.exception))

    def test_the_document_search_uses_the_cut_key_terms(self):
        _, gather = self.build([FEATURE])
        corpus = [FEATURE] + [item("issue", f"JOB-{n}", title="ship it", text="ship") for n in range(2, 40)]
        self.assertEqual(gather.call_args[0][2](corpus), ["widget", "export"])

    def test_a_big_project_with_common_words_keeps_only_the_related_tickets(self):
        feat = item("issue", "JOB-1", "started", title="Resume picker", text="## Intent\nOne fast way to pick a resume on the page, like every form you work on.\n")
        noise = [item("issue", f"JOB-{n}", title=f"Fix the form on page {n}", text="Like every page you work on, one fast form.") for n in range(100, 500)]
        loners = [item("issue", f"JOB-{n}", title="Resume export", text="one form") for n in range(50, 53)]
        related = [item("issue", f"JOB-{n}", title="Resume picker polish", text="pick the default resume") for n in range(10, 15)]
        child = item("issue", "JOB-2", title="Unrelated", text="", links=["JOB-1"])
        with mock.patch.object(gs, "issue_item", return_value=feat):
            index, _ = self.build([feat, child, *noise, *loners, *related])
        self.assertEqual(sorted(i["id"] for i in index["items"]), sorted(["JOB-1", "JOB-2"] + [i["id"] for i in related]))
        for w in ("one", "fast", "page", "like", "every", "form", "you", "work"): self.assertNotIn(w, index["terms"])

    def test_cmd_build_prints_the_brief_and_passes_hints_from_past_sessions(self):
        (self.proj / "linear.json").write_text('{"feature": "JOB-1"}')
        a = mock.Mock(action="build", feature=None, query=None, repo=str(self.repo), project=None)
        with mock.patch.object(fc_core, "project_dir", return_value=self.proj), mock.patch.object(gs, "gather", return_value=([FEATURE], [])), \
             mock.patch.object(fc_trailpack, "trail_pack", return_value=PACK) as tp, mock.patch("builtins.print") as pr:
            g.cmd_ground(a)
        self.assertIn("widget", tp.call_args[0][1])
        self.assertIn("hint: from a learning (a.md) JOB-3 was judged stale", pr.call_args[0][0])
        self.assertNotIn("ats-sites", pr.call_args[0][0])

    def test_no_learnings_means_no_hints(self):
        with mock.patch.object(fc_herdr, "project_worktree", return_value=self.repo), mock.patch.object(fc_trailpack, "trail_pack", return_value="1. ats-sites.ts · file [symbol]\n"):
            self.assertEqual(g._hints(self.proj, {"terms": ["widget"]}), "")

    def end(self, porcelain="", ignored=1):
        (d := self.proj / "results" / "ground" / "JOB-1").mkdir(parents=True)
        (d / "index.json").write_text("{}")
        cmds = []
        def sh(cmd, cwd, **kw):
            cmds.append(cmd)
            return mock.Mock(returncode=ignored if cmd[1] == "check-ignore" else 0, stdout=porcelain if cmd[1] == "status" else "")
        with mock.patch.object(fc_core, "sh", side_effect=sh):
            out = g.end(self.proj, "JOB-1")
        self.assertFalse(d.exists())
        return out, cmds

    def test_end_commits_only_learnings_and_deletes_the_index(self):
        out, cmds = self.end("?? .trail/learnings/a.md\n M .trail/learnings/b.md\n")
        self.assertEqual(out, "committed 2 learnings")
        self.assertEqual([c for c in cmds if c[1] == "add"], [["git", "add", "--", ".trail/learnings"]])
        self.assertIn(["git", "commit", "-m", "Save what planning learned", "--", ".trail/learnings"], cmds)

    def test_end_commits_with_the_repos_commit_convention_and_no_issue_key(self):
        (self.proj / "verify.json").write_text(json.dumps({"commit_convention": {"types": ["feat", "fix", "chore", "docs"]}}))
        _, cmds = self.end("?? .trail/learnings/a.md\n")
        msg = next(c[3] for c in cmds if c[1] == "commit")
        self.assertEqual(msg, "docs: Save what planning learned")
        self.assertEqual(fc_message.message_problem(msg, fc_core.commit_convention(self.proj)), "")

    def test_end_with_ignored_trail_commits_nothing(self):
        out, cmds = self.end(ignored=0)
        self.assertEqual(out, "learnings stay local: .trail is ignored")
        self.assertEqual([c[1] for c in cmds], ["check-ignore"])

    def test_end_with_no_new_learnings(self):
        out, cmds = self.end("")
        self.assertEqual(out, "no new learnings")
        self.assertNotIn("commit", [c[1] for c in cmds])

    def test_end_without_an_index_is_not_an_error(self):
        with mock.patch.object(fc_core, "sh", return_value=mock.Mock(returncode=1, stdout="")):
            self.assertEqual(g.end(self.proj, "JOB-1"), "no new learnings")

    def test_cmd_end_uses_the_feature_in_linear_json(self):
        (self.proj / "linear.json").write_text('{"feature": "JOB-1"}')
        with mock.patch.object(fc_core, "project_dir", return_value=self.proj), mock.patch.object(g, "end", return_value="no new learnings") as e, mock.patch("builtins.print") as pr:
            g.cmd_ground(mock.Mock(action="end", feature=None))
        e.assert_called_once_with(self.proj, "JOB-1")
        pr.assert_called_with("no new learnings")

if __name__ == "__main__":
    unittest.main()
