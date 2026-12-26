import contextlib, itertools, json, os, queue, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import fc_ac, fc_core, fc_proc, fc_config, fc_tasks, fc_ledger, fc_linear, fc_models, fc_herdr, fc_fleet, fc_stackhold, fc_worktree, fc_layers, fc_change, fc_routecost, fc_implement, fc_green, fc_gate, fc_init, fc_jev, fc_accept, fc_reroute, fc_costevent, fc_review, fc_history, fc_load, fc_trailpack, fc_update, fc_fixround, fc_layergate, fc_keepout, fc_designjudge, fc_fanout, fc_sidetrees, fc_vhost, fc_where, fc_e2e, fc_increview, fc_proof

CHECK_TIMEOUT = 900  # seconds a check may run; past it the check fails, named as a timeout


def check_env():
    """A verify.json check's env: the clean one, marked COMPOSE_CHECK so compose's own `python3 -m tests.run` runs the whole suite, with ports of
    its own (TASK_PORT, TASK_CLIENT_PORT, TASK_DB_PORT) so two checks, or two projects' verifies, never meet on one."""
    return {**fc_core.clean_env(), "COMPOSE_CHECK": "1", **fc_core.run_ports()}


def check_run(c, repo, env, cfg, proj, host):
    """One check's CompletedProcess, as fc_proc.run_limited gives it: run here, or on the verify host `host` when there is one (fc_vhost.run), where
    only the variables the check adds to a clean environment travel."""
    if host:
        return fc_vhost.run(host, repo, c, {k: v for k, v in env.items() if k == "COMPOSE_CHECK" or k.startswith("TASK_")}, CHECK_TIMEOUT,
                            cfg.get("install"), cfg.get("generate"), proj=proj)
    return fc_proc.run_limited(["/bin/sh", "-c", c], cwd=repo, env=env, timeout=CHECK_TIMEOUT)  # in a group of its own: a stop ends the whole suite


def verify_failed(proj, rounds, findings):
    """verify ended FAIL after its fix rounds: screen the settled lines against the confirmed findings. Tool errors are not
    findings, so a FAIL with none is not screened."""
    if findings.strip():
        try:
            path, _ = fc_change.reflect(proj, "verify", f"verify failed after {len(rounds)} round(s); confirmed findings:\n{findings[:15000]}")
            fc_core.say(f"reflect {path.name}")
        except Exception as e:  # noqa: BLE001  the verdict stands without the screen
            fc_core.say(f"verify reflect failed ({str(e)[:200]})")

def review_inputs(repo, proj, cfg, tasks=None, diff=None):
    """(diff, plan, docs, protected) the reviewers read. `tasks` and `diff` default to every task and the project's diff against
    its base; `compose review` passes one task's (or a range's) own."""
    diff = fc_worktree.project_diff(repo, cfg) if diff is None else diff
    tasks = fc_tasks.built_tasks(proj) if tasks is None else tasks
    named = sorted({f for t in tasks for f in t["files"] + t["protected"]})
    if not diff.strip():
        # On the base branch itself there is no range; review the current content of every file the tasks name.
        # Whole files only, up to the budget: a file cut mid-line reads as a syntax error to a small reviewer.
        budget, parts, omitted = 140000, [], []
        for f in named:
            if not (repo / f).exists():
                continue
            text = (repo / f).read_text()
            block = f"==== {f} ====\n{text}"
            if sum(len(x) for x in parts) + len(block) > budget:
                omitted.append(f)
                continue
            parts.append(block)
        if omitted:
            parts.append("==== NOT INCLUDED IN THIS PACK (too large; not a finding) ====\n" + "\n".join(omitted))
        diff = "\n\n".join(parts)
    plan = review_plan(proj, cfg, tasks)  # a diff over a reviewer's cut stays whole here: fc_review.review_packs deals it out in packs of whole files
    docs = "\n\n".join(f"==== {d} ====\n{(repo / d).read_text()}" for d in cfg.get("docs", []) if (repo / d).exists())
    protected = sorted({f for t in tasks for f in t["protected"]})
    return diff, plan, docs, protected

def review_plan(proj, cfg, tasks, files=None):
    """The plan the reviewers read: the project's design context, the feature's description, then every task's brief. With `files` (one
    pack of a diff too big for one reviewer) the tasks that own one of them come first: a reviewer reads only the start of a long plan."""
    own = [t for t in tasks if files and set(files) & set(t["files"] + t["protected"])]
    plan = fc_tasks.linear_cache(proj)["feature"].get("description", "")  # the feature issue's description is the plan
    plan += "\n\n" + "\n\n".join(f"# Task {t['id']}: {t['title']}\n{t['body']}" for t in own + [t for t in tasks if t not in own])
    if cfg.get("review_context"):
        # Design intent reviewers must not contradict (for example: test credentials come from env by design).
        plan = "DESIGN CONTEXT FROM THE PROJECT (authoritative; do not report these as findings):\n" + str(cfg["review_context"]) + "\n\n" + plan
    return plan

def issue_line(i):
    """One review finding on one line: its [severity/perspective], file:line, and note."""
    return f"[{i.get('severity')}/{i.get('perspective')}] {i.get('file')}{':' + str(i['line']) if i.get('line') else ''}: {' '.join(i.get('note', '').split())}"

e2e_stage = fc_e2e.e2e_stage  # the stage lives in fc_e2e; run_stages, prove and the tests reach it by this name

def fix_tests(tasks, files):
    """The test commands that cover a fix: each code task's `test:` whose `files:` or `protected:` holds a file the fix
    changed, once each, in task order. None when a changed file is in no task: only the full checks cover it."""
    cover = [t for t in fc_tasks.code_tasks(tasks) if set(files) & set(t["files"] + t["protected"])]
    if not files or any(all(f not in t["files"] + t["protected"] for t in cover) for f in files):
        return None
    return list(dict.fromkeys(t["test"] for t in cover))

