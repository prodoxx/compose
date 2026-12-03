import hermetic  # first: no test sees the real home
import contextlib, importlib.machinery, importlib.util, io, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_config, fc_evidence, fc_ghevidence, fc_ledger  # noqa: E402

ORCH = "hw-orchestrator"


def row(n, **kw):
    return fc_ledger.event(kw.pop("run", "r1"), "", kw.pop("tasks", []), [], kw.pop("phase", "checks"), "verify", "pass", None, f"row {n}")


def project(evidence=None):
    proj = Path(tempfile.mkdtemp()) / "hw"
    (proj / "results").mkdir(parents=True)
    if evidence is not None:
        (proj / "verify.json").write_text(json.dumps({"evidence": evidence}))
    return proj


class Target(unittest.TestCase):
    """`evidence` is "linear" or "github": the workspace's in ~/.compose/config.json, which a project's verify.json beats."""
    def setUp(self):
        saved = dict(vars(fc_config)); self.addCleanup(lambda: vars(fc_config).update(saved))

    def apply(self, cfg):
        with mock.patch.object(fc_config, "read_config", return_value=cfg): fc_config.apply_config(move=False)

    def test_the_workspace_setting_is_checked_and_defaults_to_linear(self):
        self.apply({})
        self.assertEqual(fc_config.EVIDENCE, "linear")
        self.apply({"evidence": "github"})
        self.assertEqual(fc_config.EVIDENCE, "github")
        self.apply({"evidence": "linear", "workspace": "work", "workspaces": {"work": {"evidence": "github"}}})
        self.assertEqual(fc_config.EVIDENCE, "github")  # the active workspace's entry wins over the top level
        with self.assertRaises(SystemExit) as c: self.apply({"evidence": "gitlab"})
        self.assertEqual(c.exception.code, f'{fc_config.CONFIG_PATH}: evidence must be "linear" or "github", not \'gitlab\'')

    def test_the_project_setting_beats_the_workspace_and_a_typo_exits_naming_the_file(self):
        for workspace, own, want in (("linear", None, "linear"), ("github", None, "github"), ("linear", "github", "github"), ("github", "linear", "linear")):
            with mock.patch.object(fc_config, "EVIDENCE", workspace):
                self.assertEqual(fc_evidence.target(project(own)), want, (workspace, own))
        with mock.patch.object(fc_config, "EVIDENCE", "github"):
            self.assertEqual(fc_evidence.target(None), "linear")  # no project, no file to keep rows in
        proj = project("GitHub")
        with self.assertRaises(SystemExit) as c: fc_evidence.target(proj)
        self.assertEqual(c.exception.code, f'{proj / "verify.json"}: evidence must be "linear" or "github", not \'GitHub\'')

    def test_evidence_on_github_means_compose_pushes_so_the_product_owner_is_not_asked(self):
        self.assertEqual(fc.fc_tasks.push_stance(project("linear")), "ask")
        self.assertEqual(fc.fc_tasks.push_stance(project("github")), "auto")
        self.assertEqual(fc.fc_tasks.push_stance(project("typo")), "ask")  # a read never exits on the typo


