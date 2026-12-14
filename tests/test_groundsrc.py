import hermetic  # first: no test sees the real home
import json, os, subprocess, sys, unittest
from pathlib import Path
from unittest import mock
os.environ["HERDR_ENV"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fc_core, fc_linear, fc_groundsrc as gs  # noqa: E402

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

    def test_branches_skip_merged_and_read_files(self):
        def sh(cmd, cwd, timeout=None, check=True, env=None):
            if cmd[1] == "for-each-ref": return done("refs/heads/main\td\nrefs/heads/f\t2026-02-01\nrefs/remotes/origin/f\t2026-02-01\nrefs/remotes/origin/old\td\nrefs/remotes/origin/HEAD\td\n")
            if cmd[1] == "merge-base": return done(rc=0 if cmd[3].endswith("old") else 1)
            return done("a.py\nb.py\n")
        with mock.patch.object(fc_core, "sh", side_effect=sh):
            got = gs.branches("/r", "main")
        self.assertEqual([(b["id"], b["files"], b["state_type"]) for b in got], [("f", ["a.py", "b.py"], "unmerged")])

    def test_gather_survives_a_failing_source(self):
        def gql(q, v): return {"issues": page([node()])}
        with mock.patch.object(fc_linear, "linear_gql", side_effect=lambda q, v: {"project": {"documents": page([])}} if "documents" in q else gql(q, v)), \
             mock.patch.object(fc_core, "sh", side_effect=OSError("no gh")):
            items, failures = gs.gather("P", {"owner/name": None}, "main", [], set())
        self.assertEqual(failures, ["github owner/name: no gh"])
        self.assertEqual([i["id"] for i in items], ["JOB-3"])

    def test_repo_not_on_this_machine_has_no_branches(self):
        with mock.patch.object(fc_linear, "linear_gql", side_effect=lambda q, v: {"project": {"documents": page([])}} if "documents" in q else {"issues": page([])}), \
             mock.patch.object(fc_core, "sh", return_value=done("[]")) as sh:
            items, failures = gs.gather("P", {"o/r": None}, "main", [], set())
        self.assertEqual((items, failures), ([], []))
        self.assertTrue(all(c[0][0][0] == "gh" for c in sh.call_args_list))

    def test_gather_reads_other_project_links_of_the_tree(self):
        far = node("FAR-1", project={"id": "Q"}, parent=None, relations={"nodes": []})
        def gql(q, v):
            if "documents" in q: return {"project": {"documents": page([])}}
            if "issues(" in q: return {"issues": page([node()])}
            return {"issue": far}
        with mock.patch.object(fc_linear, "linear_gql", side_effect=gql):
            items, failures = gs.gather("P", {}, "main", [], {"JOB-3"})
        self.assertEqual([i["id"] for i in items], ["JOB-3", "FAR-1", "FAR-1"])  # JOB-1 and JOB-2 are read, the stub answers both
        self.assertEqual(failures, [])

if __name__ == "__main__":
    unittest.main()