def save_output(results, cmd, started, text):
    """A check's whole output, in results/checks/ under a name from the start time and the command; returns its path.
    Two checks that start in one second with the same command prefix get `-2`, `-3`, ... so none overwrites another."""
    folder = Path(results) / "checks"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(started))}-{re.sub(r'[^A-Za-z0-9]+', '-', cmd).strip('-')[:40]}"
    for n in itertools.count(1):
        f = folder / (f"{stem}.log" if n == 1 else f"{stem}-{n}.log")
        try:
            with open(f, "x") as fh:
                fh.write(text)
            return str(f)
        except FileExistsError:
            pass

def failure_summary(full, tail, path, cap=6000):
    """What a reflect or fix round reads of a failed check: every failing test (unittest's FAIL:/ERROR: header lines, up to `cap`
    characters), then the output's tail, then where the whole output is."""
    ids = "\n".join(re.findall(r"^(?:FAIL|ERROR): .+$", full, re.M))
    ids = ids if len(ids) <= cap else ids[:cap].rsplit("\n", 1)[0] + "\n(more failing tests in the full output)"
    return (f"Failing tests:\n{ids}\n\n" if ids else "") + f"End of the output:\n{tail}\n\nThe whole output is in {path}"

def run_stages(repo, proj, cfg, a, tests=None):
    """One pass: checks (cheap, exact), then e2e in parallel with review and acceptance. With `tests` (a fix round's
    `fix_tests`) the first stage runs only those, and the full checks run once at the end, only when every stage passed.
    A review-only pass (`--review-only`, right after `run`) skips checks and e2e: just the review and acceptance."""
    report, ok, findings = {"checks": [], "scoped": [], "e2e": [], "review": None, "acceptance": None}, True, []
    home = fc_core.home_state()
    host = fc_where.resolve(proj).verify_host  # the machine that runs the checks: None is this Mac
    review_only = getattr(a, "review_only", False)
    e2e_cases = [] if a.skip_e2e or review_only else cfg.get("e2e", [])
    stages = (["checks"] if (cfg.get("checks") or tests) and not review_only else []) + [f"e2e {c.get('name', i)}"[:40] for i, c in enumerate(e2e_cases)] \
        + ([] if a.skip_review else (["review"] if cfg.get("review", True) else []) + (["jev"] if cfg.get("jev_acceptance", True) and cfg.get("depth") != "FAST" else []))
    panes = fc_fleet.verify_panes(proj, fc_fleet.space(proj), repo, stages, fc_herdr.tab_label(proj, "verify"))

    def run_checks(cmds, into):
        for c in cmds:
            tree = fc_green.tree_of(repo)
            if line := fc_green.taken(proj, tree, c, getattr(a, "fresh", False)):  # green on these very files already: not run twice
                fc_core.say(f"check  {line}")
                into.append({"cmd": c, "exit": 0, "seconds": 0, "output": "", "tool_error": False})
                continue
            t1, clk = time.time(), fc_proc.clock()
            with (contextlib.nullcontext("") if host else fc_proc.slot(fc_core.say, not fc_proc.suite(c))) as held:  # this Mac's load slots do not hold a check that runs elsewhere
                env = {**check_env(), "COMPOSE_TEST_SLOT": held}
                p = check_run(c, repo, env, cfg, proj, host)
                full = fc_core.scrub(p.stdout + p.stderr)
                out = full[-3000:]  # the retry and the label read this one text: a suite that prints harness errors in passing tests is no tool error
                nap = fc_proc.slept(clk) if p.returncode else 0  # a check the machine slept through fails on the sleep: its network and its clocks stopped with it
                if p.returncode and (nap or fc_jev.tool_error(out)):
                    fc_core.say(f"check  {fc_proc.slept_text(nap) + '; run again' if nap else 'tool error; retrying once'}  {c}")
                    p = check_run(c, repo, env, cfg, proj, host)
                    full = fc_core.scrub(p.stdout + p.stderr)
                    out = full[-3000:]
            tool = bool(p.returncode) and fc_jev.tool_error(out)
            fc_green.record(proj, tree, c, p.returncode)
            awake = time.time() - t1 - fc_proc.slept(clk)  # the time the check ran, not the time the lid was closed
            record = {"cmd": c, "exit": p.returncode, "seconds": round(awake, 1), "output": out, "tool_error": tool}
            if p.returncode:  # the cut hides most of a long suite's failures: the whole output stays in a file
                record["output_file"] = save_output(proj / "results", c, t1, full)
                if kept := fc_keepout.keep_artifacts(repo, cfg.get("check_artifacts", []), record["output_file"]):
                    record["artifacts"] = kept
            into.append(record)
            fc_core.say(f"check  {'ok  ' if p.returncode == 0 else 'TOOL ERROR' if tool else 'FAIL'} {fc_core.fmt(awake):>8}  {c}"
                        + (fc_keepout.tail(full) + f"\n           full output {record['output_file']}" + (f"\n           artifacts   {kept}" if record.get("artifacts") else "") if p.returncode else ""))
            if p.returncode and not tool:
                findings.append(fc_fixround.Finding(f"Command failed: {c}\n{failure_summary(full, out, record['output_file'])}", "check", ref=record))
        passed = all(c["exit"] == 0 for c in into)
        fc_fleet.stage(panes, "checks", "idle" if passed else "blocked", "ok" if passed else "FAIL")
        return passed

    checks_pass = None  # no checks ran: the reviewers are not told the tests pass
    if not review_only:
        if (cfg.get("checks") or tests) and not host:
            fc_load.wait(fc_core.say, getattr(a, "force", False))
        fc_fleet.stage(panes, "checks", "working", "" if tests is None else "the fix's tests")
        if tests is not None:
            fc_core.say(f"check  scope  {len(tests)} task test(s) for the fix; the full checks run once every stage passes")
        checks_pass = run_checks(cfg.get("checks", []) if tests is None else tests, report["checks"] if tests is None else report["scoped"])
        ok &= checks_pass
    # e2e drives a browser for minutes while review and jev only wait on model calls: run them side by side, after checks
    # (which may bind the same ports as e2e_setup). Findings from both land in the same list.
    pool = ThreadPoolExecutor(max_workers=1)
    if not a.skip_e2e and cfg.get("e2e") and not review_only and not fc_where.resolve(proj).e2e_runner:
        fc_load.wait(fc_core.say, getattr(a, "force", False))
    e2e = pool.submit(e2e_stage, repo, cfg, panes, report, findings, proj / "results", proj=proj) if not a.skip_e2e and cfg.get("e2e") and not review_only else None
    if not a.skip_review and cfg.get("review", True):
        t1 = time.time()
        fc_fleet.stage(panes, "review", "working")
        rv = fc_increview.review(repo, proj, cfg, getattr(a, "full_review", False), bool(checks_pass), lambda d: review_inputs(repo, proj, cfg, diff=d),
                                 lambda files: review_plan(proj, cfg, fc_tasks.built_tasks(proj), files))
        rv["seconds"] = round(time.time() - t1, 1)
        fc_increview.record(proj, repo, cfg, rv)  # the next review reads from here
        report["review"] = rv
        ok &= rv["pass"]  # review always gates; the jev acceptance stage below too, unless acceptance_gate is off
        fc_fleet.stage(panes, "review", "idle" if rv["pass"] else "blocked", f"{len(rv['confirmed'])} confirmed")
        verdict = "ok  " if rv["pass"] else "FAIL" if any(i["severity"] == "high" for i in rv["confirmed"]) else "TOOL ERROR"  # no confirmed high: only a confirm call failed
        fc_core.say(f"review {verdict} {fc_core.fmt(rv['seconds']):>8}  {rv['range']['text']}; {len(rv['confirmed'])} confirmed of {len(rv['issues'])} raised"
                    + (f", {rv['malformed']} malformed dropped" if rv.get("malformed") else ""))
        if rv.get("error"):
            print(f"           {rv['error']}")
        held = fc_fixround.held_findings(cfg.get("main_repo") or repo, proj, rv["confirmed"])
        rv["held"] = [i for i, _, _ in held]
        rv["departures"] = (asked := fc_review.departures(rv["confirmed"]))  # the product owner's to rule on: a fixer would only move the departure
        for i in rv["issues"]:
            mark = "carried  " if i.get("carried") else "confirmed" if i["confirmed"] else "dismissed" if i.get("dismissed") else "judge err" if i.get("judge_error") else "unjudged " if i.get("unjudged") else "dropped  "
            print(f"           {mark} {issue_line(i)}")
            if i["confirmed"]:
                print(f"             id {fc_review.finding_id(i)}")
            elif i.get("dismissed"):
                print(f"             dismissed by the team lead: {i['dismissed']}")
        for i, owners, top in held:
            print(f"           held      {fc_review.finding_id(i)} {i['file']} belongs to layer {', '.join(owners)}, not the top layer {top}: a fix round commits on the top layer and cannot land it. "
                  f"If it is false, dismiss it; if it is true, {fc_fixround.cut_top_task({i['file']: owners}, top)}")
        for i in asked:
            print(f"           {fc_review.departure_line(i)}")
        if rv["confirmed"]:
            print(f"           a false finding is dismissed with its id and a reason, and is left out of every later review: compose review --project {proj.name} --dismiss <id> --reason \"<why it is false>\"")
        for i in rv["confirmed"]:
            if not any(i is h for h, _, _ in held) and i not in asked:  # a held finding or a departure is for the team lead: a fixer would only be reverted
                findings.append(fc_fixround.Finding(f"[{i['severity']}] {i['file']}: {i['note']}\nEvidence: {i.get('evidence', '')}"
                                                    + (f"\nMust read: {i['fix'] or '(remove the line)'}" if "fix" in i else ""), "review", i.get("file"), ref=i))
    if not a.skip_review and cfg.get("jev_acceptance", True) and cfg.get("depth") != "FAST":
        t1 = time.time()
        fc_fleet.stage(panes, "jev", "working")
        diff = fc_worktree.project_diff(repo, cfg)  # whole: each task's hunks are picked from it, so the reviewers' cut pack would drop late files
        try:
            acc = fc_accept.jev_acceptance(cfg, proj, diff, repo=repo, fresh=getattr(a, "fresh", False))
        except Exception as e:  # noqa: BLE001
            acc = {"pass": False, "criteria": [], "failed": [], "error": str(e)}
        acc["seconds"] = round(time.time() - t1, 1)
        report["acceptance"] = acc
        gate = report["acceptance_gate"] = bool(cfg.get("acceptance_gate", True))  # kept for the app: the depth can force it on, and verify.json can change later
        fails = gate and bool(acc.get("failed"))  # only a confirmed NOT_MET: a doubt or a judge that errored is a warning
        ok &= not fails
        n = len(acc.get("criteria", []))
        met = sum(r["choice"] == "MET" for r in acc.get("criteria", []))
        fc_fleet.stage(panes, "jev", "blocked" if fails else "idle", f"{met}/{n} met")
        fc_core.say(f"jev    {'ok  ' if acc['pass'] else ('FAIL' if fails else 'warn')} {fc_core.fmt(acc['seconds']):>8}  {met}/{n} criteria met, "
            f"{len(acc.get('unclear', []))} unproven"
            + (f", {n_test} proven by their task's test" if (n_test := sum(bool(r.get("proven_by")) for r in acc.get("criteria", []))) else "")
            + (f"  error={acc['error'][:120]}" if acc.get("error") else ""))
        for line in fc_accept.report_lines(acc, proj.name):
            print(line)
        for r in acc.get("failed", []):
            if gate:
                findings.append(fc_fixround.Finding(f"[high] acceptance criterion not met (task {r['task']}, p={r['p_not_met']}): {r['criterion']}", "acceptance", task=r["task"]))
        try:  # each story's own criteria, one request per story; the story stays In Progress at the roll-up while one is not met (#558)
            report["story_acceptance"] = story = fc_accept.story_acceptance(cfg, proj, diff, repo=repo, fresh=getattr(a, "fresh", False))
            for line in fc_accept.report_lines(story, proj.name):
                print(line)
            for r in fc_accept.story_gate(proj, story) if gate else []:  # as a task's: else a later FAST verify, which skips the judge, could never clear it
                ok = False
                findings.append(fc_fixround.Finding(f"[high] story acceptance criterion not met ({r['task'].removeprefix('story-')}, p={r['p_not_met']}): {r['criterion']}", "acceptance"))
        except Exception as e:  # noqa: BLE001
            (proj / "results" / fc_ac.STORE).unlink(missing_ok=True)  # a verdict of an older tip is none for this one
            fc_core.say(f"jev    story acceptance not judged ({str(e)[:200]}); no story is held for it")
    known = len(findings)
    ok &= fc_designjudge.stage(repo, proj, cfg, a, report, findings)  # a task with figma_nodes: its code against the node; gates like the review
    findings[known:] = [fc_fixround.Finding(f, "design") for f in findings[known:]]
    if e2e:
        ok &= e2e.result()
    pool.shutdown()
    if ok and tests is not None and cfg.get("checks"):  # the fix passed its own tests and every stage: no regression anywhere else
        fc_core.say("check  full   every check, once, after the fix passed every stage")
        fc_fleet.stage(panes, "checks", "working", "full checks")
        ok &= run_checks(cfg["checks"], report["checks"])
    fc_core.flag_home(home, "verify's checks and e2e")
    return ok, report, fc_fixround.found(findings)

