"""Planning grounding's relevance filter: which tickets, documents, PRs and branches a feature's plan should see, and why the rest is left out.
Item dict: kind (issue|doc|pr|branch), id, title, url, state, state_type, project, repo, text, files, links, labels, created_at, updated_at, archived, read_at."""
import re
import fc_change, fc_prd

OTHER_PROJECT = "other project, no link or shared file"
# Given/When/Then wording and AC numbering are in every ticket with criteria, so they say nothing about relevance.
CRITERIA_FILLER = {"given", "then", "should", "must", "will", "shall"} | {f"ac{n}" for n in range(1, 100)}

def key_terms(feature):
    d = feature.get("description") or ""
    text = " ".join([feature.get("title") or "", fc_change.map_section(d, "Intent"), fc_change.map_section(d, "Acceptance criteria")])
    return list(dict.fromkeys(w for w in re.findall(r"[a-z][a-z0-9]*", text.lower()) if len(w) >= 3 and w not in fc_prd.STOP_WORDS | CRITERIA_FILLER))

def always_out(item):
    if "duplicate" in _labels(item) or (item.get("state") or "").lower() == "duplicate":  # Linear files Duplicate under canceled, so test it first
        return "duplicate"
    if item.get("state_type") == "canceled":
        return "canceled"
    if item.get("archived"):
        return "archived"
    if item.get("kind") == "pr" and item.get("state_type") == "closed":
        return "closed unmerged"
    if item.get("kind") == "branch" and item.get("state_type") == "merged":
        return "merged branch"
    return ""

def _leading_id(title):
    """The issue id a title starts with as a whole token (ENG-12 for "ENG-12 notes"), else ""."""
    m = re.match(r"[A-Za-z][A-Za-z0-9]*-\d+(?![\w-])", title)
    return m.group(0) if m else ""

def _labels(item):
    return {l.lower() for l in item.get("labels") or []}

def relevant(item, tree_ids, files, terms, kept_ids):
    links, kind, title = set(item.get("links") or []), item.get("kind"), item.get("title") or ""
    if kind in ("pr", "branch"):
        if files & set(item.get("files") or []): return "files"
        return "names kept issue" if links & kept_ids else ""
    if kind == "doc":
        if title.strip() == "PRD" or title.lower().endswith("delivery plan") or _leading_id(title) in kept_ids | tree_ids or links & tree_ids:
            return "linked"
    elif item.get("id") in tree_ids or links & tree_ids:
        return "linked"
    if kind != "doc" and files & set(item.get("files") or []): return "files"
    # shortcut: one regex over all terms, rebuilt per item; fine for hundreds of items, hoist it if the index grows past thousands
    if terms and re.search(r"\b(?:" + "|".join(map(re.escape, terms)) + r")\b", f"{title} {item.get('text') or ''}", re.I): return "terms"
    return ""

def split(items, tree_ids, files, terms, own_project):
    """(kept, left_out): kept items in input order; each left-out item is {id, kind, why}.
    Issues go first, so a PR, branch or document can name an issue that was kept."""
    verdict = {}
    def judge(i, kept_ids):
        why = always_out(i)
        if why: return "", why
        r = relevant(i, tree_ids, files, terms, kept_ids)
        if r == "terms" and i.get("kind") == "issue" and i.get("project") and i.get("project") != own_project: return "", OTHER_PROJECT
        return r, "" if r else "not relevant"
    for n, i in enumerate(items):
        if i.get("kind") == "issue": verdict[n] = judge(i, set())
    kept_ids = set(tree_ids) | {items[n]["id"] for n, v in verdict.items() if v[0]}
    for n, i in enumerate(items):
        if n not in verdict: verdict[n] = judge(i, kept_ids)
    kept = [i for n, i in enumerate(items) if verdict[n][0]]
    return kept, [{"id": i["id"], "kind": i["kind"], "why": verdict[n][1]} for n, i in enumerate(items) if not verdict[n][0]]

def _decision_items(text):
    """The Decisions so far list items of a map, or of the whole text when it has no such heading."""
    return fc_change.decision_items(text if fc_change.map_section(text, "Decisions so far") else "## Decisions so far\n" + (text or ""))

def live_decisions(text):
    """The live lines of the Decisions so far list, without the struck-through ones."""
    return [l for l in _decision_items(text) if "~~" not in l]

def struck_named(text, live):
    """The struck-through decisions a live line still names (by its id such as D1, else by its whole text): history a live decision leans on."""
    out = []
    for l in (l for l in _decision_items(text) if "~~" in l):
        s = " ".join(re.findall(r"~~(.+?)~~", l)).strip()
        key = re.match(r"[A-Za-z]+-?\d+\b", s)
        if s and any(re.search(rf"\b{re.escape(key.group(0))}\b", x) if key else s in x for x in live): out.append(s)
    return out
