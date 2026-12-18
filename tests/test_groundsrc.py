import hermetic  # first: no test sees the real home
import json, os, subprocess, sys, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fc_core, fc_linear, fc_worktree, fc_groundsrc as gs  # noqa: E402

def node(ident="JOB-3", **kw):
    base = {"identifier": ident, "title": "T", "description": "Edit `src/a.ts` and `docs/x.md`, see `foo` and `https://x.io/a.b`", "url": "u", "archivedAt": "2026-01-01T00:00:00Z",
            "createdAt": "c", "updatedAt": "up", "state": {"name": "Todo", "type": "unstarted"}, "labels": {"nodes": [{"name": "Bug"}]}, "parent": {"identifier": "JOB-1"},
            "project": {"id": "P"}, "relations": {"nodes": [{"type": "blocks", "relatedIssue": {"identifier": "JOB-2"}}]}}
    return {**base, **kw}

def page(nodes): return {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}

def done(out="", rc=0): return subprocess.CompletedProcess([], rc, out, "")

def pr(n, state="OPEN", merged=None): return {"number": n, "title": "t", "body": "b", "headRefName": "h", "state": state, "files": [{"path": "a.py"}], "url": "u", "createdAt": "c", "updatedAt": "u", "mergedAt": merged}

class GroundSrc(unittest.TestCase):
    def test_project_issues_maps_fields(self):
        with mock.patch.object(fc_linear, "linear_gql", return_value={"issues": page([node()])}):
            [i] = gs.project_issues("P")
        self.assertEqual(i["links"], ["JOB-1", "JOB-2"])
        self.assertEqual((i["parent"], i["relations"]), ("JOB-1", {"JOB-2": "blocks"}))
        self.assertEqual(i["files"], ["src/a.ts", "docs/x.md"])
        self.assertTrue(i["archived"])
        self.assertEqual((i["kind"], i["state_type"], i["labels"], i["project"]), ("issue", "unstarted", ["Bug"], "P"))

    def test_issue_item_maps_one_and_none_when_missing(self):
        with mock.patch.object(fc_linear, "linear_gql", return_value={"issue": node("JOB-9")}) as g:
            self.assertEqual(gs.issue_item("JOB-9")["id"], "JOB-9")
        self.assertEqual(g.call_args[0][1], {"id": "JOB-9"})
        with mock.patch.object(fc_linear, "linear_gql", return_value={"issue": None}):
            self.assertIsNone(gs.issue_item("JOB-9"))

    def test_linked_issues_keep_only_other_projects(self):
        by = {"JOB-8": node("JOB-8"), "JOB-9": node("JOB-9", project={"id": "Q"})}
        with mock.patch.object(fc_linear, "linear_gql", side_effect=lambda q, v: {"issue": by[v["id"]]}):
            self.assertEqual([i["id"] for i in gs.linked_issues({"JOB-8", "JOB-9"}, "P")], ["JOB-9"])

    def test_documents_add_workspace_title_matches(self):
        proj = {"id": "d1", "title": "PRD", "content": "see JOB-4", "project": {"id": "P"}}
        hit, miss = {"id": "d2", "title": "Resume notes"}, {"id": "d3", "title": "Other"}
        def gql(q, v):
            if "searchDocuments" in q: return {"searchDocuments": {"nodes": [hit, miss]}}
            return {"project": {"documents": page([proj])}}
        with mock.patch.object(fc_linear, "linear_gql", side_effect=gql):
            docs = gs.documents("P", ["resume"])
        self.assertEqual([d["id"] for d in docs], ["d1", "d2"])
        self.assertEqual(docs[0]["links"], ["JOB-4"])

    def test_pull_requests_for_a_repo_not_checked_out_use_repo_flag(self):
        with mock.patch.object(fc_core, "sh", return_value=done("[]")) as sh:
            gs.pull_requests("owner/name", None, "2026-01-01")
        cmd = sh.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--repo") + 1], "owner/name")
        self.assertEqual(sh.call_args.kwargs["timeout"], 60)
        with mock.patch.object(fc_core, "sh", return_value=done("[]")) as sh:
            gs.pull_requests("owner/name", "/r", "2026-01-01")
        self.assertNotIn("--repo", sh.call_args[0][0])

    def test_pull_requests_drop_old_merged(self):
        out = json.dumps([pr(1, "MERGED", "2025-01-01T00:00:00Z"), pr(2, "MERGED", "2026-06-01T00:00:00Z"), pr(3)])
        with mock.patch.object(fc_core, "sh", return_value=done(out)):
            got = gs.pull_requests("o/r", None, "2026-01-01T00:00:00Z")
        self.assertEqual([(p["id"], p["state_type"]) for p in got], [("PR#2", "merged"), ("PR#3", "open")])
        self.assertEqual((got[0]["merged_at"], got[0]["files"], got[0]["repo"]), ("2026-06-01T00:00:00Z", ["a.py"], "o/r"))

    def test_pull_request_reads_one_by_number(self):
        with mock.patch.object(fc_core, "sh", return_value=done(json.dumps(pr(7, "MERGED", "2020-01-01T00:00:00Z")))) as sh:
            got = gs.pull_request("o/r", None, 7)
        self.assertEqual((got["id"], got["state_type"], got["repo"]), ("PR#7", "merged", "o/r"))
        self.assertEqual(sh.call_args[0][0][:4], ["gh", "pr", "view", "7"])
        self.assertIn("--repo", sh.call_args[0][0])

    def test_branches_skip_merged_and_read_files(self):
        def sh(cmd, cwd, timeout=None, check=True, env=None):
            if "--merged" in cmd: return done("refs/heads/main\nrefs/remotes/origin/old\n")
            if cmd[1] == "for-each-ref": return done("refs/heads/main\td\nrefs/heads/f\t2026-02-01\nrefs/remotes/origin/f\t2026-02-01\nrefs/remotes/origin/old\td\nrefs/remotes/origin/HEAD\td\n")
            if cmd[1] == "merge-base": return done("abc\n")
            return done("a.py\nb.py\n")
        with mock.patch.object(fc_core, "sh", side_effect=sh):
            got = gs.branches("/r", "main")
        self.assertEqual([(b["id"], b["files"], b["state_type"]) for b in got], [("f", ["a.py", "b.py"], "unmerged")])

    def test_trunk_is_the_default_branch_else_the_remote_head(self):
        with mock.patch.object(fc_worktree, "default_branch", return_value="master"):
            self.assertEqual(gs.trunk("/r"), "master")
        with mock.patch.object(fc_worktree, "default_branch", return_value=None), mock.patch.object(fc_core, "sh", return_value=done("origin/testing\n")):
            self.assertEqual(gs.trunk("/r"), "origin/testing")
        with mock.patch.object(fc_worktree, "default_branch", return_value=None), mock.patch.object(fc_core, "sh", return_value=done(rc=1)):
            self.assertIsNone(gs.trunk("/r"))

    def test_a_bad_branch_is_skipped_and_counted_once(self):
        def sh(cmd, cwd, timeout=None, check=True, env=None):
            if "--merged" in cmd: return done()
            if cmd[1] == "for-each-ref": return done("refs/heads/a\td\nrefs/heads/b\td\nrefs/heads/c\td\nrefs/remotes/origin/testing\td\n")
            if cmd[1] == "merge-base": return done("abc\n")
            if cmd[-1].endswith(("/a", "/b")): raise RuntimeError(f"{cmd}\n\nfatal: ambiguous argument 'x'\nUse '--' to separate paths")
            return done("x.py\n")
        errs = []
        with mock.patch.object(fc_core, "sh", side_effect=sh):
            self.assertEqual([b["id"] for b in gs.branches("/r", "origin/testing", errs)], ["c"])
            with self.assertRaises(RuntimeError): gs.branches("/r", "origin/testing")
        self.assertEqual(errs, ["skipped 2 branches: Use '--' to separate paths"])  # git's last line, not the command

    def test_a_branch_with_no_merge_base_is_left_out_quietly(self):
        def sh(cmd, cwd, timeout=None, check=True, env=None):
            if "--merged" in cmd: return done()
            if cmd[1] == "for-each-ref": return done("refs/remotes/origin/far\td\nrefs/heads/c\td\n")
            if cmd[1] == "merge-base": return done(rc=1 if cmd[-1].endswith("far") else 0)
            if cmd[-1].endswith("far"): raise RuntimeError("fatal: no merge base")
            return done("x.py\n")
        errs = []
        with mock.patch.object(fc_core, "sh", side_effect=sh):
            got = gs.branches("/r", "main", errs)
        self.assertEqual([(b["id"], b["state_type"], b["files"]) for b in got], [("far", "unrelated", []), ("c", "unmerged", ["x.py"])])
        self.assertEqual(errs, [])

    def test_a_merge_base_error_is_a_branch_failure_not_unrelated(self):
        def sh(cmd, cwd, timeout=None, check=True, env=None):
            if "--merged" in cmd: return done()
            if cmd[1] == "for-each-ref": return done("refs/heads/bad\td\nrefs/heads/c\td\n")
            if cmd[1] == "merge-base" and cmd[-1].endswith("bad"):
                return subprocess.CompletedProcess([], 128, "", "fatal: Not a valid object name refs/heads/bad\n")
            if cmd[1] == "merge-base": return done("abc\n")
            return done("x.py\n")
        errs = []
        with mock.patch.object(fc_core, "sh", side_effect=sh):
            self.assertEqual([b["id"] for b in gs.branches("/r", "main", errs)], ["c"])
        self.assertEqual(errs, ["skipped 1 branch: fatal: Not a valid object name refs/heads/bad"])

    def test_a_slow_branch_read_stops_at_the_limit_and_says_what_it_left(self):
        # #614: 1,928 branches took minutes in silence; the loop now has a limit and names what it did not read
        def sh(cmd, cwd, timeout=None, check=True, env=None):
            if "--merged" in cmd: return done()
            if cmd[1] == "for-each-ref": return done("".join(f"refs/heads/b{i}\td\n" for i in range(5)))
            if cmd[1] == "merge-base": return done("abc\n")
            return done("x.py\n")
        errs = []
        with mock.patch.object(fc_core, "sh", side_effect=sh), mock.patch.object(gs.time, "monotonic", side_effect=[0, 0, 0, 999, 999, 999]):
            self.assertEqual([b["id"] for b in gs.branches("/r", "main", errs)], ["b0", "b1"])
        self.assertEqual(errs, [f"stopped after 2 of 5 unmerged branches: the {gs.BRANCH_SECONDS} s limit"])

    def test_gather_reads_each_repos_branches_against_its_own_trunk(self):
        trunks, seen = {"/a": "main", "/b": "origin/testing"}, []
        def branches(path, trunk, errors=None):
            seen.append((path, trunk))
            if path == "/b": errors.append("skipped 1 branch: bad ref")
            return []
        with mock.patch.object(fc_linear, "linear_gql", side_effect=lambda q, v: {"project": {"documents": page([])}} if "documents" in q else {"issues": page([])}), \
             mock.patch.object(fc_core, "sh", return_value=done("[]")), mock.patch.object(gs, "trunk", side_effect=trunks.get), mock.patch.object(gs, "branches", side_effect=branches):
            _, failures = gs.gather("P", {"o/a": "/a", "o/b": "/b", "o/c": "/c"}, lambda issues: [], set())
        self.assertEqual(seen, [("/a", "main"), ("/b", "origin/testing")])
        self.assertEqual(failures, ["git o/b: skipped 1 branch: bad ref", "git o/c: no trunk branch (origin HEAD, main or master)"])

    def test_documents_keep_project_docs_when_a_search_fails(self):
        def gql(q, v):
            if "searchDocuments" in q: raise RuntimeError("boom")
            return {"project": {"documents": page([{"id": "d1", "title": "PRD"}])}}
        errs = []
        with mock.patch.object(fc_linear, "linear_gql", side_effect=gql):
            self.assertEqual([d["id"] for d in gs.documents("P", ["a", "b"], errs)], ["d1"])
            with self.assertRaises(RuntimeError): gs.documents("P", ["a"])
        self.assertEqual(errs, ["search a: boom", "search b: boom"])

    def test_linked_issues_keep_the_rest_when_one_fails(self):
        def gql(q, v):
            if v["id"] == "JOB-8": raise RuntimeError("boom")
            return {"issue": node(v["id"], project={"id": "Q"})}
        errs = []
        with mock.patch.object(fc_linear, "linear_gql", side_effect=gql):
            self.assertEqual([i["id"] for i in gs.linked_issues({"JOB-8", "JOB-9"}, "P", errs)], ["JOB-9"])
        self.assertEqual(errs, ["JOB-8: boom"])

    def test_gather_reports_isolated_failures_and_keeps_the_rest(self):
        def gql(q, v):
            if "searchDocuments" in q: raise RuntimeError("down")
            if "documents" in q: return {"project": {"documents": page([{"id": "d1", "title": "PRD"}])}}
            if "issues(" in q: return {"issues": page([node()])}
            raise RuntimeError("gone")
        with mock.patch.object(fc_linear, "linear_gql", side_effect=gql):
            items, failures = gs.gather("P", {}, lambda issues: ["x"], {"JOB-3"})
        self.assertEqual([i["id"] for i in items], ["JOB-3", "d1"])
        self.assertEqual(failures, ["linear linked issues: JOB-1: gone", "linear linked issues: JOB-2: gone", "linear documents: search x: down"])

    def test_gather_searches_documents_with_terms_cut_by_the_issues_read(self):
        def gql(q, v):
            if "searchDocuments" in q: return {"searchDocuments": {"nodes": []}}
            if "documents" in q: return {"project": {"documents": page([])}}
            return {"issues": page([node(), node("JOB-4")])}
        with mock.patch.object(fc_linear, "linear_gql", side_effect=gql), mock.patch.object(gs, "documents", return_value=[]) as docs:
            gs.gather("P", {}, lambda issues: [f"n{len(issues)}"], set())
        self.assertEqual(docs.call_args[0][1], ["n2"])

    def test_gather_reads_merged_prs_back_to_the_oldest_open_issue(self):
        old = node("JOB-3", createdAt="2026-03-01T00:00:00Z", archivedAt=None)
        older_done = node("JOB-4", createdAt="2020-01-01T00:00:00Z", archivedAt=None, state={"name": "Done", "type": "completed"})
        older_arch = node("JOB-5", createdAt="2020-01-01T00:00:00Z")
        prs = json.dumps([pr(1, "MERGED", "2026-02-01T00:00:00Z"), pr(2, "MERGED", "2026-04-01T00:00:00Z")])
        def gql(q, v):
            if "documents" in q: return {"project": {"documents": page([])}}
            return {"issues": page([old, older_done, older_arch])}
        with mock.patch.object(fc_linear, "linear_gql", side_effect=gql), mock.patch.object(fc_core, "sh", return_value=done(prs)):
            items, _ = gs.gather("P", {"o/r": None}, lambda issues: [], set())
        self.assertEqual([i["id"] for i in items if i["kind"] == "pr"], ["PR#2"])

    def test_branches_keep_an_unmerged_remote_hidden_by_a_merged_local(self):
        def sh(cmd, cwd, timeout=None, check=True, env=None):
            if "--merged" in cmd: return done("refs/heads/f\n")
            if cmd[1] == "for-each-ref": return done("refs/heads/f\td\nrefs/remotes/origin/f\td\n")
            if cmd[1] == "merge-base": return done("abc\n")
            return done("a.py\n")
        with mock.patch.object(fc_core, "sh", side_effect=sh):
            self.assertEqual([b["id"] for b in gs.branches("/r", "main")], ["f"])

    def test_gather_survives_a_failing_source(self):
        def gql(q, v): return {"issues": page([node()])}
        with mock.patch.object(fc_linear, "linear_gql", side_effect=lambda q, v: {"project": {"documents": page([])}} if "documents" in q else gql(q, v)), \
             mock.patch.object(fc_core, "sh", side_effect=OSError("no gh")):
            items, failures = gs.gather("P", {"owner/name": None}, lambda issues: [], set())
        self.assertEqual(failures, ["github owner/name: no gh"])
        self.assertEqual([i["id"] for i in items], ["JOB-3"])

    def test_repo_not_on_this_machine_has_no_branches(self):
        with mock.patch.object(fc_linear, "linear_gql", side_effect=lambda q, v: {"project": {"documents": page([])}} if "documents" in q else {"issues": page([])}), \
             mock.patch.object(fc_core, "sh", return_value=done("[]")) as sh:
            items, failures = gs.gather("P", {"o/r": None}, lambda issues: [], set())
        self.assertEqual((items, failures), ([], []))
        self.assertTrue(all(c[0][0][0] == "gh" for c in sh.call_args_list))

    def test_gather_reads_other_project_links_of_the_tree(self):
        far = node("FAR-1", project={"id": "Q"}, parent=None, relations={"nodes": []})
        def gql(q, v):
            if "documents" in q: return {"project": {"documents": page([])}}
            if "issues(" in q: return {"issues": page([node()])}
            return {"issue": far}
        with mock.patch.object(fc_linear, "linear_gql", side_effect=gql):
            items, failures = gs.gather("P", {}, lambda issues: [], {"JOB-3"})
        self.assertEqual([i["id"] for i in items], ["JOB-3", "FAR-1", "FAR-1"])  # JOB-1 and JOB-2 are read, the stub answers both
        self.assertEqual(failures, [])

if __name__ == "__main__":
    unittest.main()