def verify_root(repo, proj, cfg):
    """Where verify runs. Task branches are never merged locally, so with unmerged layers verify runs in the CLI worktree
    checked out at the stack's top branch (fix commits then land on that layer, reviewed like everything else); the review
    base is the trunk. With no open layers it runs on the user's checkout against fc_worktree.review_base. A chain whose
    rebase stopped fails verify here, before any stage and with no result recorded."""
    trunk = fc_core.current_branch(repo)
    if not fc_worktree.stack_order(repo, proj):
        return repo, fc_worktree.review_base(repo, cfg) or trunk, None
    with fc_stackhold.stack_hold(proj, "standing the stack top for a verify"):  # no other compose process moves the checkout until the stack top stands
        wt = fc_worktree.stack_worktree(repo, proj, trunk)
        chain = fc_layers.linearize(repo, proj, trunk, wt)
        if fc_layers.STACK_STOP:  # the top of a partial chain lacks every layer above the stop: a pass there would claim the feature
            fc_core.say(f"verify FAIL  nothing verified or recorded: {fc_layers.STACK_STOP}")
            sys.exit(1)
        if not chain:
            return repo, fc_worktree.review_base(repo, cfg) or trunk, None
        if held := fc_layers.held_stop(repo, wt, chain[-1]):  # a branch stands in one worktree only: name the holder, never move it
            fc_core.say(f"verify FAIL  nothing verified or recorded: {held} and run verify again")
            sys.exit(1)
        fc_core.sh(["git", "checkout", "-q", chain[-1]], wt)
        fc_worktree.ready_checkout(repo, wt, install=cfg.get("install"), generate=cfg.get("generate"))
        fc_core.say(f"verify at    stack top {chain[-1]} ({len(chain)} layer(s) on {trunk}); fixes commit on that layer")
        return wt, trunk, wt

