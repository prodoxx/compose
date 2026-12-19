"""The `max_open_stacks` standing policy (#544): the factory starts no new feature while this many of the repo's stacks are submitted and not merged."""
from pathlib import Path
import fc_core, fc_factorystate, fc_fleetview, fc_repos, fc_standing

def open_stacks(repo):
    """How many projects of the repo have a stack on GitHub that is not merged or closed: its PRs as results/prs.json recorded them, their
    state asked once per project. A state gh cannot give counts as open."""
    try:
        gh_repo = fc_repos.repo_name(repo)
    except (OSError, ValueError):
        gh_repo = ""
    held = 0
    for _, proj in fc_core.all_projects(repo).values():
        numbers = list(fc_fleetview.read(Path(proj) / "results" / "prs.json", {}).values())
        known = fc_fleetview.gh_states(gh_repo, numbers) if numbers else {}
        held += bool(numbers) and any(known.get(n, {}).get("state") not in ("merged", "closed") for n in numbers)
    return held

def hold(repo, state, out):
    """True while `max_open_stacks` (workspace or config) is reached: no new feature is dispatched, and one `event factory=held` line says so
    (said again only when the count changes)."""
    limit, where = fc_standing.get("max_open_stacks")
    if not limit:
        state["said"].pop("stacks", None)
        return False
    n = open_stacks(repo)
    if n < limit:
        state["said"].pop("stacks", None)
        return False
    fc_factorystate.say_once(state, "stacks", f"event factory=held max_open_stacks={limit} open={n}  ({n} stacks are submitted and not merged, the limit in "
                             f"{where}: no new feature starts until one merges; land them, or raise max_open_stacks)", out)
    return True
