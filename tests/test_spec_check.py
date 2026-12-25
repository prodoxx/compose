import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_ac

SETTLED = "## Not yet specified\n\nNone\n\n### Codebase brief\n\nWhere things live.\n\n### Grounding brief\n\nWhat Linear holds.\n\n## Plan\n\nThe plan."
STORY = {"id": "ENG-2", "title": "Story", "description": "## Acceptance criteria\n\n* it works", "status": "Todo", "blockedBy": []}
# What `compose tasks` printed before file_clashes was pulled out of it, plus the route column.
MAP = """
  acceptance criteria to tasks (a task names its criteria with `covers: AC1, AC3`):
    ENG-2 AC1 <- 001, 002, 003: it works
    ENG-2 proof unlabelled
"""
TASKS_OUT = """project p   3 tasks   stack order (bottom first): 001 <- 002 <- 003
  id   route                             title                                    after      linear    files | protected | test
  001  STANDARD test-first               T                                        -          ENG-3     a.go | 001_test.go | t
       proof unlabelled
  002  -                                 T                                        -          ENG-4     a.go | 002_test.go | t
       proof unlabelled
  003  DEEP fix-then-regression-test     T                                        001        ENG-5     b.go | 003_test.go | t
       proof 1 test

  WARNING two tasks own the same file (they must be one task, or one must be `after:` the other):
    a.go: 001, 002

  acceptance criteria to tasks (a task names its criteria with `covers: AC1, AC3`):
    ENG-2 AC1 <- 001, 002, 003: it works
    ENG-2 proof unlabelled

  run waves (each wave in parallel): 001, 002  then  003

  WARNING SERIAL CHAIN: 3 tasks run in 2 waves, mostly one after another. Keep an `after:` (blocked-by) only where a task needs another task's code or file; the stack puts a task above its `after:` tasks and orders the rest by id, so review order needs no `after:`.
"""


def task(ident, tid, blocked_by=(), crit="- works", **kv):
    kv = {"id": tid, "covers": "AC1", "files": f"{tid}.go", "protected": f"{tid}_test.go", "test": "t", **kv}
    desc = f"## Acceptance criteria\n{crit}\n\n```compose\n" + "\n".join(f"{k}: {v}" for k, v in kv.items()) + "\n```\n"
    return {"id": ident, "title": "T", "description": desc, "status": "Todo", "blockedBy": list(blocked_by), "parentId": "ENG-2"}


def routed(issue, *bullets):
    """The issue with a Route section of these bullets right above its compose block."""
    section = "## Route\n\n" + "\n".join(bullets) + "\n\n"
    return {**issue, "description": issue["description"].replace("```compose", section + "```compose")}


def data(issues, desc=SETTLED):
    return {"feature": {"id": "ENG-1", "title": "F", "description": desc}, "issues": [STORY, *issues]}


def check(issues, desc=SETTLED):
    return {i: (ok, level, gaps) for ok, i, level, gaps in fc.fc_spec.spec_check(data(issues, desc))}


def show_at(rev, files):
    """A fake `sh` that answers only `git show <rev>:<path>`, the one call that reads a file at a revision."""
    def sh(argv, *a, **kw):
        path = argv[2].partition(":")[2] if argv[:2] == ["git", "show"] and argv[2].startswith(rev + ":") else None
        return subprocess.CompletedProcess(argv, 0 if path in files else 128, files.get(path, ""), "")
    return sh


def branches(have=(), merged=()):
    """`compose tasks` and `spec-check` with git's answers about the project's task branches faked: these are the branches that exist and the ones merged."""
    facts = {"prefix": "fast/p/", "have": {f"fast/p/{t}" for t in have}, "merged": {f"fast/p/{t}" for t in merged}}
    return mock.patch.multiple(fc.fc_status, project_head=lambda *a: "head", branch_facts=lambda *a: facts)


def has(gaps, *kws):
    return any(k in g for g in gaps for k in kws)


