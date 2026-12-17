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
    name = (login or "").lower().removesuffix("[bot]")
    return name if name in KNOWN else None

def detect(repo):
    """The KNOWN logins among the review authors of the repo's last 20 PRs, in one GraphQL call. Empty when gh fails."""
    p = fc_core.sh(["gh", "api", "graphql", "-f", f"query={QUERY}", "-F", "owner={owner}", "-F", "name={repo}"], repo, check=False)
    if p.returncode:
        return []
    try:
        prs = json.loads(p.stdout)["data"]["repository"]["pullRequests"]["nodes"]
    except (ValueError, KeyError, TypeError):
        return []
    found = {bot((r.get("author") or {}).get("login")) for pr in prs for r in pr["reviews"]["nodes"]}
    return [k for k in KNOWN if k in found]

def reviewers(repo, proj):
    """The AI reviewers of this project: verify.json `ai_reviewers` when set (an entry that is not a KNOWN bot is dropped and said), else the
    detection kept in results/ai-reviewers.json while it is under a day old, else a fresh one (kept only when it found some)."""
    try:
        cfg = json.loads((Path(proj) / "verify.json").read_text())
    except (OSError, ValueError):
        cfg = {}
    if isinstance(cfg, dict) and isinstance(cfg.get("ai_reviewers"), list):
        names = [bot(str(l)) for l in cfg["ai_reviewers"]]
        for l, n in zip(cfg["ai_reviewers"], names):
            if not n:
                fc_core.say(f"reviews  ai_reviewers: {l} is not a known AI reviewer, dropped")
        return [n for n in names if n]
    f = Path(proj) / "results" / "ai-reviewers.json"
    try:
        if time.time() - f.stat().st_mtime < KEEP_SECONDS:
            return json.loads(f.read_text())
    except (OSError, ValueError):
        pass
    found = detect(repo)
    if found:  # shortcut: an empty detection is not kept, since a failed gh looks the same; a repo with no AI reviewer asks again on each new PR
        f.parent.mkdir(parents=True, exist_ok=True)
        fc_core.atomic_write(f, json.dumps(found))
    return found

def request(repo, numbers, proj):
    """Ask Copilot, which reviews on request, for a review of each PR in `numbers` when the repo has it. Greptile and the like start on their own.
    A refusal (no Copilot on the repo or its plan) says one line and never fails the caller."""
    if not numbers or not set(reviewers(repo, proj)) & set(COPILOT):
        return
    for n in numbers:
        p = fc_core.sh(["gh", "pr", "edit", str(n), "--add-reviewer", "@copilot"], repo, check=False)
        if p.returncode:
            fc_core.say(f"reviews  PR #{n} Copilot not asked: {(p.stderr or p.stdout).strip()[-200:]}")
