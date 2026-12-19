"""The project's open questions, on one page (`compose decisions`), and the one way a decision is recorded (`compose decide`):
with the product owner's words attached, as an unconfirmed recommendation while away or yolo is on, or as compose's own ruling
on an easily reversible decision (`--ruling`), posture or not."""
import json, re, sys, time
import fc_core, fc_tasks, fc_linear, fc_linear_cmd, fc_linearlock, fc_layout, fc_plan, fc_herdr, fc_fleet, fc_change, fc_stale, fc_buildgos, fc_ask, fc_waiting, fc_clauses


# ---------- the map's two decision sections ----------
OPEN, DECIDED = "Not yet specified", "Decisions so far"
UNCONFIRMED = "({mode} recommendation, unconfirmed, {date})"  # the tag on a line the engineering manager decided for the product owner
CONFIRMED = '(product owner, {date}; said: "{quote}")'       # the tag on a line the product owner decided, their words attached
RULING = "(compose ruling, unconfirmed, {date})"            # the tag on a reversible decision compose ruled on itself, so the work never stalled
# The never-set: actions no posture, words, or ruling ever pre-authorize (sections/0h.md). The night answerer reads it too.
NEVER_WORDS = re.compile("|".join((
    r"force[- ]?push|push\s+--force|--force\b|--delete-unmerged|--delete-remote|--abandon",
    r"(?:delete|drop|wipe|truncate)\s+(?:the\s+)?(?:branch|database|table|data|bucket)",
    r"(?:add|create|rotate|new|generate|paste|use)\s+(?:a\s+|an\s+|the\s+)?(?:new\s+)?(?:api[- ]?key|secret key|access token|credential)",
    r"(?:switch|change)\s+(?:the\s+)?(?:model|provider)",
    r"(?:buy|purchase|pay for|subscribe to|upgrade (?:the )?plan)",
    r"billing account|payment halt|toolsmith")), re.I)
# What a ruling never covers beyond the never-set: an act that leaves the project's worktrees and Linear (a push, a merge, a land, a
# deploy, a message sent), a delete, money, and the scope the product owner settled. Verbs with their object, so `push notifications`
# and `landing page` stay rulable.
IRREVERSIBLE = re.compile("|".join((
    r"push(?:es|ed|ing)?\s+(?:the\s+|a\s+|it\s+)?(?:stack|branch|base|main|layer|pr|to\b|--)",
    r"merg(?:e|es|ed|ing)\s+(?:the\s+|a\s+|it\s+)?(?:pr|pull|branch|stack|layer|into|to\s+main)",
    r"land(?:s|ed)?\s+(?:the\s+|a\s+)?(?:stack|pr|layer|branch)",
    r"deploy(?:s|ed|ing)?\b|publish(?:es|ed|ing)?\b|release\s+(?:the\s+|a\s+)?(?:build|version|app)|ship(?:s|ped)?\s+(?:it|the|to)\b",
    r"delet(?:e|es|ed|ing)\s+(?:the\s+|a\s+)?(?:branch|worktree|file|repo|remote|issue|ticket|story|stories|data|record)",
    r"(?:send|post|mail)(?:s|ed|ing)?\s+(?:an?\s+|the\s+)?(?:e-?mail|mail|message|notification|comment to|tweet|announcement)",
    r"\b(?:pay|pays|paid|paying|charge|charges|charged|buy|buys|bought|purchase[sd]?)\b",
    r"(?:drop|cancel|remove|add|cut)(?:s|ped|led|ed|ting|ling|ing)?\s+(?:the\s+|a\s+)?(?:story|stories|scope|epic)\b")), re.I)
# New infrastructure the team would run or pay for after compose is gone: a hosted datastore, queue, or cloud service, and the
# infra-as-code that creates one. It is the product owner's call even before anything is deployed (JOB-749 D19 and D29 were ruled a
# DynamoDB table and its CloudFormation stack, and nobody was asked). Names, plus `new <kind>`; SQLite, memory, and browser storage stay rulable.
INFRA = re.compile("|".join((
    r"\b(?:dynamo\s?db|redis|valkey|elasticache|memcached|mongo\s?db|cassandra|scylla|couchbase|elasticsearch|opensearch|firestore|"
    r"bigtable|bigquery|snowflake|redshift|clickhouse|pinecone|supabase|planetscale|cockroach\s?db|aurora|rds|cloud\s?sql)\b",
    r"\b(?:sqs|sns|kinesis|kafka|rabbitmq|eventbridge|(?:google |cloud )pub/?sub|step functions|aws lambda|cloud functions|cloudfront|api gateway)\b",
    r"\b(?:cloudformation|terraform|pulumi|aws cdk|cdk stack|helm chart|iam (?:role|policy|user)|s3 bucket|gcs bucket|vpc|subnet|security group)\b",
    r"\bnew\s+(?:\w+\s+)?(?:database|datastore|data store|queue|bucket|cluster|microservice|cron job|aws account|cloud account)s?\b")), re.I)

