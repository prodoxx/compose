import hermetic  # first: no test sees the real home
import os, sys, time, unittest
from datetime import datetime, timezone
from pathlib import Path
os.environ["HERDR_ENV"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fc_groundlinks as gl  # noqa: E402

NOW = datetime(2026, 12, 14, tzinfo=timezone.utc).timestamp()

def item(**kw):
    base = {"kind": "issue", "id": "ENG-1", "title": "", "url": "", "state": "Todo", "state_type": "unstarted", "project": "P", "repo": None,
            "text": "", "files": [], "links": [], "labels": [], "created_at": "", "updated_at": "", "archived": False, "read_at": ""}
    return {**base, **kw}

def pr(n, title, state_type="open", **kw): return item(**{"kind": "pr", "id": f"PR#{n}", "title": title, "url": f"u/pr{n}", "state_type": state_type, **kw})

def ago(days): return datetime.fromtimestamp(NOW - days * 86400, timezone.utc).isoformat()

def why(edges, w): return [e for e in edges if e["why"] == w]

class GroundLinks(unittest.TestCase):
    def test_pr_names_issue(self):
        edges = gl.connect([item(id="JOB-12"), item(id="JOB-1"), pr(5, "JOB-12: add upload")])
        self.assertEqual(edges, [{"from": "JOB-12", "to": "PR#5", "why": "names"}])

    def test_branch_name_and_pr_links_name_issue(self):
        edges = gl.connect([item(id="JOB-7"), item(id="JOB-8"), item(kind="branch", id="job-7-upload", state_type="unmerged"), pr(2, "x", links=["JOB-8"])])
        self.assertEqual(sorted((e["from"], e["to"]) for e in edges), [("JOB-7", "job-7-upload"), ("JOB-8", "PR#2")])

    def test_id_is_a_whole_token(self):
        self.assertEqual(gl.connect([item(id="JOB-1"), pr(5, "JOB-12: add upload")]), [])

    def test_relations_dedupe_and_type(self):
        a, b = item(id="A-1", links=["A-2"], relations={"A-2": "blocks"}), item(id="A-2", links=["A-1"], relations={"A-1": "blocks"})
        self.assertEqual(gl.connect([a, b, item(id="A-3", links=["A-9"])]), [{"from": "A-1", "to": "A-2", "why": "relation:blocks"}])
        child = item(id="A-4", links=["A-1"], parent="A-1")
        self.assertEqual(gl.connect([a, child]), [{"from": "A-4", "to": "A-1", "why": "relation:parent"}])

    def test_shared_file_and_collision(self):
        p1, p2 = pr(1, "JOB-1: a", files=["src/a.ts"]), pr(2, "JOB-2: b", files=["src/a.ts", "src/b.ts"])
        edges = gl.connect([item(id="JOB-1"), item(id="JOB-2"), p1, p2])
        self.assertEqual(why(edges, "collides"), [{"from": "PR#1", "to": "PR#2", "why": "collides"}])
        edges = gl.connect([item(id="JOB-1", files=["src/a.ts"]), item(id="JOB-2", files=["src/a.ts"])])
        self.assertEqual(edges, [{"from": "JOB-1", "to": "JOB-2", "why": "files"}])

    def test_no_collision_for_same_issue_or_merged_work(self):
        same = [item(id="JOB-1"), pr(1, "JOB-1: a", files=["a"]), item(kind="branch", id="job-1-x", state_type="unmerged", files=["a"])]
        self.assertEqual(why(gl.connect(same), "collides"), [])
        merged = [item(id="JOB-1"), item(id="JOB-2"), pr(1, "JOB-1", files=["a"], state_type="merged"), pr(2, "JOB-2", files=["a"])]
        self.assertEqual(why(gl.connect(merged), "collides"), [])

    def test_live_decision_replaces_a_struck_one(self):
        old = item(id="JOB-1", text="## Decisions so far\n- ~~D1: store in S3~~\n- D2: keep it local")
        new = item(id="JOB-2", text="## Decisions so far\n- D3: store on disk, replaces D1")
        edges = gl.connect([old, new])
        self.assertEqual(why(edges, "replaces"), [{"from": "JOB-2", "to": "JOB-1", "why": "replaces"}])

    def test_merged_pr_covers_open_issue_by_name_or_files(self):
        issue4 = item(id="JOB-4", files=["a", "b"], created_at=ago(10))
        edges = gl.connect([item(id="JOB-3"), issue4, pr(9, "JOB-3", state_type="merged", files=["a", "b", "c"], updated_at=ago(2))])
        self.assertEqual(sorted(e["to"] for e in why(edges, "covers")), ["JOB-3", "JOB-4"])
        done = gl.connect([item(id="JOB-3", state_type="completed"), pr(9, "JOB-3", state_type="merged")])
        self.assertEqual(why(done, "covers"), [])

    def test_covers_by_files_needs_the_pr_to_merge_after_the_issue_was_created(self):
        def covers(created, merged_at="", updated=""):
            p = pr(9, "unrelated", state_type="merged", files=["a", "b"], merged_at=merged_at, updated_at=updated)
            return why(gl.connect([item(id="JOB-4", files=["a", "b"], created_at=created), p]), "covers")
        self.assertEqual(len(covers(ago(10), merged_at=ago(2))), 1)
        self.assertEqual(covers(ago(2), merged_at=ago(10)), [])
        self.assertEqual(len(covers(ago(10), updated=ago(2))), 1)  # no merged_at: updated_at stands in
        self.assertEqual(covers(ago(2), merged_at=ago(10), updated=ago(1)), [])  # merged_at wins over updated_at
        self.assertEqual(covers(""), [])
        self.assertEqual(covers(ago(10)), [])

    def test_covers_by_files_needs_two_shared_files(self):
        one = item(id="JOB-4", files=["package.json"], created_at=ago(10))
        p = pr(9, "unrelated", state_type="merged", files=["package.json", "x"], updated_at=ago(2))
        self.assertEqual(why(gl.connect([one, p]), "covers"), [])
        named = pr(9, "JOB-4", state_type="merged", files=["x"], updated_at=ago(20))
        self.assertEqual(len(why(gl.connect([one, named]), "covers")), 1)  # naming the id needs neither guard

    def test_findings_follow_the_edges_passed_in(self):
        items = [item(id="JOB-1"), item(id="JOB-2"), pr(1, "JOB-1", files=["a"]), pr(2, "JOB-2", files=["a"])]
        self.assertEqual(gl.findings(items, [], NOW), [])
        old, new = item(id="JOB-1", text="## Decisions so far\n- ~~D1: x~~"), item(id="JOB-2", text="## Decisions so far\n- D2: y, replaces D1")
        live = item(id="JOB-3", text="## Decisions so far\n- D1: x")
        self.assertEqual(gl.findings([old, new, live], [], NOW), [])

    def test_a_big_project_still_builds(self):
        items = [item(id=f"JOB-{n}", url=f"u/{n}", files=[f"src/{n % 50}/f{n}.ts"], text="## Decisions so far\n" + "\n".join(f"- D{k}: pick {n} {k}" for k in range(3))) for n in range(600)]
        items += [pr(n, f"JOB-{n}: work", files=[f"src/{n % 50}/f{n}.ts", "src/shared.ts"] if n % 7 == 0 else [f"src/{n % 50}/f{n}.ts"]) for n in range(400)]
        t = time.time()
        edges = gl.connect(items)
        gl.findings(items, edges, NOW)
        self.assertLess(time.time() - t, 2)
        self.assertTrue(why(edges, "collides"))

    def test_stale_when_merged_pr_covers_it(self):
        items = [item(id="JOB-3", url="u/3"), pr(9, "JOB-3: ship it", state_type="merged")]
        f = gl.findings(items, gl.connect(items), NOW)
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["kind"], f[0]["subject"]), ("stale", "JOB-3"))
        self.assertIn("PR#9 merged", f[0]["evidence"])
        self.assertTrue(f[0]["recommendation"].startswith("Cancel"))
        self.assertEqual(f[0]["links"], ["u/3", "u/pr9"])

    def test_stale_when_in_progress_and_quiet(self):
        def run(days, extra=()):
            items = [item(id="JOB-4", state="In Progress", state_type="started", updated_at=ago(days)), *extra]
            return gl.findings(items, gl.connect(items), NOW)
        f = run(15)
        self.assertEqual([(x["kind"], x["subject"]) for x in f], [("stale", "JOB-4")])
        self.assertEqual(run(13), [])
        self.assertEqual(run(15, [pr(3, "JOB-4: wip")]), [])
        self.assertEqual(gl.findings([item(id="JOB-5", state="Todo", updated_at=ago(60))], [], NOW), [])

    def test_stale_when_parent_canceled(self):
        items = [item(id="JOB-1", url="u/1", state="Canceled", state_type="canceled"), item(id="JOB-2", parent="JOB-1", links=["JOB-1"])]
        f = gl.findings(items, gl.connect(items), NOW)
        self.assertEqual([(x["kind"], x["subject"]) for x in f], [("stale", "JOB-2")])
        self.assertTrue(any("JOB-1" in e for e in f[0]["evidence"]))

    def test_conflict_on_collision_and_contradicting_decisions(self):
        items = [item(id="JOB-1"), item(id="JOB-2"), pr(1, "JOB-1", files=["src/a.ts"], url="u/p1"), pr(2, "JOB-2", files=["src/a.ts"], url="u/p2")]
        f = gl.findings(items, gl.connect(items), NOW)
        self.assertEqual([x["kind"] for x in f], ["conflict"])
        self.assertEqual(f[0]["links"], ["u/p1", "u/p2"])
        self.assertTrue(any("src/a.ts" in e for e in f[0]["evidence"]))
        a = item(id="JOB-1", text="## Decisions so far\n- D1: use the cache")
        b = item(id="JOB-2", text="## Decisions so far\n- D1: skip the cache")
        self.assertEqual(gl.findings([a, b], gl.connect([a, b]), NOW), [])

    def test_conflict_when_replaced_decision_is_still_live(self):
        old = item(id="JOB-1", text="## Decisions so far\n- ~~D1: store in S3~~")
        new = item(id="JOB-2", text="## Decisions so far\n- D3: store on disk, replaces D1")
        live = item(id="JOB-5", text="## Decisions so far\n- D1: store in S3")
        f = gl.findings([old, new, live], gl.connect([old, new, live]), NOW)
        self.assertEqual([x["kind"] for x in f], ["conflict"])
        self.assertIn("JOB-5", f[0]["evidence"][0] + f[0]["evidence"][-1])
        self.assertEqual(sorted(f[0]["ids"]), ["JOB-1", "JOB-2", "JOB-5"])
        self.assertEqual(gl.findings([old, new], gl.connect([old, new]), NOW), [])

if __name__ == "__main__": unittest.main()
