"""Planning grounding's connections and findings: how the kept tickets, PRs, branches and decisions relate, and which tickets are stale or which work collides.
Items are fc_groundfilter's dicts; an issue may also carry `parent` (the parent issue id) and `relations` ({linked id: Linear relation type}, default "related").
Edge: {from, to, why} with why names | relation:<type> | files | replaces | covers | collides.
Finding: {kind: stale|conflict, subject, evidence, links, recommendation, ids}; ids are the items it rests on, the first being its subject for a stale one."""
import re
from collections import defaultdict
from datetime import datetime, timezone
import fc_groundfilter as gf

ID_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9]*-\d+")
HUB_FILES = 8  # a file more items than this share (package.json, a router) says nothing about how they relate

def _is_work(i): return i["kind"] in ("pr", "branch")

def _open_work(i): return i.get("state_type") in ("open", "unmerged") and _is_work(i)

def _open_issue(i): return i["kind"] == "issue" and i.get("state_type") not in ("completed", "canceled")

def _ts(s):
    """Epoch seconds of an ISO time, None when empty or unreadable."""
    try: t = datetime.fromisoformat((s or "").replace("Z", "+00:00"))
    except ValueError: return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()

def _named_issues(work, issue_ids):
    """The issue ids a PR or branch names in its title, body or branch name (a whole id token, any case), or lists in its links. issue_ids maps upper-case id to id."""
    blob = f"{work.get('title') or ''} {work.get('text') or ''} {work['id']}"
    found = {issue_ids[t.upper()] for t in ID_TOKEN.findall(blob) if t.upper() in issue_ids}
    return sorted(found | {l for l in work.get("links") or [] if issue_ids.get(l.upper()) == l})

def _file_pairs(items):
    """Index pairs (i, j), i < j, of items that share a file other than a hub file, found through a file index rather than by comparing every pair."""
    by_file = defaultdict(list)
    for n, i in enumerate(items):
        for f in set(i.get("files") or []): by_file[f].append(n)
    return sorted({(a, b) for ns in by_file.values() if len(ns) <= HUB_FILES for k, a in enumerate(ns) for b in ns[k + 1:]})

def _shared(a, b): return sorted(set(a.get("files") or []) & set(b.get("files") or []))

def _replaced(items, joined):
    """(replacing item, item holding the struck line): a live decision of an issue or doc names a struck decision of the same item or of
    one it is joined to (`joined`: {id: linked ids}); a bare id such as D1 means nothing across unrelated tickets."""
    docs = {i["id"]: i for i in items if i["kind"] in ("issue", "doc")}
    out = []
    for y in (y for y in docs.values() if "~~" in (y.get("text") or "")):
        for x in (docs[n] for n in [y["id"], *sorted(joined.get(y["id"], ()))] if n in docs):
            if gf.struck_named(y["text"], gf.live_decisions(x.get("text") or "")): out.append((x, y))
    return out

def connect(items):
    edges, seen, joined = [], set(), defaultdict(set)
    def add(a, b, why):
        key = (frozenset((a, b)), why)
        if (a != b or why == "replaces") and key not in seen:  # an item may replace its own struck decision
            seen.add(key)
            edges.append({"from": a, "to": b, "why": why})
    ids = {i["id"] for i in items}
    issues = [i for i in items if i["kind"] == "issue"]
    issue_ids = {i["id"].upper(): i["id"] for i in issues}
    named = {w["id"]: _named_issues(w, issue_ids) for w in items if _is_work(w)}
    for w in items:
        for n in named.get(w["id"], ()): add(n, w["id"], "names")
        if _is_work(w): continue
        rel = {l: "related" for l in w.get("links") or []}
        if w.get("parent"): rel[w["parent"]] = "parent"
        rel.update(w.get("relations") or {})
        for l, t in rel.items():
            if l in ids:
                add(w["id"], l, f"relation:{t}")
                joined[w["id"]].add(l); joined[l].add(w["id"])
    shared = _file_pairs(items)
    for a, b in shared:
        a, b = items[a], items[b]
        ia, ib = set(named.get(a["id"], ())), set(named.get(b["id"], ()))
        if _open_work(a) and _open_work(b) and ia and ib and ia.isdisjoint(ib): add(a["id"], b["id"], "collides")
        else: add(a["id"], b["id"], "files")
    for x, y in _replaced(items, joined): add(x["id"], y["id"], "replaces")
    by_id = {i["id"]: i for i in items}
    # only naming the ticket covers it: shared files stay a "files" edge, context and never a stale finding
    for p in (i for i in items if i["kind"] == "pr" and i.get("state_type") == "merged"):
        for n in named[p["id"]]:
            if _open_issue(by_id[n]): add(p["id"], n, "covers")
    return edges

