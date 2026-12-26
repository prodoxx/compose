"""`compose fleet`: what a project is building and what waits for review, in one read for the product owner or a host's panel.

Everything here is read from the project's own files, never from Linear, GitHub, or the terminal host: the feature and its tasks
as the last sync stored them (results/tasks.json), the stack's PRs as `stack --submit` recorded them (results/prs.json, layers.json)
with the text compose wrote for each (pr_text.json), and the Linear pages built from the organization in the repo's linear.json.
So it answers in milliseconds and can be polled by the Herdr app's compose panel (docs/hosts.md). `--live` adds each PR's state on
GitHub (open, draft, merged, closed, and its review decision), one GraphQL call per repository. `--state` adds where the project
stands, as `status --digest` says it in words: tasks built, the run, the last verify, what waits on the product owner, each story's
progress and what the project cost, and what the Mac app draws (fc_appview): the stage, the team, the product. `--workspaces`
instead prints every workspace with the repositories recorded under it and which one is active, so a panel can show one
workspace's projects alone; it holds no key and needs no repository. `--machines` instead prints how this Mac and the browser and
verify hosts are doing (fc_machines): the only mode that logs in to another machine, over ssh, and never to one Tailscale says is offline.
`--state` also names the project's engineering manager session, and `--show-manager` takes the person to it, in whichever host it
sits: the one place where the terminal host is asked."""
import contextlib, functools, json, re, signal, subprocess, sys
from pathlib import Path
import fc_appview, fc_ask, fc_cost, fc_config, fc_core, fc_background, fc_fleet, fc_hc, fc_herdr, fc_history, fc_host, fc_machines, fc_repos, fc_rex, fc_status, fc_tasks, fc_waiting

ISSUE_LINE = re.compile(r"^(?:-\s*)?(?:Fixes|Closes|Resolves|Part of)\b[^A-Za-z0-9]*([A-Z][A-Z0-9]*-\d+)", re.I | re.M)
TICKET = re.compile(r"\b([A-Z][A-Z0-9]*-\d+)\b")
SUMMARY_CHARS = 300

