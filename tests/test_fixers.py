import hermetic  # first: no test sees the real home
import importlib.machinery, importlib.util, os, sys, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
os.environ["HERDR_ENV"] = ""

_spec = importlib.util.spec_from_loader("fc", importlib.machinery.SourceFileLoader("fc", str(Path(__file__).resolve().parents[1] / "bin" / "compose.py")))
fc = importlib.util.module_from_spec(_spec)
for _m in [m for m in sys.modules if m.startswith("fc_") and m not in ("fc_cost", "fc_mcp", "fc_sessions")]: del sys.modules[_m]
_spec.loader.exec_module(fc)
import fc_fixround, fc_sidetrees, fc_fanout, fc_config, fc_models  # noqa: E402

F = fc_fixround.Finding
TASKS = [{"id": "001", "files": ["a.py"], "protected": [], "test": "ta"}, {"id": "002", "files": ["b.py", "c.py"], "protected": [], "test": "tb"}]


def dirs_with(files):
    """A checkout and two side worktrees as plain folders, each holding `files` (no test runs git): (repo, [side, side])."""
    root = Path(tempfile.mkdtemp()).resolve()
    out = []
    for name in ("repo", "side1", "side2"):
        (root / name).mkdir()
        for f, text in files.items():
            (root / name / f).write_text(text)
        out.append(root / name)
    return out[0], out[1:]


class Findings(unittest.TestCase):
    def test_a_finding_is_its_text_and_knows_its_stage_file_task_and_report_item(self):
        ref = {"file": "./a.py"}
        f = F("[high] a.py: wrong", "review", "./a.py", ref=ref)
        self.assertEqual((f, f.kind, f.file, f.task, f.ref is ref), ("[high] a.py: wrong", "review", "a.py", "", True))
        self.assertEqual(f[:6], "[high]")

    def test_found_is_the_one_text_verify_passed_around_and_keeps_the_findings_apart(self):
        got = fc_fixround.found([F("one", "check"), "two"])
        self.assertEqual((got, got.strip(), got[:3]), ("one\n\ntwo", "one\n\ntwo", "one"))
        self.assertEqual([getattr(p, "kind", None) for p in got.parts], ["check", None])
        self.assertEqual((fc_fixround.found([]), fc_fixround.found([]).parts), ("", []))

    def test_groups_go_by_the_task_that_owns_the_file_then_the_file_and_checks_e2e_and_design_are_one_each(self):
        parts = [F("r1", "review", "a.py"), F("c1", "check"), F("r2", "review", "./c.py"), F("e1", "e2e"), F("r3", "review", "b.py"),
                 F("x", "review", "lib/z.py"), F("a1", "acceptance", task="001"), F("c2", "check"), F("e2", "e2e"), F("d1", "design"), F("r4", "review")]
        self.assertEqual([(n, list(g)) for n, g in fc_fixround.fix_groups(parts, TASKS)],
                         [("task 001", ["r1", "a1"]), ("checks", ["c1", "c2"]), ("task 002", ["r2", "r3"]), ("e2e", ["e1", "e2"]), ("file lib/z.py", ["x"]), ("design", ["d1"]), ("review", ["r4"])])

    def test_findings_of_no_kind_are_one_group_so_a_round_of_plain_texts_is_one_fixer(self):
        self.assertEqual(fc_fixround.fix_groups(["all of it"], TASKS), [("findings", ["all of it"])])
        self.assertEqual([n for n, _ in fc_fixround.fix_groups(["a", F("c", "check"), "b"], TASKS)], ["findings", "checks"])

    def test_a_group_answers_only_its_own_part_of_the_report(self):
        r1, r2 = {"file": "a.py", "evidence": "x"}, {"file": "b.py", "evidence": "y"}
        report = {"review": {"confirmed": [r1, r2], "pass": False}, "checks": [{"cmd": "c", "exit": 1}], "scoped": [], "e2e": [{"name": "n", "exit": 1}], "design": {"failed": [1]}}
        self.assertEqual(fc_fixround.group_report(report, [F("r1", "review", "a.py", ref=r1)]), {"review": {"confirmed": [r1]}})
        self.assertEqual(fc_fixround.group_report(report, [F("c", "check")]), {"review": {"confirmed": []}, "checks": report["checks"], "scoped": []})
        self.assertEqual(fc_fixround.group_report(report, [F("e", "e2e")]), {"review": {"confirmed": []}, "e2e": report["e2e"]})
        self.assertEqual(fc_fixround.group_report(report, [F("d", "design")]), {"review": {"confirmed": []}, "design": report["design"]})
        self.assertIs(fc_fixround.group_report(report, [F("r1", "review", "a.py", ref=r1), "plain"]), report)

    def test_a_fixer_is_told_the_first_line_of_what_the_others_hold_and_never_its_own(self):
        groups = [("task 001", [F("[high] a.py: wrong\nEvidence: x", "review", "a.py")]), ("checks", [F("Command failed: t\nlong tail", "check"), F("Command failed: u", "check")])]
        self.assertEqual(fc_fixround.others_note(groups, "task 001"), "- (checks) Command failed: t\n- (checks) Command failed: u")
        self.assertEqual(fc_fixround.others_note(groups, "checks"), "- (task 001) [high] a.py: wrong")
        self.assertLessEqual(len(fc_fixround.others_note([("a", ["x" * 500] * 100), ("b", ["y"])], "b")), fc_fixround.OTHERS_CHARS)

    def test_the_prompt_names_the_root_the_findings_and_the_other_fixers_only_beside_them(self):
        alone = fc_fixround.fix_prompt("/r", "FIND", ["p_test.py"], "ctx", "PACK")
        self.assertIn("REPOSITORY ROOT: /r\n", alone)
        self.assertIn("Do not edit these files: p_test.py.", alone)
        self.assertIn("DESIGN CONTEXT (authoritative; never contradict it): ctx ", alone)
        self.assertIn("CONTEXT PACK from trail", alone)
        self.assertTrue(alone.endswith("\n\nFINDINGS:\nFIND"))
        self.assertNotIn("OTHER FIXERS", alone)
        beside = fc_fixround.fix_prompt("/r", "FIND", [], others="- (checks) Command failed: t")
        self.assertIn("OTHER FIXERS work beside you", beside)
        self.assertLess(beside.index("- (checks) Command failed: t"), beside.index("FINDINGS:\nFIND"))
        self.assertIn("Do not edit these files: none.", beside)


