"""The one way the CLI calls Linear's GraphQL API: every call is paced with every other compose process on the machine (fc_pace),
learns the hour's budget from Linear's reply headers, and a rate limit one call runs into holds the whole fleet as long as Linear says.
The key is the active workspace's `linear_api_key`; it goes in a header, never argv or a results file."""
import collections, http.client, json, os, re, socket, sys, threading, time, urllib.error, urllib.parse, urllib.request
import fc_config, fc_core, fc_pace, fc_states

LINEAR_URL = "https://api.linear.app/graphql"

LINEAR_RETRIES = 5     # waits before a rate-limited call gives up
LINEAR_MAX_WAIT = 300  # the doubling pause stops growing here
LINEAR_TRANSIENT_WAITS = (2, 5, 15)  # pauses before each retry of a read that failed in transit (a timeout, a reset, a 5xx); a write is never repeated
LINEAR_CALL_SECONDS = 120  # one call, its turn in the pace, its rate-limit waits and slow replies included, never takes longer: it fails naming the time, so no caller waits silently

# Linear's hour for an API key: 2,500 requests and 3,000,000 complexity points, shared by every compose process using the
# key. Linear's bucket refills continuously (a full limit per hour), so the reset header slides with the clock and is no
# deadline. Calls go at full speed while over a tenth of both remain; below that they keep to the refill rate, down to a
# reserve the CLI never spends (50 requests, 60,000 points), so a call from outside the pace still has room.
LINEAR_PACE_FLOOR = 0.25  # seconds between two calls from this machine at most speed
LINEAR_RESERVE = 0.02     # the share of each hourly limit the CLI leaves untouched
LINEAR_SLOW = 0.1         # the share of each hourly limit left under which calls slow to the refill rate
LINEAR_REFILL = 3600      # seconds the bucket takes to give back a full limit

class LinearRateLimited(RuntimeError):
    def __init__(self, message, wait):
        super().__init__(message)
        self.wait = wait

class LinearBusy(RuntimeError):
    """Linear's rate limit outlasted the call's time: nothing ran, and Linear lets calls through again after `wait` seconds."""

NO_ANSWER = "Linear did not answer a read"

class LinearNoAnswer(RuntimeError):
    """A read Linear did not answer in any of its tries: the connection timed out, was reset, or came back 5xx. Nothing was refused,
    so running the command again is the way on. The message starts with NO_ANSWER."""

def _number(v):
    try:
        return float(v) if isinstance(v, (str, int, float)) else None
    except ValueError:
        return None

def _reset_at(v):
    """A reset header as epoch seconds: Linear sends milliseconds."""
    return None if v is None else v / 1000 if v > 1e11 else v

def _rate_limit_wait(headers, attempt):
    """Seconds to wait: Retry-After, else the sooner reset header (UTC epoch seconds or milliseconds), else a doubling pause."""
    h = headers or {}
    try:
        if h.get("Retry-After"):
            return max(1, float(h["Retry-After"]))
        resets = [float(h[k]) for k in ("X-RateLimit-Complexity-Reset", "X-RateLimit-Requests-Reset") if h.get(k)]
    except ValueError:
        resets = []
    resets = [r / 1000 if r > 1e11 else r for r in resets]
    return max(1, min(resets) - time.time()) if resets else min(LINEAR_MAX_WAIT, 10 * 2 ** attempt)

def _learn(headers):
    """What the reply's headers say about the hour: each limit, what is left, when it resets, and this call's complexity."""
    h = headers or {}
    facts = {}
    for kind in ("Requests", "Complexity"):
        limit, left, reset = (_number(h.get(f"X-RateLimit-{kind}-{k}")) for k in ("Limit", "Remaining", "Reset"))
        if limit and left is not None and reset:
            facts.update({f"{kind.lower()}_limit": limit, f"{kind.lower()}_left": left, f"{kind.lower()}_reset": _reset_at(reset)})
    cost = _number(h.get("X-Complexity"))
    if facts or cost is not None:
        fc_pace.learn("linear", cost=cost, **facts)

def linear_pace(s, now):
    """fc_pace's policy for Linear, from what the last reply taught (nothing known: full speed): (not before, spacing)."""
    not_before, spacing = 0, LINEAR_PACE_FLOOR
    for kind, per_call in (("requests", 1), ("complexity", max(1, s.get("cost") or 1))):
        limit, left, reset = s.get(f"{kind}_limit"), s.get(f"{kind}_left"), s.get(f"{kind}_reset")
        if not limit or left is None or not reset or reset <= now:  # nothing learned, or the hour it described is over
            continue
        refill = LINEAR_REFILL / limit  # seconds the bucket takes to give back one point
        if left <= limit * LINEAR_SLOW:
            spacing = max(spacing, per_call * refill)
        spare = left - limit * LINEAR_RESERVE
        if spare < per_call:
            not_before = max(not_before, now + (per_call - spare) * refill)
    return not_before, spacing

