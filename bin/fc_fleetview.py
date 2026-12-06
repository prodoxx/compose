"""`compose fleet`: what a project is building and what waits for review, in one read for the product owner or a host's panel.

Everything here is read from the project's own files, never from Linear, GitHub, or the terminal host: the feature and its tasks
as the last sync stored them (results/tasks.json), the stack's PRs as `stack --submit` recorded them (results/prs.json, layers.json)
with the text compose wrote for each (pr_text.json), and the Linear pages built from the organization in the repo's linear.json.
So it answers in milliseconds and can be polled by the Herdr app's compose panel (docs/hosts.md). `--live` adds each PR's state on
GitHub (open, draft, merged, closed, and its review decision), one `gh pr list` per repository."""
import json, re, subprocess, sys
from pathlib import Path
import fc_core, fc_background, fc_repos, fc_tasks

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

def project_view(repo, proj, live=False):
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
    if live:
        known = gh_states(gh_repo, [p["number"] for p in stack])
        for p in stack:
            p.update(known.get(p["number"]) or {"state": "", "review": ""})
    base = fc_background.linear_url(repo, "X")[:-1]  # the organization's issue page, "" when the link names no project
    issues = {k: {"title": (v or {}).get("title", ""), "parent": (v or {}).get("parentId") or "", "url": base + k if base else ""}
              for k, v in (cache.get("issues") or {}).items() if isinstance(v, dict)}
    return {"project": proj.name, "worktree": str(repo), "repo": gh_repo,
            "feature": {"id": feature, "title": titles[feature], "url": fc_background.linear_url(repo, feature) if feature else ""},
            "tasks": {"total": len(tasks), "done": sum(1 for t in tasks if fc_tasks.linear_done(t)), "states": states},
            "prs": stack, "issues": issues}

def line(p):
    """The text form of one PR: `#289 owner/repo  title  [JOB-12]  Medium  <linear page>`."""
    mark = {"low": "low", "medium": "MEDIUM", "high": "HIGH"}.get(p["risk"]["level"], "unjudged")
    state = f"  {p['state']}" if p.get("state") else ""
    return f"#{p['number']} {p['repo']}  {p['title']}  [{p['issue']}]  risk {mark}{state}  {p['linear_url'] or p['github_url']}"

def cmd_fleet(a):
    """Print the projects of the repository (or --project's alone): the feature, task progress, and the stack's PRs with risk."""
    projects = fc_core.all_projects(Path(a.repo).resolve())
    if a.project:
        if a.project not in projects:
            sys.exit(f"no project {a.project!r}; known: {sorted(projects)}")
        projects = {a.project: projects[a.project]}
    views = [project_view(wt, proj, getattr(a, "live", False)) for _, (wt, proj) in sorted(projects.items())]
    if a.json:
        print(json.dumps({"projects": views}, indent=2))
        return
    if not views:
        print("no compose projects in this repository")
    for v in views:
        f = v["feature"]
        print(f"{v['project']}  [{f['id']}]: {f['title']}  {v['tasks']['done']}/{v['tasks']['total']} tasks done  {f['url']}".rstrip())
        for p in v["prs"]:
            print(f"  {line(p)}")
