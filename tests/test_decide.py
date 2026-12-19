import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, re, sys, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)

MAP = """## Destination

A shop.

## Decisions so far

- Q0: Stripe (product owner, 2026-10-20; said: "stripe")
- Q3: dark theme (yolo recommendation, unconfirmed, 2026-10-21)
- D4: one store (product owner, 2026-10-20; said: "one")

## Not yet specified

- Q1: Which auth? - Recommendation: Clerk - every screen signs in
- Q2: Which database? - Recommendation: SQLite - hosting hangs on it

## Out of scope

- payments v2
"""
OLD_CARDS = """## Decisions so far

- Q0: Stripe (product owner, 2026-10-20; said: "stripe")

## Not yet specified

Q1. Which auth?
Why: every screen signs in.
A. Clerk - affects: billing, vendor
B. Own JWT - affects: two tasks of work
Recommendation: A - less to build

Q2. Database?
A. Postgres - affects: hosting
B. SQLite - affects: deploy only
Recommendation: B

## Out of scope

- payments v2
"""
TODAY = time.strftime("%Y-%m-%d")


class FakeLinear:
    """Linear as two calls use it: a read of the map and a description write."""
    def __init__(self, body):
        self.body = body
        self.writes = []
        self.children = []

    def gql(self, query, variables):
        if "issueUpdate" in query:
            self.writes.append(variables["in"]["description"])
            self.body = variables["in"]["description"]
            return {"issueUpdate": {"success": True}}
        if "children" in query:
            return {"issue": {"children": {"nodes": self.children, "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
        return {"issue": {"id": "uuid-1", "identifier": "NEB-1", "description": self.body}}


class Decide(unittest.TestCase):
    def setUp(self):
        self.proj = Path(tempfile.mkdtemp()) / ".compose" / "shop"
        (self.proj / "results").mkdir(parents=True)
        (self.proj / "linear.json").write_text(json.dumps({"feature": "NEB-1"}))
        self.linear = FakeLinear(MAP)

    def run_cmd(self, fn, *answers, quote=None, accept_all=False, issue=None, change=None, new=None, replaces=None, closes=None, drop=None, ruling=False, retract=None, reason=None):
        out = io.StringIO()
        a = SimpleNamespace(repo=".", project="shop", answers=list(answers), quote=quote, accept_all=accept_all, issue=issue, change=change,
                            new=new or [], replaces=replaces, closes=closes or [], drop=drop or [], ruling=ruling, retract=retract, reason=reason)
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_linear, "linear_gql", self.linear.gql), \
                mock.patch.object(fc.fc_linear_cmd, "SETTLE_SECONDS", 0), contextlib.redirect_stdout(out):
            fn(a)
        return out.getvalue()

    def decide(self, *answers, **kw):
        return self.run_cmd(fc.fc_decide.cmd_decide, *answers, **kw)

    def decisions(self):
        return self.run_cmd(fc.fc_decide.cmd_decisions)

    def test_the_decisions_page_shows_open_questions_with_their_recommendations_then_the_decisions_to_confirm(self):
        (self.proj / "results" / "asked.json").write_text(json.dumps({"manager@/NEB-1/Q1": {"at": "2026-10-24 09:00:00"}}))
        out = self.decisions()
        self.assertIn("shop: 2 open question(s) on NEB-1, 1 decision(s) to confirm", out)
        self.assertIn("ask the product owner one question at a time as superpowers:brainstorming's The Conversation says", out.splitlines()[1])
        self.assertIn("Q1: Which auth?  (asked 2026-10-24 09:00:00)\n   Recommendation: Clerk\n   Why: every screen signs in", out)
        self.assertIn("Q2: Which database?  (not asked yet)", out)
        self.assertIn("Decisions to confirm (1):\n- Q3: dark theme (yolo recommendation, unconfirmed, 2026-10-21)", out)
        self.assertNotIn("Q0: Stripe", out)
        self.assertNotIn("affects", out)
        self.assertIn('compose decide --project shop --new "<decision>" --quote "<their words>" --closes <id>', out)
        self.assertIn("--drop <id>", out)
        self.assertIn("--accept-all", out)
        self.assertEqual(self.linear.writes, [])

    def test_the_page_names_a_question_without_a_recommendation(self):
        self.linear.body = "## Not yet specified\n- Q5: Colors?\n"
        self.assertIn("Q5: Colors?  (not asked yet)\n   Recommendation: (none)", self.decisions())

    def test_the_page_reads_an_old_card_as_its_question_and_recommended_option(self):
        self.linear.body = OLD_CARDS
        out = self.decisions()
        self.assertIn("Q1: Which auth?  (not asked yet)\n   Recommendation: A. Clerk\n   Why: every screen signs in.", out)
        self.assertIn("Q2: Database?  (not asked yet)\n   Recommendation: B. SQLite", out)
        self.assertNotIn("Own JWT", out)

    def test_an_empty_page_says_nothing_is_open(self):
        self.linear.body = "## Not yet specified\n\n## Out of scope\n"
        self.assertIn("no open questions: Not yet specified is empty", self.decisions())
        self.assertNotIn("brainstorming style", self.decisions())

    def test_an_approval_takes_the_placeholder_off_the_ticket_and_any_other_decision_leaves_it(self):
        # a story went to In Review still opening with "Not shaped yet. Needs a deep dive.": nobody came back to remove the line
        placeheld = ('Not shaped yet. Needs a deep dive.\nWhy the shop.\n\n## Tech doc\n\nhttps://linear.app/d/1\n\n## Decisions so far\n\n'
                     '- D1: one store (product owner, 2026-10-20; said: "one")\n')
        self.linear.body = placeheld
        self.decide(new=["two stores"], quote="two")
        self.assertTrue(self.linear.body.startswith("Not shaped yet. Needs a deep dive.\n"))  # still being shaped: the line is true
        out = self.decide(new=["the tech doc on NEB-1 is approved"], quote="approved")
        self.assertTrue(self.linear.body.startswith("Why the shop.\n"), self.linear.body[:60])
        self.assertIn("- D3: the tech doc on NEB-1 is approved (product owner,", self.linear.body)
        self.assertIn('removed "Not shaped yet" from NEB-1: it is shaped', out)

    def test_a_decision_on_an_issue_with_a_tech_doc_says_to_reread_the_doc(self):
        # a change of course removed the token expiry, and the tech doc went on describing it
        self.assertNotIn("has a tech doc", self.decide(new=["two stores"], quote="two"))  # the map links none
        self.linear.body = MAP + "\n## Tech doc\n\nhttps://linear.app/d/1\n"
        out = self.decide(new=["three stores"], quote="three")
        self.assertIn("NEB-1 has a tech doc, and D5 may have outdated it: reread it now", out)
        self.assertNotIn("has a tech doc", self.decide(new=["the tech doc on NEB-1 stands after D5"], ruling=True))  # the line that answers the note

    def test_a_decision_is_recorded_only_with_the_product_owners_words(self):
        with self.assertRaises(SystemExit) as e:
            self.decide(new=["Clerk"], closes=["Q1"])
        self.assertIn("recorded only with the product owner's words", str(e.exception.code))
        self.assertIn("--quote", str(e.exception.code))
        self.assertEqual(self.linear.writes, [])

    def test_an_answer_closes_its_question_into_the_next_d_line_and_names_what_is_left(self):
        out = self.decide(new=["Clerk, it is the least to build"], closes=["Q1"], quote='Clerk, "less to build" wins')
        body = self.linear.body
        self.assertIn(f'- D5: Clerk, it is the least to build (closes Q1) (product owner, {TODAY}; said: "Clerk, \'less to build\' wins")', body)
        self.assertNotIn("Which auth?", body)
        self.assertIn("## Not yet specified\n\n- Q2: Which database?", body)
        self.assertIn("recorded on NEB-1: D5: Clerk", out)
        self.assertIn("open questions on NEB-1 (1):\n- Q2: Which database?", out)
        self.assertIn("tell the team lead: compose crew prompt --project shop --role orchestrator", out)
        self.assertNotIn("\u2014", body + out)

    def test_one_answer_may_close_several_questions_and_the_last_leaves_none_open(self):
        out = self.decide(new=["Clerk on SQLite"], closes=["Q1", "Q2"], quote="clerk and sqlite")
        self.assertIn("- D5: Clerk on SQLite (closes Q1, Q2) (product owner,", self.linear.body)
        self.assertIn("## Out of scope\n\n- payments v2\n\n---\n\n## Planning and decision log\n", self.linear.body)  # the questions and decisions sit under the log
        self.assertTrue(self.linear.body.endswith("\n\n## Not yet specified\n"))
        self.assertIn("no open questions on NEB-1", out)

    def test_closing_a_question_on_a_story_clears_it_from_the_feature_and_its_other_stories(self):
        other = "## Not yet specified\n\n- Q9: Which font? - Recommendation: Inter - brand\n"
        maps = {"NEB-1": MAP, "NEB-2": MAP, "NEB-3": other}
        def gql(query, variables):
            if "issueUpdate" in query:
                maps[variables["id"]] = variables["in"]["description"]
                return {"issueUpdate": {"success": True}}
            if "children" in query:
                kids = [{"identifier": i, "description": maps[i], "state": {"name": "Todo"}} for i in ("NEB-2", "NEB-3")]
                return {"issue": {"children": {"nodes": kids, "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
            i = variables["id"]
            return {"issue": {"id": i, "identifier": i, "description": maps[i]}}
        self.linear.gql = gql
        out = self.decide(new=["Clerk"], closes=["Q1"], quote="clerk", issue="NEB-2")
        self.assertNotIn("Q1: Which auth?", maps["NEB-2"] + maps["NEB-1"])  # the story it was closed on, and the feature that listed it too
        self.assertIn("- Q2: Which database?", maps["NEB-1"])
        self.assertEqual(maps["NEB-3"], other)
        self.assertIn("cleared Q1 from Not yet specified on NEB-1", out)

    def test_closing_a_question_on_a_story_keeps_another_issue_s_own_question_of_the_same_id(self):
        story = "## Decisions so far\n\n## Not yet specified\n\n- Q1: Which font on the card? - Recommendation: Inter - brand\n"
        other = "## Decisions so far\n\n## Not yet specified\n\n- Q1: Retry on 500s? - Recommendation: yes, twice - flaky upstream\n"
        maps = {"NEB-1": MAP, "NEB-2": story, "NEB-3": other}  # ids run per map: three different Q1s
        self.maps_on_linear(maps)
        out = self.decide(new=["Inter"], closes=["Q1"], quote="inter", issue="NEB-2")
        self.assertNotIn("Which font on the card?", maps["NEB-2"])
        self.assertEqual((maps["NEB-1"], maps["NEB-3"]), (MAP, other))
        self.assertNotIn("cleared", out)

    def test_a_copied_question_clears_though_its_markup_and_spacing_differ(self):
        story = MAP.replace("- Q1: Which auth?", "* **Q1**:  which  auth")  # Linear saves `- ` as `* `; the copy kept the question
        maps = {"NEB-1": MAP, "NEB-2": story}
        self.maps_on_linear(maps)
        out = self.decide(new=["Clerk"], closes=["Q1"], quote="clerk")
        self.assertIn("cleared Q1 from Not yet specified on NEB-2", out)
        self.assertNotIn("auth", fc.fc_decide.fc_change.map_section(maps["NEB-2"], "Not yet specified"))

    def test_an_ask_about_another_issue_s_own_question_of_the_same_id_stays_open(self):
        story = "## Decisions so far\n\n## Not yet specified\n\n- Q1: Which font on the card? - Recommendation: Inter - brand\n"
        self.maps_on_linear({"NEB-1": MAP, "NEB-2": story, "NEB-3": self.STORY})
        fc.fc_waiting.open_item(self.proj, "answer", "report:shop-planner:t1", "NEB-1: 1 question Q1", ids=["Q1"], issue="NEB-1")
        fc.fc_waiting.open_item(self.proj, "answer", "report:shop-planner:t2", "NEB-3: 1 question Q1", ids=["Q1"], issue="NEB-3")  # the feature's Q1, asked from a story
        out = self.decide_reading_maps(new=["Inter"], closes=["Q1"], quote="inter", issue="NEB-2")
        self.assertNotIn("on the waiting list", out)
        self.assertEqual([i["closed"] for i in fc.fc_waiting.load(self.proj)["items"]], [None, None])

    def maps_on_linear(self, maps, outside=()):
        """Linear with one map per issue: NEB-1 the feature, the others its stories, but for the issues `outside` its tree."""
        def gql(query, variables):
            if "issueUpdate" in query:
                maps[variables["id"]] = variables["in"]["description"]
                return {"issueUpdate": {"success": True}}
            if "children" in query:
                kids = [{"identifier": i, "description": maps[i], "state": {"name": "Todo"}} for i in maps if i != "NEB-1" and i not in outside]
                return {"issue": {"children": {"nodes": kids, "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
            i = variables["id"]
            return {"issue": {"id": i, "identifier": i, "description": maps[i]}}
        self.linear.gql = gql

    STORY = "## Decisions so far\n\n## Not yet specified\n\n- Q9: Which copy? - Recommendation: short - it is on every screen\n"

    def decide_reading_maps(self, **kw):
        """A decide that can read the other maps of the workspace, as one with a Linear key does."""
        with mock.patch.object(fc.fc_config, "LINEAR_KEY", "k"):
            return self.decide(**kw)

    def test_an_ask_headed_by_a_story_closes_when_its_question_is_decided_on_the_feature_that_holds_it(self):
        self.maps_on_linear({"NEB-1": MAP, "NEB-12": self.STORY})  # `report` let the ask through: Q2 is open on the feature's map
        fc.fc_waiting.open_item(self.proj, "answer", "report:shop-orchestrator:t1", "NEB-12: 1 question Q2", ids=["Q2"], issue="NEB-12")
        out = self.decide_reading_maps(new=["SQLite"], closes=["Q2"], quote="sqlite")
        self.assertNotIn("cleared", out)  # the story's map never held it
        self.assertIn("closed WAIT1 on the waiting list", out)
        self.assertEqual(fc.fc_waiting.load(self.proj)["items"][0]["closed_by"], "decided")

    def test_an_ask_headed_by_a_story_closes_though_it_also_named_a_question_decided_before_it_was_asked(self):
        self.maps_on_linear({"NEB-1": MAP, "NEB-12": self.STORY})  # Q0 is under Decisions so far on the feature; `report` let the ask through on Q2
        fc.fc_waiting.open_item(self.proj, "answer", "report:shop-orchestrator:t1", "NEB-12: 2 questions Q0, Q2", ids=["Q0", "Q2"], issue="NEB-12")
        out = self.decide_reading_maps(new=["SQLite"], closes=["Q2"], quote="sqlite")
        self.assertIn("closed WAIT1 on the waiting list", out)
        self.assertEqual(fc.fc_waiting.load(self.proj)["items"][0]["closed_by"], "decided")

    def test_an_ask_on_a_story_the_decide_cleared_keeps_only_what_the_story_still_holds(self):
        story = MAP.replace("- Q2: Which database?", "- Q9: Which copy?")  # the story lists Q1 as the feature does, and its own Q9
        self.maps_on_linear({"NEB-1": MAP, "NEB-12": story})
        fc.fc_waiting.open_item(self.proj, "answer", "report:shop-orchestrator:t1", "NEB-12: 3 questions Q0, Q1, Q9", ids=["Q0", "Q1", "Q9"], issue="NEB-12")
        out = self.decide_reading_maps(new=["Clerk"], closes=["Q1"], quote="clerk")
        self.assertIn("cleared Q1 from Not yet specified on NEB-12", out)
        self.assertEqual(fc.fc_waiting.load(self.proj)["items"][0]["ids"], ["Q9"])

    def test_a_decide_on_a_story_keeps_its_ask_about_a_question_still_open_on_the_feature(self):
        self.maps_on_linear({"NEB-1": MAP, "NEB-12": self.STORY})
        fc.fc_waiting.open_item(self.proj, "answer", "report:shop-orchestrator:t1", "NEB-12: 2 questions Q2, Q7", ids=["Q2", "Q7"], issue="NEB-12")
        out = self.decide_reading_maps(new=["short copy"], closes=["Q9"], quote="short", issue="NEB-12")
        item = fc.fc_waiting.load(self.proj)["items"][0]
        self.assertEqual((item["closed_by"], item["ids"]), (None, ["Q2"]))  # Q7 is open on neither map: it goes
        self.assertNotIn("on the waiting list", out)

    def test_a_decide_on_a_story_that_cannot_read_the_feature_keeps_the_ask_whole(self):
        self.maps_on_linear({"NEB-1": MAP, "NEB-12": self.STORY})
        fc.fc_waiting.open_item(self.proj, "answer", "report:shop-orchestrator:t1", "NEB-12: 2 questions Q2, Q7", ids=["Q2", "Q7"], issue="NEB-12")
        out = self.decide(new=["short copy"], closes=["Q9"], quote="short", issue="NEB-12")  # no key: the feature's map is not read
        self.assertEqual(fc.fc_waiting.load(self.proj)["items"][0]["ids"], ["Q2", "Q7"])
        self.assertNotIn("on the waiting list", out)

    def test_an_ask_of_an_issue_outside_the_tree_keeps_its_own_question_of_the_same_id(self):
        other = MAP.replace("Which database?", "Which queue?")
        self.maps_on_linear({"NEB-1": MAP, "NEB-50": other}, outside=["NEB-50"])
        fc.fc_waiting.open_item(self.proj, "answer", "report:shop-planner:t1", "NEB-50: 1 question Q2", ids=["Q2"], issue="NEB-50")
        out = self.decide_reading_maps(new=["SQLite"], closes=["Q2"], quote="sqlite")
        self.assertNotIn("on the waiting list", out)
        self.assertIsNone(fc.fc_waiting.load(self.proj)["items"][0]["closed"])

    def test_an_ask_on_a_story_closes_when_the_feature_decides_its_question(self):
        maps = {"NEB-1": MAP, "NEB-12": MAP}
        self.maps_on_linear(maps)
        fc.fc_waiting.open_item(self.proj, "answer", "report:shop-orchestrator:t1", "NEB-12: 1 question Q1", ids=["Q1"], issue="NEB-12")
        out = self.decide(new=["Clerk"], closes=["Q1"], quote="clerk")
        self.assertIn("cleared Q1 from Not yet specified on NEB-12", out)
        self.assertIn("closed WAIT1 on the waiting list", out)
        self.assertEqual(fc.fc_waiting.load(self.proj)["items"][0]["closed_by"], "decided")

    def test_a_decide_on_the_asks_own_map_closes_only_the_ids_that_map_no_longer_holds_open(self):
        maps = {"NEB-1": MAP, "NEB-12": MAP}
        self.maps_on_linear(maps)
        fc.fc_waiting.open_item(self.proj, "answer", "report:shop-orchestrator:t1", "NEB-12: 2 questions Q1, Q2", ids=["Q1", "Q2"], issue="NEB-12")
        out = self.decide(new=["Clerk"], closes=["Q1"], quote="clerk", issue="NEB-12")
        item = fc.fc_waiting.load(self.proj)["items"][0]
        self.assertEqual((item["closed_by"], item["ids"]), (None, ["Q2"]))
        self.assertNotIn("on the waiting list", out)

    def test_closing_a_question_that_is_not_open_refuses_naming_the_open_ones(self):
        self.refuses("Q7 is not an open question on NEB-1; the open ones are Q1, Q2", new=["x"], closes=["Q7"], quote="x")

    def test_closes_goes_with_exactly_one_new_decision(self):
        self.refuses("--closes", closes=["Q1"], quote="x")
        self.refuses("--closes", new=["x", "y"], closes=["Q1"], quote="x")

    def test_a_question_the_answers_made_moot_is_dropped_with_a_decision_line(self):
        out = self.decide(drop=["Q2"], quote="we decided no database for now")
        self.assertIn(f'- D5: no longer applies: Which database? (closes Q2) (product owner, {TODAY}; said: "we decided no database for now")', self.linear.body)
        self.assertNotIn("- Q2: Which database?", self.linear.body)
        self.assertIn("open questions on NEB-1 (1):\n- Q1: Which auth?", out)

    def test_dropping_a_question_that_is_not_open_refuses(self):
        self.refuses("Q9 is not an open question on NEB-1", drop=["Q9"], quote="x")

    def test_a_follow_up_with_no_question_line_is_a_plain_new_decision(self):
        out = self.decide(new=["billing waits for auth"], quote="auth first")
        self.assertIn("- D5: billing waits for auth (product owner,", self.linear.body)
        self.assertIn("- Q1: Which auth?", self.linear.body)
        self.assertIn("open questions on NEB-1 (2):", out)

    def test_an_approval_is_refused_while_questions_are_open_neb_2181(self):
        for text in ("stories NEB-1 approved", "Design for checkout approved", "tech doc NEB-1 is approved", "the PRD v2 approved"):
            self.refuses("NEB-1 still has open questions: Q1, Q2", new=[text], quote="looks good")
        self.refuses('--closes <id>', new=["stories NEB-1 approved"], quote="looks good")

    def test_every_approval_form_the_skill_writes_is_guarded(self):
        root = Path(__file__).resolve().parents[1]
        forms = {m for f in [*root.glob("sections/*.md"), *root.glob("commands/*.md")]
                 for m in re.findall(r'--new "([^"]*approved[^"]*)"', f.read_text())}
        self.assertGreaterEqual(len(forms), 3, forms)
        for form in forms:
            text = re.sub(r"<[^>]*>", "NEB-7", form)
            with self.subTest(form):
                self.assertRegex(text, fc.fc_decide.APPROVAL)
                self.refuses("NEB-1 still has open questions: Q1, Q2", new=[text], quote="go")

    def test_one_answer_named_twice_is_refused_without_a_traceback(self):
        for kw in ({"new": ["Clerk"], "closes": ["Q1"], "drop": ["Q1"]}, {"new": ["Clerk"], "closes": ["Q1", "Q1"]},
                   {"drop": ["Q2", "Q2"]}):
            with self.subTest(kw):
                self.refuses("Q", quote="x", **kw)
                with self.assertRaises(SystemExit) as e:
                    self.decide(quote="x", **kw)
                self.assertIn("more than once", str(e.exception.code))
        self.linear.body = OLD_CARDS
        self.refuses("Q1 is named more than once", "Q1: A", new=["Clerk"], closes=["Q1"], quote="x")

    def test_closing_a_question_takes_its_continuation_lines_with_it(self):
        self.linear.body = MAP.replace("- Q1: Which auth? - Recommendation: Clerk - every screen signs in",
                                       "- Q1: Which auth? - Recommendation: Clerk - every screen signs in,\n  and the admin too (NEB-9)\nsee the auth note")
        self.decide(new=["Clerk"], closes=["Q1"], quote="clerk")
        body = self.linear.body
        self.assertNotIn("admin too", body)
        self.assertNotIn("auth note", body)
        self.assertIn("## Not yet specified\n\n- Q2: Which database?", body)

    def test_an_approval_goes_through_once_every_question_is_closed(self):
        self.decide(new=["Clerk"], closes=["Q1"], quote="clerk")
        self.decide(drop=["Q2"], quote="no db")
        out = self.decide(new=["stories NEB-1 approved"], quote="ship it")
        self.assertIn("- D7: stories NEB-1 approved (product owner,", self.linear.body)
        self.assertIn("no open questions on NEB-1", out)

    def test_an_approval_may_close_the_last_questions_itself(self):
        self.decide(new=["stories NEB-1 approved, Clerk and SQLite as recommended"], closes=["Q1", "Q2"], quote="all as you said, approved")
        self.assertIn("- D5: stories NEB-1 approved, Clerk and SQLite as recommended (closes Q1, Q2) (product owner,", self.linear.body)

    def test_accept_all_records_each_recommendation_as_its_own_unconfirmed_line_and_logs_it(self):
        y = {"mode": "away", "since": "2026-10-24 08:00:00", "decisions": [], "words": "", "push": False}
        (self.proj / "results" / "yolo.json").write_text(json.dumps(y))
        out = self.decide(accept_all=True)
        self.assertIn(f"- D5: Clerk (closes Q1) (away recommendation, unconfirmed, {TODAY})", self.linear.body)
        self.assertIn(f"- D6: SQLite (closes Q2) (away recommendation, unconfirmed, {TODAY})", self.linear.body)
        self.assertNotIn("Which auth?", self.linear.body)
        logged = json.loads((self.proj / "results" / "yolo.json").read_text())["decisions"]
        self.assertEqual([d["text"].split(" (")[0] for d in logged], ["D5: Clerk", "D6: SQLite"])
        self.assertIn("no open questions on NEB-1", out)
        self.decide("D5", quote="yes, Clerk")
        self.assertIn(f'- D5: Clerk (closes Q1) (product owner, {TODAY}; said: "yes, Clerk")', self.linear.body)
        self.assertIn("- D6: SQLite (closes Q2) (away recommendation", self.linear.body)

    def test_accept_all_needs_a_recommendation_on_every_question(self):
        self.linear.body = MAP.replace(" - Recommendation: SQLite - hosting hangs on it", "")
        self.refuses("Q2 carry none", quote="all yours", accept_all=True)

    def test_accept_all_leaves_the_questions_closed_in_the_same_command(self):
        self.decide(new=["Postgres"], closes=["Q2"], quote="postgres, and the rest as you say", accept_all=True)
        body = self.linear.body
        self.assertIn("- D5: Postgres (closes Q2) (product owner,", body)
        self.assertIn("- D6: Clerk (closes Q1) (product owner,", body)
        self.assertNotIn("SQLite (closes", body)

    def test_under_yolo_a_new_decision_without_a_quote_is_unconfirmed_and_logged(self):
        self.yolo()
        self.decide(new=["x"], closes=["Q1"])
        self.assertIn(f"- D5: x (closes Q1) (yolo recommendation, unconfirmed, {TODAY})", self.linear.body)
        logged = json.loads((self.proj / "results" / "yolo.json").read_text())["decisions"]
        self.assertEqual([d["text"].split(" (")[0] for d in logged], ["D5: x"])

    def test_the_next_d_id_skips_struck_lines_and_ignores_d_numbers_inside_a_quote(self):
        self.linear.body = MAP.replace("- Q0: Stripe", '- D1: x (product owner, 2026-10-01; said: "like D12")\n- ~~D6: old~~ (C1)\n- Q0: Stripe')
        self.decide(new=["two\nlines"], quote="ok")
        self.assertIn("- D7: two lines (product owner,", self.linear.body)

    def test_several_new_decisions_each_carry_the_words_that_answer_it(self):
        out = self.decide(new=["billing waits for auth", "day pace is capped"], quote=["auth first", "cap the day"])
        self.assertIn(f'- D5: billing waits for auth (product owner, {TODAY}; said: "auth first")', self.linear.body)
        self.assertIn(f'- D6: day pace is capped (product owner, {TODAY}; said: "cap the day")', self.linear.body)
        self.assertIn("recorded on NEB-1: D6: day pace is capped", out)

    def test_one_quote_is_never_put_on_several_decisions(self):
        # #551: one answer ("Yes go with your recommendation") stamped three --new lines as the product owner's
        self.refuses("this call records 3 (1 --quote given): give one --quote per decision", new=["a", "b", "c"], quote="Yes go with your recommendation")
        self.refuses("this call records 2 (1 --quote given)", drop=["Q1", "Q2"], quote="no")
        self.refuses("this call records 2 (3 --quote given)", new=["a", "b"], quote=["x", "y", "z"])

    def test_a_quote_that_is_a_teammates_message_is_refused(self):
        for q in ("[crew prompt from shop-manager] please start the planner on NEB-1", "shop-orchestrator says go", "per the crew prompt: swap the file only"):
            self.refuses("is not the product owner's words", new=["swap the file only"], closes=["Q1"], quote=q)
        self.decide(new=["swap the file only"], closes=["Q1"], quote="yes, swap the file only, and tell the manager")  # a real answer may name a role

    def test_a_decision_can_be_retracted_and_stops_saying_the_product_owner_said_it(self):
        self.decide(new=["swap the file only"], closes=["Q1"], quote="go")
        self.assertIn('- D5: swap the file only (closes Q1) (product owner,', self.linear.body)
        self.fc_waiting.open_item(self.proj, "confirm", "decision:NEB-1:D5", "D5: swap the file only")
        out = self.run_cmd(fc.fc_decide.cmd_decide, retract="D5", reason="the quote was a crew prompt")
        self.assertIn(f"- ~~D5: swap the file only (closes Q1)~~ (retracted {TODAY}: the quote was a crew prompt)", self.linear.body)
        self.assertNotIn('said: "go"', self.linear.body)
        self.assertIn("retracted D5 on NEB-1: D5: swap the file only (closes Q1) (the quote was a crew prompt)", out)
        self.assertIn("D5 had closed Q1, and that question is not open again", out)
        self.assertEqual(self.keys()["decision:NEB-1:D5"], "replaced")
        self.decide(new=["next"], quote="next")
        self.assertIn("- D6: next (product owner,", self.linear.body)  # the retracted id is not reused
        self.linear.writes = []
        self.refuses("D5 is not a live decision on NEB-1; --retract names a line", retract="D5", reason="again")

    def test_a_retraction_needs_a_reason_and_takes_back_one_line_only(self):
        self.refuses("--reason", retract="D4")
        self.refuses("leave out new, quote", retract="D4", reason="wrong", new=["x"], quote="x")
        self.refuses("D9 is not a live decision", retract="D9", reason="wrong")
        self.linear.children = [{"identifier": "NEB-2", "state": {"name": "Todo"}}]
        self.refuses("already has stories or tasks, so D4 changes through a change of course", retract="D4", reason="wrong")

    def test_a_retracted_recommendation_closes_its_waiting_item_and_a_retracted_go_is_taken_back(self):
        self.fc_waiting.open_item(self.proj, "confirm", "decision:NEB-1:Q3", "Q3: dark theme")
        self.run_cmd(fc.fc_decide.cmd_decide, retract="Q3", reason="not a decision")
        self.assertEqual(self.keys()["decision:NEB-1:Q3"], "replaced")
        self.decide(new=["build go for NEB-1: build it"], quote="build it")
        self.assertIn("NEB-1", fc.fc_buildgos.build_gos(self.proj))
        self.run_cmd(fc.fc_decide.cmd_decide, retract="D5", reason="that was the manager's prompt")
        self.assertEqual(fc.fc_buildgos.build_gos(self.proj), {})

    def test_new_on_a_map_without_decisions_so_far_creates_the_section(self):
        self.linear.body = "## Destination\n\nA shop.\n"
        out = self.decide(new=["one store"], quote="one store")
        self.assertIn("## Decisions so far\n\n- D1: one store (product owner,", self.linear.body)
        self.assertIn("no open questions on NEB-1", out)

    def test_a_hyphenated_or_lettered_question_id_closes_like_any_other(self):
        self.linear.body = "## Not yet specified\n\n- C1-8: Which? - Recommendation: one - x\n- REC-19: Other? - Recommendation: two - y\n"
        self.decide(new=["two"], closes=["C1-8", "REC-19"], quote="two")
        self.assertIn(f"- D1: two (closes C1-8, REC-19) (product owner, {TODAY}", self.linear.body)
        self.assertNotIn("Which?", self.linear.body)

    def recorded(self, *lines):
        self.linear.body = "## Destination\n\nA shop.\n\n## Decisions so far\n\n" + "\n".join(lines) + "\n\n## Not yet specified\n\n## Out of scope\n"

    def test_a_quote_confirms_an_unconfirmed_line(self):
        self.recorded("- Q3: A. dark (yolo recommendation, unconfirmed, 2026-10-21)", "- D2: one store (yolo recommendation, unconfirmed, 2026-10-21)")
        out = self.decide("Q3", "D2", quote=["dark is fine", "one store"])
        self.assertIn(f'- Q3: A. dark (product owner, {TODAY}; said: "dark is fine")', self.linear.body)
        self.assertIn(f'- D2: one store (product owner, {TODAY}; said: "one store")', self.linear.body)
        self.assertNotIn("unconfirmed", self.linear.body)
        self.assertNotIn("the new form", out)

    def test_confirming_a_confirmed_line_refuses(self):
        self.recorded('- D2: one store (product owner, 2026-10-20; said: "ok")')
        self.refuses("already decided", "D2", quote="yes")
        self.refuses("compose change start", "D2", quote="yes")

    def test_a_bare_id_with_nothing_recorded_refuses(self):
        self.refuses("Q9", "Q9", quote="yes")

    def test_a_bare_id_naming_an_open_question_says_how_to_answer_it(self):
        self.refuses("--closes Q1", "Q1", quote="yes")

    def test_a_bare_id_without_a_quote_refuses_under_yolo(self):
        self.recorded("- D1: one store (yolo recommendation, unconfirmed, 2026-10-21)")
        self.yolo()
        self.refuses("--quote", "D1")

    def test_replaces_strikes_the_old_line_and_adds_the_next(self):
        self.recorded('- D1: one store (product owner, 2026-10-20; said: "ok")', '- D2: dark (product owner, 2026-10-20; said: "ok")')
        self.decide(new=["two stores"], replaces="D1", quote="two")
        body = self.linear.body
        self.assertIn('- ~~D1: one store (product owner, 2026-10-20; said: "ok")~~ (replaced by D3)', body)
        self.assertIn(f'- D3: two stores (product owner, {TODAY}; said: "two")', body)
        self.assertIn("- D2: dark", body)

    def test_new_numbers_on_from_star_bullets_linear_writes(self):
        # Linear saves `- ` list items as `* `: NEB-2181 got a second and third D1 next to D1-D4
        self.recorded('* D1: one store (product owner, 2026-10-20; said: "ok")', '* Q1: A. dark (product owner, 2026-10-20; said: "ok")',
                      '* ~~D4: two stores (product owner, 2026-10-20; said: "ok")~~ (replaced by D5)', '* D5: three stores (product owner, 2026-10-20; said: "ok")')
        out = self.decide(new=["one shop page"], quote="yes")
        self.assertIn(f'- D6: one shop page (product owner, {TODAY}; said: "yes")', self.linear.body)
        self.assertNotIn("D1: one shop page", out)

    def test_replaces_may_name_an_old_q_line(self):
        self.decide(new=["Paddle"], replaces="Q0", quote="paddle")
        self.assertIn('- ~~Q0: Stripe (product owner, 2026-10-20; said: "stripe")~~ (replaced by D5)', self.linear.body)

    def test_replaces_refuses_once_the_feature_has_children_unless_a_change_of_course_is_named(self):
        self.recorded('- D1: one store (product owner, 2026-10-20; said: "ok")')
        self.linear.children = [{"id": "c1"}]
        self.refuses("NEB-1 already has stories or tasks, so D1 changes through a change of course: compose change start", new=["x"], replaces="D1", quote="q")

    def test_replacing_a_confirmed_line_needs_a_quote_under_yolo(self):
        self.recorded('- D1: one store (product owner, 2026-10-20; said: "ok")')
        self.yolo()
        self.refuses("--quote", new=["x"], replaces="D1")

    def test_a_replaced_id_is_not_reused(self):
        self.recorded('- D1: one store (product owner, 2026-10-20; said: "ok")')
        self.decide(new=["two stores"], replaces="D1", quote="two")
        self.decide(new=["three stores"], replaces="D2", quote="three")
        self.assertIn("(replaced by D2)", self.linear.body)
        self.assertIn("(replaced by D3)", self.linear.body)
        self.assertIn("- D3: three stores", self.linear.body)

    def test_replaces_needs_a_live_line_and_one_new(self):
        self.recorded('- ~~D1: old (product owner, 2026-10-20; said: "ok")~~ (replaced by D2)', '- D2: one store (product owner, 2026-10-20; said: "ok")')
        for kw in ({"new": ["x"], "replaces": "D9"}, {"new": ["x"], "replaces": "D1"}, {"new": [], "replaces": "D2"}, {"new": ["x", "y"], "replaces": "D2"}):
            self.refuses("", quote="q", **kw)

    def test_replaces_under_yolo_without_a_quote_is_unconfirmed_and_logged(self):
        self.recorded("- D1: one store (yolo recommendation, unconfirmed, 2026-10-21)")
        self.yolo()
        self.decide(new=["two stores"], replaces="D1")
        self.assertIn("- D2: two stores (yolo recommendation, unconfirmed,", self.linear.body)
        self.assertIn("(replaced by D2)", self.linear.body)
        self.assertEqual(len(json.loads((self.proj / "results" / "yolo.json").read_text())["decisions"]), 1)

    CHANGE_Q = "- C1-2: Stripe fees are too high for micro-payments; move to Paddle? (replaces D4) - Recommendation: Paddle - 30 cents a sale\n"

    def change_map(self):
        self.linear.body = MAP.replace("- Q2: Which database?", self.CHANGE_Q + "- Q2: Which database?")
        self.linear.children = [{"identifier": "NEB-2", "state": {"name": "Todo"}}]

    def test_a_change_of_course_answer_that_changes_a_decision_strikes_it_with_the_change_id(self):
        self.change_map()
        self.linear.body = self.linear.body.replace("- Q3: dark", "- ~~Q-1: light theme (product owner, 2026-10-19)~~ (C0)\n- Q3: dark")
        out = self.decide(new=["Paddle for every sale"], closes=["C1-2"], replaces="D4", change="C1", quote="go with Paddle")
        body = self.linear.body
        self.assertIn('- ~~D4: one store (product owner, 2026-10-20; said: "one")~~ (C1)\n', body)
        self.assertIn(f'- D5: Paddle for every sale (closes C1-2) (C1; product owner, {TODAY}; said: "go with Paddle")', body)
        self.assertIn("- ~~Q-1: light theme (product owner, 2026-10-19)~~ (C0)\n", body, "a line struck by an earlier change stays")
        self.assertNotIn("Stripe fees", body)
        self.assertIn("- Q1: Which auth?", body, "the other questions stay open")
        self.assertIn("recorded on NEB-1: D5: Paddle for every sale (closes C1-2) (C1;", out)

    def test_an_answer_that_keeps_the_decision_strikes_nothing(self):
        self.change_map()
        self.decide(new=["D4 stands: fees are fine at our volume"], closes=["C1-2"], change="C1", quote="keep it")
        body = self.linear.body
        self.assertIn('- D4: one store (product owner, 2026-10-20; said: "one")\n', body)
        self.assertNotIn("~~", body)
        self.assertIn(f"- D5: D4 stands: fees are fine at our volume (closes C1-2) (C1; product owner, {TODAY}", body)

    def test_a_questions_replaces_pointer_is_never_acted_on_silently(self):
        self.change_map()
        self.decide(new=["Paddle"], closes=["C1-2"], change="C1", quote="paddle")
        self.assertNotIn("~~", self.linear.body)

    OLD_CHANGE_CARD = "C1-2. Fees too high?\nSupersedes: Q0: Stripe\nA. keep it - affects: none\nB. Paddle - affects: checkout\nRecommendation: B\n\n## Out of scope"

    def test_the_old_change_card_answer_strikes_its_supersedes_line_as_main_did(self):
        self.linear.body = OLD_CARDS.replace("## Out of scope", self.OLD_CHANGE_CARD)
        self.decide("C1-2: B", quote="paddle", change="C1")
        self.assertIn('- ~~Q0: Stripe (product owner, 2026-10-20; said: "stripe")~~ (C1)\n', self.linear.body)
        self.assertIn(f'- C1-2: B. Paddle (C1; product owner, {TODAY}; said: "paddle")', self.linear.body)

    def test_accept_all_on_a_change_of_course_question_strikes_the_decision_it_replaces(self):
        self.change_map()
        self.decide(accept_all=True, quote="all as you say")
        body = self.linear.body
        self.assertIn('- ~~D4: one store (product owner, 2026-10-20; said: "one")~~ (C1)\n', body)
        self.assertIn("- D6: Paddle (closes C1-2) (product owner,", body)

    def test_accept_all_under_away_strikes_with_the_change_id_from_the_question_id(self):
        self.change_map()
        self.linear.body = self.linear.body.replace("C1-2", "C3-1")
        (self.proj / "results" / "yolo.json").write_text(json.dumps({"mode": "away", "since": "x", "decisions": [], "words": "", "push": False}))
        self.decide(accept_all=True)
        self.assertIn('- ~~D4: one store (product owner, 2026-10-20; said: "one")~~ (C3)\n', self.linear.body)

    def test_an_old_card_block_closes_whole_with_closes(self):
        self.linear.body = OLD_CARDS
        out = self.decide(new=["Own JWT, we keep auth in house"], closes=["Q1"], quote="our own JWT")
        body = self.linear.body
        self.assertIn("- D1: Own JWT, we keep auth in house (closes Q1) (product owner,", body)
        for gone in ("Which auth?", "every screen signs in", "Clerk", "less to build"):
            self.assertNotIn(gone, body)
        self.assertIn("## Not yet specified\n\nQ2. Database?\nA. Postgres - affects: hosting\nB. SQLite - affects: deploy only\nRecommendation: B\n", body)
        self.assertLess(body.index("## Out of scope"), body.index("## Planning and decision log"))
        self.assertIn("open questions on NEB-1 (1):\n- Q2: Database?", out)

    def test_a_multi_line_quote_records_one_line_and_replaces_strikes_it_cleanly(self):
        self.recorded('- D1: one store (product owner, 2026-10-20; said: "ok")')
        self.decide(new=["two stores"], quote='two,\nand "soon"\r\n  please')
        said = f'(product owner, {TODAY}; said: "two, and \'soon\' please")'
        self.assertIn(f"- D2: two stores {said}\n", self.linear.body)
        self.decide(new=["three stores"], replaces="D2", quote="three\nnow")
        dec = fc.fc_change.map_section(self.linear.body, "Decisions so far").splitlines()
        self.assertEqual(dec[1:], [f"- ~~D2: two stores {said}~~ (replaced by D3)", f'- D3: three stores (product owner, {TODAY}; said: "three now")'])

    def test_a_duplicate_child_does_not_block_replaces_either(self):
        self.recorded('- D1: one store (product owner, 2026-10-20; said: "ok")')
        self.linear.children = [{"identifier": "NEB-2", "state": {"name": "Duplicate", "type": "canceled"}}]
        self.decide(new=["two stores"], replaces="D1", quote="two")
        self.assertIn("(replaced by D2)", self.linear.body)

    def test_canceled_children_do_not_block_replaces(self):
        self.recorded('- D1: one store (product owner, 2026-10-20; said: "ok")')
        self.linear.children = [{"identifier": "NEB-2", "state": {"name": "Canceled"}}, {"identifier": "NEB-3", "state": {"name": "cancelled"}}]
        self.decide(new=["two stores"], replaces="D1", quote="two")
        self.assertIn("(replaced by D2)", self.linear.body)
        self.linear.children.append({"identifier": "NEB-4", "state": {"name": "Todo"}})
        self.linear.writes = []
        self.refuses("already has stories or tasks", new=["three stores"], replaces="D2", quote="three")

    # ---------- --ruling: compose's own call on an easily reversible decision, posture or not ----------
    def test_a_ruling_records_a_reversible_decision_without_a_quote_and_without_a_posture(self):
        out = self.decide(new=["split 004 in two along the API boundary"], closes=["Q1"], ruling=True)
        self.assertIn(f"- D5: split 004 in two along the API boundary (closes Q1) (compose ruling, unconfirmed, {TODAY})", self.linear.body)
        self.assertNotIn("Which auth?", self.linear.body)
        self.assertIn("ruled, not the product owner's: name it `ruled: D5 <decision>` in the next report", out)
        self.assertIn("by its words and never by its id alone (D5: split 004 in two along the API boundary (closes Q1))", out)  # #542: the product owner reads the words, not D5
        self.assertIn('compose decide --project shop --quote "<their words>" D5', out)
        self.assertFalse((self.proj / "results" / "yolo.json").exists())

    def test_a_retry_of_a_decision_already_on_the_map_is_refused_not_recorded_twice(self):
        # #569: a decide that said "not recorded" for a write that landed was repeated, and D39 and D40 were one sentence
        self.decide(new=["Clerk"], closes=["Q1"], ruling=True)
        self.linear.writes = []
        self.refuses("D5 already says this, with the same tag", new=["Clerk"], ruling=True)

    def test_a_ruling_is_listed_to_confirm_and_a_quote_makes_it_the_product_owners(self):
        self.decide(new=["Clerk"], closes=["Q1"], ruling=True)
        self.assertIn("Decisions to confirm (2):", self.decisions())
        self.assertIn(f"- D5: Clerk (closes Q1) (compose ruling, unconfirmed, {TODAY})", self.decisions())
        self.decide("D5", quote="yes, Clerk")
        self.assertIn(f'- D5: Clerk (closes Q1) (product owner, {TODAY}; said: "yes, Clerk")', self.linear.body)

    def test_a_ruling_that_names_an_act_it_never_covers_is_refused(self):
        for text, hit in (("push the stack now", "push the stack"), ("merge the PR into main", "merge the pr"), ("land the stack tonight", "land the stack"),
                          ("delete the branch and start over", "delete the branch"), ("switch the model to opus", "switch the model"),
                          ("drop the story about exports", "drop the story"), ("send an email to the beta list", "send an email"),
                          ("deploy to staging", "deploy"), ("pay for the pro tier", "pay for")):
            self.refuses(f"a ruling covers only an easily reversible decision, and this one names {hit}", new=[text], closes=["Q1"], ruling=True)

    def test_a_ruling_reads_verbs_with_their_object_so_everyday_words_stay_rulable(self):
        for text in ("push notifications stay off by default", "the landing page shows three cards", "merge the two helper modules into one file",
                     "ship dates come from the order record", "the pushed state lives in the store"):
            self.assertEqual(fc.fc_decide.irreversible(text), [], text)
        self.decide(new=["push notifications stay off by default"], closes=["Q1"], ruling=True)
        self.assertIn("- D5: push notifications stay off by default (closes Q1) (compose ruling", self.linear.body)

    # The bug: a planning session ruled a new DynamoDB table (JOB-749 D19) and its CloudFormation stack (D29) as compose's own calls,
    # so the product owner never saw them. New infrastructure the team runs or pays for is theirs, deployed or not.
    D19 = ("The selector cache lives in one DynamoDB table per AWS account named autofill-job-selectors (env JOB_SELECTORS_TABLE overrides it), "
           "partition key host, sort key pattern, with DynamoDB TTL on expires_at for the 90-day expiry; tests run against DynamoDB Local in Docker.")
    D29 = ("Infra is a JSON CloudFormation template beside the task definition: the table with TTL on expires_at and the autofill-engine-task "
           "role with five item actions on the table only; the task definition names that role.")

    def test_a_ruling_on_new_infrastructure_is_refused_and_goes_to_the_product_owner(self):
        for text in (self.D19, self.D29):
            out = self.refuses("new infrastructure the team would run or pay for", new=[text], closes=["Q1"], ruling=True)
        self.assertNotIn("compose ruling", self.linear.body)
        for text in ("cache job reads in Redis", "a new SQS queue for the imports", "add a new database for audit logs", "an S3 bucket for the exports",
                     "a new IAM role for the worker", "define it in Terraform", "store events in Kafka", "a new Postgres database for reports",
                     "index the jobs in Elasticsearch", "an AWS Lambda that expires old entries", "a new CDK stack for the cache"):
            self.assertNotEqual(fc.fc_decide.irreversible(text), [], text)

    def test_a_ruling_on_new_infrastructure_named_only_in_a_recommendation_is_refused(self):
        self.linear.body = MAP.replace("Recommendation: SQLite", "Recommendation: a DynamoDB table keyed by host")
        self.refuses("dynamodb", accept_all=True, ruling=True)

    def test_everyday_storage_words_stay_rulable(self):
        for text in ("use SQLite", "the cache lives in memory for the session", "a new table component on the settings page",
                     "the store keeps the last 20 reads", "a new service class wraps the client", "keep the selectors in chrome.storage.local",
                     "a new stack for the fix", "a new server action saves the form", "sort with a lambda", "neon green badge"):
            self.assertEqual(fc.fc_decide.irreversible(text), [], text)

    def test_a_ruling_and_a_quote_together_are_refused(self):
        self.refuses("one or the other", new=["Clerk"], closes=["Q1"], quote="clerk", ruling=True)

    def test_a_ruling_confirms_nothing(self):
        self.refuses("a ruling records a decision, it confirms none", "Q3", ruling=True)

    def test_accept_all_as_a_ruling_records_each_recommendation_as_a_ruling(self):
        self.decide(accept_all=True, ruling=True)
        self.assertIn(f"- D5: Clerk (closes Q1) (compose ruling, unconfirmed, {TODAY})", self.linear.body)
        self.assertIn(f"- D6: SQLite (closes Q2) (compose ruling, unconfirmed, {TODAY})", self.linear.body)

    def test_accept_all_as_a_ruling_is_refused_when_a_recommendation_names_an_irreversible_act(self):
        self.linear.body = MAP.replace("Recommendation: SQLite", "Recommendation: push the stack to Postgres")
        self.refuses("push the stack", accept_all=True, ruling=True)

    def test_a_ruling_under_away_is_tagged_a_ruling_and_logged_for_the_digest(self):
        y = {"mode": "away", "since": "2026-10-24 08:00:00", "decisions": [], "words": "", "push": False}
        (self.proj / "results" / "yolo.json").write_text(json.dumps(y))
        self.decide(new=["Clerk"], closes=["Q1"], ruling=True)
        self.assertIn(f"- D5: Clerk (closes Q1) (compose ruling, unconfirmed, {TODAY})", self.linear.body)
        logged = json.loads((self.proj / "results" / "yolo.json").read_text())["decisions"]
        self.assertEqual([d["text"].split(" (")[0] for d in logged], ["D5: Clerk"])

    def test_a_ruling_replaces_a_confirmed_line_only_inside_a_change_of_course(self):
        self.refuses("D4 is confirmed", new=["two stores"], replaces="D4", ruling=True)
        self.decide(new=["two stores"], replaces="D4", change="C1", ruling=True)
        self.assertIn('- ~~D4: one store (product owner, 2026-10-20; said: "one")~~ (C1)', self.linear.body)
        self.assertIn(f"- D5: two stores (C1; compose ruling, unconfirmed, {TODAY})", self.linear.body)

    def test_the_refusal_without_a_quote_names_the_ruling_form(self):
        self.refuses("recorded with --ruling", new=["x"], closes=["Q1"])

    def yolo(self):
        (self.proj / "results" / "yolo.json").write_text(json.dumps({"mode": "yolo", "since": "2026-10-24 08:00:00", "decisions": [], "words": "", "push": False}))

    def waiting(self, kind=None):
        """The open waiting items of the project, optionally of one kind."""
        return [i for i in self.fc_waiting.open_items(self.proj) if kind in (None, i["kind"])]

    @property
    def fc_waiting(self):
        return fc.fc_waiting

    def keys(self):
        """key -> what closed it (None while open), for every waiting item of the project."""
        return {i["key"]: i["closed_by"] for i in self.fc_waiting.load(self.proj)["items"]}

    def test_a_ruling_opens_a_confirm_item(self):
        self.decide(new=["use SQLite"], closes=["Q2"], ruling=True)
        (item,) = [i for i in self.waiting() if i["key"] == "decision:NEB-1:D5"]
        self.assertEqual((item["kind"], item["stops"]), ("confirm", False))
        self.assertTrue(item["line"].startswith("D5: use SQLite"))
        self.assertNotIn("compose ruling", item["line"])
        self.assertEqual(self.keys(), {"decision:NEB-1:Q3": None, "decision:NEB-1:D5": None})  # the map's earlier unconfirmed line too

    def test_a_recommendation_under_away_opens_a_confirm_item_per_line_and_closes_the_asks_it_answers(self):
        (self.proj / "results" / "yolo.json").write_text(json.dumps({"mode": "away", "decisions": []}))
        self.fc_waiting.open_item(self.proj, "answer", "report:shop-orchestrator:t1", "NEB-1: 2 questions Q1, Q2", ids=["Q1", "Q2"], issue="NEB-1")
        out = self.decide(accept_all=True)
        self.assertEqual(sorted(i["key"] for i in self.waiting("confirm")), ["decision:NEB-1:D5", "decision:NEB-1:D6", "decision:NEB-1:Q3"])
        self.assertEqual(self.keys()["report:shop-orchestrator:t1"], "decided")
        self.assertIn("closed WAIT1 on the waiting list", out)

    def test_their_words_on_the_line_close_the_confirm_item(self):
        self.decide(new=["use SQLite"], closes=["Q2"], ruling=True)
        out = self.decide("D5", quote="yes")
        self.assertEqual(self.keys(), {"decision:NEB-1:Q3": None, "decision:NEB-1:D5": "confirmed"})
        self.assertIn("closed WAIT2 on the waiting list", out)

    def test_the_older_form_with_new_words_confirms_the_line_and_closes_its_item(self):
        self.decide(new=["use SQLite"], closes=["Q2"], ruling=True)
        self.decide("Q3: light theme", quote="light, please")
        self.assertIn(f'- Q3: light theme (product owner, {TODAY}; said: "light, please")', self.linear.body)
        self.assertEqual(self.keys(), {"decision:NEB-1:Q3": "confirmed", "decision:NEB-1:D5": None})

    def test_a_hand_decorated_id_is_read_as_its_id(self):
        self.linear.body = MAP.replace("- Q3: dark theme", "- **Q3**: dark theme")
        self.decide(new=["Clerk"], closes=["Q1"], quote="clerk")
        self.assertEqual(self.keys(), {"decision:NEB-1:Q3": None})
        self.decide("Q3", quote="yes, dark")
        self.assertEqual(self.keys(), {"decision:NEB-1:Q3": "confirmed"})

    def test_replacing_a_ruling_closes_its_item(self):
        self.decide(new=["use SQLite"], closes=["Q2"], ruling=True)
        self.decide(new=["use Postgres"], replaces="D5", ruling=True)
        self.assertEqual(self.keys(), {"decision:NEB-1:Q3": None, "decision:NEB-1:D5": "replaced", "decision:NEB-1:D6": None})

    def test_an_answer_closes_the_ask_that_named_the_question(self):
        self.fc_waiting.open_item(self.proj, "answer", "report:shop-orchestrator:t1", "NEB-1: 1 question Q1", ids=["Q1"])
        out = self.decide(new=["Clerk"], closes=["Q1"], quote="clerk")
        (item,) = [i for i in self.fc_waiting.load(self.proj)["items"] if i["kind"] == "answer"]
        self.assertEqual((item["closed_by"], item["ids"]), ("decided", []))
        self.assertIn("closed WAIT1 on the waiting list\n", out)
        self.assertEqual(self.waiting("answer"), [])

    def test_an_answer_closes_only_the_asks_about_its_own_issue(self):
        self.fc_waiting.open_item(self.proj, "answer", "report:a:t1", "NEB-1: 1 question Q1", ids=["Q1"], issue="NEB-1")
        self.fc_waiting.open_item(self.proj, "answer", "report:b:t2", "NEB-9: 1 question Q1", ids=["Q1"], issue="NEB-9")
        self.decide(new=["Clerk"], closes=["Q1"], quote="clerk")
        self.assertEqual((self.keys()["report:a:t1"], self.keys()["report:b:t2"]), ("decided", None))

    def test_an_ask_keeps_only_the_questions_still_open_on_the_map(self):
        self.fc_waiting.open_item(self.proj, "answer", "report:a:t1", "NEB-1: 2 questions Q1, Q7", ids=["Q1", "Q7"], issue="NEB-1")  # Q7 left the map
        self.fc_waiting.open_item(self.proj, "answer", "report:b:t2", "NEB-1: 2 questions Q2, Q8", ids=["Q2", "Q8"], issue="NEB-1")
        self.decide(new=["Clerk"], closes=["Q1"], quote="clerk")
        items = {i["key"]: i for i in self.fc_waiting.load(self.proj)["items"]}
        self.assertEqual(items["report:a:t1"]["closed_by"], "decided")
        self.assertEqual((items["report:b:t2"]["closed_by"], items["report:b:t2"]["ids"]), (None, ["Q2"]))

    def test_a_waiting_list_that_cannot_be_written_does_not_stop_the_decision(self):
        with mock.patch.object(fc.fc_waiting, "answered", side_effect=OSError("disk")):
            out = self.decide(new=["Clerk"], closes=["Q1"], quote="clerk")
        self.assertIn("- D5: Clerk (closes Q1)", self.linear.body)
        self.assertIn("waiting list not updated (disk)", out)
        self.assertIn("recorded on NEB-1: D5: Clerk", out)

    def test_a_damaged_waiting_list_of_any_kind_does_not_stop_the_decision(self):
        with mock.patch.object(fc.fc_waiting, "answered", side_effect=TypeError("ids")):
            out = self.decide(new=["Clerk"], closes=["Q1"], quote="clerk")
        self.assertIn("- D5: Clerk (closes Q1)", self.linear.body)
        self.assertIn("waiting list not updated (ids)", out)
        self.assertIn("recorded on NEB-1: D5: Clerk", out)

    def test_an_accepted_question_that_replaces_a_line_closes_that_lines_item(self):
        self.change_map()
        self.fc_waiting.open_item(self.proj, "confirm", "decision:NEB-1:D4", "D4: one store")
        self.decide(accept_all=True, quote="all as you say")
        self.assertEqual(self.keys()["decision:NEB-1:D4"], "replaced")

    def test_an_old_card_answer_that_strikes_a_line_closes_that_lines_item(self):
        self.linear.body = OLD_CARDS.replace("## Out of scope", self.OLD_CHANGE_CARD)
        self.fc_waiting.open_item(self.proj, "confirm", "decision:NEB-1:Q0", "Q0: Stripe")
        self.decide("C1-2: B", quote="paddle", change="C1")
        (item,) = self.fc_waiting.load(self.proj)["items"]
        self.assertEqual(item["closed_by"], "replaced")

    def test_a_decide_waits_for_another_writer_of_the_same_issue_and_reads_after_it(self):
        # #550: decide and `linear update --section` read the whole description and write it back, so the later write replaced the earlier
        read, out = threading.Event(), io.StringIO()
        gql = self.linear.gql
        self.linear.gql = lambda q, v: (read.set(), gql(q, v))[1]
        with fc.fc_linear_cmd.fc_linearlock.issue_lock("NEB-1"):
            t = threading.Thread(target=lambda: self.decide(new=["two stores"], quote="two"))
            t.start()
            self.assertFalse(read.wait(0.3), "decide read the map while another writer held the issue")
        t.join(10)
        self.assertTrue(read.is_set() and not t.is_alive())
        self.assertIn("- D5: two stores", self.linear.body)

    def test_a_write_another_writer_replaced_is_refused_and_never_reported_as_recorded(self):
        # the other writer's whole description lands right after decide's: the map no longer holds D5, and the old text is gone from it too
        other = MAP + "\n## Notes\n\ncodebase brief\n"
        update = self.linear.gql
        def replaced(q, v):
            out = update(q, v)
            if "issueUpdate" in q:
                self.linear.body = other
            return out
        self.linear.gql = replaced
        out = io.StringIO()
        with self.assertRaises(SystemExit) as e, contextlib.redirect_stdout(out):
            self.run_cmd(fc.fc_decide.cmd_decide, new=["two stores"], quote="two")
        self.assertIn("not recorded", str(e.exception.code))
        self.assertIn("two stores", str(e.exception.code))
        self.assertNotIn("recorded on", out.getvalue())

    def refuses(self, want, *a, **kw):
        before = self.linear.body
        with self.assertRaises(SystemExit) as e:
            self.decide(*a, **kw)
        self.assertIn(want, str(e.exception.code))
        self.assertEqual((self.linear.writes, self.linear.body), ([], before))
if __name__ == "__main__":
    unittest.main()