class SpecCheck(unittest.TestCase):
    def run_cli(self, stdin=None, **kw):
        """The printed lines and the SystemExit (SystemExit(0) when it returns normally); no stdin reads the synced cache."""
        with mock.patch.object(sys, "stdin", io.StringIO(stdin or "")), mock.patch("sys.stdout", io.StringIO()) as out, branches():
            try:
                fc.fc_spec.cmd_spec_check(SimpleNamespace(**{"repo": ".", "project": None, **kw}, stdin=stdin is not None))
            except SystemExit as e:
                return out.getvalue().splitlines(), e
        return out.getvalue().splitlines(), SystemExit(0)

    def test_settled_feature_prints_only_pass_and_skips_canceled_issues(self):
        canceled = {**STORY, "id": "ENG-9", "description": "", "status": "Canceled"}
        done = {**STORY, "id": "ENG-8", "description": "An audit, finished.", "status": "Done"}  # no bullets, no tasks: nothing left to specify
        lines, e = self.run_cli(json.dumps(data([task("ENG-3", "001"), canceled, done])))
        self.assertIn(e.code, (0, None))
        self.assertEqual(lines[0], "PASS ENG-1 feature")
        self.assertEqual(sorted(lines[1:]), ["PASS ENG-2 story", "PASS ENG-3 task"])

    def test_a_piped_issue_in_linears_duplicate_or_wont_do_state_is_no_task_like_a_canceled_one(self):
        # #518: stdin has no state type, so the names Linear gives its canceled-type states are read as canceled, and a `statusType` says so for a team's own
        dup = {**task("ENG-4", "002"), "status": "Duplicate"}
        wont = {**task("ENG-5", "003"), "status": "Won’t Do"}
        own = {**task("ENG-6", "004"), "status": "Obsolete", "statusType": "canceled"}
        lines, e = self.run_cli(json.dumps(data([task("ENG-3", "001"), dup, wont, own])))
        self.assertEqual(sorted(lines), ["PASS ENG-1 feature", "PASS ENG-2 story", "PASS ENG-3 task"])

    def test_fail_line_exits_1_and_bad_stdin_names_the_shape(self):
        lines, e = self.run_cli(json.dumps(data([], "## Not yet specified\n\n- which color?")))
        self.assertEqual(e.code, 1)
        self.assertRegex(lines[0], r"^FAIL ENG-1 feature: [^;]+; [^;]+; [^;]+; [^;]+$")
        self.assertIn(fc.fc_tasks.SYNC_SHAPE, str(self.run_cli("not json")[1]))

    def test_each_feature_gap_alone(self):
        for desc, kw in ((SETTLED.replace("None", "- which color?"), "Not yet specified"),
                         (SETTLED.replace("### Codebase brief", "### Brief"), "Codebase brief"),
                         (SETTLED.replace("### Grounding brief", "### Brief"), "Grounding brief"),
                         (SETTLED.replace("## Plan", ""), "Plan")):
            ok, level, gaps = check([task("ENG-3", "001")], desc)["ENG-1"]
            self.assertEqual((ok, level, len(gaps), has(gaps, kw)), (False, "feature", 1, True), desc)

    def test_a_feature_without_a_grounding_brief_fails_spec_check(self):
        without = SETTLED.replace("### Grounding brief\n\nWhat Linear holds.\n\n", "")
        ok, _, gaps = check([task("ENG-3", "001")], without)["ENG-1"]
        self.assertEqual((ok, gaps), (False, ["no `### Grounding brief` section: run `compose ground build` and write it under the feature's Notes"]))
        self.assertEqual(check([task("ENG-3", "001")], SETTLED)["ENG-1"][2], [])
        empty = SETTLED.replace("Where things live.", "Empty repo: no code yet.")  # 0e: a new or empty repo's team lead writes this one line
        self.assertEqual(check([task("ENG-3", "001")], empty)["ENG-1"][2], [])

    def test_a_section_saying_none_passes_bare_or_as_a_bullet_in_both_sections(self):  # #552: fc_linear.open_questions already read these as no questions
        for name in ("Not yet specified", "Open questions"):
            for body in ("None.", "None", "none", "* None.", "- None", "- NONE.", "\n\n* None.\n"):
                ok, _, gaps = check([task("ENG-3", "001")], SETTLED.replace("## Not yet specified\n\nNone", f"## {name}\n\n{body}"))["ENG-1"]
                self.assertEqual((ok, gaps), (True, []), (name, body))
                self.assertEqual(fc.fc_linear.open_questions(f"## Open questions\n\n{body}\n"), [], body)

    def test_a_section_is_judged_by_all_its_lines_and_both_messages_say_none_is_accepted(self):
        for name in ("Not yet specified", "Open questions"):
            ok, _, gaps = check([task("ENG-3", "001")], SETTLED.replace("## Not yet specified\n\nNone", f"## {name}\n\n* None.\n* which color?"))["ENG-1"]
            self.assertEqual((ok, len(gaps), has(gaps, "holds * which color?"), has(gaps, "`None`")), (False, 1, True, True), name)

    def test_a_task_with_two_compose_blocks_fails_naming_their_ids(self):
        # a --section write that held a block put a second above the old one (#454); `compose tasks` reads only the first
        t = task("ENG-3", "001")
        twice = {**t, "description": t["description"] + "\n" + t["description"].split("\n\n", 1)[1].replace("001", "001b")}
        ok, _, gaps = check([twice])["ENG-3"]
        self.assertFalse(ok)
        self.assertTrue(has(gaps, "2 `compose` blocks (ids 001, 001b): a task has one, and only the first (id 001) is read by `compose tasks`, `run` and `spec-check`"), gaps)
        self.assertEqual(check([t])["ENG-3"][2], [])

    def test_compose_tasks_reads_the_block_spec_check_names_and_says_when_there_are_more(self):
        # #485: three tasks ended with 2 or 3 blocks; the list showed the first and said nothing, spec-check said "the first" without naming it
        t = task("ENG-3", "001", test="first test")
        twice = {**t, "description": t["description"] + "\n" + t["description"].replace("001", "001b").replace("first test", "second test")}
        gaps = check([twice])["ENG-3"][2]
        repo = Path(tempfile.mkdtemp())
        proj = repo / ".compose" / "p"
        (proj / "results").mkdir(parents=True)
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        fc.fc_tasks.sync_tasks(proj, data([twice]))
        out = io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=proj), mock.patch("sys.stdout", out), branches():
            fc.fc_spec.cmd_tasks(SimpleNamespace(repo=str(repo), project="p"))
        printed = out.getvalue()
        self.assertEqual((fc.fc_tasks.load_tasks(proj)[0]["id"], "first test" in printed, "second test" in printed), ("001", True, False))
        self.assertIn("WARNING an issue holds more than one compose block", printed)
        self.assertIn("    ENG-3: " + fc.fc_tasks.extra_blocks(twice["description"]) + "\n", printed)
        self.assertTrue(any(g.startswith(fc.fc_tasks.extra_blocks(twice["description"])) for g in gaps), gaps)

    def test_none_in_not_yet_specified_ignores_case_period_and_whitespace(self):
        for none in ("None.", "none", "NONE.", "  None  ", "None ."):
            ok, level, gaps = check([task("ENG-3", "001")], SETTLED.replace("None", none, 1))["ENG-1"]
            self.assertEqual((ok, gaps), (True, []), none)

    DESIGN = ("## Intent\n\nA shop.\n\n## Goals\n\n- sell\n\n## Non-goals\n\n- rent\n\n## Anti-goals\n\n- ads\n\n## Constraints\n\n- one box\n\n"
              "## Decided by the product owner\n\n- D1\n\n## My calls\n\n- SQLite\n\n## Left to the builder\n\n- names\n\n## Open questions\n\n"
              "## Decisions so far\n\n- D1: one store (product owner, 2026-10-25; said: \"one\")\n"
              "- D2: the design on ENG-1 is approved (product owner, 2026-10-25; said: \"go\")\n\n"
              "### Codebase brief\n\nWhere things live.\n\n### Grounding brief\n\nWhat Linear holds.\n\n## Plan\n\nThe plan.")

    def test_a_brainstormed_design_without_not_yet_specified_is_settled(self):
        ok, level, gaps = check([task("ENG-3", "001")], self.DESIGN)["ENG-1"]
        self.assertEqual((ok, gaps), (True, []))

    def test_an_open_question_left_on_the_design_fails_it(self):
        desc = self.DESIGN.replace("## Open questions\n\n", "## Open questions\n\nWhich payment provider?\n\n")
        ok, level, gaps = check([task("ENG-3", "001")], desc)["ENG-1"]
        self.assertEqual((ok, len(gaps), has(gaps, "Open questions"), has(gaps, "Which payment provider?")), (False, 1, True, True))

    def test_open_questions_under_not_yet_specified_still_fail_and_an_empty_section_is_settled(self):
        held = "## Not yet specified\n\n- Q1: Which auth? - Recommendation: Clerk - every screen signs in\n\n"
        ok, _, gaps = check([task("ENG-3", "001")], held + self.DESIGN)["ENG-1"]
        self.assertEqual((ok, has(gaps, "Not yet specified"), has(gaps, "Q1: Which auth?"), has(gaps, "answer its open questions with `compose decide`")), (False, True, True, True))
        self.assertFalse(has(gaps, "card"))
        card = "## Not yet specified\n\nQ1. Which auth?\nA. Clerk - affects: billing\nB. JWT - affects: work\nRecommendation: A\n\n"
        ok, _, gaps = check([task("ENG-3", "001")], card + self.DESIGN)["ENG-1"]
        self.assertEqual((ok, has(gaps, "Q1. Which auth?")), (False, True))
        ok, _, gaps = check([task("ENG-3", "001")], "## Not yet specified\n\n" + self.DESIGN)["ENG-1"]
        self.assertEqual((ok, gaps), (True, []))

    def test_tasks_chained_by_blocked_by_may_share_a_file(self):
        issues = [task("ENG-3", "001", files="a.go"), task("ENG-4", "002", ["ENG-3"], files="a.go"), task("ENG-5", "003", ["ENG-4"], files="a.go")]
        self.assertFalse(has(check(issues)["ENG-1"][2], "a.go"))

    def test_a_reads_entry_must_name_a_file_inside_the_repo(self):
        r = check([task("ENG-3", "001", reads="src/keywords.ts, 940bd04:src/cases.ts"), task("ENG-4", "002", reads="/etc/passwd, ../x.ts, src/*.ts, 940bd04:../y")])
        self.assertEqual(r["ENG-3"], (True, "task", []))
        self.assertTrue(not r["ENG-4"][0] and len([g for g in r["ENG-4"][2] if "`reads:`" in g]) == 4, r["ENG-4"])

    def test_story_and_task_gaps(self):
        r = check([task("ENG-3", "001"), task("ENG-4", "002", files="x.go, y.go, z.go"), task("ENG-5", "003", crit="- a\n" * 6),
                   task("ENG-6", "004", files=""), task("ENG-7", "005", protected=""),
                   task("ENG-9", "007", crit="- prints the line\n\nSignatures and exact lines come from the contract."),
                   {**STORY, "id": "ENG-10"}, {**STORY, "id": "ENG-11", "description": "## Acceptance criteria\n\nTBD"}])
        self.assertEqual((r["ENG-1"][0], r["ENG-2"][0], r["ENG-3"]), (True, True, (True, "task", [])))  # its test is not written yet
        for i, *kws in (("ENG-4", "owns 3 files"), ("ENG-5", "Acceptance criteria"), ("ENG-6", "files"), ("ENG-7", "protected"),
                        ("ENG-9", "implementers never see"), ("ENG-10", "task"), ("ENG-11", "Acceptance criteria")):
            self.assertTrue(not r[i][0] and has(r[i][2], *kws), (i, r[i]))
        self.assertTrue(check([{**STORY, "id": "ENG-10"}])["ENG-10"][0])  # no issue has parentId: a story needs no task
        bare, marked = {**STORY, "id": "ENG-12"}, {**STORY, "id": "ENG-13", "description": STORY["description"] + "\n\nGroundwork: dependency bump"}
        r = check([task("ENG-3", "001"), bare, marked])
        self.assertTrue(not r["ENG-12"][0] and has(r["ENG-12"][2], "task"), r["ENG-12"])
        self.assertTrue(not r["ENG-13"][0] and has(r["ENG-13"][2], "task"), r["ENG-13"])  # a Groundwork line never excuses a story

    def test_criteria_fold_nested_bullets_and_continuations(self):
        parse = lambda body: fc.fc_tasks.parse_criteria("## Acceptance criteria\n" + body)
        self.assertEqual(parse("- a\n* b\n"), ["a", "b"])
        for pad in ("  ", "    "):
            self.assertEqual(parse(f"* Sheet shows one example per role:\n{pad}* primary\n{pad}* ghost\n* other"),
                             ["Sheet shows one example per role: primary; ghost", "other"])
        self.assertEqual(parse("* wraps onto\n  a second line\n* next"), ["wraps onto a second line", "next"])
        self.assertEqual(parse("  - indented base\n  - same level\n    - child"), ["indented base", "same level; child"])

    def test_numbered_and_plain_given_when_then_criteria_count(self):  # #435
        parse = lambda body: fc.fc_tasks.parse_criteria("## Acceptance criteria\n\n" + body)
        self.assertEqual(parse("1. Given a user, then a price.\n2) Given a payer, then it succeeds.\n   wrapped\n"),
                         ["Given a user, then a price.", "Given a payer, then it succeeds. wrapped"])
        self.assertEqual(parse("**1.** Given a user\nWhen they scan\nThen they see a price\n**2.** Given a payer\n"),
                         ["Given a user When they scan Then they see a price", "Given a payer"])
        self.assertEqual(parse("Given a user\nWhen they scan\nThen a price\n\nGiven a payer\nThen it succeeds\n"),
                         ["Given a user When they scan Then a price", "Given a payer Then it succeeds"])
        self.assertEqual(parse("* **1.** Given a user\n  * When they scan\n*emphasis* wraps\n"), ["**1.** Given a user; When they scan *emphasis* wraps"])
        ac = ["AC1: Given I am logged in, When I click Download, Then a PDF downloads.", "AC2: Given no report, When I click Download, Then I see why."]
        self.assertEqual(parse("- " + ac[0] + "\n- " + ac[1] + "\n"), ac)  # the form 0w asks of a feature and a story
        self.assertEqual(parse(ac[0] + "\n" + ac[1] + "\n"), ac)  # a person typed them with no bullets
        self.assertEqual(parse("**AC1:** Given I am logged in\nWhen I click Download\nThen a PDF downloads\n\nAC2. Given no report\n"),
                         ["**AC1:** Given I am logged in When I click Download Then a PDF downloads", "AC2. Given no report"])
        story = {**STORY, "id": "ENG-2", "description": STORY["description"].split("## Acceptance criteria")[0]
                 + "## Acceptance criteria\n\n1. Given a user, when they scan, then they see a price.\n"}
        self.assertFalse(has(check([story])["ENG-2"][2], "no bullet"), check([story])["ENG-2"])

    def test_qa_checklists_and_change_notes_are_no_criteria(self):  # #564
        ac = [f"AC{n}: Given a, When b{n}, Then c" for n in range(1, 4)]
        body = ("\n".join("* " + c for c in ac) + "\n\nQA additions (user flow, unhappy paths)\n\nUser flow\n\n- [ ] Upload a new resume\n- [x] Press \"Upload\"\n"
                "**Unhappy paths**\n- [ ] Offline\n\nChange notes\n\n* 2026-12-10 Misty (QA): Added user-flow AC.\n* 2026-12-11 C1 (planner): AC1 follows the design\n")
        parse = lambda b: fc.fc_tasks.parse_criteria("## Acceptance criteria\n\n" + b + "\n## Next\n")
        self.assertEqual(parse(body), ac)  # no label line glued onto AC3, no checkbox, no note
        self.assertEqual([n for n, _ in fc_ac.numbered("## Acceptance criteria\n\n" + body)], [1, 2, 3])
        story = {**STORY, "id": "ENG-2", "description": "## Acceptance criteria\n\n" + body}
        r = check([story, {**task("ENG-3", "001", covers="AC1, AC2, AC3"), "parentId": story["id"]}])["ENG-2"]
        self.assertFalse(has(r[2], "too big", "no task"), r)
        # a story with no AC labels: the checkbox and the note still never count, and the plain lines still read as before
        self.assertEqual(parse("* one\n* two\n- [ ] check\n* 2026-12-10 Name (QA): note\n* three"), ["one", "two", "three"])
        self.assertEqual(parse("* wraps\ncontinues here\n* two"), ["wraps continues here", "two"])
        self.assertEqual([n for n, _ in fc_ac.numbered("## Acceptance criteria\n* one\n* two\n")], [1, 2])

    def test_size_lint_counts_top_level_bullets_only(self):
        sub = "".join(f"  * s{n}\n" for n in range(6))
        self.assertFalse(has(check([task("ENG-3", "001", crit=f"* parent:\n{sub}* two")])["ENG-3"][2], "Acceptance criteria"))

    def test_lockfiles_never_count_toward_the_file_cap(self):
        got = check([task("ENG-3", "001", files="server/go.mod, server/go.sum, server/db/migrate.go"),
                     task("ENG-4", "002", files="app/package.json, app/package-lock.json, app/src/session.ts"),
                     task("ENG-5", "003", files="Cargo.toml, Cargo.lock, src/a.rs, src/b.rs")])
        self.assertEqual((got["ENG-3"], got["ENG-4"]), ((True, "task", []), (True, "task", [])))
        self.assertTrue(has(got["ENG-5"][2], "owns 3 files"), got["ENG-5"])

    def test_serial_chain_and_file_clashes(self):
        chain = [task("ENG-3", "001"), task("ENG-4", "002", ["ENG-3"]), task("ENG-5", "003", [{"id": "ENG-4", "title": "T"}])]
        self.assertTrue(has(check(chain)["ENG-1"][2], "wave"))
        self.assertEqual(fc.fc_spec.file_clashes([]), {})
        tasks = [{"id": "001", "files": ["a.go"]}, {"id": "002", "files": ["a.go", "b.go"]}, {"id": "003", "files": ["c.go"]}]
        self.assertEqual(fc.fc_spec.file_clashes(tasks), {"a.go": ["001", "002"]})
        two = [task("ENG-3", "001", files="a.go"), task("ENG-4", "002", files="a.go"),
               task("ENG-5", "003", files="b.go"), task("ENG-6", "004", files="b.go")]
        g, = [g for g in check(two)["ENG-1"][2] if "a.go" in g]
        self.assertTrue("a.go: 001, 002" in g and "b.go: 003, 004" in g, g)
        self.assertEqual(g.count(g[:min(g.index("a.go"), g.index("b.go"))]), 1, g)  # the explanation leads, once

    def test_a_task_naming_code_another_task_owns_needs_an_after_on_it(self):
        miss = lambda *t: fc.fc_spec.missing_after(list(t))
        shrink = {"id": "001", "files": ["bin/fc_shrink.py"], "body": "", "test": "t"}
        cmd = {"id": "002", "files": ["bin/fc_shrink.py"], "body": "", "test": "t", "after": "001"}
        jev = {"id": "004", "files": ["bin/fc_jev.py"], "body": "Call `fc_shrink.shrink(p, tmp)` on every jpg.", "test": "t"}
        self.assertEqual(miss(shrink, cmd, jev), {"004": {"001": ["bin/fc_shrink.py"]}})  # the first owner, not the one that adds on top of it
        for after in ("001", "002"):  # a path to any owner, direct or through another task, orders it
            self.assertEqual(miss(shrink, cmd, dict(jev, after=after)), {})
        self.assertEqual(miss(dict(shrink, after="004"), jev), {})  # the owner waits for it instead
        for body in ("import fc_shrink", "see bin/fc_shrink.py", "see bin/fc_shrink and fc_shrink.shrink"):
            self.assertEqual(miss(shrink, dict(jev, body=body)), {"004": {"001": ["bin/fc_shrink.py"]}}, body)
        self.assertEqual(miss(shrink, dict(jev, body="", test="python3 -m unittest tests.test_x; python3 bin/fc_shrink.py")), {"004": {"001": ["bin/fc_shrink.py"]}})
        for body in ("see bin/fc_shrink_extra.py and old/bin/fc_shrink.py", "the shrink step", "fc_shrinker.run(x)", "tests in bin/fc_shrink.test.py"):  # a lookalike names nothing
            self.assertEqual(miss(shrink, dict(jev, body=body)), {}, body)
        self.assertEqual(miss(shrink, dict(jev, files=["bin/fc_shrink.py"])), {})  # the same file is the file clash's to report
        for owner, body in (("app/src/lib/api.ts", "returns api.Identity and api.NewRouter"), ("server/api/api.go", "from api import x"), ("app/package.json", "imports from package X")):
            self.assertEqual(miss(dict(shrink, files=[owner]), dict(jev, body=body)), {}, body)  # a bare stem names a module only in Python (stem.name, import stem) and JS/TS (require)
        for owner, body in (("app/src/lib/limit-message.ts", "Delete app/src/lib/limit-message.test.ts."), ("app/src/app/[threadId]/page.tsx", "app/src/app/[threadId]/page.test.tsx")):
            self.assertEqual(miss(dict(shrink, files=[owner]), dict(jev, body=body)), {}, body)  # a test file's path does not name its source
        for owner, body in (("app/src/lib/api.ts", "require('./api')"), ("app/package.json", "see app/package.json"), ("app/src/lib/limit-message.ts", "see app/src/lib/limit-message.")):
            self.assertEqual(miss(dict(shrink, files=[owner]), dict(jev, body=body)), {"004": {"001": [owner]}}, body)
        for owner, body in (("app/src/lib/auth.ts", "see app/src/lib/auth-client.ts"), ("app/.env.example", "set it in app/.env"),
                            ("app/.env", "copy app/.env.example"), ("app/src/lib/auth.ts", "app/src/lib/auth.ts-old")):
            self.assertEqual(miss(dict(shrink, files=[owner]), dict(jev, body=body)), {}, body)  # a hyphen goes on the name; a dotfile's suffix is part of it
        for owner, body in (("app/.env.example", "add it to app/.env.example."), ("app/src/lib/auth.ts", "see app/src/lib/auth - the server half")):
            self.assertEqual(miss(dict(shrink, files=[owner]), dict(jev, body=body)), {"004": {"001": [owner]}}, body)
        self.assertEqual(miss(dict(shrink, files=["app/package-lock.json"]), dict(jev, body="app/package-lock.json")), {})  # generated
        self.assertEqual(miss(dict(shrink, kind="design"), jev), {})  # a design task builds a page, not code
        self.assertEqual(fc.fc_spec.missing_after_text(miss(shrink, jev)), ["004 names bin/fc_shrink.py, which 001 owns: add `after: 001`"])

    def test_a_task_naming_only_code_already_on_the_base_needs_no_after(self):
        base = {"bin/fc_tasks.py": {"load_tasks", "code_tasks"}}
        miss = lambda body: fc.fc_spec.missing_after([owner, dict(user, body=body)], lambda path, name: name in base.get(path, ()))
        owner = {"id": "001", "files": ["bin/fc_tasks.py"], "body": "Add a new helper to fc_tasks.", "test": "t"}
        user = {"id": "002", "files": ["bin/fc_other.py"], "body": "", "test": "t"}
        for body in ("Call fc_tasks.load_tasks (exists on trunk) from the new command.", "from fc_tasks import load_tasks, code_tasks"):
            self.assertEqual(miss(body), {}, body)
        # a name the base lacks is the owner's to add; the path or a bare import says nothing of which part it needs
        for body in ("Call fc_tasks.new_helper.", "fc_tasks.load_tasks and fc_tasks.new_helper", "from fc_tasks import load_tasks, new_helper",
                     "Call fc_tasks.load_tasks in bin/fc_tasks.py", "import fc_tasks; fc_tasks.load_tasks"):
            self.assertEqual(miss(body), {"002": {"001": ["bin/fc_tasks.py"]}}, body)

    def test_package_scripts_reads_what_a_check_runs_and_where(self):
        ps = fc.fc_spec.package_scripts
        self.assertEqual(ps("bun run build-storybook"), [("package.json", "build-storybook")])
        self.assertEqual(ps("cd app && . /x/smoke.env && bun --bun run prisma generate && bun run test:storybook"),
                         [("app/package.json", "prisma"), ("app/package.json", "test:storybook")])
        self.assertEqual(ps("cd ./web; npm run lint || pnpm run e2e"), [("web/package.json", "lint"), ("web/package.json", "e2e")])
        for c in ("bun test", "yarn build", "make build", "cd /abs/app && bun run x", "cd .. && bun run x", "bun --cwd app run x", "FOO=1 bun run x"):
            self.assertEqual(ps(c), [], c)  # nothing it can tell is a script of a package.json it can name

    def test_base_scripts_are_scripts_dependencies_and_installed_bins_at_the_base(self):
        with tempfile.TemporaryDirectory() as d:
            at_base = {"app/package.json": json.dumps({"scripts": {"build": "vite build"}, "devDependencies": {"prisma": "6"}})}
            Path(d, "app").mkdir(); Path(d, "app", "package.json").write_text(json.dumps({"scripts": {"build-storybook": "storybook build"}}))  # the worktree is not the base
            Path(d, "node_modules", ".bin").mkdir(parents=True); Path(d, "node_modules", ".bin", "tsc").write_text("")
            with mock.patch.object(fc.fc_core, "sh", show_at("HEAD", at_base)):
                has = fc.fc_spec.base_scripts(d, "HEAD")
                self.assertEqual([n for n in ("build", "prisma", "tsc") if not has("app/package.json", n)], [])
                self.assertFalse(has("app/package.json", "build-storybook"))
                self.assertFalse(has("web/package.json", "build"))  # no package.json at the base defines nothing

    def test_a_check_running_a_script_the_base_lacks_needs_a_toolchain_task_that_adds_it(self):
        checks = ["bun run build", "bun run build-storybook"]
        scripts = lambda pkg, name: name == "build"
        gaps = lambda issues: fc.fc_spec.spec_check(data(issues), checks, scripts=scripts)[0][3]
        self.assertEqual(gaps([task("ENG-3", "001")]), ["verify check `bun run build-storybook` runs build-storybook, which package.json does not define "
                         "on the base, and no task adds it: put it in the `kind: toolchain` task that sets its tool up, or drop the check"])
        self.assertEqual(gaps([task("ENG-3", "001", files="package.json, bun.lock")]), ["verify check `bun run build-storybook` runs build-storybook, "
                         "which package.json does not define on the base: make the task of 001 that sets its tool up `kind: toolchain`, so its "
                         "layer goes below groundwork and every layer can run the check"])
        self.assertEqual(gaps([task("ENG-3", "001", files="package.json, bun.lock", kind="toolchain")]), [])
        self.assertEqual(fc.fc_spec.spec_check(data([task("ENG-3", "001")]), checks)[0][3], [])  # no base to read says nothing

    def test_the_base_is_read_from_git_at_the_given_revision(self):
        at_base = {"m.py": "import os\nX = 1\nA, (B, C) = 1, (2, 3)\nT: int = 0\n\ndef f():\n    inner = 1\n\nclass K: pass\nasync def g(): pass\n", "bad.py": "def broken(:\n"}
        with mock.patch.object(fc.fc_core, "sh", show_at("HEAD", at_base)):
            defined = fc.fc_spec.base_definitions("d", "HEAD")
            self.assertEqual([n for n in ("X", "A", "B", "C", "T", "f", "K", "g") if not defined("m.py", n)], [])
            for path, name in (("m.py", "inner"), ("m.py", "os"), ("m.py", "later"), ("bad.py", "broken"), ("gone.py", "f")):
                self.assertFalse(defined(path, name), (path, name))
            self.assertFalse(fc.fc_spec.base_definitions("d", "")("m.py", "X"))  # no base revision defines nothing

    def test_spec_check_and_tasks_say_which_after_a_task_is_missing(self):
        brief = lambda **kv: task("ENG-4", "002", files="b.go", crit="- calls `a.go` Run", **kv)
        owner = task("ENG-3", "001", files="a.go")
        self.assertEqual(check([owner, brief()])["ENG-4"], (False, "task", ["002 names a.go, which 001 owns: add `after: 001`"]))
        self.assertEqual(check([owner, brief(), task("ENG-5", "003", ["ENG-3"], files="c.go", crit="- calls `a.go` Run")])["ENG-5"], (True, "task", []))
        self.assertEqual(check([owner, task("ENG-4", "002", ["ENG-3"], files="b.go", crit="- calls `a.go` Run")])["ENG-4"], (True, "task", []))
        repo = Path(tempfile.mkdtemp())
        proj = repo / ".compose" / "p"
        (proj / "results").mkdir(parents=True)
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        def printed(*issues):
            fc.fc_tasks.sync_tasks(proj, data(list(issues)))
            out = io.StringIO()
            with mock.patch.object(fc.fc_core, "project_dir", return_value=proj), mock.patch("sys.stdout", out), branches():
                fc.fc_spec.cmd_tasks(SimpleNamespace(repo=str(repo), project="p"))
            return out.getvalue()
        self.assertIn("WARNING a task names code another task owns, with no `after:` on it", printed(owner, brief()))
        self.assertIn("\n    002 names a.go, which 001 owns: add `after: 001`\n", printed(owner, brief()))
        self.assertNotIn("names code another task owns", printed(owner, task("ENG-4", "002", ["ENG-3"], files="b.go", crit="- calls `a.go` Run")))

    def test_serial_chain_counts_only_tasks_left_to_run(self):
        chain = [{**task("ENG-3", "001"), "status": "In Review"}, {**task("ENG-4", "002", ["ENG-3"]), "status": "Done"},
                 task("ENG-5", "003", ["ENG-4"])]
        self.assertTrue(check(chain)["ENG-1"][0], check(chain)["ENG-1"])
        repo = Path(tempfile.mkdtemp())
        proj = repo / ".compose" / "p"
        (proj / "results").mkdir(parents=True)
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        fc.fc_tasks.sync_tasks(proj, data([task("ENG-3", "001"), task("ENG-4", "002", ["ENG-3"]), task("ENG-5", "003", ["ENG-4"])]))
        for tid in ("001", "002"):  # passed layers, their branches not merged yet
            (proj / "results" / f"{tid}.json").write_text('{"status": "passed"}')
        out = io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=proj), mock.patch("sys.stdout", out), branches(have=("001", "002")):
            fc.fc_spec.cmd_tasks(SimpleNamespace(repo=str(repo), project="p"))
        self.assertIn("run waves (each wave in parallel): 003\n", out.getvalue())
        self.assertNotIn("SERIAL CHAIN", out.getvalue())

    def test_tasks_prints_the_stack_order_the_chain_builds_with_a_task_above_a_higher_id_it_is_after(self):
        """A re-plan made 012 and 013 wait on 025: `tasks` stacks them above it, before and after their branches exist, as the chain
        does, and a merged task is no layer."""
        repo = Path(tempfile.mkdtemp())
        proj = repo / ".compose" / "p"
        (proj / "results").mkdir(parents=True)
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        (proj / "verify.json").write_text('{"task_prefix": "fast/p/"}')
        fc.fc_tasks.sync_tasks(proj, data([task("ENG-3", "011"), task("ENG-4", "012", ["ENG-3", "ENG-7"]), task("ENG-5", "013", ["ENG-3", "ENG-7"]),
                                           task("ENG-6", "024"), task("ENG-7", "025", ["ENG-6"]), task("ENG-8", "026", files="z.go")]))
        def header(have=(), merged=()):
            out = io.StringIO()
            with mock.patch.object(fc.fc_core, "project_dir", return_value=proj), mock.patch("sys.stdout", out), contextlib.suppress(SystemExit), branches(have, merged):  # until a layer passes, this plan is a serial chain
                fc.fc_spec.cmd_tasks(SimpleNamespace(repo=str(repo), project="p"))
            return out.getvalue().splitlines()[0].partition("stack order (bottom first): ")[2]
        (proj / "results" / "026.json").write_text('{"status": "passed"}')
        self.assertEqual(header(("026",), ("026",)), "011 <- 024 <- 025 <- 012 <- 013")  # no layer is built yet
        built = ("011", "012", "013", "024", "025")
        for tid in built:
            (proj / "results" / f"{tid}.json").write_text('{"status": "passed"}')
        with mock.patch.object(fc.fc_worktree, "task_branches", return_value={f"fast/p/{t}": None for t in built}):
            chain = [b.removeprefix("fast/p/") for b in fc.fc_worktree.stack_order(repo, proj)]
        self.assertEqual((header(built + ("026",), ("026",)), " <- ".join(chain)), ("011 <- 024 <- 025 <- 012 <- 013",) * 2)

    def clash_tasks(self, cache=None):
        """`compose tasks` of three synced tasks, two sharing a.go, 001 and 003 routed; `cache` edits tasks.json first."""
        clash = [routed(task("ENG-3", "001", files="a.go"), "* workflow: test-first", "* depth: STANDARD", "* decided by: jev"),
                 task("ENG-4", "002", files="a.go"),
                 routed(task("ENG-5", "003", ["ENG-3"], files="b.go"), "- depth: DEEP", "- decided by: fallback", "- workflow: fix-then-regression-test", "- proof: 1 test")]
        repo = Path(tempfile.mkdtemp())
        proj = repo / ".compose" / "p"
        proj.mkdir(parents=True)
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        fc.fc_tasks.sync_tasks(proj, data(clash, ""))
        if cache:
            path = proj / "results" / "tasks.json"
            path.write_text(json.dumps(cache(json.loads(path.read_text()))))
        out = io.StringIO()
        self.exit_code = 0
        with mock.patch.object(fc.fc_core, "project_dir", return_value=proj), mock.patch("sys.stdout", out), branches():
            try:
                fc.fc_spec.cmd_tasks(SimpleNamespace(repo=str(repo), project="p"))
            except SystemExit as e:
                self.exit_code = e.code
        return clash, proj, out.getvalue()

    def test_tasks_exits_1_on_a_serial_chain_after_printing_it(self):
        _, _, out = self.clash_tasks()
        self.assertIn("WARNING SERIAL CHAIN", out)
        self.assertEqual(self.exit_code, 1)

    def test_route_is_a_dash_for_an_issue_missing_from_the_cache_or_a_cache_without_issues(self):
        wide = lambda r: f"{r:33}"
        _, _, out = self.clash_tasks(lambda c: {**c, "issues": {k: v for k, v in c["issues"].items() if k != "ENG-5"}})
        self.assertEqual(out, TASKS_OUT.replace("proof 1 test", "proof unlabelled").replace(wide("DEEP fix-then-regression-test"), wide("-")).replace("001, 002, 003: it works", "001, 002: it works"))  # 003 is not in the cache: no child of the story
        _, _, out = self.clash_tasks(lambda c: {k: v for k, v in c.items() if k != "issues"})
        self.assertEqual(out, TASKS_OUT.replace("proof 1 test", "proof unlabelled").replace(wide("DEEP fix-then-regression-test"), wide("-")).replace(wide("STANDARD test-first"), wide("-")).replace(MAP, ""))

    def test_synced_cache_prints_what_stdin_prints(self):
        d = data([task("ENG-3", "001"), {**STORY, "id": "ENG-11", "description": "TBD"}])
        repo = Path(tempfile.mkdtemp())
        proj = repo / ".compose" / "p"
        proj.mkdir(parents=True)
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        fc.fc_tasks.sync_tasks(proj, d)
        with mock.patch.object(fc.fc_core, "project_dir", return_value=proj):
            lines, e = self.run_cli(repo=str(repo), project="p")
        want, we = self.run_cli(json.dumps(d))
        self.assertTrue(any(l.startswith("FAIL ENG-11") for l in want), want)
        self.assertEqual((lines, e.code), (["spec-check: the project's repo list was not checked (no Linear key)", *want], we.code))

    def test_a_task_whose_test_is_a_verify_check_runs_the_whole_suite_and_fails(self):
        d = data([task("ENG-3", "001", test="go  test ./..."), task("ENG-4", "002", test="go test ./b -run '^TestB'")])
        repo = Path(tempfile.mkdtemp())
        proj = repo / ".compose" / "p"
        proj.mkdir(parents=True)
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        (proj / "verify.json").write_text(json.dumps({"checks": ["go vet ./...", "go test ./..."]}))
        fc.fc_tasks.sync_tasks(proj, d)
        with mock.patch.object(fc.fc_core, "project_dir", return_value=proj):
            lines, e = self.run_cli(repo=str(repo), project="p")
        self.assertEqual(e.code, 1)
        self.assertIn("PASS ENG-4 task", lines)
        bad, = [l for l in lines if l.startswith("FAIL ENG-3 task")]
        self.assertIn("`test:` is the verify check `go  test ./...`, the whole suite: run only this task's test", bad)
        self.assertIn("PASS ENG-3 task", self.run_cli(json.dumps(d))[0])  # stdin has no verify.json to compare with


