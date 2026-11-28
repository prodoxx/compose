"""Spend per tier, in real dollars and in Claude Code's reference dollars at list prices."""
import json

import fc_cost, fc_tiers


def spend(proj):
    """{tier: {"real": real dollars, "ref": reference dollars, "unpriced": a call had no price}} for every tier, then "other" for what a
    model on no tier spent, only when it spent anything: a model off the tiers is shown, never dropped."""
    out = {t: {"real": 0.0, "ref": 0.0, "unpriced": False} for t in fc_tiers.ORDER}

    def cell(model):
        return out.setdefault(fc_tiers.tier_of(model) or "other", {"real": 0.0, "ref": 0.0, "unpriced": False})
    for r in fc_cost.rows(proj):
        if r["role"] == "run" or r["input"] is None:
            continue
        c, p = cell(r["model"]), fc_cost.priced(r)
        if p is None:
            c["unpriced"] = True
        else:
            c["real"] += p[0]
            c["ref"] += p[1]
    res = proj / "results"
    for f in sorted(res.glob("[0-9][0-9][0-9].json")) if res.is_dir() else []:
        r = json.loads(f.read_text())
        model = r.get("model") or ""  # a blocked task's result has no model
        if model:
            c = cell(model)
            c["real"] += r.get("cost") or 0.0
            if r.get("reference_cost") is not None:
                c["ref"] += r["reference_cost"]
            elif model.startswith("claude"):
                c["unpriced"] = True
    return {t: c for t, c in out.items() if t in fc_tiers.ORDER or c["real"] or c["ref"] or c["unpriced"]}

def lines(proj, limit=None):
    s = spend(proj)
    if not any(c["real"] or c["ref"] or c["unpriced"] for c in s.values()):
        return []
    out = [f"  {'tier spend':12} {'real $':>9} {'ref $':>9}"]
    for t, c in s.items():
        out.append(f"  {t:12} {c['real']:>9.4f} {c['ref']:>9.4f}" + ("+?" if c["unpriced"] else "")
                   + (f"  limit {limit:.2f}" if t == "frontier" and limit is not None else ""))
    return out

def frontier(proj):
    s = spend(proj)
    return s["frontier"]["real"] + s["frontier"]["ref"]