def never_hits(*texts) -> list[str]:
    """The never-set words `texts` carry, lowercased and sorted; empty when none."""
    return sorted({m.group(0).lower() for t in texts for m in NEVER_WORDS.finditer(t)})

def irreversible(*texts) -> list[str]:
    """The words in `texts` that name an act a ruling never covers: the never-set, and anything that leaves the worktrees and Linear."""
    hits = set(never_hits(*texts)) | {m.group(0).lower() for t in texts for r in (IRREVERSIBLE, INFRA) for m in r.finditer(t)}
    return sorted(h for h in hits if not any(h != o and h in o for o in hits))  # `pay` inside `pay for` is the one hit
ANSWER = re.compile(rf"^\s*({fc_ask.CARD_ID}|D\d+)(?:\s*[:=.]\s*(.+?))?\s*$")  # a bare `D7` or `Q3` confirms a recorded line; the old `Q1: A` answers a card
TAG = re.compile(r"\s*\([^()]*\)\s*$")  # the tag a decision line ends with
APPROVAL = re.compile(r"^(?:the )?(?:design|stories|tech doc|PRD)\b[^.]{0,60}?\b(?:is |are )?approved\.?$", re.I)  # a go line the skill writes: refused while questions are open
BUILD_GO = re.compile(r"^(?:the )?build go\b", re.I)  # `build go for <issue id>: ...`: the product owner's go to start implementers on that issue; `compose run` refuses without one (fc_buildgo)
KEEP = re.compile(r"^(?:keep\b|[A-Z]+\d+ stands\b)", re.I)  # a change-of-course answer that leaves the replaced line standing
ASK_STYLE = ("ask the product owner one question at a time as superpowers:brainstorming's The Conversation says (invoke the skill and follow it, sections/0h.md): the feature's why is known, so each recommendation and why above is the proposal and reason you put to them")
NEW_FORM = '`compose decide --project {slug} --new "<decision>" --quote "<their words>" --closes <id>`'

def map_issue(proj, a):
    """The map whose questions are asked: --issue, else the project's feature."""
    if getattr(a, "issue", None):
        return a.issue
    meta = json.loads((proj / "linear.json").read_text()) if (proj / "linear.json").exists() else {}
    if not meta.get("feature"):
        sys.exit(f"{proj.name} has no feature issue in linear.json; pass --issue <id>")
    return meta["feature"]

def read_map(issue):
    """(Linear id, identifier, description) of the map."""
    got = fc_linear.linear_gql("query($id: String!) { issue(id: $id) { id identifier description } }", {"id": issue})["issue"]
    if not got:
        sys.exit(f"no issue {issue} on Linear")
    return got["id"], got["identifier"], got.get("description") or ""

def heading_line(body, name):
    """The map's heading line for the section, as written (`## Not yet specified`), or the plain `## <name>` when the map has none yet."""
    m = re.search(rf"^(#+[ \t]*{re.escape(name)}[^\n]*)$", body, re.M)
    return m.group(1) if m else f"## {name}"

def asked_at(proj):
    """question id -> when it was first asked, from results/asked.json, whatever the hop and issue."""
    path = proj / "results" / "asked.json"
    asked = json.loads(path.read_text()) if path.exists() else {}
    out = {}
    for key, rec in asked.items():
        out.setdefault(key.rsplit("/", 1)[-1], rec["at"])
    return out

def decided_line(body, cid):
    """The live Decisions so far line the id heads, or None."""
    return next((l for l in fc_change.decision_lines(body) if re.match(rf"[\s*_`(\[]*{re.escape(cid)}(?!\w)", l)), None)


def open_questions(body):
    """The map's open questions, by id (fc_ask.questions_in on its Not yet specified)."""
    return fc_ask.questions_in(fc_change.map_section(body, OPEN))

def open_left(ident, body):
    """What every successful decide prints: the open questions left on the map, ids and text, or that none is."""
    qs = open_questions(body)
    return "\n".join([f"open questions on {ident} ({len(qs)}):"] + [f"- {cid}: {q['question']}" for cid, q in qs.items()]) if qs else f"no open questions on {ident}"


