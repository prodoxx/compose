"""Planning grounding's relevance filter: which tickets, documents, PRs and branches a feature's plan should see, and why the rest is left out.
Item dict: kind (issue|doc|pr|branch), id, title, url, state, state_type, project, repo, text, files, links, labels, created_at, updated_at, archived, read_at."""
import re
from collections import Counter
from functools import lru_cache
import fc_change, fc_prd

OTHER_PROJECT = "other project, no link or shared file"
# Given/When/Then wording and AC numbering are in every ticket with criteria, so they say nothing about relevance.
CRITERIA_FILLER = {"given", "then", "should", "must", "will", "shall"} | {f"ac{n}" for n in range(1, 100)}
MAX_SHARE, MAX_TITLE_SHARE = 0.02, 0.10  # a word in more of the project's items than this says nothing about relevance
MIN_COMMON = 10  # a word in this many items or fewer is never cut as common, so a small project keeps its terms
MIN_TERMS = 2  # distinct key terms an item must name to be kept by terms alone
STRENGTH = {"linked": 0, "files": 1, "names kept issue": 2, "terms": 3}  # how strongly a kept item's why ties it to the feature, strongest first
# URLs, ids (ENG-12) and negations (isn't) go whole, and a contraction ending ('s, 're) goes, so their pieces (https, com, eng, isn) never
# become words; a quote opening a word ('Pause') is not an apostrophe, so the word stays
NOT_WORDS = re.compile(r"(?:https?://|www\.)\S+|[A-Za-z][A-Za-z0-9]*-\d+|\b[A-Za-z]+n['’]t\b|(?<=[A-Za-z])['’](?:s|re|ll|ve|d|m|t)\b")

def _words(text):
    """Lower-case words of text without URLs and ids; a token with a digit (a hex key, D32) is not a word."""
    return [w for w in re.findall(r"[a-z0-9]+", NOT_WORDS.sub(" ", text or "").lower()) if not any(c.isdigit() for c in w)]

def key_terms(feature, corpus=()):
    """The feature's words that say what it is about: from its title, Intent and criteria, minus stop words and the words common in
    `corpus` (the project's items, without the feature): more than MAX_SHARE of them, or MAX_TITLE_SHARE for a title word."""
    d = feature.get("description") or ""
    title = set(_words(feature.get("title")))
    text = " ".join([feature.get("title") or "", fc_change.map_section(d, "Intent"), fc_change.map_section(d, "Acceptance criteria")])
    df = Counter(w for i in corpus for w in set(_words(f"{i.get('title') or ''} {i.get('text') or ''}")))
    def common(w): return df[w] > max(MIN_COMMON, len(corpus) * (MAX_TITLE_SHARE if w in title else MAX_SHARE))
    return list(dict.fromkeys(w for w in _words(text) if len(w) >= 3 and w not in fc_prd.STOP_WORDS | CRITERIA_FILLER and not common(w)))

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
    if item.get("kind") == "branch" and item.get("state_type") == "unrelated":
        return "no merge base with trunk"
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
    if terms and _score(item, terms) >= min(MIN_TERMS, len(terms)): return "terms"
    return ""

def _score(item, terms):
    """How many distinct key terms the item names, as whole words."""
    return len({m.lower() for m in _terms_re(tuple(terms)).findall(f"{item.get('title') or ''} {item.get('text') or ''}")}) if terms else 0

def ranked(items):
    """Kept items strongest first: by why (linked, files, names a kept issue, terms), then more key terms matched, then most recently updated.
    An item with no why (one ask read in later) goes last."""
    newest = sorted(items, key=lambda i: i.get("updated_at") or "", reverse=True)
    return sorted(newest, key=lambda i: (STRENGTH.get(i.get("why"), len(STRENGTH)), -(i.get("score") or 0)))

@lru_cache(maxsize=4)
def _terms_re(terms): return re.compile(r"\b(?:" + "|".join(map(re.escape, terms)) + r")\b", re.I)

def split(items, tree_ids, files, terms, own_project):
    """(kept, left_out): kept items in input order, each with `why` (its reason, see STRENGTH) and `score` (distinct key terms it names);
    each left-out item is {id, kind, why}.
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
    kept = [{**i, "why": verdict[n][0], "score": _score(i, terms)} for n, i in enumerate(items) if verdict[n][0]]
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