class DeleteLine(unittest.TestCase):
    """Task 013 (NEB-934): delete: parsed from the compose block; spec-check and the 2-file cap with delete: paths."""

    def test_a_delete_only_task_passes_and_one_with_neither_still_fails(self):
        got = check([task("ENG-3", "001", files="", delete="old.go, old/"), task("ENG-4", "002", files=""),
                      task("ENG-5", "003", files="", delete="")])
        self.assertEqual(got["ENG-3"], (True, "task", []))
        for i in ("ENG-4", "ENG-5"):
            self.assertFalse(got[i][0])
            self.assertTrue(has(got[i][2], "empty `files:`"), got[i])

    def test_a_delete_only_task_still_reports_its_other_gaps(self):
        ok, _, gaps = check([task("ENG-3", "001", crit="\n".join(f"- c{n}" for n in range(6)), files="", protected="", delete="old.go")])["ENG-3"]
        self.assertFalse(ok)
        self.assertTrue(has(gaps, "6 bullets"), gaps)
        self.assertFalse(has(gaps, "empty `protected:`"), gaps)
        self.assertFalse(has(gaps, "empty `files:`"), gaps)

class BeyondAnImplementer(unittest.TestCase):
    """8 of 38 missed tasks on one machine had a brief that asked for what an implementer cannot do: delete a file, `git mv`, `uv lock`,
    draw a PNG. Each cost an attempt and a re-plan; spec-check now says so before the run."""

    def gaps(self, crit, **kv):
        return check([task("ENG-3", "001", crit=crit, **kv)])["ENG-3"][2]

    def test_a_brief_that_tells_the_implementer_to_delete_or_rename_names_the_route_that_can(self):
        g = self.gaps("- the workflow is renamed\n\nRun `git mv .github/workflows/pr-build-dev.yml .github/workflows/pr-build-qa.yml`.")
        self.assertTrue(has(g, "`git mv .github/workflows/pr-build-dev.yml .github/workflows/pr-build-qa.yml`") and has(g, "`delete:`") and has(g, "kind: hand"), g)
        for cmd in ("rm tests/old_test.go", "git rm -r scripts", "mv a.go b.go"):
            self.assertTrue(has(self.gaps(f"- gone\n\nThen `{cmd}`."), f"`{cmd}`"), cmd)
        g = self.gaps("- the harness is gone\n\nDelete `scripts/` and `tests/test_e2e_driver.py`, then remove the file `tools/run.sh`.")
        self.assertTrue(has(g, "scripts/, tests/test_e2e_driver.py, tools/run.sh") and has(g, "`delete:`"), g)
        self.assertEqual(self.gaps("- the harness is gone\n\nDelete `scripts/` and `tests/test_e2e_driver.py`.", delete="scripts/, tests/test_e2e_driver.py"), [])
        self.assertEqual(self.gaps("- gone\n\nRemove `scripts/old/run.sh`.", delete="scripts/"), [])  # under a `delete:` directory

    def test_what_a_brief_removes_inside_a_file_is_no_file_to_delete(self):
        for text in ("Remove the `hover:opacity-90` class from `src/button.ts`.", "Delete the `company` prop.", "Remove `Button.Root` and `props.id`.", "Remove `w-1/2` and the `/v4/auth/me` call.",
                     "Removes `application/json` from the header list.", "The test does `rm -rf dist` itself.", "Do not delete `src/keep.ts`: only its export changes."):
            self.assertEqual(self.gaps(f"- works\n\n{text}", test="rm -rf dist && go test ./..."), [], text)

    def test_a_package_manager_command_needs_the_package_file_in_files_and_a_form_the_guard_allows(self):
        g = self.gaps("- http2 works\n\nRegenerate `uv.lock` with `uv lock`.", files="server/app.py")
        self.assertTrue(has(g, "`uv lock`") and has(g, "`files:`"), g)
        self.assertEqual(self.gaps("- http2 works\n\nRegenerate `uv.lock` with `uv lock`, then `uv add 'httpx[http2]>=0.27'`.", files="pyproject.toml, uv.lock"), [])
        self.assertEqual(self.gaps("- zod is there\n\nRun `bun add zod@4` in `app/`.", files="app/package.json, bun.lock"), [])
        g = self.gaps("- zod is newer\n\nRun `bun update zod`.", files="package.json, bun.lock")
        self.assertTrue(has(g, "`bun update zod`") and has(g, "`bun install` and `bun add <package>[@version]`"), g)
        g = self.gaps("- deps\n\nRun `pip install httpx` and `poetry lock`.", files="pyproject.toml")
        self.assertTrue(has(g, "`pip install httpx`, `poetry lock`") and has(g, "kind: hand"), g)
        self.assertEqual(self.gaps("- builds\n\nThe check is `bun install && bun run build`.", files="src/a.ts", test="bun install && bun run build"), [])  # the task's own check, which compose runs

    def test_a_file_only_a_program_can_make_is_a_hand_task(self):
        g = self.gaps("- the icon exists", files="qa-icons/icon-128.png, public/font.woff2")
        self.assertTrue(has(g, "qa-icons/icon-128.png, public/font.woff2") and has(g, "kind: hand"), g)
        self.assertEqual(self.gaps("- the icon exists", files="qa-icons/icon.svg, src/a.ts"), [])  # text, which an implementer writes
        self.assertEqual(self.gaps("- the icon exists\n\nRun `git mv a.png b.png` and `uv lock`.", files="qa-icons/icon-128.png", kind="hand", protected=""), [])  # built by hand: nothing to refuse