# ---------- `compose decisions`: the page the engineering manager reads the open questions from ----------
def question_text(cid, q, asked):
    """One open question as the page shows it: id, question, when it was asked, the recommendation, and why it matters."""
    out = [f"{cid}: {q['question']}" + (f"  (asked {asked[cid]})" if cid in asked else "  (not asked yet)"),
           f"   Recommendation: {q['recommendation'] or '(none)'}"]
    return "\n".join(out + ([f"   Why: {q['why']}"] if q["why"] else []))

def decisions_page(proj, ident, body, asked):
    """The project's open questions with their recommendations and when each was asked, then the decisions still to confirm."""
    qs = open_questions(body)
    unconfirmed = [l for l in fc_change.decision_lines(body) if "unconfirmed" in l]
    out = [f"{proj.name}: {len(qs)} open question(s) on {ident}" + (f", {len(unconfirmed)} decision(s) to confirm" if unconfirmed else "")]
    out += [ASK_STYLE] if qs else []
    out += [x for cid, q in qs.items() for x in ("", question_text(cid, q, asked))] or ["", "no open questions: Not yet specified is empty"]
    if unconfirmed:
        out += ["", f"Decisions to confirm ({len(unconfirmed)}):"] + [f"- {l}" for l in unconfirmed]
    if qs:
        out += ["", f"record each answer with {NEW_FORM.format(slug=proj.name)}, `--drop <id>` for a question the answers made moot, "
                    "or `--accept-all` for every recommendation"]
    if unconfirmed:
        out += [f"confirm a decision with `compose decide --project {proj.name} --quote \"<their words>\" <id>`"]
    return "\n".join(out)

def cmd_decisions(a):
    """Print the project's open questions with their recommendations and when each was asked, then the decisions still to confirm."""
    proj = fc_core.project_dir(a)
    issue = map_issue(proj, a)
    _, ident, body = read_map(issue)
    print(decisions_page(proj, ident, body, asked_at(proj)))


# ---------- `compose decide`: a decision lands on the map only with the product owner's words, or tagged unconfirmed under away/yolo ----------
def parse_answers(words):
    """Bare ids to confirm, or the old `Q1: A` card answers -> [(id, answer)], the answer None for a bare id; a word that is neither is refused."""
    out = []
    for w in words:
        m = ANSWER.match(w)
        if not m:
            sys.exit(f'not recorded: {w!r} is not an answer; confirm a recorded line with its bare id ("D7"), and record an answer with --new "<decision>" --closes <id>')
        out.append((m.group(1), m.group(2)))
    return out

def answer_text(cid, q, answer):
    """The old answer's text: a letter becomes `A. <option>` (plus anything after it); other words stay as given."""
    m = re.match(r"^([A-Da-d])\b[.)]?\s*(.*)$", answer)
    if m and m.group(1).upper() in q["options"]:
        letter = m.group(1).upper()
        rider = m.group(2).strip(" ,;:-")
        return f"{letter}. {q['options'][letter][0]}" + (f" ({rider})" if rider else "")
    if m and not m.group(2).strip():
        sys.exit(f"not recorded: {cid} has no option {m.group(1).upper()}; it has {', '.join(sorted(q['options'])) or 'none'}")
    return answer

def close_questions(body, ids):
    """The map with those questions' lines (a whole old card block) gone from Not yet specified; an emptied section keeps its heading."""
    qs = open_questions(body)
    gone = {n for cid in ids for n in range(*qs[cid]["span"])}
    lines = fc_change.map_section(body, OPEN).splitlines()
    kept = re.sub(r"\n{3,}", "\n\n", "\n".join(l for i, l in enumerate(lines) if i not in gone)).strip()
    return fc_plan.replace_section(body, heading_line(body, OPEN), kept or heading_line(body, OPEN))

def superseded(live, q):
    """The live Decisions so far line an old change card's `Supersedes:` names, when the map still has it."""
    want = " ".join(q["supersedes"].split()).strip("~ ")
    return next((l for l in live if want and (want in l or " ".join(l.split()).startswith(want))), None)

