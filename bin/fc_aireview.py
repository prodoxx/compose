"""The AI reviewers a repo has: which they are, and asking the ones that review on request. KNOWN is also the trust boundary of the review watcher: only these logins are ever judged or answered."""
import json, time
from pathlib import Path
import fc_core

KNOWN = ("copilot-pull-request-reviewer", "copilot", "greptile-apps", "coderabbitai", "cursor", "gemini-code-assist", "sourcery-ai", "qodo-merge-pro")
COPILOT = KNOWN[:2]
KEEP_SECONDS = 86400
QUERY = "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { pullRequests(last: 20) { nodes { reviews(first: 50) { nodes { author { login } } } } } } }"

def bot(login):
    """The KNOWN name for a login, with a trailing `[bot]` removed (REST adds it, GraphQL does not) and case ignored, else None."""
    name = str(login or "").lower().removesuffix("[bot]")
    return name if name in KNOWN else None

def detect(repo):
    """The KNOWN logins among the review authors of the repo's last 20 PRs, in one GraphQL call. Empty when gh fails."""
    p = fc_core.sh(["gh", "api", "graphql", "-f", f"query={QUERY}", "-F", "owner={owner}", "-F", "name={repo}"], repo, check=False)
    if p.returncode:
        return []
    try:
        prs = json.loads(p.stdout)["data"]["repository"]["pullRequests"]["nodes"]
        found = {bot(((r or {}).get("author") or {}).get("login")) for pr in prs for r in ((pr or {}).get("reviews") or {}).get("nodes") or []}
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
    return [k for k in KNOWN if k in found]

def configured(proj):
    """verify.json `ai_reviewers` as KNOWN names (an entry that is not one is dropped and said), or None when it is not set."""
    try:
        cfg = json.loads((Path(proj) / "verify.json").read_text())
    except (OSError, ValueError):
        cfg = {}
    if not (isinstance(cfg, dict) and isinstance(cfg.get("ai_reviewers"), list)):
        return None
    names = [bot(str(l)) for l in cfg["ai_reviewers"]]
    for l, n in zip(cfg["ai_reviewers"], names):
        if not n:
            fc_core.say(f"reviews  ai_reviewers: {l} is not a known AI reviewer, dropped")
    return [n for n in names if n]

def copilot(proj):
    """What results/copilot.json says of a review request to Copilot on a repo where none was seen: True once one was accepted, False
    while a refusal is under a day old, None when it was not tried (or the refusal is older)."""
    f = Path(proj) / "results" / "copilot.json"
    try:
        if json.loads(f.read_text()).get("accepted"):
            return True
        return False if time.time() - f.stat().st_mtime < KEEP_SECONDS else None
    except (OSError, ValueError, AttributeError):
        return None

def reviewers(repo, proj):
    """The AI reviewers of this project: verify.json `ai_reviewers` when set, else the detection (plus Copilot once it accepted a request)."""
    names = configured(proj)
    if names is not None:
        return names
    found = detected(repo, proj)
    return found + [c for c in COPILOT if c not in found] if copilot(proj) else found

def detected(repo, proj):
    """The detection kept in results/ai-reviewers.json while it is under a day old, else a fresh one (kept only when it found some)."""
    f = Path(proj) / "results" / "ai-reviewers.json"
    try:
        if time.time() - f.stat().st_mtime < KEEP_SECONDS:
            kept = json.loads(f.read_text())
            names = [bot(n) for n in kept] if isinstance(kept, list) else []
            if names and all(names):  # anything else in the file is not a detection of ours
                return names
    except (OSError, ValueError, TypeError):
        pass
    found = detect(repo)
    if found:  # shortcut: an empty detection is not kept, since a failed gh looks the same; a repo with no AI reviewer asks again on each new PR
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            fc_core.atomic_write(f, json.dumps(found))
        except OSError:
            pass  # not kept: the next PR detects again
    return found

def request(repo, numbers, proj):
    """Ask Copilot, which reviews on request, for a review of each PR in `numbers` when it is a reviewer of the project. Greptile and the
    like start on their own. On a repo where Copilot was never seen (and verify.json names no reviewers) it is tried once on the first PR,
    and the answer kept (copilot): accepted, it is a reviewer from then on; refused, it is not tried again for a day.
    A refusal says one line, and nothing in here ever fails the caller."""
    try:
        if not numbers:
            return
        trial = not set(reviewers(repo, proj)) & set(COPILOT)
        if trial and (configured(proj) is not None or copilot(proj) is False):
            return
        for n in numbers:
            p = fc_core.sh(["gh", "pr", "edit", str(n), "--add-reviewer", "@copilot"], repo, check=False)
            if p.returncode:
                fc_core.say(f"reviews  PR #{n} Copilot not asked: {(p.stderr or p.stdout).strip()[-200:]}")
            if trial:
                f = Path(proj) / "results" / "copilot.json"
                f.parent.mkdir(parents=True, exist_ok=True)
                fc_core.atomic_write(f, json.dumps({"accepted": not p.returncode}))
                if p.returncode:  # refused: no more asks for a day
                    return
                trial = False
    except Exception as e:  # a review request is a courtesy: no error here may cost the submit its PR record
        fc_core.say(f"reviews  Copilot not asked: {type(e).__name__}: {str(e)[-200:]}")