class StaleTicket(unittest.TestCase):
    """A story went to In Review still opening with "Not shaped yet. Needs a deep dive." and holding a readiness question nobody would
    ever answer; spec-check now fails a ticket whose own lines its state contradicts."""

    def test_a_story_or_feature_that_says_what_is_no_longer_true_fails(self):
        shaped = ("Not shaped yet. Needs a deep dive.\n\n## Tech doc\n\nhttps://linear.app/d/1\n\n## Acceptance criteria\n\n* it works\n\n"
                  "## Open questions\n\n* ENG-2's tech doc is not approved yet (readiness check, 2026-11-11)\n")
        stale_story = {**STORY, "description": shaped, "status": "In Review", "labels": ["Story", "deep-dive"]}
        r = fc.fc_spec.spec_check({"feature": {"id": "ENG-1", "title": "F", "description": SETTLED}, "issues": [stale_story, task("ENG-3", "001")]})
        got = {i: (ok, gaps) for ok, i, _, gaps in r}
        self.assertFalse(got["ENG-2"][0])
        for want in ('"Not shaped yet"', '"Needs a deep dive"', "readiness check"):
            self.assertTrue(has(got["ENG-2"][1], want), (want, got["ENG-2"]))
        waiting = {**STORY, "description": shaped, "status": "Backlog", "labels": ["Story", "needs-shaping"]}
        r = fc.fc_spec.spec_check({"feature": {"id": "ENG-1", "title": "F", "description": SETTLED}, "issues": [waiting, task("ENG-3", "001")]})
        self.assertEqual(next(gaps for _, i, _, gaps in r if i == "ENG-2"), [])  # still waiting to be shaped: every line is true
        r = fc.fc_spec.spec_check({"feature": {"id": "ENG-1", "title": "F", "description": "Not shaped yet.\n\n" + SETTLED}, "issues": [STORY, task("ENG-3", "001")]})
        self.assertTrue(has(next(gaps for _, i, _, gaps in r if i == "ENG-1"), '"Not shaped yet"'))