def cmd_verify(a):
    proj = fc_core.project_dir(a); repo = Path(a.repo).resolve()
    fc_update.refuse_while_building(proj, repo)
    fc_init.start_checks(repo, stack=False, tree=False, force=getattr(a, "force", False), proj=proj)  # keys and machine only: verify tolerates a dirty tree
    fc_proc.keep_awake()  # a display that sleeps fails every e2e check, and a verify takes long enough for the Mac to sleep
    cfg_path = proj / "verify.json"
    cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
    review_only = getattr(a, "review_only", False)
    where = fc_where.resolve(proj)
    if bad := fc_where.conflicts(where, proj_checks=not review_only):
        sys.exit("verify: " + "; ".join(bad) + ". Change verify_host, verify_e2e_on, browser_host or local_runs (docs/config.md), or run `compose doctor` to see them.")
    if where.verify_host and not review_only:  # waited for while it is offline, checked for what the work needs, kept awake: nothing starts here in its place
        fc_vhost.at(where.verify_host, compose=bool(where.e2e_runner and cfg.get("e2e") and not a.skip_e2e))
    if review_only:
        a.fix = 0  # it only reports: the fix loop belongs to the full verify
    t0 = time.time()
    # Review, acceptance, and a fixer read the plan, the criteria, and the protected files from Linear, read again here; checks and e2e read only verify.json, so groundwork proves them before planning with --skip-review --fix 0.
    fc_linear.refresh_tasks(proj, say_stale=False)
    tasks = fc_tasks.load_tasks(proj, required=not a.skip_review or a.fix > 0,
                                hint=f"; checks and e2e alone run without one: `compose verify --project {proj.name} --skip-review --fix 0`")
    if unbuilt := [t["id"] for t in tasks if not fc_tasks.built(proj, t)]:  # held and never-dispatched tasks have no branch in the stack: not judged, fixed or tested
        fc_core.say(f"verify skip  {len(unbuilt)} task(s) not built (held, waiting or never run), not judged, fixed or tested: {', '.join(unbuilt)}")
        tasks = fc_tasks.built_tasks(proj, tasks)
    import fc_depth
    base_cfg = cfg
    cfg, depth, deep = fc_depth.depth_config(cfg, proj, tasks, covered := fc_depth.verified_tasks(proj, repo, tasks))
    fc_core.say(f"verify depth {depth}" + (f" (deepest task {deep})" if deep and depth != "STANDARD" else "") + (f"; {len(covered)} task(s) the last passed verify covered not counted" if covered else ""))
    left_out = (["tasks"] if not tasks else []) + (["review"] if a.skip_review else []) + (["e2e"] if a.skip_e2e and not review_only else []) + (["checks", "e2e"] if review_only else [])
    fc_core.say(f"verify start project={proj.name} fix_rounds={a.fix} parallel={fc_fanout.widen(cfg, getattr(a, 'parallel', None))}")
    rounds = []
    root, base, wt = verify_root(repo, proj, cfg)
    fc_depth.record_depth(proj, root, base_cfg, cfg, depth, deep)
    cfg = {**cfg, "review_base": base}
    if root != repo:
        # Checks and e2e cases (setup, driver, assert, env, every string) may name the main checkout or the project worktree
        # by absolute path; run them against the stack top.
        olds = (repo, fc_core.main_checkout(repo))
        cfg.update({k: fc_layergate.at_root(cfg[k], olds, root) for k in ("checks", "e2e", "e2e_setup", "e2e_env") if k in cfg})
        cfg["main_repo"] = repo
    try:
        fc_reroute.before_verify(repo, proj, tasks, base)
        verify_rounds(root, proj, cfg, a, rounds, t0, left_out)
    except fc_models.PaymentRequired as e:
        fc_models.payment_halt(repo, proj, "verify", [], {"fix": a.fix, "skip_e2e": a.skip_e2e, "skip_review": a.skip_review}, e)
    finally:
        fc_vhost.end_all()
        fc_sidetrees.release(repo, proj)
        fc_fanout.WIDTH = 1  # the width was this verify's: whatever the process does next is a plain loop again
        if wt is not None:
            fc_core.sh(["git", "checkout", "-q", "--detach", fc_core.current_branch(repo)], wt, check=False)  # free the top branch again

