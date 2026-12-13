import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, os, shutil, subprocess, tempfile, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import sys
os.environ["COMPOSE_NO_TREEHOUSE"] = "1"  # these cover the plain-worktree path, not the treehouse pool
os.environ["HERDR_ENV"] = ""
os.environ["COMPOSE_E2E_HEADLESS"] = "1"  # testing the tool itself never opens a browser window; real projects keep theirs

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)


def git_show(base):
    """fc_core.sh answering only `git show HEAD:<file>` from `base` ({file: text on HEAD}); a file it lacks is not on HEAD. Anything else really runs."""
    real = fc.fc_core.sh
    def sh(cmd, cwd=None, **k):
        if cmd[:2] != ["git", "show"]:
            return real(cmd, cwd, **k)
        name = cmd[2].removeprefix("HEAD:")
        return SimpleNamespace(returncode=0, stdout=base[name]) if name in base else SimpleNamespace(returncode=128, stdout="")
    return mock.patch.object(fc.fc_core, "sh", sh)


class FormatOnPass(unittest.TestCase):
    def test_final_newline_added_without_a_formatter_but_base_and_binary_kept(self):
        wt = Path(tempfile.mkdtemp())
        (wt / "new.mjs").write_bytes(b"export {}")
        (wt / "bare.txt").write_bytes(b"still none")
        (wt / "bin.dat").write_bytes(b"\0\2")
        (wt / "old.mjs").write_bytes(b"a\n\n\n")
        with git_show({"bare.txt": "no newline", "bin.dat": "\0\1"}):
            fc.fc_format.format_files(wt, ["new.mjs", "bare.txt", "bin.dat", "old.mjs"], "HEAD")
        self.assertEqual((wt / "new.mjs").read_bytes(), b"export {}\n")
        self.assertEqual((wt / "old.mjs").read_bytes(), b"a\n")
        self.assertEqual((wt / "bare.txt").read_bytes(), b"still none")
        self.assertEqual((wt / "bin.dat").read_bytes(), b"\0\2")


class FormatScope(unittest.TestCase):
    """Issue #533: prettier runs only on a file that was prettier-clean on base, so a layer holds only the task's change."""

    def test_an_unclean_base_file_is_left_alone_and_a_clean_or_new_one_is_formatted(self):
        wt = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, wt, True)
        prettier = wt / "node_modules" / ".bin" / "prettier"  # a stand-in whose style is single spaces; it reads stdin or writes the file
        prettier.parent.mkdir(parents=True)
        prettier.write_text('#!/bin/sh\nif [ "$1" = --write ]; then sed "s/  */ /g" "$2" > "$2.t" && mv "$2.t" "$2"; else sed "s/  */ /g"; fi\n'); prettier.chmod(0o755)
        (wt / ".prettierrc").write_text("{}")
        for f, t in {"dirty.js": "a  = 1\nb  = 3\n", "clean.js": "a = 1\nb  = 3\n", "crlf.js": "a = 1\r\nb  = 3\r\n", "new.js": "c  = 1\n"}.items():
            (wt / f).write_bytes(t.encode())
        base = {"dirty.js": "a  = 1\nb = 2\n", "clean.js": "a = 1\nb = 2\n", "crlf.js": "a = 1\nb = 2\n"}  # git's text read has no \r
        with git_show(base):
            done = fc.fc_format.format_files(wt, list(base) + ["new.js"], "HEAD")
        self.assertEqual(sorted(done), ["clean.js", "new.js"])
        self.assertEqual([(wt / f).read_bytes() for f in ("dirty.js", "clean.js", "crlf.js", "new.js")],
                         [b"a  = 1\nb  = 3\n", b"a = 1\nb = 3\n", b"a = 1\r\nb  = 3\r\n", b"c = 1\n"])

