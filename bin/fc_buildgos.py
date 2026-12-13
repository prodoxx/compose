"""The product owner's gos to build, one per Linear issue: what `compose decide` records and the gate (fc_buildgo) reads.
A go is for the issue it names, a story or a feature (or an epic): a go on a feature covers every story and task under it, a go on a story
covers that story and its tasks only, and an answer about one story never covers another. They live in results/build-go.json as
{issue id: {"decision", "quote", "at"}}. The first shape was one dict for the whole project ({"issue", "decision", "quote", "at"}); it reads
as a go on the project's feature, so nothing recorded then is lost.
A go also waits for the tech docs it builds on: an issue that links a tech doc nobody approved is not given a go (`tech_doc_gaps`)."""
import json, re, sys, time
import fc_core, fc_tasks, fc_change

BUILD_GO_FILE = "build-go.json"
NAMES = re.compile(r"^(?:the )?build go for ([A-Za-z][A-Za-z0-9]*-\d+)\b", re.I)  # `build go for NEB-12: ...`: the id is the issue the go is for

def feature_of(proj):
    """The Linear issue the project builds (linear.json `feature`), else the project's name."""
    try:
        return json.loads((proj / "linear.json").read_text()).get("feature") or proj.name
    except (OSError, ValueError, AttributeError):
        return proj.name