class Model(unittest.TestCase):
    def model(self, cfg, rnd, env=None, fallbacks=None, stuck=False, fix="opus", last="fable"):
        fallbacks = fallbacks or {}
        with mock.patch.object(fc_config, "DEFAULT_MODEL", "fast"), mock.patch.object(fc_models, "fallback_for", lambda m: fallbacks.get(m)), \
                mock.patch.object(fc_config, "FIX_MODEL", fix), mock.patch.object(fc_config, "FIX_LAST_RESORT", last), \
                mock.patch.dict(os.environ, {"COMPOSE_FIX_MODEL": env} if env else {}):
            os.environ.pop("COMPOSE_FIX_MODEL", None) if not env else None
            return fc_fixround.fix_model(cfg, rnd, stuck)

    def test_every_round_is_opus_until_the_fixers_are_stuck_and_never_steps_up_by_itself(self):
        up = {"fast": "strong", "opus": "fable"}  # the tiers put Fable above Opus: a later round still does not take it
        self.assertEqual([self.model({}, r, fallbacks=up) for r in (0, 1, 2)], ["opus", "opus", "opus"])

    def test_the_last_resort_takes_the_round_only_once_stuck_whatever_the_fix_model_is(self):
        self.assertEqual([self.model({}, r, stuck=True) for r in (0, 2)], ["fable", "fable"])
        self.assertEqual(self.model({"fix_model": "mine"}, 1, "theirs", stuck=True), "fable")
        self.assertEqual(self.model({"fix_last_resort": "other"}, 1, stuck=True), "other")

    def test_with_no_last_resort_a_stuck_round_stays_on_the_fix_model(self):
        self.assertEqual(self.model({}, 2, stuck=True, last=None), "opus")
        self.assertEqual(self.model({"fix_last_resort": False}, 2, stuck=True), "opus")  # a project turns it off

    def test_a_model_the_project_or_the_config_names_is_every_rounds(self):
        up = {"fast": "strong", "mine": "strong", "theirs": "strong"}
        self.assertEqual([self.model({"fix_model": "mine"}, r, "theirs", up) for r in (0, 1)], ["mine", "mine"])
        self.assertEqual([self.model({}, r, "theirs", up) for r in (0, 1)], ["theirs", "theirs"])

    def test_a_session_of_another_harness_with_no_model_named_starts_on_the_fallback_and_steps_up(self):
        up = {"fast": "strong", "strong": "frontier"}
        self.assertEqual([self.model({}, r, fallbacks=up, fix=None, last=None) for r in (0, 1, 2)], ["strong", "frontier", "frontier"])
        self.assertEqual([self.model({}, r, fix=None, last=None) for r in (0, 1)], ["fast", "fast"])

    def test_the_last_resort_and_the_stuck_time_come_from_verify_json_then_the_config(self):
        with mock.patch.object(fc_config, "FIX_LAST_RESORT", "fable"), mock.patch.object(fc_config, "FIX_STUCK_MINUTES", 20):
            self.assertEqual((fc_fixround.last_resort({}), fc_fixround.last_resort({"fix_last_resort": "x"}), fc_fixround.last_resort({"fix_last_resort": None})), ("fable", "x", None))
            self.assertEqual((fc_fixround.stuck_after({}), fc_fixround.stuck_after({"fix_stuck_minutes": 5}), fc_fixround.stuck_after({"fix_stuck_minutes": 0})), (1200, 300, 0))

    def test_fixers_at_once_stop_at_the_groups_the_places_the_width_and_claude_parallel_for_claude(self):
        with mock.patch.object(fc_fanout, "WIDTH", 4), mock.patch.object(fc_config, "CLAUDE_PARALLEL", 2):
            self.assertEqual(fc_fixround.fixers_at_once("pi:x/y", 9, 9), 4)
            self.assertEqual(fc_fixround.fixers_at_once("pi:x/y", 3, 9), 3)
            self.assertEqual(fc_fixround.fixers_at_once("pi:x/y", 9, 2), 2)
            self.assertEqual(fc_fixround.fixers_at_once("claude:claude-sonnet-5-5", 9, 9), 2)
            self.assertEqual(fc_fixround.fixers_at_once("pi:x/y", 0, 0), 1)


