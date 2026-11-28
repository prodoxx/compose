import json
from pathlib import Path

import fc_config, fc_core, fc_sessions

FIELDS = ("turns", "input", "cache_created", "cache_read", "output")


def ref_dollars(model, input, cache_created, cache_read, output):
    """The list price of one call in dollars: (input, output) or (input, output, cache write, cache read) per million
    tokens, a two-number price charging cache tokens at its input price; None when the model has no price."""
    price = fc_config.PRICES.get(model) or fc_config.PRICES.get("claude:" + model)
    if price is None:
        return None
    if len(price) == 2:
        return ((input + cache_created + cache_read) * price[0] + output * price[1]) / 1e6
    return (input * price[0] + output * price[1] + cache_created * price[2] + cache_read * price[3]) / 1e6


def rows(proj: Path, runs=()) -> list[dict]:
    """The teammate sessions, then the run providers. `runs` are the project's run-end lines of the run history: when there are
    any, the providers total every run (run-cost.json holds only the latest); else run-cost.json is read."""
    proj = Path(proj)
    out = []
    crew = proj / "results" / "crew"
    records = []
    for f in sorted(crew.glob("*.json")) if crew.is_dir() else []:
        try:
            c = json.loads(f.read_text())
        except ValueError:
            continue
        if isinstance(c, dict) and "role" in c:
            records.append(c)
    records.sort(key=lambda c: c.get("started_at", ""))
    for c in records:
        row = {"name": c["name"], "role": c["role"], "model": c.get("model", ""),
               **dict.fromkeys(FIELDS, None), "note": "no session log"}
        brief = crew / (c["name"] + ".brief.md")
        log = fc_sessions.find_session(c.get("cwd"), c["started_at"], brief)
        if log:
            u = fc_sessions.usage(log)
            row.update({k: u[k] for k in FIELDS})
            row["model"] = u["model"] or row["model"]
            row["note"] = ""
        out.append(row)
    if runs:
        total_by = {}
        for r in runs:
            for name, v in (r.get("providers") or {}).items():
                t = total_by.setdefault(name, {"calls": 0, "tokens_in": 0, "tokens_out": 0, "runs": 0})
                t["runs"] += 1
                for k in ("calls", "tokens_in", "tokens_out"):
                    t[k] += v.get(k) or 0
        for name, v in sorted(total_by.items()):
            out.append({"name": name, "role": "run", "model": "", "turns": v["calls"], "input": v["tokens_in"], "cache_created": 0,
                        "cache_read": 0, "output": v["tokens_out"], "note": f"{v['runs']} runs"})
    rc = proj / "results" / "run-cost.json"
    if rc.exists() and not runs:
        try:
            run = json.loads(rc.read_text())
        except ValueError:
            run = {}
        for name, v in sorted(run.items()):
            if name == "total" or not isinstance(v, dict):
                continue
            out.append({"name": name, "role": "run", "model": "", "turns": v.get("calls"),
                        "input": v.get("tokens_in"), "cache_created": 0, "cache_read": 0,
                        "output": v.get("tokens_out"), "note": ""})
    return out


def priced(r):
    """(real, list) dollars of a teammate row: a Claude Code model's are list dollars, any other model's real ones. None when its
    session's model has no price; (0, 0) for a run provider or a teammate with no session."""
    if r["role"] == "run" or r["input"] is None:
        return (0.0, 0.0)
    d = ref_dollars(r["model"], r["input"], r["cache_created"], r["cache_read"], r["output"])
    return None if d is None else (0.0, d) if r["model"].startswith("claude") else (d, 0.0)


def total(rows) -> dict:
    t = {k: sum(r[k] or 0 for r in rows) for k in FIELDS}
    t["teammates"] = sum(1 for r in rows if r["role"] != "run")
    return t


def money(rows):
    """The teammates' dollars for a person to read (`~$` list prices, `$` real), `+?` when a model has no price."""
    ps = [priced(r) for r in rows]
    return fc_core.money(sum(p[0] for p in ps if p), sum(p[1] for p in ps if p)) + ("+?" if None in ps else "")


def render(rows) -> str:
    if not rows:
        return "cost  none"
    head = {"name": "name", "role": "role", "model": "model", "turns": "turns", "input": "input",
            "cache_created": "cache created", "cache_read": "cache read", "output": "output", "dollars": "dollars", "note": "note"}
    t = total(rows)
    tot = {"name": "total", "role": "", "model": "", "note": "", **t, "dollars": money(rows)}
    cells = [{k: fmt(r[k]) for k in head if k != "dollars"} | {"dollars": cell(r)} for r in rows] + [{k: fmt(tot[k]) for k in head}]
    w = {k: max(len(head[k]), *(len(c[k]) for c in cells)) for k in head}
    return "\n".join("  ".join(c[k].ljust(w[k]) for k in head).rstrip() for c in [head, *cells])


def cell(r):
    """A row's dollars: `~$` list price, `$` real dollars, `?` when its model has no price, `-` for a run provider or a teammate with no session."""
    p = priced(r)
    return "?" if p is None else "-" if r["role"] == "run" or r["input"] is None else fc_core.money(*p)


def fmt(v):
    if v is None:
        return "-"
    return str(v)