def read(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default

def section(body, heading):
    """The text under `## <heading>` in a PR body, up to the next heading; "" when it has none."""
    m = re.search(r"^##\s+" + re.escape(heading) + r"\s*$(.*?)(?=^##\s|\Z)", body or "", re.M | re.S)
    return m.group(1).strip() if m else ""

def one_line(text, limit):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "..."

def risk(body):
    """The PR's `## Risk Assessment` as {level, text}: the level is `low`, `medium` or `high` from its first line, "" when unjudged."""
    text = section(body, "Risk Assessment").splitlines()
    first = text[0].strip() if text else ""
    m = re.search(r"\b(low|medium|high)\b", first, re.I)
    return {"level": m.group(1).lower() if m else "", "text": first}

def pr_issue(text, feature):
    """The Linear issue a PR belongs to: the first `Closes|Fixes|Resolves|Part of <id>` line of its body, else a ticket in its
    title, else the project's feature."""
    m = ISSUE_LINE.search(text.get("body") or "") or TICKET.search(text.get("title") or "")
    return m.group(1).upper() if m else feature

def prs(proj, repo, gh_repo, feature, titles):
    """The stack's PRs, bottom layer first: number, repo, title, its GitHub and Linear pages, the issue it belongs to, its risk and
    the summary its body opens with. A layer with no PR yet is left out."""
    numbers, layers, texts = read(proj / "results" / "prs.json", {}), read(proj / "layers.json", {}), read(proj / "pr_text.json", {})
    order = [b for b in layers if b in numbers] + sorted(b for b in numbers if b not in layers)
    out = []
    for i, branch in enumerate(order, 1):
        n, text = numbers[branch], texts.get(branch) or {}
        issue = pr_issue(text, feature)
        out.append({"number": n, "repo": gh_repo, "title": text.get("title") or branch, "branch": branch, "layer": i,
                    "github_url": f"https://github.com/{gh_repo}/pull/{n}" if gh_repo else "",
                    "issue": issue or "", "issue_title": titles.get(issue, ""), "linear_url": fc_background.linear_url(repo, issue) if issue else "",
                    "risk": risk(text.get("body")), "summary": one_line(section(text.get("body"), "Why") or section(text.get("body"), "Summary"), SUMMARY_CHARS)})
    return out

def gh_states(gh_repo, numbers):
    """{PR number: {state, review}} for exactly the numbers asked, in one GitHub GraphQL call (an alias per PR, so an old PR is found
    as surely as a new one); {} when gh cannot say."""
    owner, _, name = (gh_repo or "").partition("/")
    if not owner or not name or not numbers:
        return {}
    fields = " ".join(f"p{int(n)}: pullRequest(number: {int(n)}) {{ number state isDraft reviewDecision }}" for n in dict.fromkeys(numbers))
    query = f"query($o: String!, $n: String!) {{ repository(owner: $o, name: $n) {{ {fields} }} }}"
    try:
        p = subprocess.run(["gh", "api", "graphql", "-f", f"query={query}", "-F", f"o={owner}", "-F", f"n={name}"],
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        found = ((json.loads(p.stdout) or {}).get("data") or {}).get("repository") or {} if p.stdout.strip() else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}
    return {r["number"]: {"state": "draft" if r.get("isDraft") and r.get("state") == "OPEN" else (r.get("state") or "").lower(),
                          "review": (r.get("reviewDecision") or "").lower()} for r in found.values() if isinstance(r, dict) and r.get("number")}

def cost(repo, proj, rows):
    """What the project cost: `real` dollars paid and `list` dollars (the list price of Claude Code on the subscription, which paid
    nothing), over the tasks' implementers and every teammate session, with a row per teammate and run provider. `unpriced` when a
    teammate's model has no price."""
    runs = [e for e in fc_history.read(repo, proj.name, 0) if e["kind"] == "run-end"]
    out, real, listed, unpriced = [], sum(r.get("cost") or 0 for r in rows), sum(r.get("reference_cost") or 0 for r in rows), False
    for r in fc_cost.rows(proj, runs):
        p = fc_cost.priced(r)
        unpriced = unpriced or p is None
        real, listed = real + (p or (0, 0))[0], listed + (p or (0, 0))[1]
        out.append({"name": r["name"], "role": r["role"], "model": r["model"], "turns": r["turns"] or 0,
                    "tokens_in": sum(r[k] or 0 for k in ("input", "cache_created", "cache_read")), "tokens_out": r["output"] or 0,
                    "real": (p or (0, 0))[0], "list": (p or (0, 0))[1], "priced": p is not None})
    return {"real": round(real, 4), "list": round(listed, 4), "unpriced": unpriced, "rows": out}

def stories(cache, feature, rows, base):
    """The feature's stories with how many of each one's tasks are built: an issue labelled Story, else one whose parent is the
    feature and that has tasks of its own. Each has an empty `team` and `waits` False until fc_appview.on_stories says otherwise,
    so the keys are there when it cannot."""
    issues = {k: v for k, v in (cache.get("issues") or {}).items() if isinstance(v, dict)}
    done = {r["id"] for r in rows if fc_status.built(r)}
    under = {}
    for t in cache.get("tasks") or []:
        parent = (issues.get(str(t.get("linear"))) or {}).get("parentId")
        if parent:
            under.setdefault(parent, []).append(t.get("id") in done)
    return [{"id": k, "title": v.get("title", ""), "status": v.get("status") or "", "url": base + k if base else "",
             "tasks": {"total": len(under.get(k, ())), "built": sum(under.get(k, ()))}, "team": [], "waits": False}
            for k, v in sorted(issues.items(), key=lambda kv: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", kv[0])])
            if "Story" in (v.get("labels") or ()) or (v.get("parentId") == feature and k in under)]

APPS = {fc_host.REX: "Rex", fc_host.HC: "Herdr"}  # the macOS app that draws each host's window

@functools.lru_cache(maxsize=None)
def seat_live(host, session):
    """Whether the session still runs in its host. One session drives many projects, so each is asked about once a call."""
    if host == fc_host.REX:
        return fc_rex.live(session)
    return fc_hc.live(session) if host == fc_host.HC else fc_herdr.herdr_manager_live(session)

def manager(proj):
    """The project's engineering manager, where the product owner answers what waits on them: the session its record names, the host
    that session sits in, whether it still runs there, and the herdr session its pane is in (`herdr`, None when the record does not
    say). None when no session has driven the project."""
    rec = fc_fleet.manager_record(proj)
    if not (session := rec.get("session")):
        return None
    host = fc_host.kind_of(session)
    name = rec.get("herdr")
    return {"session": session, "host": host, "live": bool(seat_live(host, session)), "since": rec.get("since") or "",
            "herdr": name if name and isinstance(name, str) else None}

def show_manager(proj):
    """Take the person to the project's engineering manager in whichever host it sits, and bring that host's window forward (macOS):
    a panel in one host does it for a manager in another. {"project", "session", "host", "shown", "why"}: `why` says what stopped
    it (no manager yet, its session ended, herdr, which is steered only from its own terminal) or what the host did not do."""
    m = manager(proj) or {}
    out = {"project": Path(proj).name, "session": m.get("session"), "host": m.get("host"), "shown": False, "why": ""}
    if not m:
        return {**out, "why": "no engineering manager session has driven it yet"}
    where = f"{fc_host.name(m['host'])} pane {m['session']}"
    if not m["live"]:
        return {**out, "why": f"its engineering manager's session has ended ({where})"}
    if m["host"] == fc_host.HERDR:
        return {**out, "why": f"its engineering manager sits in {where}, which only herdr's own terminal shows"}
    if m["host"] == fc_host.REX:
        session, block = fc_rex.find(m["session"])
        note = fc_rex.focus(space=session, tab=(block or {}).get("window_id"), pane=m["session"])
    else:
        note = fc_hc.focus(pane=m["session"])
    if sys.platform == "darwin":
        subprocess.run(["open", "-a", APPS[m["host"]]], capture_output=True, timeout=15, check=False)
    return {**out, "shown": True, "why": note or ""}

def map_questions(cache):
    """The open questions on the maps the last sync cached, by id (the feature's first); none when the cache holds no descriptions."""
    try:
        maps = {(cache.get("feature") or {}).get("id"): cache.get("feature"), **(cache.get("issues") or {})}
        return fc_ask.open_questions({k: v["description"] for k, v in maps.items() if v and v.get("description")})
    except (AttributeError, TypeError, ValueError):
        return {}

def asked(proj, item, questions):
    """Who raised a waiting item and what can be picked for it; neither for a damaged item, which still shows."""
    try:
        return {"by": fc_appview.asked_by(proj, item), "options": fc_appview.options(item, questions)}
    except (OSError, ValueError, KeyError, TypeError):
        return {"by": "", "options": []}

def state(repo, proj, cache, feature, base):
    """Where the project stands: the board's count, the run, the last verify with why it failed, the runs in flight, the open items
    of the waiting list as they are stored (read only: nothing is synced), its engineering manager (its host is asked whether the
    session still runs, nothing more), its stories and its cost; for the Mac app, the stage, the team, and who raised each waiting
    item with its options."""
    rows = fc_status.board(repo, proj)["rows"]
    m = fc_tasks.run_marker(proj)
    v, verify = proj / "results" / "verify.json", None
    if isinstance(vd := read(v, None), dict):
        verify = {"passed": bool(vd.get("passed")), "at": int(v.stat().st_mtime), "why": "", "stages": []}
        try:
            verify["why"] = "" if verify["passed"] else fc_status.verify_why(vd)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        try:
            verify["stages"] = fc_appview.verify_stages(proj, vd)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
    in_flight = [l.strip().removeprefix("in flight").strip() for l in fc_status.in_flight(repo, proj)]
    questions = map_questions(cache)
    try:
        items = fc_waiting.open_items(proj)
        waiting = [{**{k: i.get(k) for k in ("id", "kind", "line", "recommendation", "stops", "opened", "seen")}, **asked(proj, i, questions)}
                   for i in items]
    except (OSError, ValueError, KeyError, TypeError):
        items, waiting = [], []
    try:
        team = fc_appview.team(proj, rows, in_flight)
    except (OSError, ValueError, KeyError, TypeError):
        team = []
    run = "live" if m and fc_tasks.pid_alive(m.get("pid")) else "interrupted" if m and fc_tasks.run_ended(proj) else "none"
    by_story = stories(cache, feature, rows, base)
    try:
        parents = {k: v.get("parentId") for k, v in (cache.get("issues") or {}).items() if isinstance(v, dict)}
        by_story = fc_appview.on_stories(proj, by_story, rows, team, items, parents)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return {"board": {"total": len(rows), "built": sum(fc_status.built(r) for r in rows), "failed": [r["id"] for r in rows if r["state"] in fc_status.FAILED_STATES]},
            "run": run, "stage": fc_appview.stage(rows, run, verify, waiting, by_story, team, in_flight=in_flight), "team": team,
            "verify": verify, "in_flight": in_flight,
            "waiting": waiting, "manager": manager(proj), "stories": by_story, "cost": cost(repo, proj, rows)}

def project_view(repo, proj, live=False, full=False):
    """One project as `compose fleet --json` prints it. `issues` is every synced issue with its title, parent and Linear page, so a
    host's panel can put an agent working on a task under its story."""
    proj, cache = Path(proj), fc_tasks.linear_cache(proj)
    feature = (cache.get("feature") or {}).get("id") or read(proj / "linear.json", {}).get("feature") or ""
    tasks = cache.get("tasks") or []
    titles = {k: (v or {}).get("title", "") for k, v in (cache.get("issues") or {}).items() if isinstance(v, dict)}  # every synced issue, stories too
    titles.update({str(t.get("linear") or t.get("id")): t.get("title", "") for t in tasks})
    titles[feature] = (cache.get("feature") or {}).get("title", "")
    states = {}
    for t in tasks:
        s = t.get("linear_state") or t.get("status") or "unknown"
        states[s] = states.get(s, 0) + 1
    try:
        gh_repo = fc_repos.repo_name(repo)
    except (OSError, ValueError):
        gh_repo = ""
    stack = prs(proj, repo, gh_repo, feature, titles)
    if full:  # the whole text compose wrote for the PR, for a panel that shows it
        texts = read(proj / "pr_text.json", {})
        for p in stack:
            p["body"] = (texts.get(p["branch"]) or {}).get("body") or ""
    if live:
        known = gh_states(gh_repo, [p["number"] for p in stack])
        for p in stack:
            p.update(known.get(p["number"]) or {"state": "", "review": ""})
    base = fc_background.linear_url(repo, "X")[:-1]  # the organization's issue page, "" when the link names no project
    issues = {k: {"title": (v or {}).get("title", ""), "parent": (v or {}).get("parentId") or "", "url": base + k if base else ""}
              for k, v in (cache.get("issues") or {}).items() if isinstance(v, dict)}
    more = {**state(repo, proj, cache, feature, base), "product": fc_appview.product(repo)} if full else {}
    return {"project": proj.name, "worktree": str(repo), "repo": gh_repo, **more,
            "feature": {"id": feature, "title": titles[feature], "url": fc_background.linear_url(repo, feature) if feature else ""},
            "tasks": {"total": len(tasks), "done": sum(1 for t in tasks if fc_tasks.linear_done(t)), "states": states},
            "prs": stack, "issues": issues}

def line(p):
    """The text form of one PR: `#289 owner/repo  title  [JOB-12]  Medium  <linear page>`."""
    mark = {"low": "low", "medium": "MEDIUM", "high": "HIGH"}.get(p["risk"]["level"], "unjudged")
    state = f"  {p['state']}" if p.get("state") else ""
    return f"#{p['number']} {p['repo']}  {p['title']}  [{p['issue']}]  risk {mark}{state}  {p['linear_url'] or p['github_url']}"

def workspaces():
    """Every workspace and where its repositories are checked out on this machine (the path map `sync` keeps, minus folders that
    are gone), with the active one named: what a panel needs to show one workspace alone."""
    held = fc_repos.read_all()
    names = ["default", *[n for n in fc_config.read_config().get("workspaces", {}) if n != "default"]]
    return {"active": fc_config.WORKSPACE,
            "workspaces": [{"name": n, "repos": {r: p for r, p in sorted(held.get(n, {}).items()) if Path(p).is_dir()}} for n in names]}

REPO_SECONDS = 10  # how long one of several repositories may take before it is left out

class TookTooLong(BaseException):
    """Not an Exception, so nothing that reads a file with care takes it for a file that cannot be read."""

@contextlib.contextmanager
def budget():
    """Raises TookTooLong in the block once REPO_SECONDS are over; subprocess.run ends its child on the way out."""
    def stop(*_):
        raise TookTooLong
    before = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, REPO_SECONDS)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)

