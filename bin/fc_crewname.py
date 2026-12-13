"""`crew start`'s check that nothing of the teammate's name is in the way."""
import json, sys
from pathlib import Path
import fc_fleet, fc_reports, fc_blocks

def free_name(proj, rec, name, role, live, space):
    """`crew start`'s check that nothing of the teammate's name is in the way, by the lookup `list` and `stop` read (fc_blocks.teammate_blocks).
    An idle block (idle or done) is not running: it is closed, the record's own only once the teammate reported done, so what a person
    was saying there is never lost. Any other is refused, a stranger's named by block, space and status. `live` without the closed."""
    slug = Path(proj).name
    c = json.loads(rec.read_text()) if rec.exists() else {"name": name}
    last = (fc_reports.crew_reports(proj, name) or [{}])[-1]
    mine, others = fc_blocks.teammate_blocks(c, live, space)
    for ag in ([mine] if mine else []) + others:
        if ag.get("agent_status") in ("idle", "done") and (ag is not mine or last.get("state") == "done"):
            print(f"closing {name}'s earlier block, {fc_blocks.block_text(ag)}: it is not running")
            fc_fleet.close_agent(ag)
            live = [x for x in live if x is not ag]
        elif ag is mine:
            sys.exit(f"{name} is already running; steer it with: compose crew prompt --project {slug} --role {role} \"...\"")
        else:
            sys.exit(f"{name} is held by a block that is not this record's teammate (its record names {c.get('space')}): {fc_blocks.block_text(ag)}; "
                     f"close it with `compose crew stop --project {slug} --role {role} --force` or in the host, then start again")
    return live

def stop_check(proj, c, name, role, force, agents):
    """Whether teammate record `c` is gone by the lookup `list` reads (fc_fleet.tab_closed): a teammate it shows ended has no session left
    to lose. Exits when it is still there and has not reported done, unless forced: closing mid-conversation loses what the product owner was saying."""
    last = (fc_reports.crew_reports(proj, name) or [{}])[-1]
    gone = fc_fleet.tab_closed(c, agents)
    if last.get("state") != "done" and not gone and not force:
        sys.exit(f"{name} has not reported done (last: {last.get('state', 'nothing')} {last.get('message', '')!r}); "
                 f"read it with `compose crew read --project {Path(proj).name} --role {role} --lines 60`, or pass --force to close it anyway")
    return gone

def close_holders(proj, c, agents, force):
    """With --force, the blocks of the teammate's name that are not the record's (an earlier run's, a copied record's) close too: the product owner's say-so."""
    if force and agents:
        for ag in fc_blocks.teammate_blocks(c, agents, fc_fleet.project_space(proj))[1]:
            print(f"closing {fc_blocks.block_text(ag)}")
            fc_fleet.close_agent(ag)