def file_gos(proj):
    """{issue id: {"decision", "quote", "at"}} for each go in results/build-go.json, {} when there is none or the file does not read.
    The old single dict reads as a go on the project's feature. Only a go with a quote counts: `record` is called by `compose decide`,
    which checks the quote."""
    try:
        raw = json.loads((proj / "results" / BUILD_GO_FILE).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    if isinstance(raw.get("quote"), str):
        raw = {feature_of(proj): raw}
    return {str(i): g for i, g in raw.items() if isinstance(g, dict) and g.get("quote")}

DECIDED_TAG = re.compile(r'\s*\((?:C\d+; )?product owner, (\d{4}-\d\d-\d\d); said: "(.*)"\)\s*$')  # what `compose decide` ends a line the product owner decided with
DECISION_ID = re.compile(r"^[\s*_`(\[]*D\d+[\s*_`)\]]*[:=.]?\s*")

def synced_gos(proj):
    """The same gos, read from the decision lines of the issues in the last sync (results/tasks.json): a project that moved without its
    results/ still has them on Linear. A line counts when it is live (not struck, so a retracted or replaced go is not revived), names the
    issue it sits on, and carries the product owner's words in its tag, so a recommendation or a ruling is never read as a go."""
    out = {}
    for iid, issue in issues_of(proj).items():
        for line in fc_change.decision_lines(issue.get("description") or ""):
            text = DECISION_ID.sub("", line)
            if (m := NAMES.match(text)) and m.group(1).upper() == iid.upper() and (tag := DECIDED_TAG.search(text)):
                out[iid] = {"decision": " ".join(text[:tag.start()].split()), "quote": tag.group(2), "at": tag.group(1)}
    return out

def build_gos(proj):
    """{issue id: {"decision", "quote", "at"}} for each go the product owner gave in their words: those in results/build-go.json, and
    those on Linear's decision lines that the file lost (a go in the file stands for its issue)."""
    return {**synced_gos(proj), **file_gos(proj)}

def record(proj, issue, text, quote):
    """Write the go for `issue` next to the others; a later go for the same issue replaces the earlier one."""
    gos = file_gos(proj)
    gos[issue] = {"decision": text, "quote": quote, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    fc_core.atomic_write(proj / "results" / BUILD_GO_FILE, json.dumps(gos, indent=2))

def wrong_name(texts, ident):
    """The first go line that does not name `ident`, the issue `compose decide` writes it on: a go is for one issue, and the line says which."""
    return next((t for t in texts if not (m := NAMES.match(t)) or m.group(1).upper() != ident.upper()), None)

def issues_of(proj):
    """{issue id: {"title", "description", "status", "parentId"?}} from the last sync, the feature included."""
    cache = fc_tasks.linear_cache(proj)
    f = cache.get("feature") or {}
    out = {i: dict(v) for i, v in (cache.get("issues") or {}).items()}
    if f.get("id"):
        out.setdefault(f["id"], {"title": f.get("title", ""), "description": f.get("description", ""), "status": "",
                                 **({"parentId": f["parentId"]} if f.get("parentId") else {})})  # the epic above it: a go there covers the feature
    return out

def chain(issues, iid, feature):
    """`iid` and the parents it sits under, nearest first, then the project's feature: every task of the project is under it, whatever the
    sync knew of its parents, and on up from the feature to the epic it sits under."""
    ids = [iid]
    for start in (None, feature):  # up from the issue, then (if it did not pass the feature) the feature and up from it
        if start and start not in ids:
            ids.append(start)
        while (p := (issues.get(ids[-1]) or {}).get("parentId")) and p not in ids:
            ids.append(p)
    return ids

def covered_by(gos, ids):
    """The issue of `ids` (a chain) a go was given on, else None."""
    return next((i for i in ids if i in gos), None)

def title_of(issues, iid):
    return (issues.get(iid) or {}).get("title") or ""

def tech_doc_approved(iid, description, said=()):
    """Whether the tech doc on `iid` has a live approval line on the issue (the readiness rule), or `said` (decisions the same message
    records) approves it."""
    want = re.compile(rf"tech doc on {re.escape(iid)} is approved", re.I)
    return any(want.search(l) for l in fc_change.decision_lines(description)) or any(want.search(t) for t in said)

def related(issues, ident, feature):
    """`ident`, what it sits under, then what sits under it (canceled issues left out): the issues whose tech docs a go on `ident` builds on."""
    under = [i for i in issues if i != ident and ident in chain(issues, i, None)[1:]
             and (issues[i].get("status") or "").lower() not in fc_tasks.CANCELED]
    return list(dict.fromkeys([*chain(issues, ident, feature), *under]))

def tech_doc_gaps(issues, ident, feature, body=None, said=()):
    """The issues related to `ident` that link a tech doc under `## Tech doc` and have no approval line. `body` is `ident`'s description as
    Linear holds it now, `said` the decisions the same message records (the product owner's words may approve `ident`'s own tech doc and
    give the go together); the others read from the last sync."""
    out = []
    for iid in related(issues, ident, feature):
        desc = body if iid == ident and body is not None else (issues.get(iid) or {}).get("description") or ""
        if fc_change.map_section(desc, "Tech doc") and not tech_doc_approved(iid, desc, said if iid == ident else ()):
            out.append(iid)
    return out

def approve_command(proj, iid):
    return f'compose decide --project {proj.name} --issue {iid} --new "the tech doc on {iid} is approved" --quote "<their words>"'

def refuse_unless_ready(proj, ident, body, news, gos):
    """Exit unless every `build go` line in `gos` names `ident`, the issue `compose decide` writes it on, and the tech docs it builds on are
    approved: `ident`'s own, the ones above it, and the ones under it. The same message may approve `ident`'s own tech doc (`news` holds
    its lines); another issue's tech doc is approved by its own decide."""
    if bad := wrong_name(gos, ident):
        sys.exit(f'not recorded: a build go is for one issue and names it: "build go for {ident}: <what they said, in short>" on {ident}; got "{bad}". '
                 f"Record the go on the story or feature you asked about (--issue <id>), one go per issue.")
    gaps = tech_doc_gaps(issues_of(proj), ident, feature_of(proj), body, news)
    if not gaps:
        return
    fix = [approve_command(proj, g) for g in gaps if g != ident]
    if ident in gaps:
        fix.insert(0, f'compose decide --project {proj.name} --issue {ident} --new "the tech doc on {ident} is approved" '
                      f'--new "build go for {ident}: <what they said, in short>" --quote "<their words>"')
    sys.exit(f"not recorded: {'; '.join(f'the tech doc on {g} is not approved' for g in gaps)}, and the go to build {ident} waits for it. "
             "Ask the product owner for the tech doc's approval and the go in one question, then record both from their one message: "
             + "; then ".join(fix) + ("; then the go again" if ident not in gaps or len(gaps) > 1 else ""))

def retract(proj, issue, text, body=None):
    """Take back the go for `issue` when `text` is the decision it was recorded from: `compose decide --retract` struck that line. `body` is
    the issue's description as it reads now: the last sync keeps the struck line live until the next one, and would give the go back."""
    gos = file_gos(proj)
    if " ".join(str(gos.get(issue, {}).get("decision", "")).split()) == text.strip():
        del gos[issue]
        fc_core.atomic_write(proj / "results" / BUILD_GO_FILE, json.dumps(gos, indent=2))
    if body is not None and issue in synced_gos(proj):
        try:
            fc_tasks.set_cached_description(proj, issue, body)
        except (OSError, ValueError, KeyError):
            pass
