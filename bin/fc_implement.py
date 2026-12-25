import json, os, re, shlex, shutil, subprocess, sys, time, uuid
from pathlib import Path
import fc_core, fc_pause, fc_config, fc_where, fc_providers, fc_readguard, fc_tasks, fc_linear, fc_claude, fc_models, fc_proc, fc_load, fc_harness, fc_herdr, fc_fleet, fc_background, fc_stackhold, fc_worktree, fc_message, fc_layers, fc_taskbase, fc_libapi, fc_reads, fc_green, fc_gate, fc_fast, fc_format, fc_started, fc_figma, fc_trailpack, fc_attempt, fc_reader, fc_retro, fc_reviewfix, fc_routerec, fc_testrule

def implementer(cwd, model, prompt, session=None, task=None, timeout=None):
    """Route a turn to the harness named by the model id: `pi:<provider/model>` runs pi (as a named herdr agent when the run
    is inside herdr and `task` names the project's space), anything else runs OpenCode. The turn runs at the effort the config
    gives the model (fc_config.effort_for): pi at `low` thinking when none is set, every other harness at its own default."""
    effort = fc_config.effort_for(model)
    fake = os.environ.get("COMPOSE_FAKE_402")  # test hook: behave as if the provider refused for billing (optionally only for prompts matching)
    if fake and os.environ.get("COMPOSE_FAKE_402_MATCH", "") in prompt:
        raise fc_models.PaymentRequired(fake, "Payment required to access this resource (simulated)")
    prompt = fc_core.scrub(prompt)
    if fc_harness.harness_of(model):
        p = fc_proc.run(fc_harness.once_command(model, cwd, prompt, effort=effort), cwd=cwd, env={**fc_claude.headless_env(), **fc_where.bp_env((task or {}).get("proj"))},
                        timeout=timeout or 900)  # a scratch config: the browser host reaches its headed `bp launch` as BP_HOST
        return fc_harness.once_result(model, p)
    if fc_claude.is_claude(model):
        return fc_claude.claude_once(cwd, prompt, model=fc_claude.claude_id(model), effort=effort)
    if model.startswith("pi:"):
        if fc_fleet.inside() and task and task.get("space") and (fc_fleet.hides() or not fc_fleet.background("implementer")):
            return herdr_pi(cwd, model[3:], prompt, session, task, timeout, effort)  # a host that cannot hide a pane runs a background implementer headless
        return fc_models.pi_turn(cwd, model[3:], prompt, session, timeout, effort, proj=(task or {}).get("proj"))
    return fc_models.opencode(cwd, model, prompt, session, effort=effort, proj=(task or {}).get("proj"))

def herdr_pi(cwd, model, prompt, session, task, timeout=None, effort=None):
    """One turn of an interactive pi running as a named agent of the terminal host, in its own pane of the space's `implementers` tab.
    Same contract as pi_turn(): (session, reply_text, tool_calls, usage). The session dict names the agent, its pane and tab,
    and the pi session file the turn's text and usage are read from. The team lead steers the same agent with
    `compose crew prompt --agent <name> ...` between the CLI's own prompts."""
    timeout = timeout or fc_models.TURN_TIMEOUT
    meta, proj = task["meta"], task["proj"]
    tid, name = meta["id"], fc_fleet.agent_name(proj.name, meta["id"])
    title = f"{tid} {meta.get('title', '')}".strip()[:60]
    if session is None:
        guard = fc_readguard.guard_file(cwd)
        env = {**({"OPENROUTER_API_KEY": os.environ["OPENROUTER_API_KEY"]} if "OPENROUTER_API_KEY" in os.environ else {}),
               "GRAFT_NO_GITIGNORE": "1", "GRAFT_NO_IGNORE": "1", "COMPOSE_CONFIG": fc_core.scratch_config(),
               "PI_CODING_AGENT_DIR": fc_models.pi_agent_dir(cwd), **fc_providers.pi_env(model), **fc_where.bp_env(proj)}
        if guard.exists():
            env["COMPOSE_READGUARD"] = fc_readguard.command(guard)
        sdir = Path(cwd).parent / (Path(cwd).name + ".pi-sessions")
        sdir.mkdir(exist_ok=True)
        args = ["--tui-mode", "regular", "--no-extensions", *(["-e", str(fc_herdr.PI_HERDR_EXT)] if fc_herdr.PI_HERDR_EXT.exists() else []),
                *(["-e", str(fc_readguard.PI_EXT)] if guard.exists() else []), *fc_providers.pi_args(model),
                "--no-skills", "--no-prompt-templates", "--thinking", effort or "low", "--session-id", str(uuid.uuid4()), "--session-dir", str(sdir), "--model", model]
        made = fc_fleet.start_implementer(proj, task["space"], cwd, env, name, title, args, model,
                                          labels=fc_background.agent_labels(proj, "implementer", meta.get("linear"), meta.get("title")))
        pids = fc_fleet.agent_pids(made["pane"])
        if pids:
            fc_started.record(min(pids), "implementer", str(proj), waiter=os.getpid(), cwd=str(cwd))
        session = {"name": name, "pane": made["pane"], "sfile": made.get("sfile"), "seen": 0, "argv": args}
    fc_proc.HOOKS[name] = lambda: (fc_fleet.send_keys(session["name"], "esc"), fc_fleet.close_pane(session["pane"]))
    t0 = time.time()
    for attempt in range(2):
        result, err = fc_fleet.prompt(session["name"], prompt, wait=True, timeout=timeout)
        if err == "agent_blocked" and attempt == 0:  # pi is showing a dialog from the last turn; dismiss it and resend
            fc_fleet.send_keys(session["name"], "esc")
            time.sleep(1)
            continue
        break
    if fc_proc.task_paused(meta["id"]):  # the pause hook's esc and pane close ended the wait, with an error or without
        raise fc_proc.Paused
    def read_turn():  # what pi wrote to its session file since the last turn, priced and added to the ledger
        session["seen"], text, tools, usage, errors = fc_models.parse_pi_session(fc_fleet.session_file(session, session.get("argv", ())) or "", session["seen"])
        usage["cost"] = fc_providers.cost(model, usage)
        fc_core.LEDGER.add("openrouter" if "openrouter" in model else model.split("/")[0], usage["tokens_in"], usage["tokens_out"], usage["cost"])
        return text, tools, usage, errors
    if err == "agent_prompt_stalled":  # the host saw no work within its first seconds, which does not mean pi dropped the prompt
        err = fc_fleet.stalled(session, prompt, t0 + timeout, session.get("argv", ()))
    if err == "timeout" or err == "agent_prompt_stalled":
        fc_fleet.send_keys(session["name"], "esc")
        fc_fleet.close_pane(session["pane"])
        timed_out = subprocess.TimeoutExpired("agent prompt", timeout)
        _, timed_out.tools, timed_out.usage, _ = read_turn()  # the tokens a cut turn spent were billed all the same
        raise timed_out
    if err:
        raise RuntimeError(f"agent prompt {session['name']}: {err}")
    text, tools, usage, errors = read_turn()
    busy = fc_models.provider_busy(errors, not text and not tools and not usage["tokens_in"])
    if not text and not tools and not usage["tokens_in"] and not busy:  # a 429 or a 503 refuses before any token, and passes
        raise RuntimeError(f"provider refused the request: {'; '.join(errors) or 'empty turn with no usage'}")
    if busy:
        raise fc_models.RateLimited(usage, busy)
    return session, text, tools, usage

