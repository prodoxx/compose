import hermetic  # first: no test sees the real home
import os, sys, unittest
from pathlib import Path
os.environ["HERDR_ENV"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import fc_groundfilter as gf  # noqa: E402

def item(**kw):
    base = {"kind": "issue", "id": "ENG-1", "title": "", "url": "", "state": "Todo", "state_type": "unstarted", "project": "P", "repo": None,
            "text": "", "files": [], "links": [], "labels": [], "created_at": "", "updated_at": "", "archived": False, "read_at": ""}
    return {**base, **kw}

class GroundFilter(unittest.TestCase):
    def test_key_terms_come_from_title_intent_and_criteria(self):
        f = {"title": "Resume picker: upload a new resume", "description": "## Intent\nPick a resume.\n## Acceptance criteria\n- AC1: Given a file, When uploaded, Then it is the default"}
        t = gf.key_terms(f)
        for w in ("resume", "picker", "upload", "default"): self.assertIn(w, t)
        for w in ("the", "a", "given", "then", "ac1"): self.assertNotIn(w, t)
        self.assertEqual(len(t), len(set(t)))

    def test_key_terms_with_no_intent_use_the_title(self):
        self.assertEqual(gf.key_terms({"title": "Export to CSV", "description": ""}), ["export", "csv"])

    def test_always_out(self):
        self.assertEqual(gf.always_out(item(state_type="canceled", state="Canceled")), "canceled")
        self.assertEqual(gf.always_out(item(labels=["Duplicate"])), "duplicate")
        self.assertEqual(gf.always_out(item(state="Duplicate", state_type="canceled")), "duplicate")
        self.assertEqual(gf.always_out(item(archived=True)), "archived")
        self.assertEqual(gf.always_out(item(kind="pr", state_type="closed")), "closed unmerged")
        self.assertEqual(gf.always_out(item(kind="branch", state_type="merged")), "merged branch")
        self.assertEqual(gf.always_out(item()), "")
        self.assertEqual(gf.always_out(item(state="Done", state_type="completed")), "")
        self.assertEqual(gf.always_out(item(kind="pr", state_type="merged")), "")

    def test_relevant_reasons(self):
        args = ({"ENG-9"}, {"a.py"}, ["resume"], {"ENG-5"})
        self.assertEqual(gf.relevant(item(links=["ENG-9"]), *args), "linked")
        self.assertEqual(gf.relevant(item(files=["a.py"]), *args), "files")
        self.assertEqual(gf.relevant(item(title="Resume bug"), *args), "terms")
        self.assertEqual(gf.relevant(item(text="fix the RESUME page"), *args), "terms")
        self.assertEqual(gf.relevant(item(text="resumed later"), *args), "")
        self.assertEqual(gf.relevant(item(kind="pr", links=["ENG-5"]), *args), "names kept issue")
        self.assertEqual(gf.relevant(item(kind="pr", title="resume"), *args), "")
        self.assertEqual(gf.relevant(item(kind="doc", title="ENG-5 notes"), *args), "linked")
        self.assertEqual(gf.relevant(item(kind="doc", title="ENG-5: notes"), *args), "linked")
        self.assertEqual(gf.relevant(item(kind="doc", title="ENG-50 notes"), *args), "")  # ENG-5 is not a prefix match of ENG-50
        self.assertEqual(gf.relevant(item(kind="doc", title="PRD"), *args), "linked")
        self.assertEqual(gf.relevant(item(kind="doc", title="Q3 delivery plan"), *args), "linked")
        self.assertEqual(gf.relevant(item(kind="doc", title="Resume notes"), *args), "terms")
        self.assertEqual(gf.relevant(item(title="Billing"), *args), "")

    def test_other_project_issue_needs_link_or_files(self):
        kept, out = gf.split([item(id="ENG-2", title="Resume x", project="Other"), item(id="ENG-3", title="Resume y", project="Other", files=["a.py"])],
                             set(), {"a.py"}, ["resume"], "P")
        self.assertEqual([i["id"] for i in kept], ["ENG-3"])
        self.assertEqual(out, [{"id": "ENG-2", "kind": "issue", "why": "other project, no link or shared file"}])

    def test_split_keeps_done_and_logs_left_out(self):
        items = [item(id="ENG-2", title="Resume", state="Done", state_type="completed"), item(id="ENG-3", title="Resume", state_type="canceled"),
                 item(id="PR-1", kind="pr", links=["ENG-2"]), item(id="x", title="Billing")]
        kept, out = gf.split(items, set(), set(), ["resume"], "P")
        self.assertEqual([i["id"] for i in kept], ["ENG-2", "PR-1"])
        self.assertEqual(out, [{"id": "ENG-3", "kind": "issue", "why": "canceled"}, {"id": "x", "kind": "issue", "why": "not relevant"}])

    def test_struck_line_kept_only_when_a_live_line_names_it(self):
        t = "## Decisions so far\n- ~~D1: use A~~\n- D2: use B, replaces D1\n"
        live = gf.live_decisions(t)
        self.assertEqual(live, ["D2: use B, replaces D1"])
        self.assertEqual(gf.struck_named(t, live), ["D1: use A"])
        t2 = "## Decisions so far\n- ~~D1: use A~~\n- D2: use B\n"
        self.assertEqual(gf.struck_named(t2, gf.live_decisions(t2)), [])

if __name__ == "__main__":
    unittest.main()
