"""How the units of a project's work (a task with its tests, one groundwork commit, the learnings) are grouped into review layers."""
import json
from pathlib import Path
import fc_core


def group_units(units, budget):
    """The `learnings` unit as the first layer, alone: a feature's learnings are reviewed and land before its code. Then
    consecutive units into layers of at most `budget` counted lines, in order. A unit (a task with its tests, or one groundwork
    commit) is never split, so one bigger than the budget is a layer of its own; groundwork and a task never share a layer.
    Consecutive groundwork is the exception to the budget: its commits are the scaffold the rest builds on (an entry page, the
    route and server it loads), nothing says which depend on which, and a cut between them can leave the lower layer unbuildable,
    so a run of groundwork is one layer however long."""
    layers = [[u for u in units if u["name"] == "learnings"]]
    for u in units:
        if u["name"] == "learnings":
            continue
        if layers[-1] and layers[-1][0]["name"] != "learnings" and (layers[-1][-1]["name"] == "groundwork") == (u["name"] == "groundwork") \
                and (u["name"] == "groundwork" or sum(x["lines"] for x in layers[-1]) + u["lines"] <= budget):
            layers[-1].append(u)
        else:
            layers.append([u])
    return [l for l in layers if l]

def group_by_record(proj, units, budget, max_prs=None, landed=(), on_base=None):
    """Groups of units: each recorded layer keeps its own tasks (groundwork commits go to the layer that held groundwork, or
    groundwork above that task), and
    units no layer holds yet are grouped as usual into new layers above. `max_prs` caps the groups (None: no cap): while the
    groups outnumber it, the adjacent unrecorded pair of the same kind (both all-groundwork, or both holding tasks) with the
    fewest combined lines folds, the lower pair on a tie, else the adjacent pair of any kind with the fewest; recorded layers
    never fold, nor does the learnings layer. A `landed` layer gets no group: the units its keys hold are on the base already, except a
    groundwork or learnings unit (each shares one key across rebuilds) that `on_base` says the base lacks: it is new work and goes into a new layer.
    [(recorded branch or None, units, folded)]."""
    rec_file = Path(proj) / "layers.json"
    rec = json.loads(rec_file.read_text()) if rec_file.exists() else {}
    groups, seen = [], set()
    for b, keys in rec.items():
        held = [i for i, u in enumerate(units) if i not in seen and u.get("key", u["name"]) in keys
                and not (b in landed and u["name"] in ("groundwork", "learnings") and on_base and not on_base(u))]
        seen.update(held)
        if held and b not in landed:
            groups.append((b, [units[i] for i in held], False))
    if rec and any(u["name"] == "learnings" for i, u in enumerate(units) if i not in seen):
        fc_core.say("stack  note  the learnings layer sits on top: the stack's layers were already recorded, so no new layer goes below them")
    groups += [(None, g, False) for g in group_units([u for i, u in enumerate(units) if i not in seen], budget)]
    kind = lambda g: "groundwork" if all(u["name"] == "groundwork" for u in g[1]) else "task"
    while max_prs is not None and len(groups) > max_prs:
        pairs = [(0 if kind(a) == kind(b) else 1, sum(u["lines"] for u in a[1]) + sum(u["lines"] for u in b[1]), i)
                 for i, (a, b) in enumerate(zip(groups, groups[1:])) if a[0] is None and b[0] is None
                 and not any(u["name"] == "learnings" for u in a[1] + b[1])]
        if not pairs:
            break
        i = min(pairs)[2]
        groups[i:i + 2] = [(None, groups[i][1] + groups[i + 1][1], True)]
    return groups
