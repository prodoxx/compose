"""`compose land --policy`: the `land` standing policy (#544). With `land` set to `low` or `low,medium` (fc_standing), a submitted stack is
merged by `compose land` once every open PR of it has passed its checks, has every review thread resolved, and states a risk level the policy
allows in its `## Risk Assessment`. With `--wait` it polls until then (the watcher `compose stack --submit` starts); without, it looks once."""
import copy, fcntl, json, os, sys, time
from pathlib import Path
import fc_core, fc_crew, fc_fleetview, fc_ghevidence, fc_herdr, fc_reviews, fc_ship, fc_standing

POLL = 60  # seconds between looks while a PR's checks or threads are not ready
WAIT_HOURS = 72  # a stack not landed by then is left to the product owner

def judge(repo, proj, allowed):
    """(stop, wait) for the stack's open PRs, or None when none is open any more. `stop` is why the policy will not merge the stack however
    long it waits (a risk the policy does not allow, or none judged), `wait` what is still pending (checks, review threads). Both empty:
    every open PR qualifies."""
    open_ = fc_reviews.threads(repo, [n for n, *_ in fc_ghevidence.placements(proj)])
    if not open_:
        return None
    stop, wait = [], []
    for n in sorted(open_):
        p = fc_ship.gh(["pr", "view", str(n), "--json", "body"], repo)
        if p.returncode:
            wait.append(f"#{n}: gh cannot read it ({(p.stderr or p.stdout).strip()[-100:]})")
            continue
        level = fc_fleetview.risk(json.loads(p.stdout).get("body"))["level"]
        if level not in allowed:
            stop.append(f"#{n}: its Risk Assessment says {level or 'nothing'}, and land allows {' and '.join(sorted(allowed, reverse=True))}")
        checks = fc_ship.required_checks(n, repo)
        checks = fc_ship.required_checks(n, repo, required=False) if checks == "none" else checks
        if checks != "pass":
            wait.append(f"#{n}: checks {'report none' if checks == 'none' else checks}")
        if unresolved := [t for t in open_[n] if not t["resolved"]]:
            wait.append(f"#{n}: {len(unresolved)} review thread(s) unresolved")
    return stop, wait

def tell(proj, state, message):
    """One line, and a report to the team lead when the project has one."""
    name = fc_herdr.agent_name(proj.name, "orchestrator")
    if fc_crew.crew_record(proj, name):
        fc_crew.write_report(proj, name, state, message)
    fc_core.say(f"land   policy  {message}")

def land(a, proj, allowed):
    """Run `compose land --yes` for the stack, and record and report that it merged by policy."""
    b = copy.copy(a)
    b.yes = True
    try:
        fc_ship.cmd_land(b)
    except SystemExit as e:
        if e.code:
            tell(proj, "blocked", f"stack not landed: compose land stopped (see results/land-policy.log); `compose land --project {proj.name}` after it is fixed")
            return False
    fc_core.atomic_write(proj / "results" / "land-policy.json", json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "land": fc_standing.get("land", proj)[0]}))
    tell(proj, "working", f"LANDED by the standing land policy ({fc_standing.get('land', proj)[0]}): checks passed, every review thread resolved, risk {' or '.join(sorted(allowed, reverse=True))}")
    return True

def cmd_land(a):
    """`compose land`; with --policy it merges only what the `land` policy allows (see the module doc)."""
    if not getattr(a, "policy", False):
        return fc_ship.cmd_land(a)
    proj = fc_core.project_dir(a)
    repo = Path(a.repo).resolve()
    allowed = fc_standing.land_levels(proj)
    if not allowed:
        fc_core.say(f"land   policy  off ({fc_standing.get('land', proj)[1]}): nothing merged. Set `land` to low or low,medium in verify.json, a workspace or the config")
        return
    (proj / "results").mkdir(exist_ok=True)
    lock = open(proj / "results" / "land-policy.lock", "a+")  # held open until the process ends: the lock goes with it
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fc_core.say("land   policy  already watched by another compose land --policy")
        return
    deadline = time.time() + WAIT_HOURS * 3600
    while True:
        try:
            verdict = judge(repo, proj, allowed)
        except (RuntimeError, OSError, ValueError) as e:  # gh down or a bad reply: a line, and the next look tries again
            verdict = [], [f"gh: {str(e)[-200:]}"]
        if verdict is None:
            return fc_core.say("land   policy  every PR of the stack is merged or closed: nothing to land")
        stop, wait = verdict
        if stop:
            return tell(proj, "needs-user", "not landing, it waits for your go: " + "; ".join(stop))
        if not wait:
            land(a, proj, allowed)
            return
        fc_core.say("land   policy  waiting: " + "; ".join(wait))
        if not getattr(a, "wait", False):
            return
        if time.time() >= deadline:
            return tell(proj, "needs-user", f"not landed after {WAIT_HOURS} hours: " + "; ".join(wait))
        time.sleep(POLL)