def record(body, answers, tags, change=None):
    """The map with each bare id's unconfirmed line rewritten under its tag, `tags` one per answer (a confirmed one refuses: a change goes through
    `compose change`), and each old `Q1: A` answer moved from Not yet specified to a Decisions so far line `<id>: <text> <tag>`.
    Under a change of course an old card's `Supersedes:` line is struck through, `~~<old>~~ (<change>)`, unless the answer keeps it."""
    qs = open_questions(body)
    dec = fc_change.map_section(body, DECIDED).splitlines()  # every line of the section, struck ones included
    live = lambda: {m.group(1): i for i, m in enumerate(map(fc_change.LIST_ITEM.match, dec)) if m and "~~" not in m.group(1)}
    out, closed = [], []
    for (cid, answer), tag in zip(answers, tags):
        old = decided_line(body, cid)
        if old and "unconfirmed" not in old:
            sys.exit(f"not recorded: {cid} is already decided ({old}); a change of a decision goes through `compose change start`")
        if cid not in qs or answer is None:
            if not old and cid in qs:
                sys.exit(f'not recorded: {cid} is an open question; record its answer with --new "<decision>" --closes {cid}')
            if not old:
                sys.exit(f"not recorded: no question {cid} under Not yet specified and no line {cid} to confirm; the open questions are {', '.join(qs) or 'none'}")
            kept = TAG.sub("", re.sub(rf"^[\s*_`(\[]*{re.escape(cid)}[\s*_`)\]]*[:=.]?\s*", "", old))
            line = f"{cid}: {answer if answer is not None else kept} {tag}"
            dec[live()[old]] = f"- {line}"
        else:
            text = answer_text(cid, qs[cid], answer)
            line = f"{cid}: {text} {tag}"
            if old:
                dec[live()[old]] = f"- {line}"
            else:
                dec.append(f"- {line}")
            if change and (gone := superseded(live(), qs[cid])) and not KEEP.match(text.split(". ", 1)[-1]):
                dec[live()[gone]] = f"- ~~{gone}~~ ({change})"
            closed.append(cid)
        out.append(line)
    body = fc_plan.replace_section(body, heading_line(body, DECIDED), "\n".join(dec))
    return (close_questions(body, closed) if closed else body), out

STRUCK_TAG = re.compile(r"\s*\((?:[^()]*; )?(?:product owner,|[\w-]+ recommendation, unconfirmed,|compose ruling, unconfirmed,).*\)\s*$")  # a line's tag, a quote with brackets in it included

def replace_decision(body, old_id, note, untag=False):
    """The map with the live Decisions so far line `old_id` heads struck through, `~~<old text and tag>~~ (<note>)`; `untag` leaves the tag off
    the struck text, so the line stops saying who decided it."""
    old = decided_line(body, old_id)
    dec = fc_change.map_section(body, DECIDED).splitlines()
    for i, m in enumerate(map(fc_change.LIST_ITEM.match, dec)):
        if m and m.group(1) == old:
            dec[i] = f"- ~~{STRUCK_TAG.sub('', old) if untag else old}~~ ({note})"
    return fc_plan.replace_section(body, heading_line(body, DECIDED), "\n".join(dec))

LINE_ID = re.compile(rf"[\s*_`(\[]*({fc_ask.CARD_ID})(?!\w)")  # the id a decision line starts with, decorated as decided_line tolerates

def decision_state(body):
    """What the waiting list follows on the map: ({id: line without its final tag} for every live Decisions so far line whose tag says it
    is unconfirmed, a recommendation or a ruling), {the id of every live line})."""
    unconfirmed, live = {}, set()
    for l in fc_change.decision_lines(body):
        if m := LINE_ID.match(l):
            live.add(m.group(1))
            if (tag := TAG.search(l)) and "unconfirmed" in tag.group(0):
                unconfirmed[m.group(1)] = TAG.sub("", l)
    return unconfirmed, live

def open_reader(ident, body):
    """issue -> the ids open on its map now, None when the map cannot be read. `ident`'s map is the body just written; another map is
    read from Linear once, and only when the waiting list asks for it."""
    known = {ident: set(open_questions(body))}
    def open_on(issue):
        if issue not in known:
            other = fc_ask.map_bodies([issue]).get(issue)
            known[issue] = None if other is None else set(open_questions(other))
        return known[issue]
    return open_on

def same_line(a, b):
    """Whether two decision lines say the same with the same tag, a `(closes ...)` note and the line's id aside."""
    return fc_plan.same_words(*(re.sub(r"\(closes [^)]*\)", "", t) for t in (re.sub(r"^D\d+\b", "", a.lstrip("*_`([ ")), b)))

def record_new(body, items):
    """The map with one `- D<n>: <text> (closes <ids>) <tag>` line appended under Decisions so far per (text, closed ids, tag), and the closed
    questions gone from Not yet specified; <n> runs on from the highest D id the section holds, struck lines included. Returns (body, the lines written)."""
    dec = fc_change.map_section(body, DECIDED).splitlines()
    top = max((int(n) for n in re.findall(r"^\s*[-*]\s+(?:~~)?D(\d+)\b", "\n".join(dec), re.M)), default=0)  # Linear saves `- ` items as `* `
    lines = [f"D{top + i}: {' '.join(t.split())}" + (f" (closes {', '.join(ids)})" if ids else "") + f" {tag}" for i, (t, ids, tag) in enumerate(items, 1)]
    for l in lines:  # a retry of a decide whose write landed (#569): the same text with the same tag is on the map already
        if twin := next((o for o in fc_change.decision_lines(body) if same_line(o, l.split(": ", 1)[1])), None):
            sys.exit(f"not recorded: {LINE_ID.match(twin).group(1)} already says this, with the same tag: nothing written (`compose decisions` shows it)")
    dec = [l for l in dec if l.strip()] + [f"- {l}" for l in lines]
    body = fc_plan.replace_section(body, heading_line(body, DECIDED), "\n".join(dec))
    return close_questions(body, [i for _, ids, _ in items for i in ids]), lines