class TaskBranches(unittest.TestCase):
    """task_base with git answered: `self.branches` are the task branches that exist, none of them in HEAD yet."""
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.repo, self.proj = root / "repo", root / "proj"
        self.repo.mkdir(); self.proj.mkdir()
        self.branches = {"compose/proj-001"}
        def sh(cmd, cwd=None, **k):
            code = 1 if "--is-ancestor" in cmd else (cmd[-1] not in self.branches) if "--verify" in cmd else 0  # no branch is in HEAD yet
            return SimpleNamespace(returncode=int(code), stdout="head" if cmd[-1] == "HEAD" else "sha-" + cmd[-1], stderr="")
        for mod, name, fake in ((fc.fc_core, "sh", sh), (fc.fc_core, "current_branch", lambda repo: "main"), (fc.fc_worktree, "stack_worktree", lambda repo, proj, trunk: repo),
                                (fc.fc_layers, "linearize", lambda repo, proj, trunk, wt, through=(): list(through))):
            patch = mock.patch.object(mod, name, fake); patch.start(); self.addCleanup(patch.stop)
        (self.proj / "verify.json").write_text('{"task_prefix": "compose/proj-"}')

    def test_an_after_task_builds_on_its_unmerged_dependency(self):
        base, sha = fc.fc_implement.task_base(self.repo, self.proj, {"id": "002", "after": "001"})
        self.assertEqual((base, sha), ("compose/proj-001", "sha-compose/proj-001"))

    def test_an_after_on_an_already_green_task_builds_on_that_task_s_own_dependency(self):
        # 002's test passes on 001's code, so 002 ends already_green with no branch; 003 needs that code all the same
        (self.proj / "results").mkdir()
        (self.proj / "results" / "tasks.json").write_text('{"feature": {}, "tasks": [{"id": "001", "after": ""}, {"id": "002", "after": "001"}, {"id": "003", "after": "002"}]}')
        (self.proj / "results" / "002.json").write_text('{"status": "already_green"}')
        base, _ = fc.fc_implement.task_base(self.repo, self.proj, {"id": "003", "after": "002"})
        self.assertEqual(base, "compose/proj-001")

    def test_a_bench_tag_follows_the_prefix_and_the_id_in_the_branch_name(self):
        name = fc.fc_implement.fc_attempt.branch_name
        self.assertEqual(name("compose/proj-", "001", ""), "compose/proj-001")
        self.assertEqual(name("compose/proj-", "001", "-bench-x"), "compose/proj-001-bench-x")
        self.assertEqual(name("team/x-", "001", ""), "team/x-001")  # a recorded project branch


class E2EBesideReview(unittest.TestCase):
    def test_e2e_runs_while_review_waits_on_models(self):
        spans = {}
        def slow(name, result):
            def run(*a, **k):
                start = time.time(); time.sleep(0.5); spans[name] = (start, time.time()); return result
            return run
        # a configured browser, so the stage does not launch its own: this times the overlap, not a Chromium start
        cfg = {"e2e": [{"name": "flow"}], "e2e_env": {"BU_CDP_URL": "http://127.0.0.1:1"}, "review": True, "jev_acceptance": True}
        args = type("A", (), {"skip_e2e": False, "skip_review": False})()
        with mock.patch.object(fc.fc_herdr, "herdr_verify_panes", return_value={}), mock.patch.object(fc.fc_herdr, "herdr_space", return_value=None), \
                mock.patch.object(fc.fc_verify.fc_increview, "git", return_value=mock.Mock(stdout="", returncode=0)), mock.patch.object(fc.fc_verify, "review_inputs", return_value=("", "", "", [])), \
                mock.patch.object(fc.fc_verify.fc_worktree, "project_diff", return_value=""), \
                mock.patch.object(fc.fc_jev, "jev_e2e", slow("e2e", {"exit": 0, "stdout": "", "stderr": ""})), \
                mock.patch.object(fc.fc_verify.fc_review, "llm_review", slow("review", {"pass": True, "issues": [], "confirmed": []})), \
                mock.patch.object(fc.fc_accept, "jev_acceptance", lambda *a, **k: {"pass": True, "criteria": [], "failed": []}):
            ok, report, _ = fc.fc_verify.run_stages(Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()), cfg, args)
        self.assertTrue(ok)
        self.assertEqual(len(report["e2e"]), 1)
        (a0, a1), (b0, b1) = spans["e2e"], spans["review"]
        self.assertLess(max(a0, b0), min(a1, b1))  # the two waits overlap; wall time would depend on machine load


def task_issue(ident, tid, crits, **kv):
    body = "## Goal\nDo it.\n\n## Acceptance criteria\n" + "".join(f"- {c}\n" for c in crits)
    block = "\n```compose\n" + "\n".join(f"{k}: {v}" for k, v in {"id": tid, **kv, "test": "t"}.items()) + "\n```\n"
    return {"id": ident, "title": tid, "description": body + block, "status": "Todo", "blockedBy": []}


def hunk(path, body):
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n+{body}\n"