def _in_transit(e):
    """True for a failure of the connection and not an answer: a timeout, a reset, a connection that did not open, or a 5xx reply."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code >= 500
    return isinstance(e, (socket.timeout, TimeoutError, ConnectionError, urllib.error.URLError, http.client.HTTPException))

def _linear_post(query, variables, attempt):
    req = urllib.request.Request(os.environ.get("LINEAR_URL") or LINEAR_URL, data=json.dumps({"query": query, "variables": variables}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": fc_config.LINEAR_KEY})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            out, headers = json.load(r), getattr(r, "headers", None)
    except urllib.error.HTTPError as e:
        try:
            out = json.loads(e.read().decode(errors="replace"))
        except ValueError:
            out = None
        headers = e.headers
        e.close()
        _learn(headers)
        if not (isinstance(out, dict) and out.get("errors")):
            if e.code == 429:
                raise LinearRateLimited("Linear rate limit (HTTP 429)", _rate_limit_wait(headers, attempt))
            raise
    else:
        _learn(headers)
    if out.get("errors"):
        message = "; ".join(x.get("message", "?") for x in out["errors"])[:300]
        if any((x.get("extensions") or {}).get("code") == "RATELIMITED" for x in out["errors"]):
            raise LinearRateLimited(message, _rate_limit_wait(headers, attempt))
        raise RuntimeError(message)
    return out["data"]

def _within(seconds, fn):
    """fn() run in a thread of its own and given up on after `seconds`: a reply that trickles in keeps urlopen's per-read timeout from ever firing."""
    box = {}
    def work():
        try:
            box["out"] = fn()
        except BaseException as e:  # noqa: BLE001  re-raised in the caller
            box["err"] = e
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(max(0, seconds))
    if t.is_alive():
        raise RuntimeError(f"Linear gave no answer within {LINEAR_CALL_SECONDS}s; a write may still have gone through, so read the issue before repeating it")
    if "err" in box:
        raise box["err"]
    return box["out"]

CALLS = collections.deque(maxlen=8)  # (kind, field, id as sent) of this process's latest Linear calls, the newest last: explain names the one that failed

def note_call(query, variables):
    m = re.match(r"\s*(query|mutation)\b[^{]*\{\s*(\w+)", query)
    CALLS.append((m.group(1), m.group(2), (variables or {}).get("id")) if m else ("query", "?", None))

def id_form(ident):
    """How an id reads to Linear: the identifier a person types (JOB-857), a UUID, or something else."""
    return "an identifier" if re.fullmatch(r"[A-Za-z][A-Za-z0-9]*-\d+", str(ident)) else "a UUID" if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f-]{27}", str(ident)) else "an id"

def workspace_hint(repo):
    """What a read that Linear answered `Entity not found` should say about the key: the Linear workspace (its url key) the active
    compose workspace's key belongs to, against the one in the repo's linear.json project url. "" when either is unknown."""
    try:
        theirs = urllib.parse.urlsplit(json.loads(fc_core.repo_link(repo).read_text())["project"]).path.strip("/").split("/")[0]
        mine = linear_gql("query { viewer { organization { urlKey } } }", {})["viewer"]["organization"]["urlKey"]
    except Exception:  # noqa: BLE001  a hint must never hide the error it explains
        return ""
    if mine != theirs:
        return (f"; the key of workspace '{fc_config.WORKSPACE}' is for the Linear workspace '{mine}', but this repo's Linear project is in '{theirs}': "
                "run `compose workspace <name>` for the compose workspace that holds the key for it")
    return f"; the key does reach this repo's Linear workspace '{theirs}', so the id is wrong or the issue is in another Linear workspace"

