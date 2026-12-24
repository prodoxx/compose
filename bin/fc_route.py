"""`compose route`: each task's depth, proof labels and workflow, project policies first, Jev for the rest, then each story criterion `hand` or
`auto`; recorded on the issues when the workspace has a Linear key, printed only without one or with COMPOSE_NO_POLICIES=1."""
import json, os, sys
from pathlib import Path

import fc_ac, fc_config, fc_core, fc_linear, fc_linear_cmd, fc_linearlock, fc_policy, fc_routejev, fc_routectx, fc_routerec, fc_tasks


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
    if fc_config.LINEAR_KEY and not fc_policy.skipped():
        label_stories(proj, env, cfg, issues, {(issues.get(m.get("linear")) or {}).get("parentId") for m in tasks}, recalculate)
    return routes, {}


def label_stories(proj, env, cfg, issues, routed, recalculate):
    """Label the criteria of each story in `routed` whose `## Proof` section is not current, or of each one with `recalculate`, and record the labels."""
    for sid, story, _ in fc_ac.stories(issues):
        if sid not in routed or (fc_routerec.proof_current(story["description"]) and not recalculate):
            continue
        numbers, texts = zip(*fc_ac.numbered(story["description"]))
        said, fallback = fc_routejev.story_labels(env, cfg, list(texts), cfg.get("e2e_browser", True))
        labels = dict(zip(numbers, said))
        print(f"story {sid} " + ", ".join(f"AC{n} {label}" for n, label in labels.items()))
        try:
            _, new = write_description(sid, lambda desc: fc_routerec.with_proof(desc, labels, fallback))
            fc_tasks.set_cached_description(proj, sid, new)
        except Exception as e:  # noqa: BLE001
            fc_core.say(f"linear {sid}: proof labels not recorded ({e})")


def write_description(ident, change):
    """Write `change(description)` as the issue's description; returns (the issue's Linear id, the new description).
    The description is read and written whole, so the write waits until Linear serves it back: the next writer (a planner's section write, the
    Evidence refresh, the next reroute) reads the body and writes all of it, and from the text before this write it would put the old body back."""
    read = lambda: fc_linear.linear_gql("query($id: String!) { issue(id: $id) { id description } }", {"id": ident})["issue"]
    with fc_linearlock.issue_lock(ident):  # another command's write to this body comes before this read or after this write is served (#616)
        issue = read()
        new = change(issue.get("description") or "")
        fc_linear.linear_gql("mutation($id: String!, $in: IssueUpdateInput!) { issueUpdate(id: $id, input: $in) { success } }",
                             {"id": ident, "in": {"description": new}})
        fc_linear_cmd.await_write(lambda: read().get("description"), issue.get("description"), new)
    return issue["id"], new


def record_route(proj, meta, section):
    """Write the section into the task issue's description, post it as a comment, and update the sync cache."""
    issue, new = write_description(meta["linear"], lambda desc: fc_routerec.with_route(desc, section))
    fc_linear.linear_comment({"id": issue}, section)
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