class AcceptanceJudge(unittest.TestCase):
    """The judge reads each task's own diff hunks, and the confirm call reads those same hunks (#457), never the files in the repo."""
    def judge(self, proj, repo, diff, tasks, reply):
        """jev_acceptance with Jev answering `reply` and the confirm call confirming every suspect with a quote of its task's code: (result, jev_ask mock, [(criterion, code the confirm was sent)])."""
        for t in fc.fc_tasks.sync_tasks(proj, {"feature": {"id": "ENG-1", "title": "F", "description": ""}, "issues": tasks}):
            (proj / "results" / f"{t['id']}.json").write_text('{"status": "passed"}')  # built: verify judges only those
        sent = []
        def confirm_call(env, system, user, max_tokens=500, key="confirmed"):
            assert key == "violated"
            crit, code = user.split("\n\nCODE:\n", 1)
            sent.append((crit[len("CRITERION: "):], code))
            return True, next(w for w in ("A_OWN", "BBBBBBBBBB", "x = 1") if w in code)
        with mock.patch.object(fc.fc_config, "ENV_FILE", proj / "none.env"), mock.patch.object(fc.fc_models, "jev_ask", return_value=reply) as ask, \
                mock.patch.object(fc.fc_accept.fc_ledger, "counted", lambda repo, proj, meta, rows: rows), mock.patch.object(fc.fc_models, "confirm_call", side_effect=confirm_call), \
                mock.patch.object(fc.fc_core, "sh", return_value=subprocess.CompletedProcess([], 0, "", "")):  # keep_verdict asks for the tip
            res = fc.fc_accept.jev_acceptance({}, proj, diff, repo=repo)
        return res, ask, sent

    def test_state_is_the_tasks_hunks_and_confirm_is_sent_the_same_code(self):
        repo, proj = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()) / "p"
        (repo / "tests").mkdir()
        for f, n in (("a.py", 21000), ("tests/test_a.py", 21000), ("b.py", 31000)):
            (repo / f).write_text("R" * n)  # whole files, which neither the judge nor the confirm reads
        proj.mkdir()
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        diff = (hunk("a.py", "A_OWN") + hunk("lib/a.py", "NOT_MINE") + hunk("tests/test_a.py", "T_OWN") + hunk("b.py", "\n+".join(["B" * 100] * 400)))  # 40,000 characters in lines, so the cut is at a whole line
        reply = {"model": "m", "answers": {f"c{i}": {"choice": "NOT_MET", "probabilities": {"NOT_MET": 0.9}} for i in range(3)}}
        res, ask, sent = self.judge(proj, repo, diff, [
            task_issue("ENG-2", "002", ["a1", "a2", "a3"], files="a.py", protected="tests/test_a.py"),
            task_issue("ENG-3", "003", ["b1", "b2", "b3"], files="b.py"),
            task_issue("ENG-4", "004", ["c1"], files="c.py")], reply)
        states = {c.args[2]["task"]: c.args[2] for c in ask.call_args_list if c.args[4] == "Jev acceptance"}
        a, b = states["002"], states["003"]
        self.assertEqual(a["files"], ["a.py", "tests/test_a.py"])
        self.assertLess(a["code"].index("A_OWN"), a["code"].index("T_OWN"))
        self.assertNotIn("NOT_MINE", a["code"])  # lib/a.py is another path, not a.py
        self.assertNotIn("B" * 10, a["code"])
        self.assertNotIn("R" * 10, a["code"] + b["code"])  # the state never reads the repo
        self.assertTrue(b["code"].startswith("diff --git a/b.py b/b.py"))
        self.assertLessEqual(len(b["code"]), fc.fc_accept.JEV_CODE_CAP)
        self.assertTrue(b["code"].endswith(fc.fc_accept.CUT_MARK))  # the tool says it cut, so the judge does not read the cut as the code's
        self.assertNotIn("004", states)  # no hunk and no file of its own: never judged on the other tasks' code (#455)
        self.assertEqual([(r["choice"], r["note"]) for r in res["criteria"] if r["task"] == "004"], [("UNCLEAR", fc.fc_accept.NO_CODE)])
        # every suspect is confirmed on exactly the code its task's state holds (cut the same way), never on the repo's whole files
        for prefix, state in (("a", a), ("b", b)):
            self.assertEqual([code for crit, code in sent if crit.startswith(prefix)], [state["code"]] * 3, prefix)
        self.assertNotIn("R" * 10, "".join(code for _, code in sent))
        self.assertEqual((len(res["failed"]), [r["evidence"] for r in res["suspects"] if not r["confirmed"]]), (6, []))  # the old 60,000-character budget per task is gone

    def test_confirm_reads_only_what_the_judge_read_so_a_directory_is_never_read(self):
        repo, proj = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()) / "p"
        for d in ("sections", "docs", "tests/fixtures"):
            (repo / d).mkdir(parents=True)
            (repo / d / "inner.md").write_text("INNER")
        (repo / "a.py").write_text("A" * 50000)
        proj.mkdir()
        (proj / "linear.json").write_text('{"feature": "ENG-1"}')
        reply = {"model": "m", "answers": {f"c{i}": {"choice": "NOT_MET", "probabilities": {"NOT_MET": 0.9}} for i in range(3)}}
        res, ask, sent = self.judge(proj, repo, hunk("a.py", "x = 1"), [
            task_issue("ENG-2", "002", ["a1", "a2", "a3"], files="sections, a.py", protected="tests/fixtures, gone.py"),
            task_issue("ENG-3", "003", ["b1"], files="docs")], reply)  # raises IsADirectoryError if a directory is read
        self.assertEqual([code for crit, code in sent if crit.startswith("a")], [hunk("a.py", "x = 1")] * 3)  # the hunk, not the file's 50,000 characters
        self.assertNotIn("INNER", "".join(code for _, code in sent))
        self.assertNotIn("b1", [crit for crit, _ in sent])  # only a directory: no code, so it is never judged or confirmed
        self.assertEqual([(r["choice"], r["note"]) for r in res["criteria"] if r["task"] == "003"], [("UNCLEAR", fc.fc_accept.NO_CODE)])
        self.assertEqual(len(res["failed"]), 3)


