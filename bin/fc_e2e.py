"""A verify's e2e stage: every case driven against a setup, a browser and ports the stage owns and ends, on this Mac or on the verify host
(`verify_e2e_on`, fc_where), its browser here, on the verify host or on the browser host. With more than one place to
stand, the cases are dealt to shards, each a whole stage of its own in a worktree of its own, and they run side by side; a case that
did not pass beside the others is run again alone before it counts. Imports only lower modules."""
import os, re, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import fc_core, fc_proc, fc_config, fc_fanout, fc_fleet, fc_worktree, fc_sidetrees, fc_jev, fc_fixround, fc_layergate, fc_review, fc_where, fc_vhost

E2E_SHARDS = 4  # the most shards unless verify.json `e2e_parallel` says: each is a dev server and a Chromium
PORTS = set()  # the fresh ports this process handed out: two shards never get the same one


def fresh_port():
    """fc_core.free_port, never one this process already gave a stage."""
    return fc_core.fresh_port(PORTS)


def shard_count(cfg, cases):
    """How many shards the cases are dealt to: verify.json `e2e_parallel` (1 is one stage, as before), else the verify's width up to
    E2E_SHARDS; never more than the cases."""
    n = cfg.get("e2e_parallel")
    if n is None:
        n = min(fc_fanout.WIDTH, E2E_SHARDS)
    elif type(n) is not int or n < 1:
        raise SystemExit(f"verify.json: e2e_parallel must be a whole number of 1 or more, not {n!r}")
    return max(1, min(n, cases))


def deal(cases, n):
    """The cases dealt to `n` shards round robin, each as (its index in the whole list, the case): a shard keeps the order of its own."""
    return [[(i, c) for i, c in enumerate(cases) if i % n == k] for k in range(n)]


def judged(proj, cases):
    """What a stage knows of its cases for `review --dismiss`: {"marks": {index: {id, case}}, "dismissed": {id: reason}, "project": name}. The id
    is of the case as verify.json holds it (fc_review.e2e_id), so it is the same in every shard, whatever root a path in the case names.
    Dismissals are read only for a project (a verify); prove and prototype have none."""
    marks = {i: {"id": fc_review.e2e_id(c), "case": fc_review.e2e_case_text(c)} for i, c in cases}
    return {"marks": marks, "project": proj.name if proj else None,
            "dismissed": {d["id"]: d["reason"] for d in fc_review.read_dismissed(proj)} if proj else {}}