class Turn(unittest.TestCase):
    def turn(self, outcomes, back=None):
        calls, said = [], []
        def impl(root, model, prompt):
            calls.append(model)
            o = outcomes[len(calls) - 1]
            if isinstance(o, Exception):
                raise o
            return ("s", *o)
        with mock.patch.object(fc.fc_implement, "implementer", impl), mock.patch.object(fc_models, "fallback_for", lambda m: back), mock.patch.object(time, "sleep") as nap:
            return fc_fixround.fixer_turn("/r", "m", "p", said.append), calls, said, nap.call_count

    def test_a_turn_that_works_is_its_reply_tools_and_usage(self):
        self.assertEqual(self.turn([("done", 3, {"cost": 0.5})]), (("done", 3, {"cost": 0.5}), ["m"], [], 0))

    def test_a_rate_limit_moves_to_the_fallback_at_once_or_waits_and_tries_the_same_model_again(self):
        limited = fc_models.RateLimited({}, "busy")
        got, calls, said, naps = self.turn([limited, ("ok", 1, {"cost": 0})], back="b")
        self.assertEqual((got[0], calls, said, naps), ("ok", ["m", "b"], ["fix    busy; retrying on b"], 0))
        got, calls, said, naps = self.turn([limited, ("ok", 1, {"cost": 0})])
        self.assertEqual((got[0], calls, said, naps), ("ok", ["m", "m"], ["fix    busy; waiting 30s and retrying once"], 1))

    def test_an_error_moves_to_the_fallback_and_a_turn_that_still_fails_is_a_reply_with_no_change(self):
        got, calls, said, _ = self.turn([RuntimeError("boom"), ("ok", 1, {"cost": 0})], back="b")
        self.assertEqual((got[0], calls, said), ("ok", ["m", "b"], ["fix    m errored; retrying on b"]))
        self.assertEqual(self.turn([RuntimeError("boom")])[0], ("fix call failed: boom", 0, {"cost": 0.0}))
        self.assertEqual(self.turn([RuntimeError("boom"), RuntimeError("again")], back="b")[0], ("fix call failed: again", 0, {"cost": 0.0}))

    def test_payment_required_is_never_caught(self):
        for outcomes in ([fc_models.PaymentRequired("p", "m")], [RuntimeError("x"), fc_models.PaymentRequired("p", "m")]):
            with self.subTest(len(outcomes)), self.assertRaises(fc_models.PaymentRequired):
                self.turn(outcomes, back="b")


class Patches(unittest.TestCase):
    def test_a_patch_is_the_staged_diff_of_the_named_files_new_deleted_and_binary_ones_too(self):
        calls = []
        def sh(cmd, cwd=None, *a, **k):
            calls.append((cmd, cwd))
            return mock.Mock(stdout="PATCH", stderr="", returncode=0)
        with mock.patch.object(fc.fc_core, "sh", sh):
            self.assertEqual(fc_sidetrees.patch(Path("/s"), ["a.py", ":odd"]), "PATCH")
        self.assertEqual(calls, [(["git", "--literal-pathspecs", "add", "-A", "--", "a.py", ":odd"], Path("/s")),
                                 (["git", "--literal-pathspecs", "diff", "--cached", "--binary", "HEAD", "--", "a.py", ":odd"], Path("/s"))])

    def test_apply_goes_in_whole_with_the_index_or_gives_gits_reason(self):
        for code, err, want in ((0, "", ""), (1, "error: patch failed: a.py:1\nerror: a.py: patch does not apply\n", "error: patch failed: a.py:1\nerror: a.py: patch does not apply"), (1, "", "git apply failed")):
            with self.subTest(code=code, err=err), mock.patch.object(fc_sidetrees.subprocess, "run", return_value=mock.Mock(returncode=code, stderr=err, stdout="")) as run:
                self.assertEqual(fc_sidetrees.apply(Path("/r"), "PATCH"), want)
                self.assertEqual((run.call_args[0][0], run.call_args[1]["cwd"], run.call_args[1]["input"]), (["git", "apply", "--index", "--whitespace=nowarn", "-"], Path("/r"), "PATCH"))  # no --3way: all or nothing

    def test_at_stands_a_side_worktree_on_a_commit_detached_and_cleans_what_is_not_ignored(self):
        calls = []
        with mock.patch.object(fc.fc_core, "sh", lambda cmd, cwd=None, *a, **k: calls.append((cmd, cwd)) or mock.Mock(stdout="")):
            self.assertEqual(fc_sidetrees.at(Path("/s"), "abc"), Path("/s"))
        self.assertEqual(calls[:2], [(["git", "checkout", "-q", "--force", "--detach", "abc"], Path("/s")), (["git", "clean", "-fdq"], Path("/s"))])  # -fd, never -x: the installs stay
        self.assertEqual(calls[2][0][:2], ["git", "ls-files"])  # then the caches in them are looked for (fc_installs.clear_caches)


class Lease(unittest.TestCase):
    def test_lease_takes_a_role_per_worktree_and_stops_where_the_pool_has_no_slot_left(self):
        held, asked, said = {"verify-1": "/s/1"}, [], []
        def stack_worktree(repo, proj, at, role):
            asked.append((at, role))
            held[role] = f"/s/{role[-1]}"
            return Path(held[role])
        shortfall = iter([None, "needs 1 worktree slot(s), 0 free"])
        with mock.patch.object(fc.fc_worktree, "use_treehouse", return_value=True), mock.patch.object(fc.fc_worktree, "slots", lambda proj, update=None: dict(held)), \
                mock.patch.object(fc.fc_worktree, "pool_shortfall", lambda repo, need: next(shortfall)), mock.patch.object(fc.fc_worktree, "stack_worktree", stack_worktree), \
                mock.patch.object(fc.fc_core, "say", said.append):
            got = fc_sidetrees.lease(Path("/r"), Path("/p"), "abc", 4)
        self.assertEqual((got, asked), ([Path("/s/1"), Path("/s/2")], [("abc", "verify-1"), ("abc", "verify-2")]))  # the held one asks the pool nothing
        self.assertEqual(said, ["verify worktrees  2 of 4: needs 1 worktree slot(s), 0 free"])

    def test_without_treehouse_every_worktree_is_made_and_release_keeps_them(self):
        with mock.patch.object(fc.fc_worktree, "use_treehouse", return_value=False), mock.patch.object(fc.fc_worktree, "stack_worktree", side_effect=lambda r, p, at, role: Path(f"/w/{role}")), \
                mock.patch.object(fc.fc_worktree, "release_slot") as back:
            self.assertEqual(fc_sidetrees.lease(Path("/r"), Path("/p"), "abc", 2), [Path("/w/verify-1"), Path("/w/verify-2")])
            fc_sidetrees.release(Path("/r"), Path("/p"))
        back.assert_not_called()

    def test_release_hands_only_the_verify_slots_back_to_the_pool_and_forgets_them(self):
        root = Path(tempfile.mkdtemp())
        (root / "v1" / ".git").mkdir(parents=True)
        held, order = {"stackroot": "/s/root", "verify-1": str(root / "v1"), "verify-2": str(root / "gone"), "tests-001": "/s/t"}, []
        def slots(proj, update=None):
            if update:
                held.update(update)
                [held.pop(k) for k, v in update.items() if v is None]
            return dict(held)
        with mock.patch.object(fc.fc_worktree, "use_treehouse", return_value=True), mock.patch.object(fc.fc_worktree, "slots", slots), \
                mock.patch.object(fc.fc_worktree, "default_branch", return_value="main"), mock.patch.object(fc.fc_worktree, "park_slot", lambda p, at: order.append(("park", p.name, at))), \
                mock.patch.object(fc.fc_worktree, "release_slot", lambda repo, p: order.append(("return", Path(p).name))):
            fc_sidetrees.release(Path("/r"), Path("/p"))
        self.assertEqual((order, sorted(held)), ([("park", "v1", "main"), ("return", "v1")], ["stackroot", "tests-001"]))


