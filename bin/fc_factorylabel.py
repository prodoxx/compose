"""The turn of a factory that builds by label: `factory.labels` in the active workspace's config (sections/0t.md)."""
import fc_config, fc_delivery, fc_load, fc_plan, fc_tasks, fc_factorystate, fc_factoryturn, fc_openstacks

def settle(repo, tickets, state, out):
    """fc_factoryturn._settle for a factory that builds by label. A ticket that is finished, canceled or lost its label is dropped. A verified one keeps
    its record, so its project still needs no build go while its team lead fixes what the reviewers found, but gives its place up."""
    leads = False  # not asked yet
    for ident, rec in list(state["dispatched"].items()):
        found = tickets.get(ident)
        if found is None:
            out.append(f"event factory=dropped story={ident}  (it is finished, canceled, or no longer carries a factory label)")
        elif rec.get("verified"):
            continue
        elif fc_factoryturn.story_verified(repo, rec):
            rec["verified"] = True
            out.append(f"event factory=verified story={ident} project={rec.get('project')}  (verified: its team lead opens its pull requests ready "
                       "and answers the AI reviewers until they are green (sections/0t.md); it no longer takes a place)")
            continue
        else:
            leads = fc_factoryturn.leads_or_none(repo) if leads is False else leads
            if leads is None or rec.get("project") in leads:
                continue
            if found["state"].lower() in fc_factoryturn.OPEN:
                out.append(f"event factory=lead-lost story={ident} project={rec.get('project')}  (its team lead is gone: the story goes back in the queue)")
            else:
                out.append(f"event factory=lead-lost story={ident} project={rec.get('project')} state={found['state'].replace(' ', '-')}  "
                           "(its team lead is gone and the story is not in Todo: start its lead again or move the story back to Todo)")
        del state["dispatched"][ident]

def turn(repo, state, labels, now, stopping, saved, out):
    """A turn of a factory that builds by label (`factory.labels`): every unfinished ticket of the project that carries one of the labels is
    built as its own project by its own team lead, oldest or newest first by `factory.order`, as many at once as the pace allows. The PRD, the delivery plan, the
    readiness judge and the planning offers have no say: the label is the product owner's go."""
    said = state["said"]
    state["turns"] += 1
    try:
        tickets = {i: t for i, t in fc_delivery.labelled(repo, labels).items() if not fc_tasks.TASK_BLOCK.search(t["description"])}  # a task is built with its ticket
        settle(repo, tickets, state, out)
    except (SystemExit, RuntimeError, OSError, ValueError, KeyError) as ex:
        fc_factorystate.say_once(state, "turn-failed", fc_factorystate.turn_failed(str(ex)), out)
        return
    said.pop("turn-failed", None)
    if "herdr" in said and fc_factoryturn.leads_or_none(repo) is not None:
        said.pop("herdr")
    plan = {"tracks": [], "features": {i: {**t, "stories": [t]} for i, t in tickets.items()}}  # each ticket as its own feature, for dispatch
    fc_factoryturn._expire(plan, state)
    building = sum(not r.get("verified") for r in state["dispatched"].values())
    free = 0 if fc_load.held() or fc_openstacks.hold(repo, state, out) else max(0, fc_factorystate.pace(state)["cap"] - building)
    picks = [({"id": i, "feature": i}, fc_factoryturn.TICKET) for i in sorted(tickets, key=fc_plan.issue_num, reverse=fc_config.FACTORY["order"] == "newest")
             if tickets[i]["state"].lower() in fc_factoryturn.OPEN and i not in state["dispatched"] and not fc_factoryturn.backed_off(state, i)][:free]
    fc_factoryturn._dispatch_all(repo, plan, picks, state, now, stopping, saved, out)

fc_factoryturn.BY_LABEL[:] = [turn]