def explain(e, any_project=False, repo=None):
    """`str(e)`, and for Linear's `Entity not found` also where it came from: which call (a read or a write), the id and its form,
    and the workspace whose key asked. Linear answers it for an id its key cannot see, so the id may be wrong or the workspace
    another one; compose sends the same calls with and without --any-project, which only skips its own project check."""
    msg = str(e)
    if not msg.startswith("Entity not found") or not CALLS:
        return msg
    kind, field, ident = CALLS[-1]
    read = next((c for c in reversed(list(CALLS)[:-1]) if c[0] == "query" and c[1] == "issue" and c[2] != ident), None)
    ws = f"workspace '{fc_config.WORKSPACE}'"
    if kind == "mutation":
        what = f"the {field} write for {ident!r}"
        why = (f"the issue was read as {read[2]} a moment before, so Linear lost it between the two calls: read it again "
               "(compose linear get <id> --any-project --fresh) before repeating the write") if read else "read the issue again before repeating the write"
    else:
        what = f"the read of issue {ident!r}"
        why = "that key cannot see an issue by that id: check the id, and that `compose workspace` names the workspace that has it"
        why += workspace_hint(repo) if repo else ""
    out = f"{msg} (Linear's own answer to {what}, sent as {id_form(ident)} with the key of {ws}; {why})"
    return out + ("; --any-project only skips compose's project check and changes nothing sent to Linear" if any_project else "")

def linear_gql(query, variables):
    """One GraphQL call, bounded by LINEAR_CALL_SECONDS: it takes its turn in the fleet's pace first. A rate-limited call did not
    run, so it holds every process off Linear, waits as long as Linear says (while that fits in the time left) and runs again,
    saying so on stderr. A read that failed in transit (a timeout, a reset, a 5xx) is run again after each of
    LINEAR_TRANSIENT_WAITS while that fits in the time left, and raises LinearNoAnswer when none of its tries is answered: one
    blip of the network must not end a long job. A write is never run again, since it may have landed. Every state in the answer
    carries compose's name for it (fc_states.read), whatever the workspace's team calls it."""
    note_call(query, variables)
    deadline = time.monotonic() + LINEAR_CALL_SECONDS
    write = query.lstrip().startswith("mutation")
    limited = transient = 0
    while True:
        fc_pace.wait("linear", linear_pace, deadline - time.monotonic(), "Linear")
        try:
            return fc_states.read(_within(deadline - time.monotonic(), lambda: _linear_post(query, variables, limited)))
        except LinearRateLimited as e:
            fc_pace.hold("linear", e.wait)
            if e.wait > deadline - time.monotonic() or limited == LINEAR_RETRIES:
                raise LinearBusy(f"{e} (Linear lets calls through again in about {fc_pace.about(e.wait)}; run it again then)") from None
            limited += 1
            print(f"Linear rate limit: waiting {int(e.wait)}s, then retry {limited} of {LINEAR_RETRIES}", file=sys.stderr)
            time.sleep(e.wait)
        except Exception as e:  # noqa: BLE001  only a read that failed in transit goes on
            if write or not _in_transit(e):
                raise
            why = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else str(getattr(e, "reason", None) or e)[:120]
            wait = LINEAR_TRANSIENT_WAITS[transient] if transient < len(LINEAR_TRANSIENT_WAITS) else None
            if wait is None or wait > deadline - time.monotonic():
                raise LinearNoAnswer(f"{NO_ANSWER} ({why}) after {transient + 1} {'try' if transient == 0 else 'tries'}") from e
            transient += 1
            print(f"Linear: no answer to a read ({why}); trying again in {wait}s, retry {transient} of {len(LINEAR_TRANSIENT_WAITS)}", file=sys.stderr)
            time.sleep(wait)

def user_filter(ref):
    """The Linear filter for the user `ref` names: a name, a display name or an email, whatever its case (`users`, `list --assignee`)."""
    return {"or": [{k: {"eqIgnoreCase": ref}} for k in ("displayName", "name", "email")]}

def assignee(who, gql):
    """The user `who` names (me, a name, a display name or an email), or None for "none": what `assign` and `--assignee` on create and update resolve
    through. `gql` is fc_linear.linear_gql, passed in because fc_linear imports this module. Exits on an unknown or ambiguous user."""
    if who.lower() == "none":
        return None
    if who.lower() == "me":
        return gql("query { viewer { id name } }", {})["viewer"]
    users = gql("query($f: UserFilter) { users(first: 5, filter: $f) { nodes { id name displayName email } } }", {"f": user_filter(who)})["users"]["nodes"]
    if len(users) != 1:
        sys.exit(f"{len(users)} users are called '{who}'" + (": " + ", ".join(f"{u['name']} {u['email']}" for u in users) if users else ": compose linear users --search lists them"))
    return users[0]

def assignee_input(who, gql):
    """The `assigneeId` input for `--assignee who` (null for none), or nothing when the flag is not given."""
    return {"assigneeId": (assignee(who, gql) or {}).get("id")} if who else {}