class Parking(unittest.TestCase):
    """park_slot and release, git faked as everywhere (tests never run it): a fixer's staged edit to a file that differs between the stack top and
    main makes a plain `git checkout --detach main` refuse, so what clears the slot must not come after a switch that can fail on it."""

    def pool(self, paths):
        """The slots record of `paths` as verify-N roles, and the list `release_slot` hands back into."""
        held, returned = {f"verify-{i}": str(p) for i, p in enumerate(paths, 1)}, []
        def slots(proj, update=None):
            for k, v in (update or {}).items():
                held.pop(k, None) if v is None else held.__setitem__(k, v)
            return dict(held)
        for p in (mock.patch.object(fc.fc_worktree, "use_treehouse", return_value=True), mock.patch.object(fc.fc_worktree, "slots", slots),
                  mock.patch.object(fc.fc_worktree, "default_branch", return_value="main"), mock.patch.object(fc.fc_worktree, "release_slot", lambda r, p: returned.append(Path(p).name))):
            p.start()
            self.addCleanup(p.stop)
        return held, returned

    def test_park_slot_switches_with_force_so_a_staged_edit_to_a_file_that_differs_from_the_default_branch_cannot_stop_it(self):
        calls = []
        with mock.patch.object(fc.fc_core, "sh", lambda cmd, cwd=None, *a, **k: calls.append((cmd, cwd))), mock.patch.object(fc.fc_worktree, "clear_leftovers"):
            fc.fc_worktree.park_slot(Path("/s"), "main")
        self.assertEqual(calls, [(["git", "checkout", "-q", "--force", "--detach", "main"], Path("/s")),  # a plain checkout refuses over a changed file that differs from main
                                 (["git", "reset", "-q", "--hard"], Path("/s")), (["git", "clean", "-fdq"], Path("/s"))])  # -fd, never -x: the installs stay

    def test_a_side_worktree_that_cannot_be_parked_is_said_and_kept_while_the_others_go_back_and_the_verdict_exit_stands(self):
        held, returned = self.pool([Path("/s/side1"), Path("/s/side2"), Path("/s/side3")])
        said, parked = [], []
        def park(path, at):
            parked.append(path.name)
            if path.name == "side1":
                raise RuntimeError("git went wrong")
        with mock.patch.object(Path, "exists", return_value=True), mock.patch.object(fc.fc_worktree, "park_slot", park), mock.patch.object(fc.fc_core, "say", said.append), \
                self.assertRaises(SystemExit) as raised:
            try:
                raise SystemExit(1)  # the verdict verify_rounds ends with
            finally:
                fc_sidetrees.release(Path("/r"), Path("/p"))
        self.assertEqual(raised.exception.code, 1)  # not replaced by the cleanup's error
        self.assertEqual((parked, returned, sorted(held)), (["side1", "side2", "side3"], ["side2", "side3"], ["verify-1"]))  # the failed one stays recorded and leased: `at` stands it up clean at the next use
        self.assertEqual(len(said), 1)
        self.assertIn("/s/side1", said[0])
        self.assertIn("git went wrong", said[0])

    def test_a_slot_that_parks_but_cannot_be_returned_is_said_and_the_rest_still_go_back(self):
        held, returned = self.pool([Path("/s/side1"), Path("/s/side2")])
        said = []
        def back(repo, path):
            if Path(path).name == "side1":
                raise OSError("treehouse died")
            returned.append(Path(path).name)
        with mock.patch.object(Path, "exists", return_value=True), mock.patch.object(fc.fc_worktree, "park_slot"), mock.patch.object(fc.fc_worktree, "release_slot", back), \
                mock.patch.object(fc.fc_core, "say", said.append):
            fc_sidetrees.release(Path("/r"), Path("/p"))
        self.assertEqual((returned, sorted(held), len(said)), (["side2"], ["verify-1"], 1))