task_base = fc_taskbase.task_base  # lives below the test writers' modules, which start from the same base

HANG_HINT = ("The test did not finish within {limit}s, so it hangs: most likely a deadlock (for example a query run while "
             "another query's rows are still open on a single connection) or something waiting forever. Fix the hang.")

def timed(cmd, cwd, limit, env=None, stdin=subprocess.DEVNULL, check=True, bound_wait=False):
    """Run a shell command with a hard time limit, whatever the language or test runner. On a hang the whole process
    group goes (a test binary must not outlive its shell) and the result is exit 124 with a deadlock hint. The output
    comes back scrubbed of secrets: it goes on to models and results/. A change to the user's ~/.compose meanwhile is flagged.
    The command runs under one of the machine's slots (fc_proc.slot; only a whole suite takes a suite slot, so any other command never waits on one)
    and its group is in fc_proc.RUNNING, so a stop ends it. A `check` (every caller but `compose timed`) gets COMPOSE_CHECK=1,
    which lets compose's own `python3 -m tests.run` run the whole suite with no files named.
    Every command gets TASK_PORT, TASK_CLIENT_PORT and TASK_DB_PORT, three free ports of its own that no other command of this process gets
    (fc_core.run_ports), unless the caller's env already names them: a test starts its server or database on those, never on a fixed port.
    `bound_wait` (`compose timed`) keeps a suite's wait at the load gate within `limit` too: a hold that lasts that long ends the call with exit 124 and the reason, the command never started."""
    quick = not fc_proc.suite(cmd)
    if not quick and "COMPOSE_TEST_SLOT" not in os.environ:  # a suite waits at the load gate before it takes its slot
        waited = fc_load.wait(fc_core.say, **({"limit": limit} if bound_wait else {}))
        if bound_wait and waited >= limit:
            return subprocess.CompletedProcess(cmd, 124, "", f"The machine's load stayed held for the whole {limit}s limit, so the command did not start. Run it again once the load has fallen.")
    with fc_proc.slot(fc_core.say, quick) as held:
        env = {**fc_core.run_ports(), **(os.environ if env is None else env), "COMPOSE_TEST_SLOT": held} | ({"COMPOSE_CHECK": "1"} if check else {})  # the caller's own TASK_* ports win
        before = fc_core.home_state()
        p = subprocess.Popen(cmd, cwd=cwd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             stdin=stdin, start_new_session=True, env=env)
        fc_proc.RUNNING.add(p.pid)
        fc_proc.watch(p.pid)
        try:
            fc_started.record(p.pid, "timed", None, waiter=os.getpid(), until=time.time() + limit, cwd=str(cwd))
            out, err = p.communicate(timeout=limit)
            return subprocess.CompletedProcess(cmd, p.returncode, fc_core.scrub(out), fc_core.scrub(err))
        except subprocess.TimeoutExpired:
            fc_proc.kill_group(p.pid, p)
            out, err = (fc_core.scrub(x or "") for x in p.communicate())
            return subprocess.CompletedProcess(cmd, 124, out[-2000:], (err[-1000:] + "\n" + HANG_HINT.format(limit=limit)).strip())
        finally:
            fc_proc.RUNNING.discard(p.pid)
            fc_proc.settle(p.pid)  # what it started that outlives it: a test runner's server, say
            fc_started.forget(p.pid)
            fc_core.flag_home(before, f"`{cmd}`", sid=p.pid)  # the command runs in a session of its own

def run_test(meta, wt):
    """A task's test command under the time limit (a task's block can set `test_timeout:`)."""
    return timed(meta["test"], wt, int(meta.get("test_timeout") or fc_models.TEST_TIMEOUT), env=fc_core.clean_env())