def milestone_input(value, project_id, gql):
    """The `projectMilestoneId` input for `--milestone value` (a name in any case, or an id; `none` clears it), or nothing when the flag is not given.
    The milestones are the project's own: exits listing them for a name it lacks."""
    if not value:
        return {}
    if value.lower() == "none":
        return {"projectMilestoneId": None}
    if not project_id:
        sys.exit("the issue is in no project, so it has no milestone to set")
    found = milestones(project_id, gql)
    hit = next((m for m in found if value.lower() in (m["name"].lower(), m["id"].lower())), None)
    if not hit:
        sys.exit(f"the project has no milestone '{value}': " + (", ".join(m["name"] for m in found) or "it has none"))
    return {"projectMilestoneId": hit["id"]}

def milestones(project_id, gql):
    """The project's milestones, `{id, name, targetDate}`, in Linear's order."""
    return gql("query($id: String!) { project(id: $id) { projectMilestones { nodes { id name targetDate } } } }", {"id": project_id})["project"]["projectMilestones"]["nodes"]

def flag_refusal(a):
    """The exit text for a flag the verb `a.action` does not take, or None: a flag a verb ignores must not be accepted as if it worked."""
    has = lambda *flags: any(getattr(a, f, None) for f in flags)
    if a.action != "update" and has("add_label", "drop_label"):
        return "--add-label and --drop-label change an existing issue: compose linear update <id> takes them, and create takes --label"
    if a.action not in ("create", "update") and has("skip_qa"):
        return "--skip-qa marks an issue Skip QA: compose linear create or update <id> takes it"
    if a.action != "update" and has("add_blocked_by", "drop_blocked_by"):
        return "--add-blocked-by and --drop-blocked-by change an existing issue: compose linear update <id> takes them, and create takes --blocked-by"
    if a.action not in ("create", "update") and has("milestone"):
        return "--milestone sets an issue's project milestone: compose linear create or update <id> takes it, and compose linear milestones lists them"
    if a.action != "cancel" and has("quote"):
        return "--quote is the product owner's go for a cancel: compose linear cancel <id> --quote \"<their words>\" --file <reason> takes it"
    if a.action != "cancel" and has("into"):
        return "--into names the issue a cancel merged into: compose linear cancel <id> --into <other> --file <reason>" + (
            "; update --section never places a subsection inside another section: write the parent's whole section with --section \"## Notes\" --expect <hash>, the subsection in its text" if a.action == "update" else "")
    if a.action not in ("list", "create", "update") and has("assignee"):
        return "--assignee filters `list`, and sets the assignee on `create` and `update`: to assign an existing issue, compose linear assign <id> <me|name|email|none>"

UPLOAD_HOST = "uploads.linear.app"  # the one host the key is sent to: an image or a file attached in an issue or a comment
UPLOAD_LIMIT = 100 * 1024 * 1024
UPLOAD_HOPS = 4

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # fetch_upload follows a redirect by hand, so the key never goes where the redirect points

def fetch_upload(url):
    """(bytes, content type) of a Linear upload. The key goes to uploads.linear.app only, as the Authorization header (never in argv,
    a url, or a file); a redirect, which Linear answers with for a signed copy, is followed without it."""
    key = fc_config.LINEAR_KEY
    opener, hop, headers = urllib.request.build_opener(_NoRedirect), 0, {"Authorization": key}
    while True:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or (hop == 0 and parts.hostname != UPLOAD_HOST):
            raise RuntimeError(f"not a Linear upload: {url.split('?')[0]} (compose sends the key to https://{UPLOAD_HOST}/ only)")
        try:
            with opener.open(urllib.request.Request(url, headers=headers), timeout=60) as r:
                data = r.read(UPLOAD_LIMIT + 1)
                if len(data) > UPLOAD_LIMIT:
                    raise RuntimeError(f"the upload is over {UPLOAD_LIMIT // 1024 // 1024} MB: not downloaded")
                return data, r.headers.get_content_type()
        except urllib.error.HTTPError as e:
            where = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
            e.close()
            if not where or hop == UPLOAD_HOPS:
                raise RuntimeError(f"Linear answered HTTP {e.code} for the upload"
                                   + (": the link has expired or the key of this workspace cannot see it; read the issue again for a fresh link" if e.code in (400, 401, 403, 404) else "")) from None
            url, headers, hop = urllib.parse.urljoin(url, where), {}, hop + 1