def owed_clauses(lines):
    """[(id, text)] of the recorded decision lines that have clauses to cover: not a dropped question, a build go or an approval, and no tag or `(closes ...)` in the text."""
    out = [(l.split(":")[0], re.sub(r"\s*\(closes [^)]*\)", "", STRUCK_TAG.sub("", l.split(": ", 1)[1]))) for l in lines]
    return [(i, t) for i, t in out if not (t.startswith("no longer applies:") or BUILD_GO.search(t) or APPROVAL.search(t))]

def check_replaces(body, ident, replaces, change, quote, ruling=False, flag="--replaces"):
    """Refuse a --replaces that names no live line, that comes after stories exist outside a change of course, or that rewrites a
    confirmed line without the product owner's words (a ruling may, inside a change of course: the struck line keeps their choice one --quote away)."""
    old = decided_line(body, replaces)
    if not old:
        sys.exit(f"not recorded: {replaces} is not a live decision on {ident}; {flag} names a line that is not struck through")
    if not change and [c for c in fc_linear.linear_children(ident) if fc_tasks.state_name(c.get("state")).lower() not in fc_tasks.CANCELED]:
        sys.exit(f"not recorded: {ident} already has stories or tasks, so {replaces} changes through a change of course: compose change start")
    if not quote and not (ruling and change) and "unconfirmed" not in old:
        sys.exit(f'not recorded: {replaces} is confirmed; replacing it needs the product owner\'s words: add --quote "<their message, verbatim>"'
                 + ("" if not ruling else ", or a change of course (--change <id>) so the struck line keeps their choice"))

def write_map(lid, old, new):
    """Write a map's description, its sections on their side of the planning and decision log's line, and wait until Linear reads it back."""
    new = fc_layout.laid_out(new)
    fc_linear.linear_gql("mutation($id: String!, $in: IssueUpdateInput!) { issueUpdate(id: $id, input: $in) { success } }", {"id": lid, "in": {"description": new}})
    try:
        fc_linear_cmd.await_write(lambda: fc_linear.linear_gql("query($id: String!) { issue(id: $id) { description } }", {"id": lid})["issue"]["description"], old, new)
    except fc_linearlock.LostWrite as e:
        sys.exit(f"not recorded: {e}")

def question_key(text):
    """A question's text as two maps listing the same question share it: no markdown marks, case, spacing or end punctuation."""
    return " ".join(re.sub(r"[*_`]", "", text).casefold().split()).rstrip(" ?.!:;,")

def clear_elsewhere(proj, ident, closed):
    """A question the feature and its stories list together leaves every Not yet specified of the feature's tree that still holds it,
    not only the map `decide` wrote. `closed` is {id: question} as the written map held them; ids run per map, so another map's question
    clears only when it is the same question (question_key), never on its id alone. Returns [(identifier, ids cleared)] for the other maps."""
    feature = json.loads((proj / "linear.json").read_text()).get("feature") if (proj / "linear.json").exists() else None
    if not closed or not feature:
        return []
    root = fc_linear.linear_gql("query($id: String!) { issue(id: $id) { id identifier description } }", {"id": feature})["issue"]
    kids = [c for c in fc_linear.linear_children(feature) if fc_tasks.state_name(c.get("state")).lower() not in fc_tasks.CANCELED]
    done = []
    held_in = lambda body: [i for i, q in closed.items() if i in (there := open_questions(body)) and question_key(there[i]["question"]) == question_key(q)]
    for m in [root] + kids:
        if m["identifier"] != ident and held_in(m.get("description") or ""):
            with fc_linearlock.issue_lock(m["identifier"]):  # the map is read again under the lock: the write builds on the text as it stands then
                body = read_map(m["identifier"])[2]
                if held := held_in(body):
                    write_map(m["identifier"], body, close_questions(body, held))
                    done.append((m["identifier"], held))
    return done

def not_theirs(quote, slug):
    """Whether a --quote is plainly not the product owner's: a bracketed relay header or crew prompt, or a message naming a teammate of the project."""
    return bool(re.search(rf"^\s*\[|\bcrew prompt\b|\b{re.escape(slug)}-(?:orchestrator|manager|planner|designer|architect|implementer|explore|reviewer)\b", quote, re.I))