def cmd_timed(argv):
    """`compose timed <seconds> -- <command>`: what teammates run tests and commands through, so a hang fails fast.
    One argument is a shell line; several are the command's own arguments, quoted so sh passes each through unchanged.
    The command gets the caller's env as it is, keys included: no config is applied here, so every key in it is the caller's
    own, not one the CLI exported. Only COMPOSE_CONFIG is a scratch one, with the browser host it would hide passed on as BP_HOST, and the
    output is still scrubbed.
    The caller's stdin goes on to the command (`< file` reaches it), unless it is a terminal: a test must not wait on the keyboard."""
    if len(argv) < 3 or argv[1] != "--":
        sys.exit("usage: compose timed <seconds> -- <command>")
    cmd = argv[2] if len(argv) == 3 else shlex.join(argv[2:])
    r = timed(cmd, os.getcwd(), int(argv[0]), env={**os.environ, "COMPOSE_CONFIG": fc_core.scratch_config(), **fc_where.bp_env()},
              stdin=subprocess.DEVNULL if sys.stdin is None or sys.stdin.isatty() else sys.stdin, check=False, bound_wait=True)
    sys.stdout.write(r.stdout); sys.stderr.write(r.stderr if r.stderr.endswith("\n") or not r.stderr else r.stderr + "\n")
    sys.exit(r.returncode)

def task_checks(cfg):
    """The checks `run` makes after each task: verify.json `task_checks` when it has them, else `checks`, which verify and the stack's
    layers run on the whole change."""
    return (cfg["task_checks"] if "task_checks" in cfg else cfg.get("checks")) or []

