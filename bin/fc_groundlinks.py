"""Planning grounding's connections and findings: how the kept tickets, PRs, branches and decisions relate, and which tickets are stale or which work collides.
Items are fc_groundfilter's dicts; an issue may also carry `parent` (the parent issue id) and `relations` ({linked id: Linear relation type}, default "related").
Edge: {from, to, why} with why names | relation:<type> | files | replaces | covers | collides.
Finding: {kind: stale|conflict, subject, evidence, links, recommendation}."""
import re
from datetime import datetime, timezone
import fc_groundfilter as gf

def _is_work(i): return i["kind"] in ("pr", "branch")

def _open_work(i): return i.get("state_type") in ("open", "unmerged") and _is_work(i)

def _open_issue(i): return i["kind"] == "issue" and i.get("state_type") not in ("completed", "canceled")

def _named_issues(item, issues):
    """The issue ids a PR or branch names in its title, body or branch name, or lists in its links."""
    blob = f"{item.get('title') or ''} {item.get('text') or ''} {item['id']}"
    return [i["id"] for i in issues if i["id"] in (item.get("links") or []) or re.search(rf"(?<![A-Za-z0-9]){re.escape(i['id'])}(?!\d)", blob, re.I)]

def _shared(a, b): return sorted(set(a.get("files") or []) & set(b.get("files") or []))

def _replaced(items):
    """(replacing item, item holding the struck line, the struck line): a live decision of one item names a struck decision of another.
    shortcut: an id such as D1 matches across items, since struck_named reads it that way; the conflict check below needs the whole line to match too."""
    docs = [i for i in items if i["kind"] in ("issue", "doc")]
    return [(x, y, s) for x in docs for y in docs if x is not y for s in gf.struck_named(y.get("text") or "", gf.live_decisions(x.get("text") or ""))]

def _collides(a, b, named):
    ia, ib = set(named.get(a["id"], ())), set(named.get(b["id"], ()))
    return _open_work(a) and _open_work(b) and ia and ib and ia.isdisjoint(ib) and bool(_shared(a, b))

def connect(items):
    edges, seen = [], set()
    def add(a, b, why):
        key = (frozenset((a, b)), why)
        if a != b and key not in seen:
            seen.add(key)
            edges.append({"from": a, "to": b, "why": why})
    ids = {i["id"] for i in items}
    issues = [i for i in items if i["kind"] == "issue"]
    named = {w["id"]: _named_issues(w, issues) for w in items if _is_work(w)}
    for w in items:
        for n in named.get(w["id"], ()): add(n, w["id"], "names")
        if _is_work(w): continue
        rel = {l: "related" for l in w.get("links") or []}
        if w.get("parent"): rel[w["parent"]] = "parent"
        rel.update(w.get("relations") or {})
        for l, t in rel.items():
            if l in ids: add(w["id"], l, f"relation:{t}")
    for n, a in enumerate(items):
        for b in items[n + 1:]:
            if _collides(a, b, named): add(a["id"], b["id"], "collides")
            elif _shared(a, b): add(a["id"], b["id"], "files")
    for x, y, _ in _replaced(items): add(x["id"], y["id"], "replaces")
    for p in (i for i in items if i["kind"] == "pr" and i.get("state_type") == "merged"):
        for i in issues:
            if _open_issue(i) and (i["id"] in named[p["id"]] or (i.get("files") and set(i["files"]) <= set(p.get("files") or []))): add(p["id"], i["id"], "covers")
    return edges

def _age_days(item, now):
    try: t = datetime.fromisoformat((item.get("updated_at") or "").replace("Z", "+00:00"))
    except ValueError: return 0
    return (now - (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()) / 86400

def findings(items, edges, now, stale_days=14):
    by_id = {i["id"]: i for i in items}
    def finding(kind, subject, evidence, ids, rec):
        return {"kind": kind, "subject": subject, "evidence": evidence, "recommendation": rec,
                "links": list(dict.fromkeys(by_id[i]["url"] for i in ids if i in by_id and by_id[i].get("url")))}
    out = []
    for i in (i for i in items if _open_issue(i)):
        ev, ids, rec = [], [i["id"]], ""
        for e in (e for e in edges if e["why"] == "covers" and e["to"] == i["id"]):
            ev.append(f"{e['from']} merged"); ids.append(e["from"])
            rec = rec or f"Cancel {i['id']}: {e['from']} already merged the work it asks for, unless some of it is still open."
        p = by_id.get(i.get("parent") or "")
        if p and p.get("state_type") == "canceled":
            ev.append(f"parent {p['id']} is canceled"); ids.append(p["id"])
            rec = rec or f"Cancel {i['id']} or move it under a live parent: its parent {p['id']} is canceled."
        touched = any(i["id"] in (e["from"], e["to"]) and _is_work(by_id.get(e["to"] if e["from"] == i["id"] else e["from"], {"kind": ""})) for e in edges)
        if (i.get("state") == "In Progress" or i.get("state_type") == "started") and not touched and _age_days(i, now) >= stale_days:
            ev.append(f"In Progress, no update for {int(_age_days(i, now))} days, no PR or branch"); rec = rec or f"Ask the owner whether {i['id']} is still being worked on; move it back to Todo or cancel it if not."
        if ev: out.append(finding("stale", i["id"], ev, ids, rec))
    named = {w["id"]: _named_issues(w, [i for i in items if i["kind"] == "issue"]) for w in items if _is_work(w)}
    for n, a in enumerate(items):
        for b in items[n + 1:]:
            if _collides(a, b, named):
                f = ", ".join(_shared(a, b))
                out.append(finding("conflict", f"{a['id']} and {b['id']}", [f"{a['id']} {a['state_type']}, changes {f}", f"{b['id']} {b['state_type']}, changes {f}"], [a["id"], b["id"]],
                                   f"Decide which of {', '.join(named[a['id']])} and {', '.join(named[b['id']])} lands first, or merge the two pieces of work."))
    for x, y, s in _replaced(items):
        for z in (z for z in items if z["kind"] in ("issue", "doc") and z is not x and s in gf.live_decisions(z.get("text") or "")):
            out.append(finding("conflict", s, [f"{x['id']} has a live decision that replaces it", f"{z['id']} still lists it as live"], [x["id"], y["id"], z["id"]],
                               f"Strike the line on {z['id']} or reopen the decision {x['id']} replaced."))
    return out