def tell_lead(proj, note):
    lead = fc_herdr.agent_name(proj.name, "orchestrator")
    if fc_fleet.inside() and fc_fleet.prompt(lead, note)[1] is None:
        print(f"told {lead}")
    else:
        print(f"tell the team lead: compose crew prompt --project {proj.name} --role orchestrator \"{note}\"")

def cmd_retract(a, proj, quotes):
    """`--retract D<n> --reason "<why>"`: the live line a decide recorded wrongly (a quote that was not the product owner's) is struck through
    with its tag left off, so it stops saying they said it, and the reason and the date stay on the line; a go it recorded is taken back too."""
    reason, cid = " ".join((getattr(a, "reason", None) or "").split()), a.retract
    if not reason or not re.fullmatch(fc_ask.CARD_ID, cid):
        sys.exit('not recorded: --retract <id> takes the live decision to retract and --reason "<why it is wrong>", e.g. --retract D5 --reason "the quote was a crew prompt"')
    if used := [f for f in ("new", "closes", "drop", "replaces", "accept_all", "ruling", "answers") if getattr(a, f, None)] + (["quote"] if quotes else []):
        sys.exit(f"not recorded: --retract takes back one line and nothing else; leave out {', '.join(used)}")
    with fc_linearlock.issue_lock(map_issue(proj, a)):
        lid, ident, body = read_map(map_issue(proj, a))
        check_replaces(body, ident, cid, getattr(a, "change", None), reason, flag="--retract")
        old = decided_line(body, cid)
        new_body = replace_decision(body, cid, f"retracted {time.strftime('%Y-%m-%d')}: {reason}", untag=True)
        write_map(lid, body, new_body)
    struck = STRUCK_TAG.sub("", old)
    fc_buildgos.retract(proj, ident, re.sub(rf"^[\s*_`(\[]*{cid}[\s*_`)\]]*[:=.]?\s*", "", struck), new_body)
    try:  # the waiting list follows the map; it never stops a retraction
        for wid in fc_waiting.reconcile_decisions(proj, ident, *decision_state(new_body)):
            print(f"closed {wid} on the waiting list")
    except Exception as e:  # noqa: BLE001
        print(f"waiting list not updated ({e})")
    print(f"retracted {cid} on {ident}: {struck.strip()} ({reason})")
    if closed := re.search(r"\(closes ([^)]*)\)", struck):
        print(f"note: {cid} had closed {closed.group(1)}, and that question is not open again: ask it again, and record their answer")
    print(open_left(ident, new_body))
    tell_lead(proj, f"retracted {cid} on {ident}: {reason}; read Decisions so far (tell the planner, or the change architect, if live)")