def left(asked, project, e):
    """The `left_out` entries for a project, or for the whole repository when None: one for each folder that led to it, since a
    program that asks about other folders next time knows it by any of them."""
    why = "took too long" if isinstance(e, TookTooLong) else " ".join(f"{type(e).__name__}: {e}".split())[:300]
    return [{"asked": r, "project": project, "why": why} for r in asked]

def views(a, projects, asked, left_out=None):
    """The projects of one repository as `fleet` prints them, only those the --manager sessions drive when given. `asked` is the --repo
    arguments that led to it: the first is each project's `asked`, the others its `asked_too`. A project that cannot be read raises, or
    with `left_out`, a list, is noted there."""
    managers, out = getattr(a, "manager", None), []
    for slug, (wt, proj) in sorted(projects.items()):
        try:
            if managers and fc_fleet.manager_record(proj).get("session") not in managers:
                continue  # before the project is read: one left out costs its manager.json and nothing more
            out.append({**project_view(wt, proj, getattr(a, "live", False), getattr(a, "state", False)), "asked": asked[0], "asked_too": asked[1:]})
        except (Exception, SystemExit) as e:  # whatever a damaged record raises
            if left_out is None:
                raise
            left_out += left(asked, slug, e)
    return out

def several(a):
    """(projects, left_out) of every --repo, in the order given, a repository named by several folders once. A folder in no repository
    adds nothing. What cannot be read, or a repository that takes too long, is in `left_out` and hides nothing else."""
    by_repo, out, left_out = {}, [], []
    for r in a.repos:
        try:
            with budget():
                c = fc_core.checkout(r)
        except (OSError, TookTooLong) as e:  # a folder this process may not look into
            left_out += left([r], None, e)
            continue
        if c:
            by_repo.setdefault(c.common, []).append(r)
    for asked in by_repo.values():
        damaged, missed = {}, []
        try:
            with budget():
                found = views(a, fc_core.all_projects(Path(asked[0]).resolve(), damaged), asked, missed)
        except (Exception, SystemExit, TookTooLong) as e:
            left_out += left(asked, None, e)
            continue
        out += found
        left_out += [x for slug, e in damaged.items() for x in left(asked, slug, e)] + missed
    return out, left_out