def story(ident, n, status="Todo", sub=""):
    crit = "\n".join(f"* c{i}{sub}" for i in range(n))
    return {"id": ident, "title": "All the screens, every flow", "description": f"## Acceptance criteria\n\n{crit}", "status": status, "blockedBy": []}


class StoryTooBig(unittest.TestCase):
    """Task 001 (NEB-1266): a story with more than 5 criteria fails spec-check and is warned about in `compose tasks`."""

    def issues(self, *stories):  # each story gets a child task, so "no task" is never one of its gaps
        return [x for n, s in enumerate(stories) for x in (s, {**task(f"T-{n}", f"{n:03}", covers=", ".join(f"AC{k}" for k in range(1, len(fc.fc_tasks.parse_criteria(s["description"])) + 1))), "parentId": s["id"]})]

    def test_spec_check_fails_a_story_over_five_criteria_naming_its_count(self):
        gap = lambda n: f"too big: {n} criteria under `## Acceptance criteria` (max 5)"
        issues = self.issues(story("ENG-20", 7), story("ENG-24", 6), story("ENG-22", 5), story("ENG-23", 5, sub="\n  * part\n  * more"),
                             story("ENG-26", 9, "Canceled"))
        issues.append(task("ENG-27", "009", crit="\n".join(f"- c{i}" for i in range(7))))
        got = check(issues)
        self.assertEqual(got["ENG-20"], (False, "story", [gap(7)]))
        self.assertEqual(got["ENG-24"], (False, "story", [gap(6)]))
        for i in ("ENG-22", "ENG-23"):
            self.assertEqual(got[i], (True, "story", []))
        self.assertNotIn("ENG-26", got)
        self.assertFalse(has(got["ENG-27"][2], "criteria under", "too big"), got["ENG-27"])
        lines, e = SpecCheck.run_cli(self, json.dumps(data(issues)))
        self.assertEqual(e.code, 1)
        self.assertIn(f"FAIL ENG-20 story: {gap(7)}", lines)

    def tasks_out(self, issues):
        repo = Path(tempfile.mkdtemp())
        proj = repo / ".compose" / "p"
        proj.mkdir(parents=True)
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        fc.fc_tasks.sync_tasks(proj, data(issues))
        out = io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=proj), mock.patch("sys.stdout", out), branches():
            fc.fc_spec.cmd_tasks(SimpleNamespace(repo=str(repo), project="p"))
        return out.getvalue()

    def test_tasks_warns_each_story_over_five_in_cache_order_and_skips_canceled_and_tasks(self):
        many = "\n".join(f"- c{i}" for i in range(7))
        out = self.tasks_out(self.issues(story("ENG-30", 8), story("ENG-22", 5), story("ENG-26", 9, "Canceled"), story("ENG-20", 6))
                            + [task("ENG-27", "009", crit=many)])
        self.assertIn("\n\n  WARNING STORY TOO BIG: split it into thinner stories before cutting its tasks:\n"
                      "    ENG-30: 8 criteria (max 5)\n    ENG-20: 6 criteria (max 5)\n", out)
        self.assertNotIn("ENG-26:", out)
        self.assertNotIn("ENG-27:", out)
        self.assertNotIn("STORY TOO BIG", self.tasks_out(self.issues(story("ENG-22", 5), story("ENG-26", 9, "Canceled"))))


class DesignAndHandTasks(unittest.TestCase):
    """A design task names `nodes:`, never `files:` or `protected:`; a Task-labelled issue without a block is a hand task, never a story."""

    def test_design_task_is_checked_for_nodes_not_files(self):
        design = lambda ident, tid, nodes: task(ident, tid, files="", protected="", kind="design", nodes=nodes,
                                                test=f"compose figma judge --project p --only {tid}")
        got = check([design("ENG-3", "001", "Primitives/Color"), design("ENG-4", "002", "")])
        self.assertEqual(got["ENG-3"], (True, "task", []))
        self.assertEqual(got["ENG-4"], (False, "task", ["empty `nodes:`"]))

    def test_task_labelled_issue_without_a_block_is_a_hand_task_of_its_story(self):
        lowfi = {**story("ENG-5", 6, "Done"), "labels": ["Task"], "parentId": "ENG-4"}
        got = check([task("ENG-3", "001"), {**story("ENG-4", 1), "parentId": "ENG-1"}, lowfi])
        self.assertEqual((got["ENG-4"], got["ENG-5"]), ((True, "story", []), (True, "hand task", [])))
        out = StoryTooBig.tasks_out(self, [task("ENG-3", "001"), lowfi])
        self.assertNotIn("STORY TOO BIG", out)
        lines, e = SpecCheck.run_cli(self, json.dumps(data([task("ENG-3", "001"), lowfi])))
        self.assertIn("PASS ENG-5 hand task", lines)



FULL = "scenario: s\ngiven: g\nwhen: w\nthen: t\ntest_type: unit\noracle: o"


def with_block(issue, *scenarios):
    block = "```scenarios\n" + "\n".join(f"id: {n}\n{s}" for n, s in scenarios) + "\n```"
    return {**issue, "description": issue["description"].replace("```compose", "## Test plan\n\n" + block + "\n\n```compose")}


class ScenarioGaps(unittest.TestCase):
    def gaps(self, *scenarios, crit="- a\n- b"):
        return check([with_block(task("ENG-3", "001", crit=crit), *scenarios)])["ENG-3"]

    def test_a_complete_block_passes_and_negative_cases_are_optional(self):
        self.assertEqual(self.gaps((1, FULL), (2, FULL + "\nnegative_cases: n")), (True, "task", []))

    def test_missing_and_empty_keys_are_named_in_order_per_scenario(self):
        no_given_oracle = FULL.replace("given: g\n", "").replace("oracle: o", "oracle:")
        ok, _, gaps = self.gaps((1, FULL), (2, no_given_oracle))
        self.assertEqual((ok, gaps), (False, ["scenario 2 lacks given, oracle"]))
        self.assertEqual(self.gaps((1, FULL.replace("scenario: s\n", "")))[2][0], "scenario 1 lacks scenario")

    def test_ids_not_one_to_k_fail_with_the_criteria_count(self):
        ok, _, gaps = self.gaps((1, FULL), (3, FULL))
        self.assertEqual((ok, gaps), (False, ["scenario ids 1, 3 do not match the 2 criteria (expected 1 to 2)"]))
        self.assertEqual(self.gaps((2, FULL), (1, FULL))[2], ["scenario ids 2, 1 do not match the 2 criteria (expected 1 to 2)"])
        self.assertEqual(self.gaps((1, FULL), crit="- a\n- b\n- c")[2], ["scenario ids 1 do not match the 3 criteria (expected 1 to 3)"])

    def test_a_line_shaped_like_a_key_with_a_capital_or_a_digit_is_named_not_merged_silently(self):
        ok, _, gaps = self.gaps((1, FULL + "\nGiven: also g\nstep2: run it\nnot a key: x"), (2, FULL))
        self.assertEqual((ok, gaps), (False, [
            "scenario line `Given: also g` is read as more text of the key above it: a key is lowercase letters and _ (`given:`)",
            "scenario line `step2: run it` is read as more text of the key above it: a key is lowercase letters and _"]))

    def test_a_scenario_without_an_id_shows_a_question_mark_and_both_gaps_come_in_order(self):
        gaps = self.gaps((1, FULL), ("", "scenario: s"))[2]
        self.assertEqual(gaps[0], "scenario 2 lacks id, given, when, then, test_type, oracle")
        self.assertEqual(gaps[1], "scenario ids 1, ? do not match the 2 criteria (expected 1 to 2)")


class ProofLabels(unittest.TestCase):
    """What a task's `files:`, `test:` and scenarios hold agrees with the `test` and `check` labels of its Route section."""
    NO_TEST = "no criterion of this task is labelled `test`: "

    def gaps(self, proof, workflow="implement-then-test", crit="- a\n- b", scenarios=(), status="Todo", **kv):
        issue = task("ENG-3", "001", crit=crit, **{"protected": "", **kv})
        if scenarios:
            issue = with_block(issue, *scenarios)
        return check([{**(routed(issue, f"* workflow: {workflow}", *([f"* proof: {proof}"] if proof else [])) if workflow else issue), "status": status}])["ENG-3"][2]

    def test_a_task_that_owns_a_test_file_with_no_test_criterion_is_a_gap(self):
        gaps = self.gaps("1 check, 2 check", "check-only", files="src/card.js, tests/card.test.js", test="bun test tests/card.test.js")
        self.assertEqual(gaps, [self.NO_TEST + "drop tests/card.test.js from `files:` and make `test:` an existing check"])
        grep = self.gaps("1 check, 2 check", "check-only", files="src/card.js", test="grep -q 'shows a badge' tests/card.test.js && bun test tests/card.test.js")
        self.assertEqual(grep, [self.NO_TEST + "make `test:` an existing check"])
        self.assertEqual(self.gaps("1 check, 2 check", "check-only", files="src/card.js", test="bun test tests/card.test.js"), [])  # an existing test file is an existing check

    def test_a_test_criterion_whose_check_runs_no_test_file_it_owns_is_a_gap(self):
        gap = " labelled `test`: name the unit's test file in `files:` and run it in `test:`"
        self.assertEqual(self.gaps("1 test", crit="- a", files="src/parse.js", test="bun run typecheck"), ["criterion 1 is" + gap])
        self.assertEqual(self.gaps("1 test, 2 test", files="src/parse.js, src/parse.test.js", test="bun run typecheck"), ["criteria 1, 2 are" + gap])
        for files, test in (("src/parse.js, src/parse.test.js", "bun test src/parse.test.js"), ("web/src/a.ts, web/src/a.test.ts", "cd web && bun test src/a.test.ts"),
                            ("bin/x.py, tests/test_x.py", "python3 -m unittest tests.test_x"), ("cart/cart.go, cart/cart_test.go", "go test ./cart -run TestTotal"),
                            ("app/user.rb, spec/user_spec.rb", "bundle exec rspec spec/user_spec.rb")):
            self.assertEqual(self.gaps("1 check, 2 test", files=files, test=test), [], test)

    def test_an_unlabelled_task_and_a_protected_task_are_read_as_before(self):
        kv = {"files": "src/x.js, tests/y.test.js", "test": "grep -q z tests/y.test.js"}
        self.assertEqual(self.gaps(None, None, route="check-only", **kv), [])
        self.assertEqual(self.gaps(None, None, **kv), ["empty `protected:`"])
        self.assertEqual(self.gaps("1 check, 2 check", protected="tests/x.test.js", **kv), [])
        self.assertEqual(self.gaps("1 check, 2 check", "check-only", status="Done", **kv), [])  # a built task is judged on its code
        self.assertEqual(self.gaps("1 test, 2 test", "test-first", files="", delete="old/", test="bun run build"), [])  # no turn, so nobody to write a test

    def test_a_task_a_policy_forces_to_test_first_still_owes_a_protected_test(self):
        self.assertEqual(self.gaps("1 test, 2 test", "test-first", files="src/x.js", test="bun run build"), ["empty `protected:`"])
        sure = lambda choice: {"choice": choice, "probabilities": {choice: 0.9}, "confidence": 0.9}
        state = {"criteria": ["a", "b"], "bug": {"label": False}, "test": None}
        with mock.patch.object(fc.fc_models, "jev_ask", return_value={"answers": {"depth": sure("STANDARD"), "proof1": sure("TEST"), "proof2": sure("CHECK")}}):  # implement-then-test, but for the policy
            route = fc.fc_route.fc_routejev.decide({}, {}, state, [{"name": "Payments", "checks": []}], [], dict)
        proof = ", ".join(f"{n} {p}" for n, p in enumerate(route["proofs"], 1))
        self.assertEqual(self.gaps(proof, route["workflow"], files="src/x.js, src/x.test.js", test="bun test src/x.test.js"), ["empty `protected:`"])

    def test_scenarios_name_the_criteria_labelled_test_only(self):
        kv = {"files": "src/x.js, src/x.test.js", "test": "bun test src/x.test.js"}
        self.assertEqual(self.gaps("1 check, 2 test", scenarios=[(2, FULL)], **kv), [])
        self.assertEqual(self.gaps("1 check, 2 test", scenarios=[(1, FULL), (2, FULL)], **kv), ["scenario ids 1, 2 do not match the criteria labelled `test` (expected 2)"])
        self.assertEqual(self.gaps("1 check, 2 check", "check-only", scenarios=[(1, FULL)], files="src/x.js"), ["scenario ids 1 do not match the criteria labelled `test` (expected none)"])
        self.assertEqual(self.gaps("1 check, 2 check", scenarios=[(1, FULL), (2, FULL)], protected="src/x.test.js", files="src/x.js"), [])
        self.assertEqual(self.gaps("1 check, 2 check", "check-only", scenarios=[(1, FULL), (2, FULL)], status="Done", files="src/x.js"), [])  # built before it was labelled

    def test_the_test_file_a_test_label_asks_for_is_not_counted_toward_the_file_cap(self):
        kv = {"files": "src/a.js, src/b.js, spec/a_spec.rb", "test": "rspec spec/a_spec.rb"}
        self.assertEqual(self.gaps("1 check, 2 test", **kv), [])
        self.assertEqual(self.gaps("1 check, 2 check", "check-only", **kv), ["too big: owns 3 files (max 2)"])
        self.assertEqual(self.gaps("1 check, 2 test", **{**kv, "files": "src/a.js, src/b.js, src/c.js, spec/a_spec.rb"}), ["too big: owns 3 files (max 2)"])


