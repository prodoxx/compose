"""The clauses of a product owner decision, traced to the acceptance criteria that cover them (#576). A decision recorded on an issue with work
under it gets a line under `## Decision clauses` (`compose decide` writes it); the planner replaces it with one line per clause, each naming
the criterion that builds it: `- D5.1: one batch answers every field - covered by: ENG-2 AC3`. spec-check fails a clause with none, a
decision that says to follow a prototype with no criterion naming it, and a brief that keeps the existing code a decision replaces."""
import re
import fc_ac, fc_change, fc_plan, fc_tasks

HEAD = "Decision clauses"
STUB = "- {id}: {text} - covered by: none"
CLAUSE = re.compile(r"(D\d+(?:\.\d+)?)\s*[:.]\s*(.*)")
COVERED = re.compile(r"(?i)\bcovered by\b:?")
REF = re.compile(r"(?:\b([A-Z][A-Z0-9]*-\d+)\s+)?\bAC\s?(\d+)")
# A decision that says to follow, port or match a prototype: the prototype's behavior is then the requirement.
PROTOTYPE = re.compile(r"(?i)\b(?:follow|port|match|mirror|replicat|reus|cop[yi]|same as|based on|as in)\w*\b[^.;\n]{0,80}\bprototype\b|\bprototype\b[^.;\n]{0,60}\b(?:is|as) the (?:spec|reference|source of truth)\b")
KEEPS = re.compile(r"(?i)\b(?:keep|keeps|retain|preserve|leave|reuse|stay with)\b[^.\n]{0,25}\b(?:existing|current|old)\b[^.\n]{0,40}")
APPROVED = re.compile(r"Departure approved:\s*(D\d+)")

def add_stubs(body, owed):
    """The map with one `covered by: none` line per (decision id, text) of `owed` under `## Decision clauses`, which the planner replaces with the decision's clauses."""
    old = fc_change.map_section(body, HEAD)
    lines = [STUB.format(id=i, text=" ".join(t.split())[:300]) for i, t in owed]
    return fc_plan.replace_section(body, f"## {HEAD}", "\n".join(([old] if old else []) + lines))

def parse(desc):
    """[(clause id, clause text, [(issue id or "", AC number)])] of the map's `## Decision clauses`; a struck-through line is no clause."""
    out = []
    for line in fc_change.map_section(desc, HEAD).splitlines():
        m = fc_change.LIST_ITEM.match(line)
        c = CLAUSE.match(m.group(1)) if m and "~~" not in m.group(1) else None
        if c:
            clause, by = (COVERED.split(c.group(2), 1) + [""])[:2]
            out.append((c.group(1), clause.strip(" -;,"), [(s, int(n)) for s, n in REF.findall(by)]))
    return out

def gaps(desc, owner, issues):
    """The spec-check lines for the clauses `desc` (the map of issue `owner`) lists: a clause that names no criterion, or one the story it names does not have.
    `issues` are the feature's issues ({id, description}); a ref with no issue id means `owner`."""
    stories = {i["id"]: i.get("description") or "" for i in issues}
    stories[owner] = desc  # A feature is not among its own child issues.
    out = []
    for cid, clause, refs in parse(desc):
        if not refs:
            out.append(f"decision clause {cid} ({clause[:70]}) has no acceptance criterion: list the decision's clauses under `## {HEAD}`, one line each, "
                       f"and name the criterion that builds it with `covered by: <story id> AC<n>` (cut a criterion and a task when none does)")
        out += [f"decision clause {cid} names {sid or owner} AC{n}, which does not exist" for sid, n in refs
                if n not in {k for k, _ in fc_ac.numbered(stories.get(sid or owner, ""))}]
    return out

def prototype_decisions(desc):
    """[(id, line)] of the live Decisions so far lines that say to follow a prototype."""
    return [(m.group(1), l) for l in fc_change.decision_lines(desc) if PROTOTYPE.search(l) and (m := CLAUSE.match(l.lstrip("*_`([ ")))]

def prototype_gaps(desc, stories):
    """The spec-check lines for the feature `desc`: a decision to follow a prototype that no story criterion names, so verify has nothing to compare the built behavior with.
    `stories` are the descriptions of its open stories; none yet is no gap (nothing is cut)."""
    crit = [c for s in stories for c in fc_tasks.parse_criteria(s)]
    return [f"{i} says to follow a prototype and no story's acceptance criterion names it: add a criterion that states the built behavior is the prototype's "
            "(its file or function, and what it does for the same input), so verify compares the two" for i, _ in prototype_decisions(desc)
            if crit and not any(re.search(r"(?i)prototype", c) for c in crit)]

def departure(desc, brief):
    """The spec-check line for a task brief that keeps existing code ("keep the existing batch") while a decision of the feature `desc` says to follow a prototype:
    a departure the product owner has not settled. It goes up as a question, unless the brief names the confirmed decision that allows it: `Departure approved: D<n>`."""
    protos, kept = prototype_decisions(desc), KEEPS.search(brief)
    if not protos or not kept:
        return []
    ok = {m.group(1) for l in fc_change.decision_lines(desc) if "(product owner," in l and (m := CLAUSE.match(l.lstrip("*_`([ ")))}
    if any(a in ok for a in APPROVED.findall(brief)):
        return []
    return [f"the brief says \"{' '.join(kept.group(0).split())[:70]}\" while {protos[0][0]} says to follow the prototype: a departure from a decision is the product owner's call, "
            "so raise it as a question (`needs-user`), or follow the prototype; `Departure approved: D<n>` names the confirmed decision that allows it"]
