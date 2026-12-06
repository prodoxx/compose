"""Agents that run in the background (fc_fleet.background): what the host's panels show for each, and ending them, since no tab
holds one, so closing a project's tabs or its space would leave them running.

The labels name the project, the role, the workspace compose was on when it started the agent, and the Linear issue the agent works
on with its title and page, so the Herdr app's compose panel lists who is running and on what without asking Linear, and can show
one workspace's agents alone (docs/hosts.md)."""
import json, re, urllib.parse
from pathlib import Path
import fc_core, fc_config, fc_tasks, fc_herdr, fc_fleet, fc_reports

def linear_url(repo, ident):
    """The Linear page of issue `ident`: `https://linear.app/<organization>/issue/<id>`, the organization read from the project URL
    in the repo's linear.json, so no call to Linear is made. "" when the link names no project or `ident` is empty."""
    project = (fc_core.read_link(repo) or {}).get("project") or ""
    org = urllib.parse.urlsplit(project).path.strip("/").split("/")[0] if project.startswith("https://linear.app/") else ""
    return f"https://linear.app/{org}/issue/{ident}" if org and ident else ""

def agent_labels(proj, role, ident=None, title=None):
    """What a host's panel shows for an agent of the project: its project, role, the active workspace, and the Linear issue it works
    on, with that issue's title and page. Without `ident` the issue is the project's feature, as the last sync stored it."""
    proj = Path(proj)
    if not ident:
        feature = fc_tasks.linear_cache(proj).get("feature") or {}
        ident, title = feature.get("id"), feature.get("title")
        if not ident and (proj / "linear.json").exists():
            try:
                ident = json.loads((proj / "linear.json").read_text()).get("feature")
            except (OSError, ValueError):
                ident = None
    one_line = lambda t: re.sub(r"\s+", " ", t or "").strip()[:140]
    return {"project": proj.name, "worktree": str(proj.resolve().parents[1]), "workspace": fc_config.WORKSPACE, "role": role,
            "issue": ident or "", "issue_title": one_line(title), "issue_url": linear_url(proj.resolve().parents[1], ident) if ident else ""}

def show(pane):
    """Give a background agent a pane in its space so the product owner can read or answer it; the tab id, or None when the host
    has no background agents or did not place it."""
    return fc_fleet.backend().show(pane) if pane and fc_fleet.hides() else None

def background_agents(space):
    """The live agents of `space` that run with no pane."""
    return [ag for ag in fc_fleet.live_agents() if ag.get("background") and ag.get("workspace_id") == space]

TICKET = re.compile(r"\b([A-Za-z][A-Za-z0-9]*-\d+)\b")

def teammate_labels(proj, role, title):
    """What the host's panel shows for a teammate: the ticket its role or title names (a planner's `planner-job-123`, a title
    `JOB-123 ...`) with that issue's title from the last sync, else the project's feature."""
    m = TICKET.search(title or "") or TICKET.search(role or "")
    if not m:
        return agent_labels(proj, role)
    ident = m.group(1).upper()
    known = next((t for t in fc_tasks.linear_cache(proj).get("tasks") or [] if str(t.get("linear") or t.get("id") or "").upper() == ident), None)
    rest = (title or "").replace(m.group(1), "").strip(" :-")
    return agent_labels(proj, role, ident, (known or {}).get("title") or rest)

def close_background(proj, space, force=False, keep_lead=True, verb="teardown"):
    """End the project's agents that run with no pane (they sit in no tab, so closing tabs or the space leaves them running): an
    implementer or verify follower always, a teammate once its last report is `done` (or with `force`), the team lead only
    without `keep_lead`. Returns the names ended."""
    crew = {}
    for f in sorted(fc_reports.reports_dir(proj).glob("*.json")):
        try:
            c = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(c, dict) and c.get("name") and "role" in c:
            crew[c.get("agent", c["name"])] = c
    orch, ended = fc_herdr.agent_name(proj.name, "orchestrator"), []
    for ag in background_agents(space):
        name, c = ag["name"], crew.get(ag["name"])
        if keep_lead and (name == orch or (c and c["name"] == orch)):
            continue
        if c:
            last = (fc_reports.crew_reports(proj, c["name"]) or [{}])[-1]
            if last.get("state") != "done" and not force:
                print(f"{verb} left {c['name']} running in the background (last report: {last.get('state', 'nothing')})")
                continue
            fc_reports.crew_closed(proj, c["name"], verb)
        elif (ag.get("labels") or {}).get("compose.project") not in (proj.name, None) or fc_herdr.agent_id(proj.name, name) is None:
            continue  # not this project's
        fc_fleet.close_pane(ag.get("pane_id"))
        ended.append(name)
        print(f"{verb} ended {name}, which ran in the background")
    return ended