class SharedTestFile(unittest.TestCase):
    """Every writer's test is collected onto the project branch before `run`, so a task whose `test:` runs a whole file other open
    tasks also write to fails its gate on their tests until they land; its command filters by its own test names instead."""
    WHOLE = "bunx vitest run src/CaseFile.test.tsx"

    def shared(self, *tests, blocked=()):
        """spec-check of 001 and 002, both protecting shared_test.go, with these `test:` commands; `blocked` makes 002 wait on 001."""
        a, b = tests
        issues = [task("ENG-3", "001", protected="shared_test.go", test=a), task("ENG-4", "002", ["ENG-3"] if blocked else (), protected="shared_test.go", test=b)]
        got = check(issues)
        return [[g for g in got[i][2] if "shared_test.go" in g] for i in ("ENG-3", "ENG-4")]

    def test_a_name_filter_is_told_from_a_whole_file_run(self):
        for cmd in ("bunx vitest run src/a.test.tsx -t 'CaseFile tab row'", "npx jest a.test.ts --testNamePattern 'row'", "npx jest a.test.ts -t=row",
                    "go test ./pkg -run '^TestRow$'", "pytest tests/test_a.py -k row", "pytest tests/test_a.py::test_row", "npx mocha a.spec.js --grep row",
                    "npx playwright test a.spec.ts -g 'row'", "node --test --test-name-pattern row a.test.js", "dotnet test --filter Name~Row", "bun test a.test.ts -t row"):
            self.assertTrue(fc.fc_tasks.name_filter(cmd), cmd)
        for cmd in (self.WHOLE, "go test ./pkg", "pytest tests/test_a.py", "npx jest a.test.ts", "bun test a.test.ts", "cd web && bunx vitest run src/a.test.tsx --reporter dot", ""):
            self.assertFalse(fc.fc_tasks.name_filter(cmd), cmd)

    def test_two_open_tasks_on_one_file_each_need_a_filter_and_the_gap_names_the_other(self):
        a, b = self.shared(self.WHOLE, self.WHOLE)
        self.assertEqual((len(a), len(b)), (1, 1))
        self.assertTrue("002" in a[0] and "001" in b[0], (a, b))
        a, b = self.shared(self.WHOLE + " -t 'one'", self.WHOLE + " -t 'two'")
        self.assertEqual((a, b), ([], []))
        a, b = self.shared(self.WHOLE + " -t 'one'", self.WHOLE)
        self.assertEqual((a, len(b)), ([], 1))

    def test_the_writers_brief_asks_for_names_the_filter_matches_only_when_the_command_has_one(self):
        meta = {"id": "001", "title": "T", "files": ["a.go"], "protected": ["s_test.go"], "body": "", "test": "go test ./a -run '^TestRow'"}
        self.assertIn("name filter", fc.fc_briefs.test_brief(meta, ""))
        self.assertNotIn("name filter", fc.fc_briefs.test_brief({**meta, "test": "go test ./a"}, ""))

    def test_a_task_above_the_other_sharer_through_after_may_run_the_whole_file_but_the_one_below_may_not(self):
        a, b = self.shared(self.WHOLE, self.WHOLE, blocked=True)
        self.assertEqual((len(a), b), (1, []))

    def test_a_sharer_already_in_review_or_done_counts_for_nothing(self):
        for state in ("In Review", "Done"):
            issues = [task("ENG-3", "001", protected="shared_test.go", test=self.WHOLE), {**task("ENG-4", "002", protected="shared_test.go", test=self.WHOLE), "status": state}]
            self.assertEqual([g for g in check(issues)["ENG-3"][2] if "shared_test.go" in g], [], state)

    def test_tasks_warns_once_per_whole_file_run_on_a_shared_file(self):
        shared = [task("ENG-3", "001", protected="s_test.go", test="go test ./a"), task("ENG-4", "002", protected="s_test.go", test="go test ./a -run '^TestTwo$'"),
                  task("ENG-5", "003", protected="s_test.go", test="go test ./a")]
        repo = Path(tempfile.mkdtemp())
        proj = repo / ".compose" / "p"
        proj.mkdir(parents=True)
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        fc.fc_tasks.sync_tasks(proj, data(shared, ""))
        out = io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=proj), mock.patch("sys.stdout", out), branches():
            try:
                fc.fc_spec.cmd_tasks(SimpleNamespace(repo=str(repo), project="p"))
            except SystemExit:
                pass
        lines = out.getvalue().splitlines()
        warned = [l.strip() for l in lines if l.strip().startswith(("001:", "002:", "003:")) and "s_test.go" in l]
        self.assertEqual(len([l for l in lines if "WARNING" in l and "s_test.go" not in l and "whole" in l.lower()]), 1, lines)
        self.assertEqual([w[:4] for w in warned], ["001:", "003:"])
        self.assertTrue("002, 003" in warned[0] and "001, 002" in warned[1], warned)


AC3 = {**STORY, "description": "## Acceptance criteria\n\n- AC1: Given a, When b, Then c\n- AC2: Given d, When e, Then f\n- AC3: Given g, When h, Then i"}


class CriteriaTrace(unittest.TestCase):
    """#555: every acceptance criterion of a story is named by a task's `covers:`."""

    def run_check(self, *tasks, story=AC3):
        r = fc.fc_spec.spec_check({"feature": {"id": "ENG-1", "title": "F", "description": SETTLED}, "issues": [story, *tasks]})
        return next((ok, gaps) for ok, i, _, gaps in r if i == story["id"])

    def test_a_criterion_no_task_names_fails_the_story_and_names_it(self):
        ok, gaps = self.run_check(task("ENG-3", "001", covers="AC1"), task("ENG-4", "002", covers="AC2"))
        self.assertEqual((ok, len(gaps), has(gaps, "AC3 has no task", "Given g")), (False, 1, True))

    def test_every_criterion_named_passes_whichever_task_names_it(self):
        self.assertEqual(self.run_check(task("ENG-3", "001", covers="AC1, AC3"), task("ENG-4", "002", covers="2")), (True, []))

    def test_a_story_whose_tasks_name_none_fails_with_the_line_to_add_and_the_tasks_still_pass(self):
        t = task("ENG-3", "001")
        t["description"] = t["description"].replace("covers: AC1\n", "")
        ok, gaps = self.run_check(t)
        self.assertEqual((ok, has(gaps, "no task names the criteria it covers", "covers: AC1, AC2, AC3")), (False, True))
        self.assertTrue(check([t])["ENG-3"][0])

    def test_a_task_naming_a_criterion_the_story_lacks_fails_the_story(self):
        ok, gaps = self.run_check(task("ENG-3", "001", covers="AC1, AC2, AC3, AC4"))
        self.assertEqual((ok, gaps), (False, ["task 001 `covers:` AC4, which the story does not have"]))

    def test_a_criterion_without_a_label_is_numbered_by_its_place(self):
        plain = {**STORY, "description": "## Acceptance criteria\n\n* one\n* two"}
        self.assertEqual(self.run_check(task("ENG-3", "001", covers="AC1"), story=plain)[1][0][:25], "AC2 has no task (two): na")
        self.assertEqual(self.run_check(task("ENG-3", "001", covers="AC1, AC2"), story=plain), (True, []))

    def test_tasks_prints_each_criterion_with_its_tasks_and_warns_of_one_with_none(self):
        clash = [task("ENG-3", "001", covers="AC1"), task("ENG-4", "002", covers="AC1, AC2", files="b.go")]
        repo = Path(tempfile.mkdtemp())
        proj = repo / ".compose" / "p"
        proj.mkdir(parents=True)
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        fc.fc_tasks.sync_tasks(proj, {**data(clash, ""), "issues": [AC3, *clash]})
        out = io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=proj), mock.patch("sys.stdout", out), branches():
            fc.fc_spec.cmd_tasks(SimpleNamespace(repo=str(repo), project="p"))
        self.assertIn("    ENG-2 AC1 <- 001, 002: AC1: Given a, When b, Then c\n    ENG-2 AC2 <- 002: AC2: Given d, When e, Then f\n"
                      "    ENG-2 AC3 <- NO TASK: AC3: Given g, When h, Then i\n", out.getvalue())
        self.assertIn("WARNING a story's criterion is named by no task", out.getvalue())
        self.assertIn("ENG-2: AC3 has no task", out.getvalue())


KNOWN = fc.fc_repos.Known("acme/api", [("acme/api", "the API"), ("acme/web", "the web app"), ("acme/engine", "")], {"acme/api": "/r/api", "acme/web": "/r/web"})


def issue(ident, tid, blocked_by=(), repo=None, **kv):
    """A task that passes every rule but the repo ones, its block naming `repo` when given."""
    return task(ident, tid, blocked_by, **({"repo": repo} if repo else {}), **kv)


def payload(*issues):
    return data(list(issues))


def at_head(objects=None):
    """spec-check with git's answer to what each path is at HEAD of another repo faked: {(checkout, path): "blob" or "tree"}."""
    return mock.patch.object(fc.fc_spec, "kind_at", side_effect=lambda repo, path: (objects or {}).get((str(repo), path)))