class LocalLedger(unittest.TestCase):
    """On GitHub the ledger is the project's results/evidence.jsonl: written and read with no Linear call, one row per event id."""
    def setUp(self):
        self.proj = project("github")
        for name in ("linear_gql", "linear_comment"):
            p = mock.patch.object(fc.fc_linear, name, side_effect=AssertionError("Linear was called")); p.start(); self.addCleanup(p.stop)

    def test_rows_are_kept_once_per_issue_and_read_back_oldest_first(self):
        a, b = row(1), row(2)
        self.assertTrue(fc_ledger.add_row(self.proj, "ENG-1", [a, b]))
        self.assertTrue(fc_ledger.add_row(self.proj, "ENG-1", [a]))
        self.assertTrue(fc_ledger.add_row(self.proj, "ENG-4", [a]))
        self.assertTrue(fc_ledger.add_row(self.proj, None, [a]))  # no issue, nothing recorded, as on Linear
        lines = (self.proj / "results" / "evidence.jsonl").read_text().splitlines()
        self.assertEqual([(json.loads(l)["issue"], json.loads(l)["event_id"]) for l in lines], [("ENG-1", a["event_id"]), ("ENG-1", b["event_id"]), ("ENG-4", a["event_id"])])
        got = fc_evidence.rows(self.proj, "ENG-1")
        self.assertEqual([r["event_id"] for r in got], [a["event_id"], b["event_id"]])
        self.assertNotIn("issue", got[0])
        self.assertRegex(got[0]["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
        self.assertEqual(fc_ledger.unsaved(), [])

    def test_record_writes_no_linear_description_and_the_task_rows_join_the_feature_ones(self):
        self.assertTrue(fc_ledger.record(self.proj, "ENG-1", [row(1, tasks=["003"]), row(2, tasks=["004"])]))
        fc_ledger.add_row(self.proj, "ENG-4", [row(3, tasks=["003"])])
        got = fc_evidence.task_rows(self.proj, "ENG-4", "ENG-1", "003")
        self.assertEqual([(r["detail"], r["shared"]) for r in got], [("row 1", True), ("row 3", False)])

    def test_a_line_that_does_not_read_is_skipped(self):
        fc_ledger.add_row(self.proj, "ENG-1", [row(1)])
        with open(self.proj / "results" / "evidence.jsonl", "a") as f: f.write("{half\n")
        fc_ledger.add_row(self.proj, "ENG-1", [row(2)])
        self.assertEqual([r["detail"] for r in fc_evidence.rows(self.proj, "ENG-1")], ["row 1", "row 2"])


class FakeGitHub:
    """gh as publish and ready use it: PR comments, posting and patching one, viewing and marking a PR ready."""
    def __init__(self, drafts=()):
        self.comments, self.next_id, self.calls, self.fail_post, self.drafts = {}, 1, [], set(), set(drafts)

    def __call__(self, args, cwd, payload=None):
        self.calls.append((args, payload))
        ok = lambda out="": subprocess.CompletedProcess(args, 0, out, "")
        if args[:2] == ["api", "--paginate"]:
            n = int(args[2].split("/")[-2])
            return ok("".join(json.dumps(c) + "\n" for c in self.comments.get(n, [])))  # what `--jq '... | @json'` prints: one object per line
        if args[0] == "api" and args[1] == "-X":
            cid = int(args[3].split("/")[-1])
            for cs in self.comments.values():
                for c in cs:
                    if c["id"] == cid: c["body"] = payload["body"]
            return ok()
        if args[0] == "api":
            n = int(args[1].split("/")[-2])
            if n in self.fail_post:
                return subprocess.CompletedProcess(args, 1, "", "HTTP 502")
            self.comments.setdefault(n, []).append({"id": self.next_id, "body": payload["body"]}); self.next_id += 1
            return ok()
        if args[:2] == ["pr", "view"]:
            return ok(json.dumps({"isDraft": int(args[2]) in self.drafts, "state": "OPEN"}))
        if args[:2] == ["pr", "ready"]:
            self.drafts.discard(int(args[2]))
            return ok()
        raise AssertionError(args)


class Publish(unittest.TestCase):
    """Each task's rows go on its layer's PR and the feature's on the top one; a row on a PR is never posted again; one table comment per PR."""
    TASKS = [{"id": "001", "linear": "ENG-4", "title": "Login form", "body": "## Acceptance criteria\n* works\n"},
             {"id": "002", "linear": "ENG-5", "title": "Logout", "body": "## Acceptance criteria\n* works\n"}]

    def setUp(self):
        self.proj = project("github")
        self.repo = Path(tempfile.mkdtemp())
        (self.proj / "linear.json").write_text('{"feature": "ENG-1"}')
        (self.proj / "layers.json").write_text(json.dumps({"p-layer-01": ["groundwork", "001"], "p-layer-02": ["002"]}))
        (self.proj / "results" / "prs.json").write_text(json.dumps({"p-layer-01": 11, "p-layer-02": 12}))
        (self.proj / "results" / "tasks.json").write_text(json.dumps({"tasks": self.TASKS}))
        self.gh, self.said = FakeGitHub(drafts=(11, 12)), []
        for target, name, fake in ((fc_ghevidence, "gh", self.gh), (fc.fc_core, "say", self.said.append),
                                   (fc_ledger, "counted", lambda repo, proj, meta, rows: rows)):
            p = mock.patch.object(target, name, fake); p.start(); self.addCleanup(p.stop)
        self.t1, self.t2, self.f = row(1, tasks=["001"], run=""), row(2, tasks=["002"], run=""), row(3)
        fc_ledger.add_row(self.proj, "ENG-4", [self.t1])
        fc_ledger.add_row(self.proj, "ENG-5", [self.t2])
        fc_ledger.add_row(self.proj, "ENG-1", [self.f])

    def posted(self, n):
        return [r["event_id"] for c in self.gh.comments.get(n, []) for r in fc_evidence.parse_comment(c["body"])]

    def tables(self, n):
        return [c["body"] for c in self.gh.comments.get(n, []) if c["body"].startswith(fc_ghevidence.MARK)]

    def test_rows_land_on_the_pr_of_their_layer_and_the_feature_on_the_top_one(self):
        self.assertTrue(fc_ghevidence.publish(self.repo, self.proj))
        self.assertEqual((self.posted(11), self.posted(12)), ([self.t1["event_id"]], [self.t2["event_id"], self.f["event_id"]]))
        [t11], [t12] = self.tables(11), self.tables(12)
        self.assertIn("### Task 001 (ENG-4): Login form", t11)
        self.assertNotIn("The whole feature", t11)
        self.assertIn("### Task 002 (ENG-5): Logout", t12)
        self.assertIn("### The whole feature", t12)
        self.assertIn("<details><summary>Evidence: verify checks (1 row)</summary>", self.gh.comments[11][0]["body"])

    def test_a_second_publish_posts_only_new_rows_and_rewrites_the_table_in_place(self):
        fc_ghevidence.publish(self.repo, self.proj)
        new = row(4, tasks=["001"], run="")
        fc_ledger.add_row(self.proj, "ENG-4", [new])
        self.assertTrue(fc_ghevidence.publish(self.repo, self.proj))
        self.assertEqual(self.posted(11), [self.t1["event_id"], new["event_id"]])
        self.assertEqual(len(self.tables(11)), 1)
        self.assertIn("row 4", self.tables(11)[0])
        self.assertEqual(len(self.gh.comments[12]), 2)  # nothing new for it: no comment added, the table left as it was
        self.assertIn("evidence github: PR #12 (p-layer-02) 0 new rows, table unchanged", self.said)

    def test_a_pr_that_refuses_a_comment_fails_the_publish_and_the_others_still_get_theirs(self):
        self.gh.fail_post.add(11)
        self.assertFalse(fc_ghevidence.publish(self.repo, self.proj))
        self.assertEqual(self.posted(12), [self.t2["event_id"], self.f["event_id"]])
        self.assertTrue(any("PR #11 (p-layer-01) not updated (HTTP 502)" in s for s in self.said))
        self.gh.fail_post.clear()
        self.assertTrue(fc_ghevidence.publish(self.repo, self.proj))
        self.assertEqual(self.posted(11), [self.t1["event_id"]])

    def test_no_submitted_layer_keeps_the_rows_local(self):
        (self.proj / "results" / "prs.json").unlink()
        self.assertFalse(fc_ghevidence.publish(self.repo, self.proj))
        self.assertEqual(self.gh.calls, [])

    def test_a_linear_project_publishes_nothing(self):
        (self.proj / "verify.json").write_text('{"evidence": "linear"}')
        self.assertTrue(fc_ghevidence.publish(self.repo, self.proj))
        self.assertEqual(self.gh.calls, [])

    def test_ready_marks_each_open_draft_ready(self):
        self.gh.drafts = {12}
        self.assertTrue(fc_ghevidence.ready(self.repo, self.proj))
        self.assertEqual([a for a, _ in self.gh.calls if a[:2] == ["pr", "ready"]], [["pr", "ready", "12"]])


class DraftGate(unittest.TestCase):
    """A draft submit runs no layer checks and pushes a changed draft with a lease; a changed PR that is ready for review still needs --update."""
    def setUp(self):
        self.pushes, self.draft = [], True
        for target, name, fake in ((fc.fc_layergate, "layer_checks", mock.Mock(side_effect=AssertionError("layer checks ran"))),
                                   (fc.fc_stack, "layer_base", lambda *a: "main"),
                                   (fc.fc_ship, "pr_info", lambda b, cwd: {"number": 4, "state": "OPEN", "headRefOid": "h" * 40, "isDraft": self.draft}),
                                   (fc.fc_core, "sh", self.sh), (fc.fc_core, "say", lambda s: None)):
            p = mock.patch.object(target, name, fake); p.start(); self.addCleanup(p.stop)

    def sh(self, cmd, cwd=None, **kw):
        if cmd[1] == "push":
            self.pushes.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "t" * 40 if cmd[1] == "rev-parse" else "", "")

    def gate(self):
        return fc.fc_ship.layer_gate(SimpleNamespace(update=False, fresh=False, draft=True), Path("."), Path("."), [{"branch": "p-layer-01"}], "compose/p", Path("."))

    def test_a_changed_draft_is_pushed_with_a_lease_and_a_ready_pr_stops(self):
        self.assertEqual(self.gate(), "")
        self.assertEqual(self.pushes, [fc.fc_ship.lease_push("p-layer-01", "h" * 40)])
        self.draft, self.pushes = False, []
        self.assertIn("changed since PR #4", self.gate())
        self.assertEqual(self.pushes, [])


class AfterVerify(unittest.TestCase):
    """With evidence on GitHub every full verify submits the stack as drafts and publishes; only a passing one marks the PRs ready."""
    def setUp(self):
        self.proj = project("github")
        (self.proj / "results" / "crew").mkdir()
        self.stacks, self.calls, self.out = [], [], io.StringIO()
        fc.fc_layers.STACK_STOP = ""
        self.addCleanup(setattr, fc.fc_layers, "STACK_STOP", "")

    def verify(self, exit_code=0, passed=True, writes=True, stop="", published=True, extra=None):
        if extra:
            (self.proj / "verify.json").write_text(json.dumps({"evidence": "github", **extra}))
        def fake_verify(a):
            if writes:
                (self.proj / "results" / "verify.json").write_text(json.dumps({"passed": passed}))
            sys.exit(exit_code)
        def fake_stack(a):
            self.stacks.append(a)
            if stop:
                fc.fc_layers.STACK_STOP = stop
                sys.exit(1)
        a = SimpleNamespace(repo=str(self.proj), project="hw", fix=0)
        with mock.patch.object(fc.fc_core, "project_dir", return_value=self.proj), mock.patch.object(fc.fc_verify, "cmd_verify", fake_verify), \
                mock.patch.object(fc.fc_ship, "cmd_stack", fake_stack), mock.patch.object(fc.fc_crew, "crew_record", return_value={"name": ORCH, "tab": "t", "pane": "p"}), \
                mock.patch.object(fc.fc_crew, "crew_attention"), \
                mock.patch.object(fc_ghevidence, "publish", side_effect=lambda repo, proj: self.calls.append("publish") or published), \
                mock.patch.object(fc_ghevidence, "ready", side_effect=lambda repo, proj: self.calls.append("ready") or True), \
                contextlib.redirect_stdout(self.out), self.assertRaises(SystemExit) as end:
            fc.fc_ship.cmd_verify(a)
        return end.exception.code

    def test_a_passing_verify_submits_drafts_publishes_then_marks_ready(self):
        self.assertEqual(self.verify(extra={"submit_after_verify": True}), 0)
        [s] = self.stacks  # submit_after_verify's own plain submit is covered by the draft one
        self.assertEqual((s.submit, s.update, s.draft), (True, False, True))
        self.assertEqual(self.calls, ["publish", "ready"])

    def test_a_failing_verify_still_publishes_on_drafts_and_marks_nothing_ready(self):
        self.assertEqual(self.verify(exit_code=1, passed=False), 1)
        self.assertEqual((len(self.stacks), self.calls), (1, ["publish"]))
        self.assertIn("stay drafts until a verify passes", self.out.getvalue())

    def test_evidence_not_all_on_github_keeps_the_drafts(self):
        self.verify(published=False)
        self.assertEqual(self.calls, ["publish"])

    def test_no_full_verify_touches_nothing(self):
        self.verify(writes=False)
        self.assertEqual((self.stacks, self.calls), ([], []))

    def test_a_stopped_draft_submit_is_reported_and_nothing_is_published(self):
        self.verify(stop="layer 1 (b) changed since PR #4. Nothing was pushed. `compose stack --submit --update` pushes it with --force-with-lease")
        self.assertEqual(self.calls, [])
        [r] = [json.loads(l) for l in (self.proj / "results" / "crew" / f"{ORCH}.status").read_text().splitlines()]
        self.assertEqual(r["state"], "needs-user")
        self.assertIn("not pushed as drafts", r["message"])


if __name__ == "__main__":
    unittest.main()