class PrettierOptIn(unittest.TestCase):
    """Task 016 (NEB-953): prettier_opted_in and format_files running prettier only on an opt-in."""

    def ran(self, files, calls, text):
        """Write `files` (relative to the clone's parent) and an unformatted web/a.js, with prettier hoisted in the clone's
        node_modules; format the file, assert prettier's recorded argv and the file's text, then return prettier_opted_in."""
        top = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, top, True)
        wt, log, prettier = top / "clone", top / "calls", top / "clone" / "node_modules" / ".bin" / "prettier"
        for f, t in {**files, "clone/web/a.js": "x  =  1"}.items():
            (top / f).parent.mkdir(parents=True, exist_ok=True); (top / f).write_text(t)
        prettier.parent.mkdir(parents=True)
        prettier.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\nprintf "pretty\\n\\n" > "$2"\n'); prettier.chmod(0o755)
        with git_show({}):
            fc.fc_format.format_files(wt, ["web/a.js"], "HEAD")
        self.assertEqual((log.read_text().replace(str(wt), "<wt>") if log.exists() else "", (wt / "web" / "a.js").read_text()), (calls, text))
        return fc.fc_format.prettier_opted_in(wt, wt / "web" / "a.js")

    def test_hoisted_prettier_alone_never_runs_and_the_file_keeps_its_text(self):
        for files in [{}, {"clone/.editorconfig": "root = true\n", "clone/web/.prettierignore": "dist\n", "clone/other/.prettierrc": ""},
                      {".prettierrc": "", "package.json": '{"prettier": {}, "devDependencies": {"prettier": "3"}}'},
                      {"clone/web/package.json": '{"scripts": {"prettier": "prettier ."}, "peerDependencies": {"prettier": "3"}}'},
                      {"clone/package.json": '{"devDependencies": {"prettier": "3"}}', "clone/web/package.json": '{"dependencies": {"x": "1"}}'}]:
            with self.subTest(files=files):
                self.assertIs(self.ran(files, "", "x  =  1\n"), False)

    def test_each_opt_in_at_the_files_directory_or_the_root_opts_in(self):
        names = [".prettierrc"] + [".prettierrc." + e for e in "json yaml yml json5 js cjs mjs ts cts mts toml".split()] \
            + ["prettier.config." + e for e in "js cjs mjs ts cts mts".split()]
        cases = [{d + n: ""} for n in names for d in ("clone/web/", "clone/")]
        cases += [{"clone/package.json": '{"prettier": "@acme/style"}', "clone/web/package.json": "{}"},
                  {"clone/web/package.json": '{"prettier": {}}'},
                  {"clone/web/package.json": '{"dependencies": {"prettier": "3"}}'},
                  {"clone/package.json": '{"devDependencies": {"prettier": "3"}}'}]
        for files in cases:
            with self.subTest(files=files):
                top = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, top, True)
                for f, t in {**files, "clone/web/a.js": ""}.items():
                    (top / f).parent.mkdir(parents=True, exist_ok=True); (top / f).write_text(t)
                self.assertIs(fc.fc_format.prettier_opted_in(top / "clone", top / "clone" / "web" / "a.js"), True)

    def test_an_opt_in_runs_prettier_on_the_file(self):
        self.assertIs(self.ran({"clone/.prettierrc": ""}, "--write <wt>/web/a.js\n", "pretty\n"), True)

if __name__ == "__main__":
    unittest.main()