class RepoRules(unittest.TestCase):
    """spec-check against the Linear project's `## Repos` list: each task names a listed repo checked out here, and the cross-task
    rules hold within each repo, since two repos never share a file, a stack or a run wave."""

    def run_spec(self, *issues, repos=KNOWN, bases=None):
        with at_head():
            return fc.fc_spec.spec_check(payload(*issues), repos=repos, bases=bases or {})

    def gaps_of(self, *issues, repos=KNOWN, bases=None):
        return {ident: gaps for ok, ident, level, gaps in self.run_spec(*issues, repos=repos, bases=bases) if level == "task"}

    def feature_gaps(self, *issues, repos=KNOWN):
        return next(gaps for ok, ident, level, gaps in self.run_spec(*issues, repos=repos) if level == "feature")

    def test_a_task_with_no_repo_fails_and_names_the_choices(self):
        self.assertIn("no `repo:`: name one of acme/api, acme/web, acme/engine", self.gaps_of(issue("ENG-1", "001"))["ENG-1"])

    def test_an_empty_list_says_so_and_what_fills_it(self):
        none = KNOWN._replace(listed=[], paths={})
        for bad in ({}, {"repo": "acme/api"}):
            self.assertEqual(self.gaps_of(issue("ENG-1", "001", **bad), repos=none)["ENG-1"], ["the project lists no repos: run compose linear project in each checkout"], bad)

    def test_a_repo_off_the_list_fails(self):
        self.assertIn("`repo: acme/other` is not in the project's Repos (acme/api, acme/web, acme/engine)", self.gaps_of(issue("ENG-1", "001", repo="acme/other"))["ENG-1"])

    def test_a_listed_repo_that_is_not_on_this_machine_fails(self):
        self.assertIn("`repo: acme/engine` is not on this machine: run `compose linear project` in its checkout", self.gaps_of(issue("ENG-1", "001", repo="acme/engine"))["ENG-1"])

    def test_tasks_of_this_repo_and_of_a_linked_repo_pass(self):
        got = self.gaps_of(issue("ENG-1", "001", repo="acme/api"), issue("ENG-2", "002", repo="Acme/Web"))
        self.assertEqual(got, {"ENG-1": [], "ENG-2": []})

    def test_this_repo_in_another_case_is_this_repo(self):
        self.assertEqual(self.gaps_of(issue("ENG-1", "001", repo="ACME/API")), {"ENG-1": []})

    def test_two_repos_may_each_own_a_file_of_the_same_path(self):
        both = (issue("ENG-1", "001", repo="acme/api", files="src/index.ts"), issue("ENG-2", "002", repo="acme/web", files="src/index.ts"))
        self.assertEqual(self.gaps_of(*both), {"ENG-1": [], "ENG-2": []})
        self.assertFalse(has(self.feature_gaps(*both), "src/index.ts"), self.feature_gaps(*both))  # a clash is the feature's gap

    def test_two_tasks_of_one_other_repo_still_clash_on_a_file(self):
        # the brief looked in the tasks' gaps; a clash is the feature's gap, as it was before repos
        got = self.feature_gaps(issue("ENG-1", "001", repo="acme/web", files="src/index.ts"), issue("ENG-2", "002", repo="acme/web", files="src/index.ts"))
        self.assertIn("two tasks of acme/web own the same file (they must be one task, or one must be `after:` the other): src/index.ts: 001, 002", got)

    def test_a_delete_path_missing_from_the_other_repo_fails(self):
        # acme/web at /r/web holds no old.ts at its HEAD
        self.assertIn("`delete:` old.ts is not in acme/web", self.gaps_of(issue("ENG-1", "001", repo="acme/web", delete="old.ts"))["ENG-1"])

    def test_delete_and_plain_reads_paths_must_be_at_the_head_of_the_other_repo(self):
        # what the working tree holds counts for nothing: the other checks read that repo at HEAD, and `run` deletes with `git rm -r`, so a
        # `delete:` may name a directory where a `reads:` must name a file
        head = {("/r/web", "old.ts"): "blob", ("/r/web", "lib"): "tree", ("/r/web", "lib/api.ts"): "blob"}
        t = issue("ENG-1", "001", repo="acme/web", delete="old.ts, lib/, gone.ts", reads="lib/api.ts, HEAD~1:was.ts, lib, lib/none.ts")
        with at_head(head):
            got = fc.fc_spec.spec_check(payload(t), repos=KNOWN, bases={})
        self.assertEqual(next(g for ok, i, level, g in got if level == "task"),
                         ["`delete:` gone.ts is not in acme/web", "`reads:` lib is not in acme/web", "`reads:` lib/none.ts is not in acme/web"])

    def test_a_path_another_task_of_that_repo_makes_is_no_gap(self):
        # spec-check run in acme/web passes it, so it passes here: the planner passes it in one repo for the whole story
        maker = issue("ENG-1", "001", repo="acme/web", files="src/new.ts, lib/gen/a.ts")
        user = issue("ENG-2", "002", ["ENG-1"], repo="acme/web", reads="src/new.ts", delete="lib/gen/, src/new.ts", files="src/use.ts")
        self.assertEqual(self.gaps_of(maker, user)["ENG-2"], [])
        apart = issue("ENG-3", "003", repo="acme/api", files="src/other.ts")  # a task of another repo makes nothing in acme/web
        got = self.gaps_of(apart, issue("ENG-2", "002", repo="acme/web", reads="src/other.ts", delete="src/"))
        self.assertEqual(got["ENG-2"], ["`delete:` src/ is not in acme/web", "`reads:` src/other.ts is not in acme/web"])
        self.assertEqual(self.gaps_of(issue("ENG-1", "001", repo="acme/web", files="lib/genx.ts"), issue("ENG-2", "002", repo="acme/web", delete="lib/gen"))["ENG-2"],
                         ["`delete:` lib/gen is not in acme/web"])  # a file beside the directory is not under it

    def test_kind_at_asks_git_what_the_path_is_at_head(self):
        answers = {"HEAD:a.py": (0, "blob\n"), "HEAD:lib": (0, "tree\n")}
        sh = lambda argv, cwd, check=True: subprocess.CompletedProcess(argv, *(answers.get(argv[-1]) or (128,  "")), "")
        with mock.patch.object(fc.fc_core, "sh", side_effect=sh) as asked:
            self.assertEqual([fc.fc_spec.kind_at("/r/web", p) for p in ("a.py", "lib", "none.py")], ["blob", "tree", None])
        self.assertEqual(asked.call_args_list[0].args, (["git", "cat-file", "-t", "HEAD:a.py"], "/r/web"))

    def test_a_task_with_an_unusable_repo_is_checked_with_this_repos_tasks(self):
        for bad in ({}, {"repo": "acme/other"}, {"repo": "acme/engine"}):
            mine = issue("ENG-1", "001", repo="acme/api", files="src/index.ts")
            got = self.feature_gaps(mine, issue("ENG-2", "002", files="src/index.ts", **bad))
            self.assertTrue(has(got, "two tasks own the same file (they must be one task, or one must be `after:` the other): src/index.ts: 001, 002"), (bad, got))
            chain = [mine, issue("ENG-2", "002", ["ENG-1"], **bad), issue("ENG-3", "003", ["ENG-2"], repo="acme/api")]
            self.assertIn("serial chain: 3 tasks run in 3 waves, mostly one after another", self.feature_gaps(*chain), bad)

    def test_a_repo_with_no_name_has_no_task_of_its_own_by_name(self):
        nameless = KNOWN._replace(own=None)
        got = self.gaps_of(issue("ENG-1", "001", repo="acme/api", files="src/index.ts"), issue("ENG-2", "002", repo="acme/web", files="src/index.ts"), repos=nameless)
        self.assertEqual(got, {"ENG-1": [], "ENG-2": []})  # acme/api is another listed repo checked out here, so the two never clash
        both = [issue("ENG-1", "001", repo="acme/api", files="src/index.ts"), issue("ENG-2", "002", repo="acme/api", files="src/index.ts")]
        self.assertTrue(has(self.feature_gaps(*both, repos=nameless), "two tasks of acme/api own the same file"))
        self.assertIn("no `repo:`: name one of acme/api, acme/web, acme/engine", self.gaps_of(issue("ENG-1", "001"), repos=nameless)["ENG-1"])

    def test_a_blocked_by_from_a_task_with_an_unusable_repo_to_another_repos_task_is_no_after(self):
        got = self.gaps_of(issue("ENG-1", "001", repo="acme/web"), issue("ENG-2", "002", ["ENG-1"], kind="toolchain"))
        self.assertFalse(has(got["ENG-2"], "drop its `after:`"), got)

    def test_a_blocked_by_across_repos_is_no_after(self):
        # it holds the task until the other repo's lands and never stacks: a toolchain task may have one, and it chains no wave
        got = self.run_spec(issue("ENG-1", "001", repo="acme/api"), issue("ENG-2", "002", ["ENG-1"], repo="acme/api"),
                            issue("ENG-3", "003", ["ENG-2"], repo="acme/web", kind="toolchain"))
        self.assertEqual({i: g for ok, i, level, g in got if level in ("task", "feature")}, {"ENG-1": [], "ENG-2": [], "ENG-3": []})
        chained = self.run_spec(issue("ENG-1", "001", repo="acme/web"), issue("ENG-2", "002", ["ENG-1"], repo="acme/web", kind="toolchain"))
        self.assertTrue(has(dict((i, g) for ok, i, level, g in chained if level == "task")["ENG-2"], "drop its `after:` (blocked-by 001)"))

    def test_the_serial_chain_is_counted_per_repo(self):
        chain = [issue("ENG-1", "001", repo="acme/web"), issue("ENG-2", "002", ["ENG-1"], repo="acme/web"), issue("ENG-3", "003", ["ENG-2"], repo="acme/web")]
        self.assertIn("serial chain in acme/web: 3 tasks run in 3 waves, mostly one after another", self.feature_gaps(*chain))
        self.assertIn("serial chain: 3 tasks run in 3 waves, mostly one after another", self.feature_gaps(*chain, repos=None))

    def test_a_task_names_code_only_its_own_repos_tasks_own_and_reads_that_repos_base(self):
        uses = lambda ident, tid, repo: issue(ident, tid, repo=repo, crit="- calls `lib.go` and `lib.thing`", files=f"{tid}.go")
        owner = issue("ENG-1", "001", repo="acme/web", files="lib.go")
        self.assertEqual(self.gaps_of(owner, uses("ENG-2", "002", "acme/api"))["ENG-2"], [])
        self.assertTrue(has(self.gaps_of(owner, uses("ENG-2", "002", "acme/web"))["ENG-2"], "add `after: 001`"))
        py = issue("ENG-1", "001", repo="acme/web", files="lib.py")
        user = issue("ENG-2", "002", repo="acme/web", crit="- calls `lib.thing`")
        self.assertTrue(has(self.gaps_of(py, user)["ENG-2"], "add `after: 001`"))
        on_web = {"acme/web": lambda path, name: (path, name) == ("lib.py", "thing")}
        self.assertEqual(self.gaps_of(py, user, bases=on_web)["ENG-2"], [])

    def test_a_verify_check_as_test_fails_only_this_repos_task(self):
        with at_head():
            got = {i: g for ok, i, level, g in fc.fc_spec.spec_check(payload(issue("ENG-1", "001", repo="acme/api", test="go test ./..."), issue("ENG-2", "002", repo="acme/web", test="go test ./...")),
                                                                     checks=["go test ./..."], repos=KNOWN, bases={}) if level == "task"}
        self.assertTrue(has(got["ENG-1"], "is the verify check"))
        self.assertEqual(got["ENG-2"], [])

    def test_a_done_task_is_never_checked_for_its_repo(self):
        # merged before the project listed its repos, or its repo since dropped: Done is left alone (the spec), on a list of one repo too
        one = KNOWN._replace(listed=[("acme/api", "the API")])
        for bad in ({}, {"repo": "acme/other"}, {"repo": "acme/engine"}):
            self.assertEqual(self.gaps_of(issue("ENG-1", "001", **bad) | {"status": "Done"}, repos=one), {"ENG-1": []}, bad)
        head = {("/r/web", "old.ts"): None}
        with at_head(head):
            got = fc.fc_spec.spec_check(payload(issue("ENG-1", "001", repo="acme/web", delete="old.ts") | {"status": "Done"}), repos=KNOWN, bases={})
        self.assertEqual(next(g for ok, i, level, g in got if level == "task"), [])

    def test_a_done_task_is_still_grouped_with_its_repos_tasks(self):
        done = lambda ident, tid, **kv: issue(ident, tid, **kv) | {"status": "Done"}
        got = self.feature_gaps(done("ENG-1", "001", repo="acme/web", files="src/index.ts"), issue("ENG-2", "002", repo="acme/web", files="src/index.ts"))
        self.assertIn("two tasks of acme/web own the same file (they must be one task, or one must be `after:` the other): src/index.ts: 001, 002", got)
        got = self.feature_gaps(done("ENG-1", "001", files="src/index.ts"), issue("ENG-2", "002", repo="acme/api", files="src/index.ts"))
        self.assertTrue(has(got, "two tasks own the same file (they must be one task, or one must be `after:` the other): src/index.ts: 001, 002"), got)

    def test_with_no_repos_given_nothing_about_repos_is_checked(self):
        self.assertEqual(self.gaps_of(issue("ENG-1", "001"), repos=None), {"ENG-1": []})