def _age_days(item, now):
    t = _ts(item.get("updated_at"))
    return 0 if t is None else (now - t) / 86400

def findings(items, edges, now, stale_days=14):
    by_id = {i["id"]: i for i in items}
    adj = defaultdict(list)
    for e in edges:
        adj[e["from"]].append(e)
        adj[e["to"]].append(e)
    def finding(kind, subject, evidence, ids, rec):
        return {"kind": kind, "subject": subject, "evidence": evidence, "recommendation": rec, "ids": list(dict.fromkeys(ids)),
                "links": list(dict.fromkeys(by_id[i]["url"] for i in ids if i in by_id and by_id[i].get("url")))}
    def other(e, i): return by_id.get(e["to"] if e["from"] == i else e["from"], {"kind": ""})
    out = []
    for i in (i for i in items if _open_issue(i)):
        ev, ids, rec = [], [i["id"]], ""
        for e in (e for e in adj[i["id"]] if e["why"] == "covers" and e["to"] == i["id"]):
            ev.append(f"{e['from']} merged"); ids.append(e["from"])
            rec = rec or f"Cancel {i['id']}: {e['from']} already merged the work it asks for, unless some of it is still open."
        p = by_id.get(i.get("parent") or "")
        if p and p.get("state_type") == "canceled":
            ev.append(f"parent {p['id']} is canceled"); ids.append(p["id"])
            rec = rec or f"Cancel {i['id']} or move it under a live parent: its parent {p['id']} is canceled."
        if (i.get("state") == "In Progress" or i.get("state_type") == "started") and _age_days(i, now) >= stale_days and not any(_is_work(other(e, i["id"])) for e in adj[i["id"]]):
            ev.append(f"In Progress, no update for {int(_age_days(i, now))} days, no PR or branch")
            rec = rec or f"Ask the owner whether {i['id']} is still being worked on; move it back to Todo or cancel it if not."
        if ev: out.append(finding("stale", i["id"], ev, ids, rec))
    for e in (e for e in edges if e["why"] == "collides"):
        a, b = by_id[e["from"]], by_id[e["to"]]
        f = ", ".join(_shared(a, b))
        side = lambda w: ", ".join(x["from"] for x in adj[w["id"]] if x["why"] == "names" and x["to"] == w["id"])
        out.append(finding("conflict", f"{a['id']} and {b['id']}", [f"{a['id']} {a['state_type']}, changes {f}", f"{b['id']} {b['state_type']}, changes {f}"], [a["id"], b["id"]],
                           f"Decide which of {side(a) or a['id']} and {side(b) or b['id']} lands first, or merge the two pieces of work."))
    replaces = [e for e in edges if e["why"] == "replaces"]
    if replaces:
        live = defaultdict(list)
        for i in items:
            if i["kind"] in ("issue", "doc"):
                for l in gf.live_decisions(i.get("text") or ""): live[l.strip()].append(i["id"])
        for e in replaces:
            x, y = by_id[e["from"]], by_id[e["to"]]
            for s in gf.struck_named(y.get("text") or "", gf.live_decisions(x.get("text") or "")):
                for z in (z for z in live.get(s, ()) if z != x["id"]):
                    out.append(finding("conflict", s, [f"{x['id']} has a live decision that replaces it", f"{z} still lists it as live"], [x["id"], y["id"], z],
                                       f"Strike the line on {z} or reopen the decision {x['id']} replaced."))
    return out