def fix_answers(repo, fixed, report, install=None, host=None, cfg=None, proj=None):
    """Whether a fix round answers something reproduced: it removes the line a confirmed review finding or design mismatch quotes, an e2e case
    failed (the next round reruns it), a criterion is a confirmed NOT_MET that fails verify (fc_accept.gated: the next round judges it again), a check that failed passes when run again, or it changes the file a confirmed finding
    names and adds a test of its own that fails without the fix and passes with it (a fix that only adds code, a guard)."""
    diff = fc_fixround.fix_diff(repo, fixed)
    removed = " ".join(" ".join(l[1:] for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")).split())
    quotes = [" ".join(str(i.get("evidence") or "").split()) for i in (report.get("review") or {}).get("confirmed", [])]
    quotes += [" ".join(r["code"].split()) for r in (report.get("design") or {}).get("failed", [])]  # the line a design mismatch quotes: a restyle rewrites it
    failed = lambda rs: [r for r in rs if r["exit"] and not r.get("tool_error") and not r.get("dismissed")]  # a dismissed e2e case is no failure to answer
    ran = [r["cmd"] for r in report.get("checks", []) + report.get("scoped", [])]
    named = [str(i.get("file") or "").lstrip("./") for i in (report.get("review") or {}).get("confirmed", [])]
    return any(q and q in removed for q in quotes) or bool(failed(report.get("e2e", []))) or bool(fc_accept.gated(cfg, proj, report)) or \
        any(check_run(r["cmd"], repo, check_env(), cfg or {}, proj, host).returncode == 0
            for r in failed(report.get("checks", []) + report.get("scoped", []))) or \
        (any(n and (f == n or f.endswith("/" + n)) and not fc_gate.TEST_FILE_RE.search(f) for n in named for f in fixed)
         and fc_gate.new_tests_prove(fc_implement.timed, repo, fixed, ran, install))

def fix_message(reply, files, conv=None):
    """The fixer's one-line description of its change; when it gave none, or one about the process, the files it changed.
    The tool's name counts only as a word of its own, so docker-compose, compose.yaml, or composer stay a real change."""
    line = next(iter((reply or "").strip().splitlines()), "").strip(" \"'`.")
    if line and len(line) <= 72 and not re.search(r"(?<![\w-])compose(?![\w.-])|verif|finding|wave|task|linear|round", line, re.I):
        return fc_core.typed(line, "fix", conv)
    return fc_core.typed("Fix " + ", ".join(Path(f).name for f in files[:3]), "fix", conv)

def changed_files(repo):
    """Each file differing from HEAD, tracked or untracked (not ignored), with its digest; never the agent wiring (fc_worktree.WIRING)."""
    out = lambda *c: fc_core.sh(["git", *c, "-z"], repo, check=False).stdout.split("\0")
    return fc_core.digests(repo, fc_fixround.unwired(out("diff", "--name-only", "--no-renames", "HEAD") + out("ls-files", "--others", "--exclude-standard")))

def fix_in(place, proj, cfg, model, report, text, protected, allowed, top, say=fc_core.say, others="", made=None):
    """One fixer's turn in the checkout `place` on the findings `text`, and the verdict on what it changed there: {reply, tools, usage,
    fixed (the files its turn changed, never a check's leftovers), added, stray, foreign, why, top}. Protected files it touched are put
    back and documents it added removed, as an implementer's are. `why` is set when the whole fix goes: it is out of scope (a stray
    edit means the fixer worked around something, an install or the toolchain, and its other edits rest on that), on a layer that
    does not own what it changed (a fix commits on the top layer), or it answers nothing in `report`. Nothing is reverted or committed here."""
    before, pending = fc_core.digests(place, protected), changed_files(place)
    prompt = fc_fixround.fix_prompt(place, text, protected, cfg.get("review_context"), fc_trailpack.trail_pack(place, text[:400]), others, fc_fixround.earlier_note(made or {}))
    reply, tools, usage = fc_fixround.fixer_turn(place, model, prompt, say)
    tampered = [f for f, d in fc_core.digests(place, protected).items() if d != before[f]]
    if tampered:
        fc_core.sh(["git", "checkout", "--"] + tampered, place, check=False)
        say(f"fix    reverted protected files the fixer touched: {', '.join(tampered)}")
    fixed = [f for f, d in changed_files(place).items() if f not in pending or pending[f] != d]  # its turn's change alone: no check's leftovers
    added = set(fc_core.sh(["git", "ls-files", "--others", "--exclude-standard", "-z"], place).stdout.split("\0")) & set(fixed)
    new_docs = [f for f in fixed if f in added and fc_config.DOC_RE.search(f)]
    for f in new_docs:  # fixers, like implementers, never add documents
        (place / f).unlink()
    if new_docs:
        say(f"fix    removed documents the fixer added: {', '.join(new_docs)}")
    fixed = [f for f in fixed if f not in new_docs]
    tasks = fc_tasks.built_tasks(proj)
    stray = fc_fixround.fix_strays(fixed, allowed, {f for t in fc_tasks.code_tasks(tasks) for f in t["files"]})
    foreign = {} if stray else fc_fixround.wrong_layer(tasks, fixed, top)
    back = fc_fixround.undone(fc_fixround.fix_diff(place, fixed), made) if made and fixed and not stray and not foreign else []
    why = (f"touched files outside the stack ({', '.join(stray[:8])})" if stray else
           f"changed a file of layer {', '.join(sorted({x for o in foreign.values() for x in o}))}, not the top layer {top}: {', '.join(foreign)}" if foreign else
           f"put back lines an earlier round removed ({'; '.join(b[:100] for b in back[:3])}): a finding and a task criterion disagree, and the team lead decides which stands" if back else
           "changed no failing check and removed no line a confirmed finding cites" if fixed and not fix_answers(place, fixed, report, cfg.get("install"), fc_where.resolve(proj).verify_host, cfg, proj) else None)
    return {"reply": reply, "tools": tools, "usage": usage, "fixed": fixed, "added": added, "stray": stray, "foreign": foreign, "why": why, "top": top}

def rejection(rnd, r, group=None):
    """A rejected fix as verify.json's `rejected_fixes` keeps it: its round, its files, why (a stray edit's files say it), what to do next, and its group beside other fixers."""
    return {"round": rnd + 1, **({"group": group} if group else {}), "files": r["stray"] or sorted(r["foreign"]) or r["fixed"], **({} if r["stray"] else {"why": r["why"]}),
            **({"next": fc_fixround.cut_top_task(r["foreign"], r["top"])} if r["foreign"] else {})}

def fix_beside(repo, main, proj, cfg, rnd, model, groups, sides, report, fix, rejected, fixes=None):
    """A fix round with one fixer per group of findings (fc_fixround.fix_groups), side by side, each in a side worktree stood on the
    stack top `repo` stands on, so none writes a file another reads or runs. Each fix is judged alone, as a lone fixer's is, against
    its own group's part of the report. The ones that stand are then carried to `repo` in the groups' order, one commit each. A fix
    that no longer applies there (an earlier one changed the same lines) is left out, and so is a rejected one: their findings come
    up again at the next round's stages. Returns the files committed."""
    sha = fc_core.sh(["git", "rev-parse", "HEAD"], repo).stdout.strip()
    fc_core.say(f"fix    start round {rnd + 1}  model={model}  {len(groups)} fixers, {len(sides)} at once: {', '.join(n for n, _ in groups)}")
    free = queue.SimpleQueue()
    for w in sides:
        free.put(w)
    def work(g):
        name, parts = g
        wt, t1 = free.get(), time.time()
        say = lambda line: fc_core.say(line.replace("fix    ", f"fix    [{name}] ", 1))
        try:
            fc_sidetrees.at(wt, sha)
            fc_worktree.ready_checkout(main, wt, install=cfg.get("install"), generate=cfg.get("generate"))
            r = fix(wt, "\n\n".join(parts), fc_fixround.group_report(report, parts), say, fc_fixround.others_note(groups, name))
            r["patch"] = fc_sidetrees.patch(wt, r["fixed"]) if r["fixed"] and not r["why"] else ""
            say(f"fix    done  {fc_core.fmt(time.time() - t1):>8}  tools={r['tools']} changed={'yes' if r['fixed'] else 'no'}  {fc_core.money(r['usage']['cost'], r['usage'].get('reference_cost'))}")
            return r
        finally:
            free.put(wt)
    done = []
    for (name, parts), r in zip(groups, fc_fanout.each(work, groups, len(sides))):
        if r["why"]:
            rejected.append(rejection(rnd, r, name))
            fc_core.say(f"fix    [{name}] REJECTED round {rnd + 1}: {r['why']}; that fix is left out" + (f"; next: {rejected[-1]['next']}" if r["foreign"] else ""))
        elif r["patch"] and (why := fc_sidetrees.apply(repo, r["patch"])):
            fc_core.say(f"fix    [{name}] left out: it does not apply on top of the fixes before it ({' '.join(why.split())}); its findings come up again next round")
        elif r["patch"]:
            msg = fix_message(r["reply"], r["fixed"], fc_core.commit_convention(proj))
            fc_core.sh(["git", "--literal-pathspecs", "commit", "-qm", msg, "--", *r["fixed"]], repo, check=False)
            fc_core.say(fc_fixround.how_line(h := fc_fixround.how(name, msg, r["fixed"], parts[0])))
            (fixes if fixes is not None else []).append(h)
            done += [f for f in r["fixed"] if f not in done]
    if done:
        fc_core.say(f"fix    committed on {fc_core.sh(['git', 'branch', '--show-current'], repo, check=False).stdout.strip() or 'HEAD'}: {len(done)} file(s)")
    return done

def verify_rounds(repo, proj, cfg, a, rounds, t0, left_out=()):
    base = fc_worktree.review_base(repo, cfg)
    allowed = set(fc_core.sh(["git", "diff", "--name-only", f"{base}...HEAD"], repo, check=False).stdout.splitlines()) if base else set()
    dirty = fc_worktree.dirty_paths(repo)  # the user's own changes, read before any stage: what a check leaves behind is verify's
    rejected, fixes, tests, made = [], [], None, {}  # the first round runs the full checks; a fix round only the tests of what its fix changed
    branch = lambda: fc_core.sh(["git", "branch", "--show-current"], repo, check=False).stdout.strip()
    stands_on = branch()
    lap = time.time()
    def round_logged(ok):
        nonlocal lap
        fc_history.record(proj, repo, "verify-round", round=len(rounds), outcome="pass" if ok else "fail", seconds=round(time.time() - lap, 1))
        lap = time.time()
    budget, fixing, stuck = a.fix, None, False  # the fix rounds left to start, when the first one began, and whether the last resort has the next
    for rnd in itertools.count():
        if cfg.get("main_repo") and not fc_where.resolve(proj).verify_host:  # a fix round may have changed the lockfile (a verify host installs on its own copy)
            fc_worktree.ready_checkout(cfg["main_repo"], repo, install=cfg.get("install"), generate=cfg.get("generate"))
        ok, report, findings = run_stages(repo, proj, cfg, a, tests)
        if fc_fixround.checkout_moved(stands_on, branch()):  # a fix commit stays on the branch; only a checkout moves it, and then the stages judged other code
            fc_core.say(fc_fixround.void_message(repo, stands_on, branch()))
            sys.exit(1)
        rounds.append(report)
        round_logged(ok)
        fc_ledger.verify_record(proj, repo, report)
        while True:
            raised, failed = fc_reroute.after_round(cfg.get("main_repo") or repo, proj, base)
            if failed or not raised:
                break
            ok, report, findings = run_stages(repo, proj, cfg, a, tests)
            rounds.append(report)
            round_logged(ok)
            fc_ledger.verify_record(proj, repo, report)
        if failed:
            ok = False
            break
        if ok or (rnd >= budget and (stuck or not a.fix or not findings.strip() or not fc_fixround.last_resort(cfg))):
            break
        if rnd >= budget or (fixing and time.time() - fixing >= fc_fixround.stuck_after(cfg) and fc_fixround.last_resort(cfg)):
            if not stuck:  # the rounds are spent, or the time is up, and verify still fails: the last resort takes over, with one round more when none is left
                fc_core.say(f"fix    stuck {'after ' + fc_core.fmt(time.time() - fixing) + ' of fixing' if rnd < budget else 'with the fix rounds spent'}: {fc_fixround.last_resort(cfg)} takes "
                            + ("the rounds left" if rnd < budget else "one last round"))
            budget, stuck = max(budget, rnd + 1), True
        fixing = fixing or time.time()
        if not findings.strip():
            if (report.get("review") or {}).get("held"):
                fc_core.say("fix    skip  every confirmed finding is in a lower layer's file (see held above): no fix round can land it; dismiss it or cut a top task")
            elif (report.get("review") or {}).get("departures"):
                fc_core.say("fix    skip  every confirmed finding departs from the design (see needs-user above): no fix round settles it; report it needs-user, or dismiss it when it is false")
            else:
                fc_core.say("fix    skip  only tool errors failed (see TOOL ERROR above); nothing for a fixer to change in the app")
            break
        # Fix loop: deal the confirmed findings to fixers (one in the repo itself, or one per group side by side), then re-run every stage.
        if dirty and rnd == 0:
            fc_core.say(f"fix    skip  repo has uncommitted changes ({', '.join(dirty[:5])}); commit first so a bad fix can be reverted")
            break
        _, _, _, protected = review_inputs(repo, proj, cfg)
        main = cfg.get("main_repo") or repo
        t1, model, top = time.time(), fc_fixround.fix_model(cfg, rnd, stuck), fc_fixround.top_task(main, proj)
        fc_tasks.mark_fixing(proj, rnd + 1)
        head = fc_core.sh(["git", "rev-parse", "HEAD"], repo, check=False).stdout.strip()
        fix = lambda place, text, rep, say=fc_core.say, others="": fix_in(place, proj, cfg, model, rep, text, protected, allowed, top, say, others, made)
        groups = fc_fixround.fix_groups(getattr(findings, "parts", None) or [findings], fc_tasks.built_tasks(proj))
        sides = fc_sidetrees.lease(main, proj, "HEAD", fc_fixround.fixers_at_once(model, len(groups), len(groups))) if cfg.get("main_repo") and len(groups) > 1 and fc_fanout.WIDTH > 1 else []
        if len(sides) > 1:
            before = len(rejected)
            fixed = fix_beside(repo, main, proj, cfg, rnd, model, groups, sides, report, fix, rejected, fixes)
            if not fixed and len(rejected) > before:  # every fix that changed something was out of scope or answered nothing: verify ends FAIL
                break
        else:
            fc_core.say(f"fix    start round {rnd + 1}  model={model}")
            r = fix(repo, findings, report)
            fixed = r["fixed"]
            if r["why"]:  # the whole round goes (see fix_in). The last stage run failed, so verify ends FAIL.
                restore, drop = fc_fixround.revert_plan(fixed, r["added"])
                if restore:
                    fc_core.sh(["git", "--literal-pathspecs", "checkout", "-q", "HEAD", "--", *restore], repo)
                for f in drop:
                    (repo / f).unlink()
                rejected.append(rejection(rnd, r))
                fc_core.say(f"fix    REJECTED round {rnd + 1}: {r['why']}; reverted the round")
                if r["foreign"]:
                    fc_core.say(f"fix    next  {rejected[-1]['next']}")
                break
            fc_core.say(f"fix    done  {fc_core.fmt(time.time() - t1):>8}  tools={r['tools']} changed={'yes' if fixed else 'no'}  {fc_core.money(r['usage']['cost'], r['usage'].get('reference_cost'))}")
            if fixed:
                fc_core.sh(["git", "--literal-pathspecs", "add", "-A", "--", *fixed], repo)
                msg = fix_message(r["reply"], fixed, fc_core.commit_convention(proj))
                fc_core.sh(["git", "--literal-pathspecs", "commit", "-qm", msg, "--", *fixed], repo, check=False)
                fc_core.say(fc_fixround.how_line(h := fc_fixround.how("", msg, fixed, findings)))
                fixes.append(h)
                fc_core.say("fix    committed on " + (fc_core.sh(["git", "branch", "--show-current"], repo, check=False).stdout.strip() or "HEAD"))
        if fixed:
            fc_fixround.remember(made, fc_core.sh(["git", "diff", "-U0", "--no-renames", head, "HEAD"], repo, check=False).stdout)
            rounds[-1]["fix_tasks"] = fc_routecost.fix_tasks(fc_tasks.built_tasks(proj), fixed)
            tests = fix_tests(fc_tasks.built_tasks(proj), fixed)
            if tests is None:
                fc_core.say("fix    scope  the fix changed a file no task names; the next round runs the full checks")
            unrouted = fc_reroute.catch_up(main, proj, fc_tasks.load_tasks(proj), [top], base, ("scope",)) if top else {}
            fc_reroute.say_unrouted(unrouted)
            if unrouted:
                break
        else:
            if note := fc_accept.no_change_note({"failed": fc_accept.gated(cfg, proj, report)}, proj.name):  # a story's criteria too
                fc_core.say(note)
            break
    sha = fc_core.sh(["git", "rev-parse", "HEAD"], repo, check=False).stdout.strip()  # the verified top, read before the layers are stood: that moves the worktree
    layers_here = ok and cfg.get("main_repo") and not left_out and not getattr(a, "review_only", False) and cfg.get("layer_checks", True)
    if layers_here and fc_where.resolve(proj).verify_host:  # the layers are checked in side worktrees on this Mac, with installs of their own: not where a verify host is meant to carry the load
        fc_core.say("verify skip  layer checks: they run in side worktrees on this Mac, and this project's verify runs on its verify host; the full checks above passed on the whole stack")
        layers_here = False
    layered = fc_layergate.layer_pass(cfg["main_repo"], proj, a, (rounds[-1].get("review") or {}).get("confirmed") or ()) if layers_here else []
    ok = ok and not layered
    final = {"rounds": rounds, "passed": ok, "rejected_fixes": rejected, "fixes": fixes, "seconds": round(time.time() - t0, 1), "cost": fc_core.LEDGER.snapshot(), "head": sha}
    full = not left_out and not getattr(a, "review_only", False)
    if full:  # compose verify (fc_ship) pushes only when this says so, and rewrites it with what happened
        final["submit"] = fc_tasks.verify_submit(proj, ok)
        final["submit_pid"] = os.getpid()
    if layered:
        final["layers"] = layered
        print("\n\n".join(layered))
    if left_out:
        final["left_out"] = left_out
    (proj / "results").mkdir(exist_ok=True)
    review_only = getattr(a, "review_only", False)  # its own record: neither the last verify's nor a smoke run's
    results = proj / "results" / ("review.json" if review_only else "smoke.json" if left_out else "verify.json")
    try:  # before the result is kept: the watch reads both the moment that lands, and the roll-up below reads this
        proof = fc_proof.verify_lines(cfg.get("main_repo") or repo, proj, sha)
    except Exception as e:  # noqa: BLE001  the finished verify is kept whatever its proof does
        proof = [f"proof  not judged ({str(e)[:200]}); the roll-up reads the last answer"]
    for line in proof:
        fc_core.say(line)
    fc_core.atomic_write(results, json.dumps(final, indent=2))
    if results.name == "verify.json":
        path = proj / "linear.json"
        feature = json.loads(path.read_text()).get("feature") if path.exists() else None
        fc_ledger.record(proj, feature, fc_costevent.verify_events(proj, fc_tasks.load_tasks(proj), ok, final["cost"]["total"], "", sha))
    for issue in list(dict.fromkeys(i for i, _ in fc_ledger.UNSAVED)):
        fc_ledger.add_row(proj, issue, [])
    lost = fc_ledger.unsaved()
    if lost:
        ok = final["passed"] = False
        if full:
            final["submit"] = fc_tasks.verify_submit(proj, False)
        fc_core.say("verify FAIL  evidence not saved: " + ", ".join(r["event_id"] for r in lost))
        fc_core.atomic_write(results, json.dumps(final, indent=2))
    (proj / "results" / "resume.json").unlink(missing_ok=True)
    fc_core.say((f"review {'PASS' if ok else 'FAIL'} (review and acceptance only; the full verify runs the checks and e2e)" if review_only else
                 f"smoke {'PASS' if ok else 'FAIL'} ({', '.join('no ' + x for x in left_out)})" if left_out else f"verify {'PASS' if ok else 'FAIL'}")
                + f"  wall {fc_core.fmt(final['seconds'])}  rounds={len(rounds)}")
    fc_history.record(proj, repo, "verify-end", rounds=len(rounds), seconds=final["seconds"], cost=final["cost"]["total"], reference_cost=final["cost"].get("reference"), outcome="pass" if ok else "fail")
    if ok and not left_out:
        fc_linear.linear_reconcile(proj, verified=True)
    fc_core.say(fc_core.LEDGER.line())
    if not ok and not left_out and not lost and not layered:  # a smoke run is a sign of life only; its findings never reach the reflect screen
        print("\nUnresolved after the fix budget. Escalate to the team lead with the confirmed findings above.")
        verify_failed(proj, rounds, findings)
    if ok and (space := fc_fleet.project_space(proj)):  # a failed run keeps its tab to read, like a missed task's pane
        fc_fleet.close_tabs(space, fc_herdr.tab_label(proj, "verify"))
    sys.exit(0 if ok else 1)
