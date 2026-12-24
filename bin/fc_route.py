"""`compose route`: each task's depth, proof labels and workflow, project policies first, Jev for the rest; recorded on the task issue
when the workspace has a Linear key, printed only without one or with COMPOSE_NO_POLICIES=1."""
import json, os, sys
from pathlib import Path

import fc_config, fc_core, fc_linear, fc_linear_cmd, fc_linearlock, fc_policy, fc_routejev, fc_routectx, fc_routerec, fc_tasks


def route_tasks(repo, proj, tasks, recalculate=False):
    """Route each task, print one line per task, record it with a Linear key. Returns ({id: route}, {id: why held})."""
    fc_linear.linear_ready()
    try:
        policies, note = fc_policy.read_policies(repo)
    except RuntimeError as e:
        return {}, {m["id"]: str(e) for m in tasks}
    cfg = fc_core.project_config(proj)
    env = {**fc_core.load_env(cfg.get("env_file", fc_config.ENV_FILE)), **os.environ}
    plain = [p for p in policies if not p["globs"]]
    issues = fc_tasks.linear_cache(proj).get("issues", {})
    routes = {}
    for m in tasks:
        state = fc_routectx.route_context(repo, proj, m, tasks, issues)
        h = fc_routectx.context_hash(repo, m, policies)
        desc = (issues.get(m.get("linear")) or {}).get("description") or ""
        rec, proofs = fc_routerec.parse_route(desc), fc_routerec.task_proofs(desc)
        if rec and proofs is not None and rec.get("context hash") == h and not recalculate and not rec["reason"].startswith("fallback"):  # a whole fallback is no answer to keep
            route = {"workflow": rec["workflow"], "depth": rec["depth"], "reason": rec["reason"], "hash": h, "proofs": proofs}
            routes[m["id"]] = route
            print(f"{m['id']} {route['depth']} {route['workflow']}  reused {route['reason']}")
            continue
        route = fc_routejev.decide(env, cfg, state, fc_policy.glob_matches(policies, m["files"]), plain, lambda: fc_routectx.dependency_context(repo, m))
        route["note"] = note
        route["hash"] = h
        route["reason"] = fc_routerec.route_reason(route, state)
        routes[m["id"]] = route
        print(f"{m['id']} {route['depth']} {route['workflow']}  {route['reason']}")
        if fc_config.LINEAR_KEY and m.get("linear") and not fc_policy.skipped():
            try:
                record_route(proj, m, fc_routerec.route_section(route))
            except Exception as e:
                fc_core.say(f"linear {m['linear']}: route not recorded ({e})")
    return routes, {}


def record_route(proj, meta, section):
    """Write the section into the task issue's description, post it as a comment, and update the sync cache.
    The description is read and written whole, so the write waits until Linear serves it back: the next writer (a planner's section write, the
    Evidence refresh, the next reroute) reads the body and writes all of it, and from the text before this write it would put the old body back."""
    read = lambda: fc_linear.linear_gql("query($id: String!) { issue(id: $id) { id description } }", {"id": meta["linear"]})["issue"]
    with fc_linearlock.issue_lock(meta["linear"]):  # another command's write to this body comes before this read or after this write is served (#616)
        issue = read()
        new = fc_routerec.with_route(issue.get("description") or "", section)
        fc_linear.linear_gql("mutation($id: String!, $in: IssueUpdateInput!) { issueUpdate(id: $id, input: $in) { success } }",
                             {"id": meta["linear"], "in": {"description": new}})
        fc_linear_cmd.await_write(lambda: read().get("description"), issue.get("description"), new)
    fc_linear.linear_comment({"id": issue["id"]}, section)
    fc_tasks.set_cached_description(proj, meta["linear"], new)


def cmd_route(a):
    """Route the project's tasks: --only NNN[,NNN], --recalculate."""
    proj = fc_core.project_dir(a)
    repo = Path(a.repo).resolve()
    tasks = fc_tasks.runnable(fc_tasks.load_tasks(proj, required=True))
    if a.only:
        ids = set(fc_core.task_ids(a.only))
        tasks = [m for m in tasks if m["id"] in ids]
    if not tasks:
        line = "no tasks on Linear under this feature carry a compose block"
        sys.exit(line + (f" with ids {a.only}" if a.only else ""))
    routes, held = route_tasks(repo, proj, tasks, a.recalculate)
    if held:
        sys.exit(f"route stopped: {next(iter(held.values()))}; nothing recorded")