class Beside(unittest.TestCase):
    """fix_beside with git faked on plain folders: one fixer per group, each in a side worktree, the fixes carried to the top in order."""

    def run_round(self, edits, groups=None, report=None, files=None, allowed=("a.py", "b.py"), width=2):
        """`edits` is what each fixer writes, by a word of its own findings: {word: {file: text}}. A patch is the files' new text, and one
        that changes a file an earlier patch changed does not apply. (files committed, rejected, said, repo, facts)."""
        base = files or {"a.py": "bad_a\nrest\n", "b.py": "bad_b\nrest\n"}
        repo, sides = dirs_with(base)
        proj = Path(tempfile.mkdtemp())
        ra, rb = {"file": "a.py", "evidence": "bad_a"}, {"file": "b.py", "evidence": "bad_b"}
        groups = groups or [("task 001", [F("[high] a.py: fix_a", "review", "a.py", ref=ra)]), ("task 002", [F("[high] b.py: fix_b", "review", "b.py", ref=rb)])]
        report = report or {"review": {"confirmed": [ra, rb]}}
        facts = {"places": [], "prompts": {}, "live": 0, "most": 0, "stood": [], "commits": [], "applied": set()}
        lock, said, rejected = threading.Lock(), [], []
        tree = lambda d: {str(f.relative_to(d)): f.read_text() for f in sorted(Path(d).rglob("*")) if f.is_file()}
        def impl(cwd, model, prompt, session=None, task=None, timeout=None):
            word = next(w for w in edits if w in prompt.split("FINDINGS:\n")[1])
            with lock:
                facts["places"].append(Path(cwd)); facts["prompts"][word] = prompt
                facts["live"] += 1; facts["most"] = max(facts["most"], facts["live"])
            time.sleep(0.05)
            for f, text in edits[word].items():
                (Path(cwd) / f).write_text(text)
            with lock:
                facts["live"] -= 1
            return "s", f"Fix {word}", 2, {"cost": 0.01}
        def at(wt, rev):
            facts["stood"].append((Path(wt).name, rev, sorted(set(tree(wt)) - set(base))))
            for f in Path(wt).iterdir():
                f.unlink()
            for f, text in base.items():
                (Path(wt) / f).write_text(text)
        def apply(root, patch):
            if facts["applied"] & set(patch):
                return "error: patch failed"
            facts["applied"] |= set(patch)
            for f, text in patch.items():
                (Path(root) / f).write_text(text)
            return ""
        def sh(cmd, cwd=None, *a, **k):
            now = tree(cwd) if cwd and Path(cwd).is_dir() else {}
            if "commit" in cmd:
                facts["commits"].append((cmd[cmd.index("-qm") + 1], cmd[cmd.index("--") + 1:]))
            out = "sha1" if "rev-parse" in cmd else "main" if "branch" in cmd else "\0".join(f for f in now if f not in base) if "ls-files" in cmd else \
                "\n".join("-" + l for f in cmd[cmd.index("--") + 1:] for l in base.get(f, "").splitlines() if l not in now.get(f, "").splitlines()) if "-U0" in cmd else ""
            return mock.Mock(stdout=out, stderr="", returncode=0)
        fix = lambda place, text, rep, say=None, others="": fc.fc_verify.fix_in(place, proj, {}, "pi:x/y", rep, text, [], set(allowed), None, say, others)
        with mock.patch.object(fc.fc_implement, "implementer", impl), mock.patch.object(fc.fc_verify.fc_trailpack, "trail_pack", return_value=""), \
                mock.patch.object(fc.fc_tasks, "load_tasks", return_value=list(TASKS)), mock.patch.object(fc.fc_worktree, "ready_checkout") as ready, \
                mock.patch.object(fc.fc_verify, "changed_files", lambda place: {f: t for f, t in tree(place).items() if base.get(f) != t}), \
                mock.patch.object(fc_sidetrees, "at", at), mock.patch.object(fc_sidetrees, "patch", lambda wt, fs: {f: (Path(wt) / f).read_text() for f in fs}), \
                mock.patch.object(fc_sidetrees, "apply", apply), mock.patch.object(fc.fc_core, "sh", sh), \
                mock.patch.object(fc.fc_core, "say", said.append), mock.patch.object(fc_fanout, "WIDTH", width):
            done = fc.fc_verify.fix_beside(repo, repo, proj, {}, 0, "pi:x/y", groups, sides[:width], report, fix, rejected)
        facts["ready"] = ready.call_count
        return done, rejected, said, repo, facts

    def test_each_group_gets_a_fixer_in_a_worktree_of_its_own_at_the_same_time_and_each_fix_is_a_commit_on_the_top_in_group_order(self):
        done, rejected, said, repo, facts = self.run_round({"fix_a": {"a.py": "good_a\nrest\n"}, "fix_b": {"b.py": "good_b\nrest\n"}})
        self.assertEqual((done, rejected), (["a.py", "b.py"], []))
        self.assertEqual(facts["commits"], [("Fix fix_a", ["a.py"]), ("Fix fix_b", ["b.py"])])
        self.assertEqual(((repo / "a.py").read_text(), (repo / "b.py").read_text()), ("good_a\nrest\n", "good_b\nrest\n"))
        self.assertEqual((len(set(facts["places"])), repo in facts["places"], facts["most"], facts["ready"]), (2, False, 2, 2))
        self.assertEqual(sorted(facts["stood"]), [("side1", "sha1", []), ("side2", "sha1", [])])  # each stood on the top's commit before its fixer
        self.assertEqual(said[0], "fix    start round 1  model=pi:x/y  2 fixers, 2 at once: task 001, task 002")
        self.assertTrue(any(s.startswith("fix    [task 001] done ") and "changed=yes" in s for s in said))
        self.assertEqual(said[-1], "fix    committed on main: 2 file(s)")

    def test_a_fixer_reads_only_its_own_findings_and_the_first_line_of_the_others(self):
        _, _, _, _, facts = self.run_round({"fix_a": {"a.py": "good_a\nrest\n"}, "fix_b": {"b.py": "good_b\nrest\n"}})
        a = facts["prompts"]["fix_a"]
        self.assertTrue(a.endswith("FINDINGS:\n[high] a.py: fix_a"))
        self.assertIn("OTHER FIXERS work beside you", a)
        self.assertIn("- (task 002) [high] b.py: fix_b", a)
        self.assertRegex(a, r"^REPOSITORY ROOT: \S+/side[12]\n")

    def test_a_fix_that_no_longer_applies_on_the_fixes_before_it_is_left_out_and_said_and_the_earlier_one_stands(self):
        done, rejected, said, repo, facts = self.run_round({"fix_a": {"a.py": "good_a\nrest\n"}, "fix_b": {"b.py": "good_b\nrest\n", "a.py": "other_a\nrest\n"}})
        self.assertEqual((done, rejected, (repo / "a.py").read_text(), (repo / "b.py").read_text()), (["a.py"], [], "good_a\nrest\n", "bad_b\nrest\n"))
        self.assertEqual(facts["commits"], [("Fix fix_a", ["a.py"])])
        self.assertIn("fix    [task 002] left out: it does not apply on top of the fixes before it (error: patch failed); its findings come up again next round", said)

    def test_a_fix_out_of_scope_or_that_answers_nothing_is_rejected_alone_and_the_others_are_committed(self):
        done, rejected, said, repo, _ = self.run_round({"fix_a": {"a.py": "good_a\nrest\n", "yarn.lock": "x\n"}, "fix_b": {"b.py": "good_b\nrest\n"}})
        self.assertEqual((done, rejected), (["b.py"], [{"round": 1, "group": "task 001", "files": ["yarn.lock"]}]))
        self.assertIn("fix    [task 001] REJECTED round 1: touched files outside the stack (yarn.lock); that fix is left out", said)
        self.assertEqual(((repo / "a.py").read_text(), (repo / "yarn.lock").exists()), ("bad_a\nrest\n", False))
        done, rejected, _, _, _ = self.run_round({"fix_a": {"a.py": "bad_a\nrest\nmore\n"}, "fix_b": {"b.py": "good_b\nrest\n"}})  # it leaves the quoted line in
        self.assertEqual((done, rejected), (["b.py"], [{"round": 1, "group": "task 001", "files": ["a.py"], "why": "changed no failing check and removed no line a confirmed finding cites"}]))

    def test_a_group_is_judged_on_its_own_part_of_the_report_so_a_failed_e2e_case_does_not_excuse_a_review_fix(self):
        ra = {"file": "a.py", "evidence": "bad_a"}
        groups = [("task 001", [F("[high] a.py: fix_a", "review", "a.py", ref=ra)]), ("e2e", [F("E2E failed: fix_e", "e2e")])]
        report = {"review": {"confirmed": [ra]}, "e2e": [{"name": "n", "exit": 1}]}
        done, rejected, _, _, _ = self.run_round({"fix_a": {"a.py": "bad_a\nrest\nmore\n"}, "fix_e": {"b.py": "anything\n"}}, groups, report)
        self.assertEqual((done, [r["group"] for r in rejected]), (["b.py"], ["task 001"]))

    def test_more_groups_than_worktrees_wait_for_one_and_a_fixer_that_changes_nothing_commits_nothing(self):
        rc = {"file": "c.py", "evidence": "bad_c"}
        groups = [("task 001", [F("[high] a.py: fix_a", "review", "a.py")]), ("task 002", [F("[high] b.py: fix_b", "review", "b.py")]), ("file c.py", [F("[high] c.py: fix_c", "review", "c.py", ref=rc)])]
        done, rejected, said, _, facts = self.run_round({"fix_a": {}, "fix_b": {}, "fix_c": {"c.py": "good_c\n"}}, groups, {"review": {"confirmed": [rc]}},
                                                        {"a.py": "a\n", "b.py": "b\n", "c.py": "bad_c\n"}, ("a.py", "b.py", "c.py"))
        self.assertEqual((done, rejected, facts["most"], len(set(facts["places"])), len(facts["stood"])), (["c.py"], [], 2, 2, 3))
        self.assertEqual(facts["commits"], [("Fix fix_c", ["c.py"])])
        self.assertTrue(any(s.startswith("fix    [task 001] done ") and "changed=no" in s for s in said))

    def test_a_worktree_is_stood_on_the_top_again_before_each_fixer_so_one_never_sees_anothers_leftovers(self):
        done, _, _, _, facts = self.run_round({"fix_a": {"a.py": "good_a\nrest\n", "new.py": "n\n"}, "fix_b": {"b.py": "good_b\nrest\n"}}, allowed=("a.py", "b.py", "new.py"), width=1)
        self.assertEqual((done, len(set(facts["places"])), facts["most"]), (["a.py", "new.py", "b.py"], 1, 1))
        self.assertEqual(facts["stood"], [("side1", "sha1", []), ("side1", "sha1", ["new.py"])])  # the first fixer's new file was there, and went
        self.assertEqual(facts["commits"], [("Fix fix_a", ["a.py", "new.py"]), ("Fix fix_b", ["b.py"])])

    def test_a_payment_refusal_in_one_fixer_reaches_verify_once_the_others_have_ended(self):
        def impl(cwd, model, prompt, session=None, task=None, timeout=None):
            raise fc_models.PaymentRequired("openrouter", "no credit")
        fix = lambda place, text, rep, say=None, others="": fc.fc_verify.fix_in(place, Path("/p"), {}, "pi:x/y", rep, text, [], set(), None, say, others)
        repo, sides = dirs_with({"a.py": "a\n"})
        with mock.patch.object(fc.fc_implement, "implementer", impl), mock.patch.object(fc.fc_verify.fc_trailpack, "trail_pack", return_value=""), mock.patch.object(fc.fc_worktree, "ready_checkout"), \
                mock.patch.object(fc.fc_verify, "changed_files", return_value={}), mock.patch.object(fc_sidetrees, "at"), mock.patch.object(fc.fc_core, "say"), \
                mock.patch.object(fc.fc_core, "sh", return_value=mock.Mock(stdout="sha1", stderr="", returncode=0)), mock.patch.object(fc_fanout, "WIDTH", 2):
            with self.assertRaises(fc_models.PaymentRequired):
                fc.fc_verify.fix_beside(repo, repo, Path("/p"), {}, 0, "pi:x/y", [("checks", [F("c", "check")]), ("e2e", [F("e", "e2e")])], sides, {}, fix, [])