class RepoRulesCli(unittest.TestCase):
    """`compose spec-check` lists this repo first, reads the project's list and checkouts, and checks every repo's tasks the cache holds."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.proj = self.repo / ".compose" / "p"
        self.proj.mkdir(parents=True)
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        self.link({"project": "https://linear.app/acme/project/p-1", "team": "Eng"})
        self.sync("acme/api")

    def link(self, link):
        (self.repo / ".compose" / "linear.json").write_text(json.dumps(link))

    def sync(self, repo):
        d = payload(issue("ENG-3", "001", repo="acme/api"), issue("ENG-4", "002", repo="acme/web", delete="old.ts", files="src/index.ts"),
                    issue("ENG-5", "003"), issue("ENG-6", "004", repo="ACME/API", files="src/index.ts"))
        fc.fc_tasks.sync_tasks(self.proj, d, repo=repo)

    def spec_check(self, key="k", stdin=None):
        calls = []
        defs = lambda path, rev: calls.append(("base", str(path), rev)) or (lambda p, n: False)
        with mock.patch.object(fc.fc_config, "LINEAR_KEY", key), mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), \
                mock.patch.object(fc.fc_repolist, "ensure", side_effect=lambda r: calls.append(("ensure", str(r))) or KNOWN), \
                mock.patch.object(fc.fc_repolist, "known", side_effect=AssertionError("ensure returns the list: nothing reads it again")), \
                mock.patch.object(fc.fc_linear, "refresh_tasks", side_effect=lambda *a, **kw: calls.append(("refresh",))), \
                mock.patch.object(fc.fc_spec, "base_definitions", side_effect=defs), mock.patch.object(fc.fc_spec, "base_scripts", return_value=lambda p, n: True), at_head():
            lines, e = SpecCheck.run_cli(self, stdin, repo=str(self.repo), project="p")
        return lines, e, calls

    def test_it_lists_the_repo_before_the_sync_and_fails_each_task_off_its_repo(self):
        lines, e, calls = self.spec_check()
        here = str(self.repo.resolve())
        self.assertEqual(calls, [("ensure", here), ("refresh",), ("base", here, "head"), ("base", "/r/web", "HEAD")])
        self.assertEqual(e.code, 1)
        self.assertIn("PASS ENG-3 task", lines)
        self.assertIn("FAIL ENG-4 task: `delete:` old.ts is not in acme/web", lines)  # set aside as another repo's, and checked still
        self.assertIn("FAIL ENG-5 task: no `repo:`: name one of acme/api, acme/web, acme/engine", lines)

    def test_without_the_list_it_says_so_checks_only_this_repos_tasks_and_holds_them_to_this_repos_name(self):
        project = "https://linear.app/acme/project/p-1"
        self.link({"project": project, "team": "Eng", "repo": "acme/api", "listed": project})
        lines, e, calls = self.spec_check(key=None)
        self.assertEqual([c for c in calls if c[0] in ("ensure", "known")], [])
        self.assertEqual(lines[0], "spec-check: the project's repo list was not checked (no Linear key)")
        self.assertEqual(sum("repo list" in l for l in lines), 1)
        self.assertFalse(any("ENG-4" in l for l in lines), lines)  # set aside as acme/web's: checked with its own repo's tasks only
        self.assertIn("PASS ENG-3 task", lines)
        self.assertIn("PASS ENG-6 task", lines)
        self.assertIn("PASS ENG-1 feature", lines)  # ENG-4's src/index.ts is acme/web's, so ENG-6 owns it alone here
        self.assertIn("FAIL ENG-5 task: no `repo:`: name acme/api", lines)
        self.assertEqual(e.code, 1)
        self.sync(None)  # synced before the project listed this repo: every task is kept
        lines, e, calls = self.spec_check(key=None)
        self.assertIn("FAIL ENG-4 task: `repo: acme/web` is not in the project's Repos (acme/api)", lines)

    def test_without_the_list_a_task_with_no_repo_fails_only_where_tasks_name_repos_or_the_list_held_several(self):
        project = "https://linear.app/acme/project/p-1"
        d = payload(issue("ENG-5", "003"), issue("ENG-7", "007"))
        fc.fc_tasks.sync_tasks(self.proj, d, repo="acme/api")  # a project that never named a repo
        for count, fails in ((None, False), (1, False), (2, True)):
            self.link({"project": project, "team": "Eng", "repo": "acme/api", **({"repos": count} if count else {})})
            lines, e, calls = self.spec_check(key=None)
            self.assertEqual(("FAIL ENG-5 task: no `repo:`: name acme/api" in lines, e.code), (fails, int(fails)), (count, lines))
        fc.fc_tasks.sync_tasks(self.proj, payload(issue("ENG-5", "003"), issue("ENG-8", "008", repo="acme/web")), repo=None)
        self.link({"project": project, "team": "Eng", "repo": "acme/api"})
        lines, e, calls = self.spec_check(key=None)
        self.assertIn("FAIL ENG-8 task: `repo: acme/web` is not in the project's Repos (acme/api)", lines)  # another repo's name still fails
        self.assertIn("FAIL ENG-5 task: no `repo:`: name acme/api", lines)  # and a named task makes the unnamed one fail

    def test_with_no_project_linked_or_no_recorded_name_only_the_line_and_this_repos_tasks(self):
        self.link({"team": "Eng"})
        lines, e, calls = self.spec_check()
        self.assertEqual([c for c in calls if c[0] in ("ensure", "known")], [])
        self.assertEqual(lines[0], "spec-check: the project's repo list was not checked (no Linear project linked)")
        self.assertFalse(any("ENG-4" in l for l in lines), lines)
        self.assertIn("PASS ENG-5 task", lines)  # no name to hold it to
        self.assertEqual(e.code, 0)

    def test_on_stdin_no_list_is_read_and_nothing_is_said(self):
        lines, e, calls = self.spec_check(stdin=json.dumps(payload(issue("ENG-5", "003"))))
        self.assertEqual(([c for c in calls if c[0] in ("ensure", "known")], e.code), ([], 0))
        self.assertFalse(any("repo list" in l for l in lines), lines)


class FigmaNodeCriteria(unittest.TestCase):
    """#496: a task that names a Figma node, with criteria about words alone, built a bare element and passed."""
    WORDS = "- Empty shows 'Upload your resume', the hint and 'Upload resume'\n- 'Upload resume' opens the file picker"

    def gaps(self, issue):
        return check([issue])[issue["id"]][2]

    def test_a_task_with_figma_nodes_and_criteria_of_words_alone_is_a_gap(self):
        gaps = self.gaps(task("ENG-3", "001", crit=self.WORDS, figma_nodes="7-21"))
        self.assertEqual(len(gaps), 1)
        self.assertIn("`figma_nodes:` and no acceptance criterion states a value measured on node 7-21", gaps[0])

    def test_a_criterion_with_a_measured_value_a_task_without_nodes_and_a_built_task_pass(self):
        self.assertEqual(self.gaps(task("ENG-3", "001", crit=self.WORDS + "\n- The card has a #FFFFFF fill, a 1px #E5E7EB border and 24px padding", figma_nodes="7-21")), [])
        self.assertEqual(self.gaps(task("ENG-3", "001", crit=self.WORDS)), [])
        for state in ("In Review", "Done"):
            with self.subTest(state):
                self.assertEqual(self.gaps({**task("ENG-3", "001", crit=self.WORDS, figma_nodes="7-21"), "status": state}), [])


class FigmaNodeFile(unittest.TestCase):
    """#523: a task with `figma_nodes:` and no Figma file passed spec-check and tasks, then `run` stopped it at its start."""
    MEASURED = "- The card has a #FFFFFF fill, a 1px #E5E7EB border and 24px padding"

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.proj = self.repo / ".compose" / "p"
        self.proj.mkdir(parents=True)

    def store(self, stored=None, **kv):
        """The project's linear.json (with a stored Figma file or without) and a synced task with `figma_nodes:` (and `kv`) beside one without."""
        (self.proj / "linear.json").write_text(json.dumps({"feature": "ENG-1", **({"figma": stored} if stored else {})}))
        fc.fc_tasks.sync_tasks(self.proj, data([task("ENG-3", "001", crit=self.MEASURED, figma_nodes="7-21", **kv), task("ENG-4", "002", crit=self.MEASURED)]))

    def spec_check(self):
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_linear, "refresh_tasks"), \
                mock.patch.object(fc.fc_spec, "base_definitions", return_value=lambda p, n: False), mock.patch.object(fc.fc_spec, "base_scripts", return_value=lambda p, n: True):
            return SpecCheck.run_cli(self, repo=str(self.repo), project="p")

    def tasks_out(self):
        out = io.StringIO()
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch("sys.stdout", out), branches():
            fc.fc_spec.cmd_tasks(SimpleNamespace(repo=str(self.repo), project="p"))
        return out.getvalue()

    def test_spec_check_fails_a_task_with_figma_nodes_and_no_file_with_the_fix_run_gives(self):
        self.store()
        lines, e = self.spec_check()
        fix = f"{fc.fc_framelink.NO_FILE}: {fc.fc_framelink.NO_FILE_FIX}"
        self.assertEqual(e.code, 1)
        self.assertEqual([l for l in lines if l.startswith("FAIL")], [f"FAIL ENG-3 task: {fix} (run stops the task at its start)"])
        self.assertIn("PASS ENG-4 task", lines)
        with self.assertRaisesRegex(RuntimeError, "^" + fix.replace("<", "\\<").replace(">", "\\>") + "$"):  # run's stop reads the same
            fc.fc_spec.fc_designmatch.task_docs(self.proj, {"id": "001", "figma_nodes": ["7-21"]})

    def test_a_task_figma_line_or_a_stored_file_passes(self):
        for stored, kv in (("StoredKey123456", {}), (None, {"figma": "TaskKey123456"})):
            with self.subTest(stored=stored, kv=kv):
                self.store(stored, **kv)
                lines, e = self.spec_check()
                self.assertEqual((e.code, "PASS ENG-3 task" in lines), (0, True), lines)
                self.assertNotIn("WARNING", self.tasks_out())

    def test_a_built_task_and_a_stdin_payload_are_not_held_to_it(self):
        issue = {**task("ENG-3", "001", crit=self.MEASURED, figma_nodes="7-21"), "status": "Done"}
        self.assertEqual({i: g for _, i, _, g in fc.fc_spec.spec_check(data([issue]), proj=self.proj)}["ENG-3"], [])
        lines, e = SpecCheck.run_cli(self, json.dumps(data([task("ENG-3", "001", crit=self.MEASURED, figma_nodes="7-21")])))  # --stdin names no project
        self.assertEqual((e.code, "PASS ENG-3 task" in lines), (0, True))

    def test_tasks_warns_of_a_task_that_cannot_start_and_says_nothing_of_the_others(self):
        self.store()
        out = self.tasks_out()
        self.assertEqual([l.strip() for l in out.splitlines() if "WARNING" in l],
                         [f"WARNING 001: {fc.fc_framelink.NO_FILE}: {fc.fc_framelink.NO_FILE_FIX} (run stops the task at its start)"])
