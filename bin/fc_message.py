"""What a commit message may say: the rules a task's and a layer's commits keep, and the message one that breaks them gets."""
import re
from pathlib import Path
import fc_core, fc_config


CONFIG_FILE_RE = re.compile(r"(^|/)(package(-lock)?\.json|[^/]*\.lock|pnpm-lock\.yaml|go\.(mod|sum)|requirements[^/]*\.txt|[^/]*\.(ya?ml|toml|ini)|\.[^/]*rc(\.\w+)?|[^/]*\.config\.\w+)$")

COMPOSE_COMMANDS = "verify|run|stack|resume|status|clean|sync|init|done|watch|crew|change|linear|report|reword|land|doctor|setup|update|cli|skill|project|tasks?|waves?"
PROCESS_RE = re.compile(
    rf"(?<![\w./-])compose(?=\s+(?:{COMPOSE_COMMANDS})\b)|\bby compose\b|(?<![\w./-])compose['’]s\b|`compose`"
    r"|\bwaves?\b(?=\s*[-#]?\d)|\b(?:this|next|last|first|second|third|each|every|previous) wave\b"
    r"|\btasks?[ -]?#?\d{2,3}\b|\blinear (?:issues?|tickets?|stor(?:y|ies)|tasks?|comments?|project)\b"
    r"|\b(?:fix|verify|review) rounds?(?=\s*[-#]?\d)|^co-authored-by:", re.I | re.M)
ROLE_RE = re.compile(r"\bteammates?\b|\bimplementers?\b|\bteam lead\b", re.I)  # narration in a body ("done by the implementer"), plain nouns in a task title

def typed_subject(subject, conv):
    """Whether a subject starts with one of the convention's types (`feat:`, `fix(api):`, `feat!:`); True when there is no convention."""
    return not conv or bool(re.match(r"(?:%s)(?:\([^)]*\))?!?: \S" % "|".join(map(re.escape, conv["types"])), subject))

def message_problem(message, conv=None, title=False):
    """Why a commit message breaks the commit rules, or "" when it keeps them: it names the process (compose and its commands,
    waves, task ids, teammates, implementers, the team lead, Linear issues, a numbered verify or fix round, a co-author trailer), or the
    repo declares a commit convention (verify.json `commit_convention`) and the subject starts with none of its types. A task
    title (`title=True`) may use the role words (implementer, teammate, team lead): in a title they name a part of the code."""
    subject = (message or "").strip().split("\n")[0]
    if not subject:
        return "the message is empty"
    if (hit := PROCESS_RE.search(message) or (not title and ROLE_RE.search(message))):
        return f"it mentions the process (`{hit.group(0).strip()}`); a commit describes the change itself, in plain words"
    if re.match(r"\s*\d{3}[:.\s-]", subject):
        return "it starts with a task id; a commit describes the change itself, in plain words"
    if not typed_subject(subject, conv):
        return f"it has no type prefix; the repo's commit convention starts with one of {', '.join(conv['types'])}"
    return ""

def commit_kind(files, subject=""):
    """What a commit changes, as fc_core.typed knows it: test (tests only), docs, deps (dependency or config files only), fix (a
    subject that starts with Fix), else feat."""
    tests = bool(files) and all(re.search(r"(^|/)(tests?|__tests__)/|[._-](test|spec)\.|(^|/)test_", f) for f in files)
    return ("test" if tests else "docs" if files and all(fc_config.DOC_RE.search(f) for f in files)
            else "deps" if files and all(CONFIG_FILE_RE.search(f) for f in files) else "fix" if re.match(r"fix\b", subject, re.I) else "feat")

def scrub_message(message, files, conv=None):
    """A message that keeps the commit rules, for a commit whose own does not: the task id cut off the subject, the body lines
    that name the process dropped, a type prefix added when the convention wants one; when no subject is left, `Update <files>`
    (`Add tests in <files>` for tests only). The message itself when it already keeps the rules."""
    if not message_problem(message, conv):
        return message
    first, *rest = message.strip().split("\n")
    subject = re.sub(r"^\s*(?:tasks?[ -]?#?)?\d{3}[:.\s-]*", "", first).strip()
    kind = commit_kind(files, subject)
    if not subject or PROCESS_RE.search(subject) or ROLE_RE.search(subject):
        names = ", ".join(Path(f).name for f in files[:3]) or "files"
        subject = f"Add tests in {names}" if kind == "test" else f"Update {names}"
    if not typed_subject(subject, conv):
        subject = fc_core.typed(subject, kind, conv)
    return "\n".join([subject, *(l for l in rest if not PROCESS_RE.search(l) and not ROLE_RE.search(l))]).rstrip()

def commit_message(meta, conv=None):
    """A task's commit says what changed, in the task title's words: no tool name, task id, or process (a title that names the
    process gives `Update <files>`). With a commit convention it starts with the type of the change: docs or dependency/config
    files only, else fix for a "Fix ..." title, else feat."""
    title = re.sub(r"^\s*\d{3}[:.\s-]*", "", meta.get("title") or "").strip()
    files = meta.get("files") or []
    msg = title if title and not message_problem(title, title=True) else "Update " + ", ".join(files or ["files"])
    return fc_core.typed(msg, commit_kind(files, title), conv)