class Rounds(unittest.TestCase):
    """verify_rounds chooses between one fixer in the checkout and one per group beside each other."""

    def rounds(self, findings, width=4, main=True, leased=2, beside=("a.py",)):
        repo, proj = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        stages, said = iter([(False, {"checks": [{"cmd": "c1", "exit": 1}]}, findings), (True, {}, "")]), []
        lone = mock.Mock(return_value={"reply": "r", "tools": 0, "usage": {"cost": 0}, "fixed": [], "added": set(), "stray": [], "foreign": {}, "why": None, "top": None})
        with mock.patch.object(fc.fc_verify, "run_stages", lambda *a, **k: next(stages)), mock.patch.object(fc.fc_verify, "review_inputs", return_value=(0, 0, 0, [])), \
                mock.patch.object(fc.fc_tasks, "load_tasks", return_value=list(TASKS)), mock.patch.object(fc.fc_change, "reflect", return_value=(Path("/p/r.json"), {})), \
                mock.patch.object(fc.fc_core, "sh", return_value=mock.Mock(stdout="", stderr="", returncode=0)), mock.patch.object(fc.fc_worktree, "stack_order", return_value=[]), \
                mock.patch.object(fc.fc_worktree, "review_base", return_value="main"), mock.patch.object(fc.fc_worktree, "dirty_paths", return_value=[]), \
                mock.patch.object(fc.fc_worktree, "ready_checkout"), mock.patch.object(fc.fc_verify.fc_reroute, "after_round", return_value=([], {})), \
                mock.patch.object(fc.fc_verify.fc_reroute, "catch_up", return_value={}), mock.patch.object(fc.fc_verify.fc_layergate, "layer_pass", return_value=[]), \
                mock.patch.object(fc.fc_core, "say", said.append), mock.patch.object(fc_fanout, "WIDTH", width), \
                mock.patch.object(fc_sidetrees, "lease", return_value=[Path(f"/s/{i}") for i in range(leased)]) as lease, \
                mock.patch.object(fc.fc_verify, "fix_beside", return_value=list(beside)) as fb, mock.patch.object(fc.fc_verify, "fix_in", lone), \
                mock.patch.object(fc_fixround, "fix_model", return_value="pi:x/y"):
            with self.assertRaises(SystemExit) as cm:
                fc.fc_verify.verify_rounds(repo, proj, {"main_repo": "/main"} if main else {}, SimpleNamespace(fix=1, skip_review=True), [], time.time())
        return cm.exception.code, fb, lone, lease, said

    TWO = fc_fixround.found([F("c", "check"), F("e", "e2e")])

    def test_two_groups_on_a_stack_with_a_width_above_1_go_to_fixers_beside_each_other_and_the_round_goes_on(self):
        code, fb, lone, lease, _ = self.rounds(self.TWO)
        self.assertEqual((code, fb.call_count, lone.call_count), (0, 1, 0))
        self.assertEqual((lease.call_args[0][3], [n for n, _ in fb.call_args[0][6]], fb.call_args[0][7]), (2, ["checks", "e2e"], [Path("/s/0"), Path("/s/1")]))

    def test_one_group_a_width_of_1_no_stack_or_fewer_than_two_worktrees_is_the_one_fixer_in_the_checkout(self):
        for name, kw in (("one group", {"findings": fc_fixround.found([F("c", "check"), F("d", "check")])}), ("plain text", {"findings": "all of it"}),
                         ("width 1", {"findings": self.TWO, "width": 1}), ("no stack", {"findings": self.TWO, "main": False}), ("one worktree", {"findings": self.TWO, "leased": 1})):
            with self.subTest(name):
                _, fb, lone, _, said = self.rounds(**kw)
                self.assertEqual((fb.call_count, lone.call_count), (0, 1))
                self.assertEqual([s for s in said if s.startswith("fix    start")], ["fix    start round 1  model=pi:x/y"])

    def test_a_round_beside_each_other_that_commits_nothing_ends_the_verify(self):
        code, fb, _, _, _ = self.rounds(self.TWO, beside=())
        self.assertEqual((code, fb.call_count), (1, 1))