def cmd_fleet(a):
    """Print the projects of the repository, or of several (or --project's alone, or those the --manager sessions drive): the
    feature, task progress, and the stack's PRs with risk.
    With --machines, print how this Mac and the configured hosts are doing instead; with --workspaces, the workspaces and their
    repositories; with --show-manager, take the person to --project's engineering manager and print what happened (exit 1 when it
    could not be shown)."""
    if getattr(a, "machines", False):
        print(json.dumps(fc_machines.machines(), indent=2))
        return
    if getattr(a, "workspaces", False):
        print(json.dumps(workspaces(), indent=2))
        return
    many = len(getattr(a, "repos", ())) > 1
    if many and a.project:
        sys.exit("fleet --project takes one --repo")
    projects = {} if many else fc_core.all_projects(Path(a.repo).resolve())
    if a.project:
        if a.project not in projects:
            sys.exit(f"no project {a.project!r}; known: {sorted(projects)}")
        projects = {a.project: projects[a.project]}
    if getattr(a, "show_manager", False):
        if not a.project:
            sys.exit("fleet --show-manager needs the project: compose fleet --show-manager --project <slug>")
        got = show_manager(projects[a.project][1])
        print(json.dumps(got, indent=2))
        sys.exit(0 if got["shown"] else 1)
    found, left_out = several(a) if many else (views(a, projects, [a.repo]), [])
    if a.json:
        print(json.dumps({"projects": found, **({"left_out": left_out} if many else {})}, indent=2))
        return
    for x in left_out:
        print(f"fleet: left out {x['project'] or 'every project'} of {x['asked']}: {x['why']}", file=sys.stderr)
    if not found:
        print(f"no compose projects in {'these repositories' if many else 'this repository'}" + (" driven by that manager session" if getattr(a, "manager", None) else ""))
    for v in found:
        f = v["feature"]
        print(f"{v['project']}  [{f['id']}]: {f['title']}  {v['tasks']['done']}/{v['tasks']['total']} tasks done  {f['url']}".rstrip())
        for p in v["prs"]:
            print(f"  {line(p)}")