def run_task(repo, proj, task, attempts, model=None, reset_files=False, tag=""):
    meta = dict(task)  # the fallback switches meta["model"]; the shared task list stays as synced
    review = fc_reviewfix.pending(proj, meta["id"]) if not tag else ""  # comments to fix: this attempt starts from the branch tip, which keeps the layer's work
    body = meta.pop("body") + (f"\n\n## Review comments to fix\n{review}" if review else "")
    delete = meta.get("delete") or []
    if model:
        meta["model"] = model
    tid, branch = meta["id"], fc_attempt.branch_name(fc_worktree.task_prefix(repo, proj), meta["id"], tag)
    wt = proj / "worktrees" / (tid + tag)
    # A separate clone, not a git worktree: opencode links worktrees to the main checkout as "project copies" and
    # resolves edits of existing files there. A clone has its own .git, so nothing can leak. Shared objects keep it cheap.
    fc_pause.clear_clone(proj, tid, wt)  # a clone a failed pause snapshot kept is moved aside, never deleted
    fc_core.sh(["git", "worktree", "prune"], repo, check=False)
    why = not tag and fc_reviewfix.stands(proj, meta["id"], fc_tasks.task_finished(proj, meta, redo=bool(os.environ.get("COMPOSE_REDO"))))
    if why:
        # A passed layer may already have a PR, and a hand-done one carries a teammate's commit. Never replace either silently;
        # `--redo` says the user wants it rebuilt.
        fc_core.say(f"{tid} keep    {why}; pass --redo to rebuild it")
        return json.loads((proj / "results" / f"{tid}.json").read_text())
    prior = None if tag else fc_tasks.result_status(proj, tid)
    kept = prior in fc_tasks.FINISHED  # a redo of a finished layer: whatever it ends without building, the layer stays what it was
    set_aside = "" if review else fc_worktree.replace_branch(repo, proj, branch) or (fc_layers.replaced_tip(repo, proj, branch) if kept else "")  # a re-run (or --redo) replaces the previous attempt; a stack run already did
    fc_core.sh(["git", "clone", "--quiet", "--shared", "--no-hardlinks", str(repo), str(wt)], repo)
    try:
        base_name, base = task_base(repo, proj, meta)
    except RuntimeError:  # its lower layers do not chain: nothing was built, so the attempt it replaced is still the layer
        fc_layers.restore_branch(repo, proj, branch, set_aside)
        raise
    if review and (tip := fc_core.sh(["git", "rev-parse", "--verify", "-q", branch], repo, check=False).stdout.strip()):
        base = tip  # the fix builds on the layer's own commits, not on its lower layer
    fc_core.sh(["git", "checkout", "-q", "-b", branch, base], wt)  # a stacked task starts from its lower layer's tip
    fc_worktree.ready_checkout(repo, wt, borrow=not fc_worktree.names_lockfile(meta), install=fc_core.project_config(proj).get("install"), generate=fc_core.project_config(proj).get("generate"))
    for name in ("opencode.jsonc", "opencode.json"):  # untracked local config the implementer needs
        if (repo / name).exists() and not (wt / name).exists():
            shutil.copy(repo / name, wt / name)
    if reset_files:
        # Benchmark mode: remove the implementation so the frozen test is red again and the model starts from scratch.
        for f in meta["files"]:
            if (wt / f).exists():
                (wt / f).unlink()
        fc_core.sh(["git", "commit", "-qam", fc_core.typed("reset implementation", "deps", fc_core.commit_convention(proj)) if fc_core.commit_convention(proj) else "bench: reset implementation"], wt, check=False)
    before = fc_core.digests(wt, meta["protected"])
    # Red first: a test that already passes on HEAD means the task is done or the test is vacuous. Do not spend an implementer on it.
    fast = fc_attempt.fast_route(tag, reset_files, lambda: fc_fast.workflow(proj, meta))  # a bench run is never routed: it leaves the real result and Linear alone
    red = run_test(meta, wt)
    # A lockfile task builds no installs of its own, and node walks up from the clone into the project worktree's node_modules: whatever
    # an earlier layer adopted there answers for a package this base lacks, so its green run proves nothing (#536).
    leaky = fc_worktree.names_lockfile(meta) and any(Path(d).name == "node_modules" for d in fc_worktree.dep_dirs(repo))
    check_only = bool(review) or not meta["protected"]  # a review fix, whose tests pass on the tip, or no protected test to be red first (what the labels or a pin leave to the implementer): its check runs after the turn, whatever the route cache says
    state = fc_attempt.base_state(fast, red.returncode, delete, leaky, check_only)
    back = state != "go" and kept and fc_layers.restore_branch(repo, proj, branch, set_aside)
    if state == "already_green" and kept:
        fc_core.say(f"{tid} keep    its {prior} result{' and its branch' if back else ''}: the test passes on {base_name}, so the redo built nothing")
        return json.loads((proj / "results" / f"{tid}.json").read_text())
    if state == "broken_base":
        return fc_fast.broken_base(proj, meta, red, base_name, branch, wt)
    if state == "already_green":
        fc_core.say(f"{tid} skip    test already passes on {base_name}; fix the test or drop the task")
        result = {"id": tid, "title": meta.get("title"), "status": "already_green", "model": meta["model"], "attempts": 0,
                  "seconds": 0.0, "cost": 0.0, "branch": branch, "worktree": str(wt), "diffstat": "", "log": []}
        (proj / "results").mkdir(exist_ok=True)
        fc_core.atomic_write((proj / "results" / f"{tid}{tag}.json"), json.dumps(result, indent=2))
        return result
    if delete:  # the task's own deletions, applied in the clone before any turn
        fc_core.sh(["git", "rm", "-r", "-q", "--"] + delete, wt)
    res = proj / "results" / f"{tid}{tag}.json"  # a bench run keeps its own file: the real task's result (and its paused record) stays
    last = res.read_text() if res.exists() else None  # the pre-run result, before progress("running") replaces it
    kept = [] if tag or reset_files else fc_pause.carry_over(repo, wt, meta, json.loads(last) if last else {})
    checks, limit = task_checks(fc_core.project_config(proj)), int(meta.get("test_timeout") or fc_models.TEST_TIMEOUT)
    def checked(where):  # the project's checks run a long time: each one says what it runs, and where, before it starts
        def run(cmd, tree, secs, env=None):
            sha = fc_green.tree_of(tree)
            if line := fc_green.taken(proj, sha, cmd):  # green on these very files already: not run twice
                fc_core.say(f"{tid} checks  {line}")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            fc_core.say(f"{tid} checks  `{cmd}` {where}, up to {secs}s")
            r = timed(cmd, tree, secs, env=env)
            fc_green.record(proj, sha, cmd, r.returncode)
            if r.returncode == 124:
                fc_core.say(f"{tid} checks  `{cmd}` {where} timed out after {secs}s")
            return r
        return run
    learned = {}  # base-tree runs of the checks whose ids settle needed, shared by this task's attempts
    goal = re.search(r"## Goal\n(.*?)(?:\n## |\Z)", body, re.S)
    words = "\n".join([goal.group(1) if goal else body] + [(wt / f).read_text() for f in meta["protected"] if (wt / f).exists()])
    section = fc_libapi.section(wt, meta["files"], words)
    pack = fc_trailpack.trail_pack(wt, f"{meta.get('title', '')}: {(goal.group(1) if goal else body)[:400]}", repo=repo, cap=12000 - len(section))
    reads, unread = fc_reads.resolve(wt, meta.get("reads") or [])  # files the task consumes or ports from: readable, never editable
    for line in unread:
        fc_core.say(f"{tid} warning  reads: {line}")
    managers = fc_readguard.installers(wt, meta["files"])  # a task that lists a package file adds a dependency, and only it can install it
    ground, ground_note = fc_reads.grounding(wt, meta["files"] + meta["protected"], bool(managers))  # what is installed, and a test of the repo to write a new one like
    fc_readguard.write_guard(wt, meta["files"] + meta["protected"] + (nodes := fc_figma.code_nodes(proj, wt, meta)), pack,
                             extra=[proj / "results" / f"{tid}.test.log", *reads, *ground], installs=managers)  # the retry prompt sends the model to read it
    context = (f"CONTEXT PACK from the repo's trail graph (exact file:line, with source). Use it instead of exploring. "
               f"If you need more, run `trail ask \"<question>\"` or `trail callers <symbol>`; do not open unrelated files.\n{pack}\n\n"
               if pack else "")
    if section:
        context += section + "\n\n"
    proofs = fc_routerec.task_proofs(((fc_tasks.linear_cache(proj).get("issues") or {}).get(meta.get("linear")) or {}).get("description") or "")
    owed = [] if review or tag else fc_attempt.owed_tests(meta, body, proofs, fast)
    tested = bool(meta["protected"] or fc_reads.tests_run(meta["files"], meta["test"]))  # else its check is a build, a lint or a probe: there is no test file to read
    root = str(wt.resolve())
    abs_files = ", ".join(str(wt.resolve() / f) for f in meta["files"]) or "files under the root as needed"
    abs_protected = ", ".join(str(wt.resolve() / f) for f in meta["protected"]) or "none"
    prompt = (fc_pause.carry_note(kept) + f"You are implementing one small task in this repository.\n\n"
              f"REPOSITORY ROOT FOR THIS TASK: {root}\n"
              f"Every file you read, create, or edit must be under that root. Project docs may mention other absolute paths "
              f"(for example the original checkout this task was cloned from); those are read-only references, never edit them.\n\n"
              f"{context}{body}\n\n"
              f"Files you may edit: {abs_files}.\n"
              f"Files you must NOT edit: {abs_protected}.\n" +
              (f"Files this task reads, read-only (a `.reads/<rev>/` file is that path as of the commit): {', '.join(reads)}.\n" if reads else "") + (f"Figma nodes this task builds, as Framelink JSON (read, never edit): {', '.join(nodes)}. Build each node's look, not only its words: "
               "verify compares your code with it, element by element: fill, border, radius, padding, gap, font size, weight, line height and colour, and the variant of each component it places.\n" if nodes else "") + ground_note +
              f"Done means this command exits 0: {meta['test']}\n"
              "Do not run it, or any other test or build: compose runs the test after your turn ends and sends you what failed. "
              f"{'Read the test file, edit' if tested else 'Edit'}, and end your turn.\n" +
              (f"{', '.join(owed)} is this task's test, and its old cases pass without the new behavior: {fc_attempt.owed_cases(body, proofs)}, "
               f"in the same turn as the code (compose fails the task while that file has no new case). {fc_testrule.TEST_RULE}\n" if owed else "") +
              (f"The files above include a package file, so you may run {fc_readguard.allowed(managers)} to add the dependencies "
               "the task names and update the lockfile: one command alone, from the root or a directory under it. That is the only shell command besides reading files.\n" if managers else "") +
              ("The test contains cases beyond the examples listed here, so implement the described behavior, not the examples. "
               "Read only the test file and the files named above; do not explore other docs or directories. "
               "When the test pins a line width, measure with `wc -L <file>` (longest line) or `awk '{print length}' <file>` instead of counting. "
               if tested else "Read only the files named above; do not explore other docs or directories. ") +
              "Make the smallest, simplest change that passes: no defensive checks, flags, "
              "hardening, helpers, or comments the task does not ask for. Do not explain, just edit.\n"
              f"Hard limits: the whole change must stay under {fc_config.MAX_DIFF_LINES} changed lines (added plus deleted), you must not "
              "create any document file (.md, .txt, .rst, docs/), and you may change ONLY the files listed above, even if other "
              "tests in the repo fail: other tasks own them. A change that breaks any of these is rejected.\n"
              "If a fact this brief states is wrong (a function, file, or API it names is missing or behaves differently), or a fact you "
              "need is not in it (which file, which signature, what a value looks like), do not work around it or guess: end your reply "
              "with one line `CONTRADICTION: <what the brief says> / <what the code shows, file:line>` (`brief lacks <fact>` before the slash "
              "for a missing one) and stop.")
    log, session, started, status, cost, reference_cost = [], None, time.time(), "failed", 0.0, 0.0
    original_prompt = prompt
    # The attempts spent: each numbered turn once (a turn and the test of the edits it left are one), never a provider's refusal.
    spent = lambda: fc_attempt.attempts_spent(log)
    def progress(state):  # a parked `watch` and the status board read this while the task runs
        (proj / "results").mkdir(exist_ok=True)
        fc_core.atomic_write(res, json.dumps({"id": tid, "title": meta.get("title"), "status": state, "model": meta["model"],
            "attempts": spent(), "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)), "seconds": round(time.time() - started, 1),
            "cost": round(cost, 6), "branch": branch, "base": base_name, "worktree": str(wt), "log": log, **fc_pause.carried(last)}, indent=2))
    progress("running")
    # A hold placed while the run cloned, based, and installed lands here, before any turn. `running` is on disk before the
    # holds are read, and `hold` writes the hold before it reads `running`: either this sees the hold, or `hold` says it runs.
    if held := fc_attempt.hold_before_turn(proj, tag, meta, res, last, wt):
        return held
    fc_core.say(f"{tid} start   {meta.get('title', '')}  model={meta['model']}")
    if not reset_files and not tag:  # bench runs leave Linear alone
        fc_linear.linear_event(proj, meta, "dispatched")
    rate_waits = 0
    attempt = 0
    fails = 0  # failed attempts on the current model
    fall = lambda: None if reset_files else fc_models.fallback_for(meta["model"])  # bench measures the named model alone
    def switch(why, next_prompt):  # hand the task to the fallback model in a fresh session (a session is bound to its model)
        nonlocal session, prompt, fails
        model = fall()
        fc_core.say(f"{tid} fallback {meta['model']} {why}; switching to {model}")
        log[-1]["fallback"] = {"from": meta["model"], "to": model, "why": why}  # on the attempt that triggered it
        meta["model"], session, prompt, fails = model, None, next_prompt, 0
    def failed(why, next_prompt):  # one more failed attempt: the fallback takes over after models.fallback_after of them
        nonlocal fails
        fails += 1
        if fc_attempt.fallback_due(fails, fall(), fc_config.FALLBACK_AFTER):
            switch(why, next_prompt)
            return True
        return False
    def edited():  # a turn cut short may leave edits: they are tested before the next session reads the brief against them
        return bool(meta["files"]) and bool(fc_core.sh(["git", "status", "--porcelain", "--", *meta["files"]], wt, check=False).stdout.strip())
    only_delete = fc_attempt.only_delete(delete, meta["files"])  # the deletion is the whole task: no model turn, one test run decides
    while attempt < attempts:
        if fc_proc.STOP.is_set():
            raise fc_proc.Stopped
        if fc_proc.task_paused(tid):
            status = "paused"
            break
        attempt += 1
        t0, clk = time.time(), fc_proc.clock()
        ref_before = fc_readguard.refused(wt)
        cut = None  # the number of a turn cut short whose edits the test and verdict below judge
        try:
            if only_delete:
                session, reply, tools, usage = None, "", 0, {"cost": 0.0}
            else:
                fc_proc.TASK.id = tid  # a hold pauses the turn's commands, not the checks and tests below
                try:
                    session, reply, tools, usage = implementer(wt, meta["model"], prompt, session, task={"proj": proj, "meta": meta, "space": fc_fleet.SPACES.get(proj.name)},
                                                               timeout=fc_attempt.turn_limit(meta))
                finally:
                    fc_proc.TASK.id = None
                if fc_proc.task_paused(tid):  # a harness that swallowed the cut: the turn's edits are kept, never tested or committed
                    raise fc_proc.Paused
        except fc_proc.Paused:
            status = "paused"
            break
        except fc_models.RateLimited as e:
            cost, reference_cost = fc_attempt.tally(cost, reference_cost, e.usage)
            act, rate_waits, wait = fc_attempt.rate_step(fall(), rate_waits)
            if act == "switch":
                log.append({"attempt": attempt, "rate_limited": True, "seconds": round(time.time() - t0, 1), "usage": e.usage})
                switch(e.why, original_prompt)
                attempt -= 1
            elif act == "give_up":
                log.append({"attempt": attempt, "rate_limited": True, "error": f"{e.why}; giving up after 4 waits"})
                break
            else:
                fc_core.say(f"{tid} {e.why}; fresh session in {wait}s (wait {rate_waits}/4)")
                log.append({"attempt": attempt, "rate_limited": True, "seconds": round(time.time() - t0, 1), "usage": e.usage})
                session = None  # the compacted session is dead; restart from the original prompt
                prompt = original_prompt
                attempt -= 1
                time.sleep(wait)
            if not edited():
                continue
            cut = attempt + 1
        except subprocess.TimeoutExpired as e:
            # A hung implementer (tool call never returning) costs one attempt, not the task: fresh session, same prompt.
            # A turn the machine slept in is no hang: it costs no attempt and no step toward the fallback (the awake clock timed it out).
            nap = fc_proc.slept(clk)
            step = fc_attempt.timeout_step(fc_proc.STOP.is_set(), nap)
            if step == "stop":
                raise fc_proc.Stopped
            fc_core.say(f"{tid} attempt {attempt} timeout  implementer turn did not finish within {fc_core.fmt(time.time() - t0)}"
                        + (f", and {fc_proc.slept_text(nap)}: it does not count" if nap else "") + "; fresh session")
            cut_tools, cut_usage = fc_attempt.cut_of(e)  # what the cut turn cost is counted here, as for a rate limit
            cost, reference_cost = fc_attempt.tally(cost, reference_cost, cut_usage)
            log.append({"attempt": attempt, "seconds": round(time.time() - t0, 1), "error": "implementer timed out", "tool_calls": cut_tools, "usage": cut_usage,
                        **({"slept": round(nap)} if nap else {})})
            session, prompt, cut = None, original_prompt, attempt
            if step == "refund":
                attempt -= 1
            else:
                failed("timed out", original_prompt)
            if not edited():
                continue
        except fc_models.PaymentRequired as e:
            fc_core.say(f"{tid} HALT    payment required at {e.provider}: {e.message[:120]}")
            log.append({"attempt": attempt, "payment_required": {"provider": e.provider, "message": e.message}})
            status = "payment_required"
            break
        except Exception as e:  # noqa: BLE001
            step = fc_attempt.error_step(fc_proc.STOP.is_set(), fall())
            if step == "stop":
                raise fc_proc.Stopped
            fc_core.say(f"{tid} error   {str(e)[-300:]}")
            log.append({"attempt": attempt, "error": str(e)[-2000:]})
            if step == "retry":  # a fresh session on the same model until the fallback takes over
                if not failed("errored", original_prompt):
                    session, prompt = None, original_prompt
                if not edited():
                    continue
                cut = attempt
            else:
                break
        if cut:
            reply, tools, usage = "", 0, {"cost": 0.0, "tokens_in": 0, "tokens_out": 0}
        n = cut or attempt
        cost, reference_cost = fc_attempt.tally(cost, reference_cost, usage)
        found = None if cut else contradiction(reply)
        if found:  # the brief states something the code disproves: more attempts would only work around it
            refused = fc_readguard.refused(wt) - ref_before
            log.append({"attempt": attempt, "seconds": round(time.time() - t0, 1), "tool_calls": tools, "usage": usage,
                        "contradiction": found, "reply": reply[-1500:], "refused": refused})
            fc_core.say(f"{tid} attempt {attempt} contradiction  {found[:160]}" + fc_attempt.reads_hint(refused))
            status = "contradiction"
            break
        sha = fc_green.tree_of(wt)
        if line := fc_green.taken(proj, sha, meta["test"]):  # the task's own test, green on these very files already
            fc_core.say(f"{tid} test    {line}")
            test = subprocess.CompletedProcess(meta["test"], 0, "", "")
        else:
            test = run_test(meta, wt)
            fc_green.record(proj, sha, meta["test"], test.returncode)
        fc_core.sh(["git", "add", "-A"], wt, check=False)
        changed = fc_core.sh(["git", "diff", "--cached", "--name-only", base], wt, check=False).stdout.split()
        cmds = fc_gate.after_checks(checks, fc_tasks.load_tasks(proj), changed, meta["test"])
        now = fc_gate.check_state(checked("after the task"), cmds, wt, limit) if cmds and test.returncode == 0 else {}  # the task's own test is not the only one that must hold
        # What passed on the base is asked only for a check that fails after the task: a suite that passes needs no base run.
        ahead = fc_gate.baseline_state(checked("on its base"), cmds, wt, (base, tuple(delete)), limit) if any(c["exit"] for c in now.values()) else {}
        broke, red_on_base = fc_gate.regressions(ahead, now, fc_gate.touches(wt, base, changed)) if now else ([], [])
        if red_on_base:  # unknown is never base-red: the base tree says which of these it failed too
            more, cannot = fc_gate.settle(checked("on its base"), wt, base, tuple(delete), limit, red_on_base, now, learned)
            broke, red_on_base = broke + more, [t for t in red_on_base if t not in more]
        else:
            cannot = []
        tampered = [f for f, d in fc_core.digests(wt, meta["protected"]).items() if d != before[f]]
        lines, new_docs, stray = fc_gate.branch_budget(wt, base, allowed=fc_attempt.scope_of(meta["files"], delete), delete=delete)
        entry = {"attempt": n, **({"cut_short": True} if cut else {}), "seconds": round(time.time() - t0, 1), "tool_calls": tools, "usage": usage,
                 "test_exit": test.returncode, "tampered": tampered, **({"broke": broke} if broke else {}), **({"base unknown": cannot} if cannot else {}), **({"red on base (baseline unknown)": red_on_base} if red_on_base else {}), "lines": lines, "new_docs": new_docs, "stray": stray,
                 "refused": fc_readguard.refused(wt) - ref_before,
                 "reply": reply[-1500:], "test_output": fc_core.excerpt(test.stdout + test.stderr)}
        log.append(entry)
        progress("running")
        if isinstance(session, dict):
            fc_fleet.label(session, f"attempt {attempt}/{attempts}", cost)
        over = lines > fc_config.MAX_DIFF_LINES
        untested = [f for f in owed if f not in changed]
        verdict = fc_attempt.verdict_of(test.returncode, over, new_docs, stray, broke, cannot, untested)
        output, reader = test.stdout + test.stderr, None
        if test.returncode != 0 and not tampered:  # the reader's brief, written before the line so its cost is on it
            (proj / "results").mkdir(parents=True, exist_ok=True)
            log_path = proj / "results" / f"{tid}.test.log"
            log_path.write_text(output)
            diff = fc_core.sh(["git", "diff", "--cached", base], wt, check=False).stdout  # the attempt's change, for the reader's DID and WHY
            entry["summary"], reader = fc_reader.read_failure(wt, meta, output, log_path, diff=diff, earlier=fc_reader.reflections(log[:-1]))
            if reader:
                entry["reader"] = {"model": fc_config.TEST_READER, "usage": reader}
                cost, reference_cost = fc_attempt.tally(cost, reference_cost, reader)
                progress("running")
        fc_core.say(f"{tid} attempt {n} {verdict}  {fc_core.fmt(entry['seconds'])}  tools={tools}  lines={lines}  refused={entry['refused']}  {fc_core.money(usage['cost'], usage.get('reference_cost'))}"
            + (f"  reader {fc_core.money(reader['cost'], reader.get('reference_cost'))}" if reader else "")
            + (f"  OVER {fc_config.MAX_DIFF_LINES}" if over else "") + (f"  new docs: {', '.join(new_docs)}" if new_docs else "")
            + (f"  outside files: {', '.join(stray)}" if stray else "") + (f"  broke: {', '.join(broke)[:160]}" if broke else "")
            + (f"  cannot tell if red on base: {'; '.join(cannot)[:300]}" if cannot else ""))
        if done := fc_attempt.settled(verdict, tampered, cannot, only_delete, status):  # cannot: another attempt cannot change what the base run did; delete-only: no turn can fix anything
            status = done
            break
        problems = []
        if test.returncode != 0:
            summary = entry["summary"]
            problems.append(f"The test still fails.\nCommand: {meta['test']}\nExit code: {test.returncode}\n"
                            + (f"What failed:\n{summary}\n" if summary else "") + f"Output (its head, the lines from its first failure, its tail; a cut says how much it dropped):\n{fc_core.excerpt(output, 2000)}"
                            + f"\nFull output: {log_path.resolve()}; read it before you change anything.")
        if untested:
            problems.append(f"{', '.join(untested)} has no new case: {fc_attempt.owed_cases(body, proofs)}, and keep the test passing.")
        if over:
            problems.append(f"Your change is {lines} lines (added plus deleted); the hard limit is {fc_config.MAX_DIFF_LINES}. Shrink it: revert "
                            "unrelated edits, drop new files that are not named in the task, remove long comments and duplication.")
        if new_docs:
            problems.append("Delete these document files; implementers never add documents: " + ", ".join(new_docs))
        if stray:
            if attempt < attempts:  # the last attempt's strays stay in the clone, for whoever reads why the task was rejected
                fc_gate.drop_stray(wt, base, stray)  # the implementer has no tool that reverts a file: its guard refuses rm and its VCS commands, so compose does it
            problems.append("These files are outside this task (another task owns them), so compose put them back as they were: " + ", ".join(stray)
                            + f"\nDo not create or edit them again; the test for this task must pass with only these files changed: {', '.join(meta['files'])}")
        if broke:
            problems.append(fc_gate.advice(broke))
        status = fc_attempt.miss_status(test.returncode, over, new_docs, stray, broke, status)
        prompt = fc_reader.retry_note(log) + "\n\n".join(problems) + "\nFix it without editing protected files."
        fresh = original_prompt + "\n\nA previous attempt left edits in the files and did not pass:\n\n" + prompt
        if cut:  # the cut-short turn already counted; its session is gone, so the next one starts from the task and what it left
            prompt = fresh
        elif not failed("missed", fresh) and session is None:  # nothing to resume (Claude Code turns are one-shot): start from the task too
            prompt = fresh
    # Isolation guard: an implementer must never touch the main checkout. If it did (seen with opencode despite --dir),
    # revert those files and record it; the task's own result lives in its worktree branch.
    # Only this task's own files are reverted: the team lead may be editing other files in the main checkout meanwhile.
    dirty = fc_worktree.dirty_paths(repo)
    mine = [f for f in dirty if f in meta["files"] or f in meta["protected"]]
    others = [f for f in dirty if f not in mine]
    if mine:
        fc_core.sh(["git", "checkout", "--"] + [f for f in mine if (repo / f).exists() and fc_core.sh(["git", "ls-files", "--error-unmatch", f], repo, check=False).returncode == 0], repo, check=False)
        for f in mine:
            if fc_core.sh(["git", "ls-files", "--error-unmatch", f], repo, check=False).returncode != 0 and (repo / f).exists():
                (repo / f).unlink()
        fc_core.say(f"{tid} WARNING implementer wrote into the main checkout; reverted its task files: {', '.join(mine)}")
        log.append({"leak_reverted": mine})
    if others:
        fc_core.say(f"{tid} note: main checkout has other uncommitted changes (left alone): {', '.join(others)[:160]}")
    if fc_pause.ends_paused(status, tid):  # a hold during the last test or checks that did not pass pauses too
        return fc_pause.paused_result(repo, proj, meta, wt, base, base_name, log, spent(), cost, started, fc_tasks.held(proj).get(tid, {}).get("reason", ""))
    if status == "passed" and review and fc_reviewfix.changed_nothing(wt, base):
        status = "failed"  # the comments stay pending: the watcher escalates a fix that did nothing
        log.append({"error": "the review fix changed nothing"})
        fc_core.say(f"{tid} review  the review fix changed nothing")
    if status == "passed":
        fc_core.sh(["git", "add", "-A"], wt)
        changed = [f for f in fc_core.sh(["git", "diff", "--cached", "--name-only", base], wt, check=False).stdout.split() if f in meta["files"]]
        kept = {f: (wt / f).read_bytes() for f in changed if (wt / f).is_file()}
        formatted = fc_format.format_files(wt, list(kept), base)
        if formatted and run_test(meta, wt).returncode != 0:
            for f, b in kept.items():
                (wt / f).write_bytes(b)
            fc_core.say(f"{tid} note    formatting broke the test; committed unformatted: {', '.join(formatted)}")
        elif formatted:
            fc_core.say(f"{tid} format  {', '.join(formatted)}")
        fc_core.sh(["git", "add", "-A"], wt)
        fc_core.sh(["git", "commit", "-qm", fc_message.commit_message(meta, fc_core.commit_convention(proj))], wt, check=False)
        if review and (moved := fc_reviewfix.onto_tip(repo, wt, branch, base)):
            status = "failed"  # the comments stay pending: the watcher escalates it
            log.append({"error": moved})
            fc_core.say(f"{tid} review  {moved}")
        else:
            fc_core.sh(["git", "fetch", "-q", str(wt), f"{branch}:{branch}"], repo)  # the task branch now exists in the main repo: a layer for review, never merged here
            if fc_worktree.names_lockfile(meta):
                fc_worktree.adopt_installs(repo, wt)
    status = fc_attempt.final_status(status, fast)
    diff = fc_core.sh(["git", "diff", base, "--stat"], wt, check=False).stdout
    total = round(time.time() - started, 1)
    fc_core.say(f"{tid} {status:10} total {fc_core.fmt(total)}  attempts={spent()}  {fc_core.money(cost, reference_cost)}")
    if isinstance(session, dict):
        fc_fleet.label(session, status, cost, state="idle")
    if status in ("passed", "unproven"):  # its branch is the record; a missed task's pane stays for the team lead to read and steer
        if isinstance(session, dict):
            fc_fleet.close_pane(session["pane"])
        else:  # a fallback turn took over: the pi pane of the earlier attempts is still open
            fc_fleet.close_task(proj, tid)
    result = {"id": tid, "title": meta.get("title"), "status": status, "model": meta["model"], "attempts": spent(),
              "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)), "seconds": total, "cost": round(cost, 6),
              "reference_cost": round(reference_cost, 6), "branch": branch, "base": base_name, "worktree": str(wt), "diffstat": diff, "log": log, **({"review": True} if review else {})}
    (proj / "results").mkdir(exist_ok=True)
    if status not in ("passed", "unproven", "already_green") and not reset_files and not tag:  # what a miss taught, for the planner, the toolsmith and the trail
        result["retrospective"] = fc_retro.record(proj, meta, result)
    fc_core.atomic_write(res, json.dumps(result, indent=2))
    if status == "passed" and review:  # after the result: a kill between them leaves a passed result with its comments still pending, never a held task with none
        fc_reviewfix.done(proj, tid)
    if not reset_files and not tag:
        if status == "passed":  # any other end leaves the task, so its story, In Progress
            fc_layers.before_roll_up(repo, proj)
        fc_linear.linear_event(proj, meta, status if status in ("passed", "unproven") else "failed", result)
    return result

CONTRADICTION_RE = re.compile(r"^[ \t>*_`-]*CONTRADICTION[*_`]*:[*_]*[ \t]*(.+?)[`*_ \t]*$", re.M)  # markdown around it too

def says_none(text):
    """True when a contradiction field only reports there is none: empty, or starting with none, n/a or no contradiction (`none - the brief and the code agreed.`)."""
    return re.fullmatch(r"(?:none|n/a)(?:\s*[-\u2013\u2014.:;,!].*)?|no contradictions?\b.*|", text.strip(), re.I) is not None

def contradiction(reply):
    """The implementer's last `CONTRADICTION:` line when it found its brief wrong; the prompt's own template echoed back, or a line saying there is none, is not one."""
    found = [x.strip() for x in CONTRADICTION_RE.findall(reply or "") if "<what the brief says>" not in x and not says_none(x)]
    return found[-1] if found else None