if __name__ == "__main__":
    unittest.main()


class Stuck(unittest.TestCase):
    """verify_rounds hands a round to the last resort only once the fixers are stuck: the time is up, or the rounds are spent."""

    def rounds(self, fails, fix=2, last="fable", minutes=20, clock=None, findings="finding"):
        """verify_rounds whose stages fail `fails` times, then pass; each fix changes a.py. (exit code, the model of each fix round, said)."""
        repo, proj = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        ran, models, said = [0], [], []
        def stages(*a, **k):
            ran[0] += 1
            return (ran[0] > fails, {"e2e": [{"name": "n", "exit": 1}]} if ran[0] <= fails else {}, findings if ran[0] <= fails else "")
        def fix_in(place, proj, cfg, model, *a, **k):
            models.append(model)
            return {"reply": "Fix a", "tools": 1, "usage": {"cost": 0}, "fixed": ["a.py"], "added": set(), "stray": [], "foreign": {}, "why": None, "top": None}
        now = iter(clock) if clock else None
        with mock.patch.object(fc.fc_verify, "run_stages", stages), mock.patch.object(fc.fc_verify, "review_inputs", return_value=(0, 0, 0, [])), \
                mock.patch.object(fc.fc_tasks, "load_tasks", return_value=list(TASKS)), mock.patch.object(fc.fc_change, "reflect", return_value=(Path("/p/r.json"), {})), \
                mock.patch.object(fc.fc_core, "sh", return_value=mock.Mock(stdout="", stderr="", returncode=0)), mock.patch.object(fc.fc_worktree, "stack_order", return_value=[]), \
                mock.patch.object(fc.fc_worktree, "review_base", return_value="main"), mock.patch.object(fc.fc_worktree, "dirty_paths", return_value=[]), \
                mock.patch.object(fc.fc_verify.fc_reroute, "after_round", return_value=([], {})), mock.patch.object(fc.fc_core, "say", said.append), \
                mock.patch.object(fc.fc_verify, "fix_in", fix_in), mock.patch.object(fc_config, "FIX_MODEL", "opus"), mock.patch.object(fc_config, "FIX_LAST_RESORT", last), \
                mock.patch.object(fc_config, "FIX_STUCK_MINUTES", minutes), \
                mock.patch.object(fc_fixround, "stuck_after", (lambda cfg: next(now)) if now else fc_fixround.stuck_after):
            with self.assertRaises(SystemExit) as cm:
                fc.fc_verify.verify_rounds(repo, proj, {}, SimpleNamespace(fix=fix, skip_review=True), [], time.time())
        return cm.exception.code, models, [s for s in said if s.startswith("fix    stuck")]

    def test_a_verify_its_first_fix_clears_never_reaches_the_last_resort(self):
        self.assertEqual(self.rounds(1), (0, ["opus"], []))
        self.assertEqual(self.rounds(2), (0, ["opus", "opus"], []))

    def test_with_the_rounds_spent_and_verify_still_failing_the_last_resort_gets_one_last_round(self):
        code, models, said = self.rounds(3)
        self.assertEqual((code, models, said), (0, ["opus", "opus", "fable"], ["fix    stuck with the fix rounds spent: fable takes one last round"]))
        code, models, said = self.rounds(9)  # it fails that round too: verify ends, with no round after the last resort's
        self.assertEqual((code, models, len(said)), (1, ["opus", "opus", "fable"], 1))

    def test_once_the_stuck_time_is_up_the_last_resort_takes_the_rounds_left_and_no_extra_one(self):
        code, models, said = self.rounds(9, fix=3, clock=[10 ** 9, 0, 0, 0])  # not yet at the second round, up at the third
        self.assertEqual((code, models), (1, ["opus", "opus", "fable"]))
        self.assertRegex(said[0], r"^fix    stuck after \S+ of fixing: fable takes the rounds left$")
        self.assertEqual(len(said), 1)

    def test_the_first_fix_round_is_never_the_last_resorts_however_short_the_stuck_time(self):
        self.assertEqual(self.rounds(2, minutes=0)[1], ["opus", "fable"])

    def test_no_last_resort_no_fix_rounds_or_nothing_to_fix_adds_no_round(self):
        self.assertEqual(self.rounds(9, last=None)[:2], (1, ["opus", "opus"]))
        self.assertEqual(self.rounds(9, fix=0)[:2], (1, []))
        self.assertEqual(self.rounds(9, findings="   ")[:2], (1, []))