def cmd_decide(a):
    """Record the product owner's answers on the map, their words attached (`--quote`), and tell the team lead. Each answer is a
    `--new` decision line, `--closes` naming the open questions it settles; `--drop` closes a question the answers made moot. Without
    --quote it refuses, unless away or yolo is on (the line lands tagged unconfirmed and is logged for the digest) or --ruling says the
    decision is compose's own, easily reversible call (tagged a compose ruling; refused when it names an act a ruling never covers). An approval
    is refused while questions are open. With --change <id>, the lines carry the change's id and --replaces strikes the old line with it."""
    proj = fc_core.project_dir(a)
    quotes = [" ".join(q.split()) for q in ([a.quote] if isinstance(a.quote, str) else a.quote or []) if q and q.strip()]  # one per decision: `--quote` repeats
    quote = quotes[0] if quotes else ""
    if getattr(a, "retract", None):
        return cmd_retract(a, proj, quotes)
    if bad := next((q for q in quotes if not_theirs(q, proj.name)), None):
        sys.exit(f"not recorded: {bad[:60]!r} is not the product owner's words: it is a teammate's message or a crew prompt. "
                 "Record what they said, or --ruling for compose's own easily reversible call")
    posture = fc_tasks.yolo_state(proj)
    ruling = bool(getattr(a, "ruling", False))
    if ruling and quote:
        sys.exit("not recorded: --ruling is compose's own call and --quote is the product owner's words; a decision is one or the other")
    if not quote and not posture and not ruling:
        sys.exit('not recorded: a decision is recorded only with the product owner\'s words: add --quote "<their message, verbatim>". '
                 "While away or yolo is on, `compose decide` without --quote records the recommendation as unconfirmed. "
                 "An easily reversible decision that is compose's own to make (SKILL.md: rule, do not stall) is recorded with --ruling.")
    news = [t for t in (getattr(a, "new", None) or []) if t.strip()]
    gos = [t for t in news if BUILD_GO.search(t)]
    if gos and (ruling or not quote):
        sys.exit("not recorded: a build go is only ever the product owner's own words (a message that says to start building, not a design approval): "
                 'add --quote "<their message, verbatim>", and never --ruling or an away or yolo recommendation')
    closes, drops = list(getattr(a, "closes", None) or []), list(getattr(a, "drop", None) or [])
    replaces, change = getattr(a, "replaces", None), getattr(a, "change", None)
    if replaces and (len(news) != 1 or not re.fullmatch(fc_ask.CARD_ID, replaces)):
        sys.exit("not recorded: --replaces <id> goes with exactly one --new \"<decision>\" that takes its place")
    if closes and len(news) != 1:
        sys.exit("not recorded: --closes goes with exactly one --new \"<decision>\", the answer that settles those questions")
    if not a.answers and not a.accept_all and not news and not drops:
        sys.exit('decide needs --new "<decision>" (with --closes <id> for the question it answers), --drop <id>, --accept-all, or a bare id to confirm')
    answers = parse_answers(a.answers or [])
    named = closes + drops + [cid for cid, _ in answers]
    if twice := list(dict.fromkeys(i for i in named if named.count(i) > 1)):
        sys.exit(f"not recorded: {', '.join(twice)} {'is' if len(twice) == 1 else 'are'} named more than once across --closes, --drop and the "
                 "answers; record each question once")
    if not quote and any(ans is None for _, ans in answers):
        sys.exit('not recorded: confirming a recorded decision needs the product owner\'s words: add --quote "<their message, verbatim>"'
                 + ("; a ruling records a decision, it confirms none" if ruling else ""))
    with fc_linearlock.issue_lock(map_issue(proj, a)):  # a write of another compose command on this map comes before this read or after this write is served
        lid, ident, body = read_map(map_issue(proj, a))
        qs = open_questions(body)
        if bad := [i for i in closes + drops if i not in qs]:
            sys.exit(f"not recorded: {', '.join(bad)} {'is' if len(bad) == 1 else 'are'} not an open question on {ident}; the open ones are {', '.join(qs) or 'none'}")
        if replaces:
            check_replaces(body, ident, replaces, change, quote, ruling)
        answered = set(closes + drops) | {cid for cid, ans in answers if ans is not None}
        accepted = [cid for cid in qs if cid not in answered] if a.accept_all else []  # answers given win
        if missing := [cid for cid in accepted if not qs[cid]["recommendation"]]:
            sys.exit(f"not recorded: --accept-all needs a recommendation on every open question; {', '.join(missing)} carry none")
        if (left := [cid for cid in qs if cid not in answered and cid not in accepted]) and any(APPROVAL.search(t) for t in news):
            sys.exit(f"not recorded: {ident} still has open questions: {', '.join(left)}. Ask them first and record each answer with "
                     f"--new \"<decision>\" --quote \"<their words>\" --closes <id> (or --drop <id> for one the answers made moot), then the approval.")
        if gos:
            fc_buildgos.refuse_unless_ready(proj, ident, body, news, gos)
        if ruling and (hits := irreversible(*news, *(qs[cid]["recommendation"] for cid in accepted), *(a.answers or []))):
            infra = any(INFRA.search(h) for h in hits)
            sys.exit(f"not recorded: a ruling covers only an easily reversible decision, and this one names {', '.join(hits)}"
                     + (" (new infrastructure the team would run or pay for, the product owner's call even before anything is deployed)" if infra else "")
                     + ": it goes to the product owner as one needs-user line with the recommendation (sections/0h.md)")
        date = time.strftime("%Y-%m-%d")
        slots = len(news) + len(drops) + len(answers) or bool(accepted)  # a quote answers one decision; --accept-all's lines share the last quote: "the rest as you say"
        if quotes and slots and len(quotes) != slots:
            sys.exit(f"not recorded: a quote is the words that answer one decision, and this call records {slots} ({len(quotes)} --quote given): give one --quote per decision, "
                     "in the order --new, --drop, answers (the same words twice when one message answered two)")
        def tag_for(n):
            tag = (CONFIRMED.format(date=date, quote=quotes[n].replace('"', "'")) if quotes else RULING.format(date=date) if ruling
                   else UNCONFIRMED.format(mode=posture["mode"], date=date))
            return f"({change}; " + tag[1:] if change else tag
        first = len(news) + len(drops)
        new_body, lines = record(body, answers, [tag_for(first + k) for k in range(len(answers))], change) if answers else (body, [])
        items = ([(t, closes if n == 0 else [], tag_for(n)) for n, t in enumerate(news)]
                 + [(f"no longer applies: {fc_ask.REPLACES.sub('', qs[i]['question']).strip()}", [i], tag_for(len(news) + n)) for n, i in enumerate(drops)]
                 + [(qs[cid]["recommendation"], [cid], tag_for(max(len(quotes) - 1, 0))) for cid in accepted])
        new_body, added = record_new(new_body, items) if items else (new_body, [])
        lines += added
        owed = owed_clauses(added)
        stubbed = bool(owed) and any(fc_tasks.state_name(c.get("state")).lower() not in fc_tasks.CANCELED for c in fc_linear.linear_children(ident))  # work is cut under it
        if stubbed:
            new_body = fc_clauses.add_stubs(new_body, owed)
        if replaces:
            new_body = replace_decision(new_body, replaces, change or f"replaced by {added[0].split(':')[0]}")
        for cid in accepted:  # an accepted change-of-course question strikes what it replaces, as --replaces with its change does
            if (rid := qs[cid]["replaces"]) and decided_line(new_body, rid) and not KEEP.match(qs[cid]["recommendation"].split(". ", 1)[-1]):
                by = next(l.split(":")[0] for l in added if f"(closes {cid})" in l)
                new_body = replace_decision(new_body, rid, change or (cid.split("-")[0] if re.fullmatch(r"C\d+-\d+", cid) else f"replaced by {by}"))
        unplaced = any(APPROVAL.search(t) for t in news) and fc_stale.shaped_text(new_body) != new_body  # an approval ends the shaping: the placeholder goes with it
        write_map(lid, body, fc_stale.shaped_text(new_body) if unplaced else new_body)
    if gos:
        fc_buildgos.record(proj, ident, gos[0], quotes[news.index(gos[0])])
    closed_items, settled = [], sorted(answered | set(accepted))
    try:  # the waiting list follows the map; it never stops a decision
        closed_items += fc_waiting.answered(proj, settled, ident)
        closed_items += fc_waiting.reconcile_decisions(proj, ident, *decision_state(new_body))
    except Exception as e:  # noqa: BLE001  a waiting-list failure never stops a decision
        print(f"waiting list not updated ({e})")
    cleared = clear_elsewhere(proj, ident, {i: q["question"] for i, q in qs.items() if i in answered or i in accepted})
    try:  # every ask this decide can have changed keeps only what is still open where `report` read it: its own map or the feature's
        closed_items += fc_waiting.settle_asks(proj, ident, settled, open_reader(ident, new_body), [other for other, _ in cleared])
    except Exception as e:  # noqa: BLE001  a waiting-list failure never stops a decision
        print(f"waiting list not updated ({e})")
    if posture and not quote:
        posture["decisions"] += [{"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "text": l} for l in lines]
        fc_core.atomic_write(proj / "results" / "yolo.json", json.dumps(posture, indent=2))
    for l in lines:
        print(f"recorded on {ident}: {l}")
    if gos:
        print(f"build go recorded for {ident}: `compose run --project {proj.name}` may start {ident} and every story and task under it "
              f"(a go on one issue covers no other)")
    if ruling and lines:
        ids = ", ".join(l.split(":")[0] for l in lines)
        print(f"ruled, not the product owner's: name it `ruled: {ids} <decision>` in the next report, by its words and never by its id alone ({'; '.join(TAG.sub('', l) for l in lines)}); they confirm or overturn it with their words, "
              f"`compose decide --project {proj.name} --quote \"<their words>\" {ids.split(', ')[0]}`, or `--new ... --replaces` (a change of course once tasks are dispatched)")
    for wid in closed_items:
        print(f"closed {wid} on the waiting list")
    for other, ids in cleared:
        print(f"cleared {', '.join(ids)} from Not yet specified on {other}")
    if unplaced:
        print(f'removed "Not shaped yet" from {ident}: it is shaped')
    if stubbed:
        print(f"note: {', '.join(i for i, _ in owed)} landed on {ident}, which has work under it: list its clauses under `## {fc_clauses.HEAD}` and name the criterion that "
              "builds each (`covered by: <story id> AC<n>`); `compose spec-check` fails a clause with none")
    if note := fc_stale.reread_note(ident, new_body, lines):
        print(f"note: {note}")
    if any(ans is not None for _, ans in answers):
        print("note: the new form is " + NEW_FORM.format(slug=proj.name))
    print(open_left(ident, new_body))
    tell_lead(proj, f"recorded on {ident}: {'; '.join(TAG.sub('', l)[:100].replace(chr(34), chr(39)) for l in lines)}; read Decisions so far (tell the planner, or the change architect, if live)")