def run_cases(repo, cfg, panes, cases, done, findings, shots=None, retry=True, keep=False, final=True, note="", known=None, host="", here=False):
    """One stage: `cases` [(index, case)] against one shared setup in `repo`; `done(index, record)` gets each case's record as it ends.
    With `final` False (a shard beside others) a case that does not pass, and is no tool error, is not a verdict yet: it is said
    once, gets no finding, and its record carries `again`, for the run alone that decides it. `note` follows a case's name on its line.
    With `known` (judged), every record carries its case's `id`, and a failed case whose id the team lead dismissed (a tool error never is) is
    run all the same but gets `dismissed`, its reason, instead of a finding: it fails nothing and no fixer is sent to it.
    `host` is the browser host the stage's browser opens on, headed ('' is the machine the stage runs on); `here` says that machine is the verify host."""
    known = known or {"marks": {}, "dismissed": {}, "project": None}
    stage_setup = None
    # The stage owns its lifecycle: fresh ports each run (the config uses $E2E_PORT / $E2E_CLIENT_PORT), and whatever
    # it started (setup's process group, plus anything left listening on its ports that was not before) ends with it,
    # pass, fail, exception, Ctrl-C, SIGTERM or SIGHUP, so no server or browser outlives a round to answer the next one.
    env = {k: str(v) for k, v in (cfg.get("e2e_env") or {}).items()}
    env.update(E2E_PORT=str(fresh_port()), E2E_CLIENT_PORT=str(fresh_port()))
    # The stage decides where its browser is, whatever the machine's BP_HOST, e2e_env or a case's env say: BP_HOST is the browser host (empty is none)
    # for the stage's browser, its setup, and every case, driver and assert.
    env["BP_HOST"] = host
    env = fc_jev.expand_ports(env, env)
    # Never the product owner's Chrome: without BU_CDP_URL, browser-harness attaches to the running Chrome and waits for approval.
    # So the stage launches its own Chromium on a fresh port and profile, unless e2e_env names one or e2e_browser is false.
    profile = None if "BU_CDP_URL" in env or cfg.get("e2e_browser") is False else tempfile.mkdtemp(prefix=f"fc-e2e-browser-{os.getpid()}-")
    if profile:
        cdp = fresh_port()
        env.update(BU_CDP_URL=f"http://127.0.0.1:{cdp}", BU_NAME=f"fc-e2e-{cdp}")
    if "BU_CDP_URL" in env:  # bp has no default port, so a driver's or assert's bp reaches this stage's browser
        env.setdefault("BP_PORT", env["BU_CDP_URL"].rstrip("/").rsplit(":", 1)[1])
    env.setdefault("BU_NAME", f"fc-e2e-{fresh_port()}")  # every stage names its daemons, so it ends its own and no one else's
    cases = [(i, fc_jev.expand_ports(c, env)) for i, c in cases]
    cfg = {**cfg, "e2e": [c for _, c in cases]}
    ports = fc_jev.e2e_ports(cfg, env)
    busy = {p for p in ports if fc_core.port_listening(p)}
    daemons = fc_jev.harness_daemons(env["BU_NAME"])

    def end_stage():
        """End what the stage started: from its `finally`, and from a SIGTERM or SIGHUP (fc_proc.HOOKS), which skips that."""
        if stage_setup:
            fc_jev.stop_group(stage_setup)
        fc_jev.kill_listeners(ports - busy)
        fc_jev.end_new_daemons(env["BU_NAME"], daemons)
        if profile:
            shutil.rmtree(profile, ignore_errors=True)
    hook = f"e2e stage {env['BU_NAME']}"
    fc_proc.HOOKS[hook] = end_stage
    try:
        if profile:
            # Headless on this Mac unless the project asks to watch (e2e_headed): an unattended verify runs while the display sleeps, and a
            # headed Chromium then stops painting, so screenshots and clicks time out. A browser on the browser host or the verify host is
            # headed: that machine is kept awake, and watching it is why the stage runs there. compose's own test suite forces
            # headless (COMPOSE_E2E_HEADLESS=1), so testing the tool never pops a window on the product owner's screen.
            headed = True if host else cfg.get("e2e_headed", here)
            headless = not headed or os.environ.get("COMPOSE_E2E_HEADLESS") == "1"
            if not headless and not host and not here:  # a watched window needs this Mac's display awake (cmd_verify already holds this for its whole run)
                fc_proc.keep_awake()
            p = fc_core.sh(["bp", "launch", "about:blank", "--profile", profile, *(["--headless"] if headless else [])], repo, timeout=30, check=False,
                   env={**os.environ, "BP_PORT": env["BP_PORT"], "BP_HOST": env["BP_HOST"]})
            if p.returncode:  # the cases then fail on the dead CDP port, which reads as a tool error, not the app's
                fc_core.say(f"e2e    browser launch failed: {(p.stderr or p.stdout).strip()[-300:]}")
        if cfg.get("e2e_setup"):
            # One setup (for example a local server) for the whole stage; per-case `setup` still works for one-offs.
            stage_setup = subprocess.Popen(cfg["e2e_setup"], shell=True, cwd=repo, env={**fc_core.clean_env(), **env}, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            fc_jev.await_setup(cfg["e2e_setup"], env, cfg.get("e2e_setup_wait", 3))
        for i, case in cases:
            t1 = time.time()
            stage = f"e2e {case.get('name', i)}"[:40]
            fc_fleet.stage(panes, stage, "working", *([note.strip(" ()")] if note else []))
            record = {"record_dir": str(shots / f"{i + 1:02d}-{re.sub(r'[^A-Za-z0-9._-]+', '-', str(case.get('name', 'case')))[:60]}"), "keep_record": keep} \
                if shots and not case.get("driver") else {}
            run_case = lambda: fc_jev.jev_e2e({**case, **record, "env": {**env, **(case.get("env") or {}), "BP_HOST": env["BP_HOST"]}}, repo)
            r = run_case()
            if retry and r["exit"] and fc_jev.tool_error(r["stdout"] + r["stderr"]):
                fc_core.say(f"e2e    tool error in {case.get('name')}; retrying once")
                r = run_case()
            r["tool_error"] = bool(r["exit"]) and fc_jev.tool_error(r["stdout"] + r["stderr"])
            r["seconds"] = round(time.time() - t1, 1)
            r.update(known["marks"].get(i, {}))
            if r["exit"] and not r["tool_error"] and not final:  # another shard may have changed what this case reads: alone decides
                r["again"] = True
                fc_fleet.stage(panes, stage, "working", "again alone")
                fc_core.say(f"e2e    again {fc_core.fmt(r['seconds']):>8}  {case.get('name')}  did not pass beside the other shards; it runs again alone, and only that run counts")
                done(i, r)
                continue
            if r["exit"] and not r["tool_error"] and (why := known["dismissed"].get(r.get("id"))):
                r["dismissed"] = why
            verdict = "ok  " if r["exit"] == 0 else "dismissed" if r.get("dismissed") else "TOOL ERROR" if r["tool_error"] and retry else "FAIL"  # prove expects its cases to fail: a blocked jev is not a tool error there
            fc_fleet.stage(panes, stage, "idle" if r["exit"] == 0 or r.get("dismissed") else "blocked", verdict.strip())
            fc_jev.say_case(f"{case.get('name')}{note}", r, verdict)
            if r["exit"] and not r["tool_error"] and r.get("id"):  # the id `review --dismiss` takes
                print(f"           id {r['id']}  " + (f"dismissed by the team lead: {r['dismissed']}" if r.get("dismissed") else
                      f"a false failure is dismissed with its id and a reason, and the case still runs: compose review --project {known['project']} --dismiss {r['id']} --reason \"<why it is false>\""
                      if known["project"] else ""))
            if r["exit"] and not r["tool_error"] and not r.get("dismissed"):  # a tool crash is not the app's failure: no fixer gets it
                findings.append(fc_fixround.Finding(f"E2E failed: {case.get('name')}\n{r['stdout']}\n{r['stderr']}", "e2e", ref=r))
            done(i, r)
    finally:
        if profile:  # browser-harness keeps one daemon per BU_NAME alive; end ours with the browser it drove
            fc_core.sh(["uv", "run", "--quiet", "python", "-c", f"from browser_harness.admin import restart_daemon; restart_daemon({env['BU_NAME']!r})"],
               fc_config.JEV_DIR, timeout=30, check=False)
        end_stage()
        fc_proc.HOOKS.pop(hook, None)  # only now: a SIGTERM during the slow daemon stop above still ends the rest


def remote_stage(host, repo, cfg, panes, report, findings, results, retry, keep, proj, browser):
    """e2e_stage on the verify host `host`: the stage runs there as one (fc_vhost.e2e), and its records come back into `report` and `findings` as
    a stage here would leave them. Returns whether all passed."""
    shots = Path(results) / "e2e" if results else None
    if shots:
        shutil.rmtree(shots, ignore_errors=True)  # only the last run's cases
    cases = cfg.get("e2e", [])
    records = fc_vhost.e2e(host, repo, cfg, judged(proj, list(enumerate(cases))), shots, retry, keep, browser, proj=proj)
    for i, r in enumerate(records):
        name = cases[i].get("name", i) if i < len(cases) else i
        ok = passed(r)
        fc_fleet.stage(panes, f"e2e {name}"[:40], "idle" if ok else "blocked", "ok" if ok else "FAIL")
        if r["exit"] and not r.get("tool_error") and not r.get("dismissed"):
            findings.append(fc_fixround.Finding(f"E2E failed: {name}\n{r['stdout']}\n{r['stderr']}", "e2e", ref=r))
        report["e2e"].append(r)
    return all(passed(r) for r in records)


def places(repo, cfg, proj, n):
    """Where `n` shards stand: the verify root, then up to n - 1 side worktrees on the root's HEAD. Only the root (one stage) when
    verify does not stand in the CLI's worktree: a person's checkout may hold changes no commit carries, and a side worktree would
    run other code. The CLI's worktree holds only commits and what a check left behind; a case that needs such a leftover fails
    in its shard and passes when it runs again alone in the root."""
    main = cfg.get("main_repo")
    if n <= 1 or not main or not proj:
        return [repo]
    head = fc_core.sh(["git", "rev-parse", "HEAD"], repo).stdout.strip()
    return [repo, *(fc_sidetrees.at(wt, head) for wt in fc_sidetrees.lease(main, proj, head, n - 1))]


def passed(r):
    """Whether a case's record is no failure: it passed, or the team lead dismissed its failure."""
    return r["exit"] == 0 or bool(r.get("dismissed"))


def e2e_stage(repo, cfg, panes, report, findings, results=None, retry=True, keep=False, proj=None, placed=None):
    """Every e2e case. Returns whether all passed. Runs beside review and jev, which only call models.
    With `results` (the project's results/), a jev case that does not pass keeps its step screenshots in results/e2e/, and with
    `keep` one that passes does too. `retry` False runs a harness failure once: prove expects failures and reads them itself.
    With `proj` (a verify), the cases are dealt to shards (shard_count, deal) that run side by side: the first in `repo`, each
    other in a side worktree on the same commit, made ready like the root, with its own setup, ports and browser. A case that did not
    pass in a shard runs again alone in `repo` once every shard has ended, and only that run counts; a tool error is not run again.
    Where it runs follows fc_where: on this Mac, or on the verify host (fc_vhost.e2e), the browser on the machine that runs the stage or on the
    browser host. `placed` ({"browser", "known"}) is `compose hostrun e2e`'s way to say it is the verify host already, with the browser host and the
    dismissals the working Mac read, and the stage then runs here whatever this machine's own config says.
    A failed case prints an `id` that `review --dismiss` takes; a dismissed one (fc_review.e2e_id, of the case as verify.json holds it) still
    runs, is shown with its reason, and fails nothing. report["e2e"] gets one record per case, in the cases' order, whatever shard ran it. Without `proj`, or with one place to
    stand, it is one stage: every case against one shared setup, in order."""
    here = placed is not None
    if not here:
        where = fc_where.resolve(proj)
        if bad := fc_where.conflicts(where):
            sys.exit("e2e stage: " + "; ".join(bad) + ". Change verify_host, verify_e2e_on, browser_host or local_runs (docs/config.md).")
        runner = where.e2e_runner
        browser = (where.e2e_browser if where.e2e_browser != runner else "") or ""  # the verify host as the browser host is its own browser, not an ssh to itself
        if runner:
            return remote_stage(runner, repo, cfg, panes, report, findings, results, retry, keep, proj, browser)
        placed = {"browser": browser, "known": None}
    # A verify killed outright ends nothing; the next stage ends that one's browser (reap_orphans), once, before any shard starts.
    for gone in fc_jev.reap_orphans():
        fc_core.say(f"e2e    ended the browser of a verify that is gone: {gone}")
    shots = Path(results) / "e2e" if results else None
    if shots:
        shutil.rmtree(shots, ignore_errors=True)  # only the last run's cases
    cases = list(enumerate(cfg.get("e2e", [])))
    known = placed["known"] or judged(proj, cases)
    roots = places(repo, cfg, proj, shard_count(cfg, len(cases))) if proj else [repo]
    if len(roots) <= 1:
        ok = []
        def done(i, r):
            report["e2e"].append(r)
            ok.append(passed(r))
        run_cases(repo, cfg, panes, cases, done, findings, shots, retry, keep, known=known, host=placed["browser"], here=here)
        return all(ok)
    records, lock = {}, threading.Lock()
    def done(i, r):
        with lock:
            r["seconds"] = round(r["seconds"] + records[i]["seconds"], 1) if i in records else r["seconds"]
            records[i] = {**r, "again_alone": True} if i in records else r
    hands = [h for h in deal([c for _, c in cases], len(roots)) if h]
    fc_core.say(f"e2e    {len(cases)} case(s) in {len(hands)} shard(s) side by side, each with its own setup, ports and browser; a case that does not pass there runs again alone")
    def shard(k):
        root = roots[k]
        try:
            own = cfg
            if k:  # the root is ready already (verify_rounds); a side worktree gets the same installs and the paths that name the root
                fc_worktree.ready_checkout(cfg["main_repo"], root, install=cfg.get("install"), generate=cfg.get("generate"))
                own = {**cfg, **{key: fc_layergate.at_root(cfg[key], (repo,), root) for key in ("e2e", "e2e_setup", "e2e_env") if key in cfg}}
            own_cases = [(i, own["e2e"][i]) for i, _ in hands[k]]
            run_cases(root, own, panes, own_cases, done, findings, shots, retry, keep, final=False, known=known, host=placed["browser"])
        except fc_proc.Stopped:
            raise
        except Exception as e:  # noqa: BLE001  a shard that could not stand or run to its end: its cases run alone in the root
            fc_core.say(f"e2e    shard {k + 1} of {len(hands)} stopped ({str(e)[:200]}); its cases run alone")
    fc_fanout.each(shard, range(len(hands)), len(hands))
    alone = [(i, c) for i, c in cases if i not in records or records[i].get("again")]
    if alone:
        run_cases(repo, cfg, panes, alone, done, findings, shots, retry, keep, note=" (run again alone)", known=known, host=placed["browser"])
    for i, _ in cases:
        records[i].pop("again", None)
        report["e2e"].append(records[i])
    return all(passed(records[i]) for i, _ in cases)