class VerifyModels(unittest.TestCase):
    """The config's models for a verify: Opus audits and fixes unless it says otherwise, Fable is the fixers' last resort."""
    def setUp(self):
        saved = dict(vars(fc_config)); self.addCleanup(lambda: vars(fc_config).update(saved))
        env = dict(os.environ); self.addCleanup(lambda: (os.environ.clear(), os.environ.update(env)))
        os.environ.pop("COMPOSE_FIX_MODEL", None)

    def apply(self, cfg, harness=None):
        with mock.patch.object(fc_config, "read_config", return_value=cfg), mock.patch.object(fc_config, "session_harness", return_value=harness):
            fc_config.apply_config(move=False)
        return fc_config.REVIEW_MODEL, fc_config.FIX_MODEL, fc_config.FIX_LAST_RESORT, fc_config.FIX_STUCK_MINUTES

    def test_unset_opus_reviews_and_fixes_at_high_effort_and_fable_at_medium_is_the_last_resort_after_20_minutes(self):
        for harness in (None, "claude"):
            with self.subTest(harness):
                self.assertEqual(self.apply({}, harness), ("claude:claude-opus-5-5", "claude:claude-opus-5-5", "claude:claude-fable-5-2", 20))
                self.assertEqual([fc_config.effort_for(m) for m in ("claude:claude-opus-5-5", "claude:claude-fable-5-2")], ["high", "medium"])

    def test_the_config_names_each_of_them_and_null_turns_the_review_model_or_the_last_resort_off(self):
        got = self.apply({"models": {"review": "claude:claude-sonnet-5-5", "fix": "pi:x/y", "fix_last_resort": {"model": "claude:claude-opus-5-5", "effort": "max"}}, "fix_stuck_minutes": 7.5})
        self.assertEqual(got, ("claude:claude-sonnet-5-5", "pi:x/y", "claude:claude-opus-5-5", 7.5))
        self.assertEqual(self.apply({"models": {"review": None, "fix_last_resort": None}})[::2], (None, None))

    def test_a_bad_last_resort_effort_or_stuck_time_stops_the_config(self):
        for cfg in ({"models": {"fix_last_resort": {"model": "claude:claude-fable-5-2", "effort": "minimal"}}}, {"fix_stuck_minutes": -1}, {"fix_stuck_minutes": "20"}):
            with self.subTest(cfg), self.assertRaises(SystemExit):
                self.apply(cfg)
