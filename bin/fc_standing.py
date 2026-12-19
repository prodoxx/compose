"""Standing permissions and review policy (#544): `push_stack`, `force_push_stack`, `pr_ready`, `submit_after_verify`, `land` and
`max_open_stacks`, set in a project's verify.json, a workspace (`workspaces.<name>` in ~/.compose/config.json) or the config's top level, the
most specific winning. Read from those files on every action, never held in memory, so a compaction or a new session cannot lose one."""
import json
from pathlib import Path
import fc_config, fc_core

# What an unset key means. pr_ready is on because `gh stack submit --open` has always been compose's way: `pr_ready: false` is the opt-out to drafts.
DEFAULTS = {"push_stack": False, "force_push_stack": False, "pr_ready": True, "submit_after_verify": False, "land": "off", "max_open_stacks": None}

def levels(proj):
    """[(where, settings)] most specific first: the project's verify.json (its older `force_push` reads as `force_push_stack`), the active
    workspace's entry, the config's top level. A file that does not read is an empty level."""
    try:
        own = json.loads((Path(proj) / "verify.json").read_text()) if proj else {}
    except (OSError, ValueError):
        own = {}
    own = own if isinstance(own, dict) else {}
    if "force_push" in own and "force_push_stack" not in own:
        own = {**own, "force_push_stack": own["force_push"]}
    try:
        cfg = fc_config.read_config()
    except (OSError, ValueError):
        cfg = {}
    cfg = cfg if isinstance(cfg, dict) else {}
    name = cfg.get("workspace") or "default"
    ws = (cfg.get("workspaces") or {}).get(name) if name != "default" else None
    return [("project verify.json", own), *([(f"workspace {name}", ws)] if isinstance(ws, dict) else []), ("config top level", cfg)]

def get(key, proj=None):
    """(value, where it came from) for a standing-policy key. A value that is not one of the key's (a typo) is the key's default, never
    the next level's, so a typo never pushes; `where` then says so. `land` comes back as "off", "low" or "low,medium"."""
    for where, block in levels(proj):
        if key in block:
            v = block[key]
            if why := fc_core.standing_problem(key, v):
                return DEFAULTS[key], f"{where}: {key} {why}, ignored"
            return (v.replace(" ", "") if key == "land" else v), where
    return DEFAULTS[key], "default"

def on(key, proj=None):
    return get(key, proj)[0] is True

def declined(key, proj=None):
    """The key is set to false somewhere: an explicit no, which a broader go (`force_push_stack` for `submit_after_verify`) does not override."""
    v, where = get(key, proj)
    return v is False and where != "default"

def land_levels(proj=None):
    """The risk levels `land` merges without asking: {} when it is off."""
    return set(get("land", proj)[0].split(",")) - {"off"}

def pushes_stack(proj=None):
    """The standing go to push a verified stack: `push_stack`, or `force_push_stack` (it covers the plain push too), unless
    `submit_after_verify` is set to false."""
    return (on("push_stack", proj) or on("force_push_stack", proj)) and not declined("submit_after_verify", proj)

def lines(proj=None):
    """The policies in force and where each came from, for `compose status`, `watch --now` and the manager's first message: one line per key that is set
    (a default is not listed), the last land by policy, and a line that says so when none is set."""
    out = []
    for key in fc_core.STANDING_KEYS:
        v, where = get(key, proj)
        if where != "default":
            out.append(f"{key}: {'none' if v is None else str(v).lower() if isinstance(v, bool) else v} ({where})")
    try:
        done = json.loads((Path(proj) / "results" / "land-policy.json").read_text()) if proj else {}
    except (OSError, ValueError):
        done = {}
    if done.get("at"):
        out.append(f"last landed by the land policy ({done.get('land')}): {done['at']}")
    return out or ["none set: a push, a force push and a land each wait for your go (set them in verify.json, a workspace or the config, docs/config.md)"]

def event(proj):
    """`watch --now`'s line (a list, empty when no policy is set): what is in force, for the manager's first read of the project."""
    found = [l for l in lines(proj) if not l.startswith("none set")]
    return ["event standing_policies " + "; ".join(found) + "  (the product owner's standing go, read from config on every action: never ask for what it allows)"] if found else []
