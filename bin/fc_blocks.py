"""Which live blocks of the host hold a teammate's name: the one lookup `crew start`, `crew list`, `crew stop` and fc_fleet.tab_closed share."""

def teammate_blocks(c, agents, space=None):
    """The one lookup of whether teammate record `c` is running, for `crew start`, `crew list`, `crew stop` and tab_closed over the host's
    `agents`: (mine, others). `mine` is the agent of the record's name in the record's own space (None: the record's tab is gone, whatever
    its last report says). `others` are agents of the teammate's name in `space` (the project's, when given) that are not `mine`: a
    block of an earlier run, or of a record copied from another machine. They are not the record's teammate, but they hold the name."""
    mine = next((ag for ag in agents if ag.get("name") == c.get("agent", c["name"]) and ag.get("workspace_id") == c.get("space")), None)
    return mine, [ag for ag in agents if space and ag.get("name") == c["name"] and ag.get("workspace_id") == space and ag is not mine]

def block_text(ag):
    return f"{ag.get('pane_id')} in {ag.get('workspace_id')}, status {ag.get('agent_status')}"
