import hashlib, json, os, re, shlex, sys, time
from datetime import datetime
from pathlib import Path
import fc_auth, fc_core, fc_config, fc_harness, fc_transcript, fc_compactlog, fc_worktree, fc_waiting

# ---------- Claude Code hooks: `guard` keeps the planner out of code, `skillcheck` names changed skill files ----------

GUARDED_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit", "apply_patch", "Bash")
LEAD_ROLES = ("orchestrator", "planner")  # the roles whose COMPOSE_ROLE is their own name; every other teammate is `crew`
GUARDED_ROLES = ("planner",)  # the team lead may make a small fix itself (SKILL.md Rules); the planner writes Linear only
CLI_FILE = re.compile(r"/\.compose/(linear\.json|[^/]+/(linear|verify)\.json|[^/]+/(?:scratch|lavish)/.+|[^/]+/pr/[^/]+\.md)$")  # the team lead's own: the CLI's config, the layers' PR text, and the Lavish question pages

def env_role(role):
    """The COMPOSE_ROLE of a teammate's tab. `guard` keeps every planner, `planner-<ticket>` too, off the code."""
    return role if role in LEAD_ROLES else "planner" if role.startswith("planner-") else "crew"

def restore_crew_env(proj):
    """A teammate's session that comes back without the env its tab was created with (herdr rebuilds the pane after a computer
    restart) is found by its pane in the project's crew records, and gets that env again: otherwise it is taken for an engineering
    manager. A session with a role, outside herdr, or in a pane no record names is left alone."""
    pane = fc_core.session_id()
    if os.environ.get("COMPOSE_ROLE") or not pane:
        return
    for f in sorted((Path(proj) / "results" / "crew").glob("*.json")):
        try:
            c = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(c, dict) and c.get("pane") == pane and c.get("role") and c.get("name"):
            os.environ.update(COMPOSE_ROLE=env_role(c["role"]), COMPOSE_TEAMMATE=c["name"], COMPOSE_PROJECT=Path(proj).name, COMPOSE_REPO=str(Path(proj).resolve().parents[1]))
            return

def restore_pane_env(cwd):
    """restore_crew_env for a hook: the project is found by the hook's cwd, over every worktree of its repo."""
    if fc_core.session_id() and not os.environ.get("COMPOSE_ROLE"):
        for _, proj in fc_core.all_projects(cwd or ".").values():
            restore_crew_env(proj)
            if os.environ.get("COMPOSE_ROLE"):
                break

def guard_decision(tool, path, role):
    """None to allow, else why not. The planner writes Linear and the CLI's JSON; code, tests, and docs are the implementers' and the
    team lead's (a small fix, SKILL.md Rules). The toolsmith edits nothing in the compose repo, in any checkout or worktree of it: it files issues, it does not fix."""
    if role not in (*GUARDED_ROLES, "toolsmith") or tool not in GUARDED_TOOLS or not path:
        return None
    p = Path(path).expanduser().resolve()
    d = next((x for x in [p.parent, *p.parents] if x.exists()), Path("/"))
    if role == "toolsmith":
        theirs = fc_worktree.common_dir(d)
        if (why := fc_worktree.shared_checkout(d, fc_core.CLI_CHECKOUT)) or (theirs is not None and theirs == fc_worktree.common_dir(fc_core.CLI_CHECKOUT)):
            return f"A toolsmith never edits {why or 'the compose repo'}: it only files an issue, and a later job fixes it. Keep scratch files (the issue body) outside the compose repo."
        return None
    if CLI_FILE.search(str(p)):
        return None
    if not fc_core.checkout(d):
        return None  # scratch outside any repository, e.g. a brief in /tmp
    return (f"Planners never edit code, tests, config, or docs ({p.name}). Put it in a task issue for `run`, "
            f"or hand it to a teammate: `compose crew start --role <job> --brief -`.")

def toplevel(path):
    """The worktree root `path` is in, or None."""
    c = fc_core.checkout(path)
    return c.top if c else None

def switch_decision(command, cwd, role, shared):
    """None to allow, else why not. A crew session started without its own worktree runs in the project worktree `shared` with the
    team lead, so a `git checkout` or `git switch` there moves the lead's HEAD, and the stack then reads the wrong task branches.
    Restoring files (`git checkout -- path`) and any checkout in another worktree (`cd`, `git -C`) are fine."""
    if role != "crew" or not command or not shared or not toplevel(shared):
        return None
    here = Path(cwd or ".")
    for segment in re.split(r"&&|\|\||[;|\n]", command):
        try:
            words = shlex.split(segment)
        except ValueError:
            continue
        if words[:1] == ["cd"] and len(words) > 1:
            here = here / Path(words[1]).expanduser()
        if words[:1] != ["git"]:
            continue
        i, where = 1, here
        while i < len(words) and words[i].startswith("-"):  # git's own options; -C and -c take a value
            if words[i] == "-C" and i + 1 < len(words):
                where = where / Path(words[i + 1]).expanduser()
            i += 2 if words[i] in ("-C", "-c") else 1
        verb, rest = (words[i] if i < len(words) else ""), words[i + 1:]
        if verb in ("checkout", "switch") and not restores_files(rest, where) and toplevel(where) == toplevel(shared):
            return (f"`git {verb}` here would move the team lead's HEAD: {shared} is the project worktree, shared with the team lead. Work in a "
                    f"worktree of your own (ask for `crew start --work-repo` or `--cwd`) and run git there with `git -C <worktree>`.")
    return None

def restores_files(rest, where):
    """True when `git checkout <rest>` restores files and leaves HEAD alone: a `--` anywhere (`git checkout <tree-ish> -- <paths>`),
    `-p`/`--patch`, or every argument an existing path under `where` (`git checkout app/page.test.tsx`). An empty `rest` is a
    plain `git checkout`, which moves nothing, and is left to the branch rule's caller: it is denied as the conservative reading."""
    if "--" in rest or rest[:1] in (["-p"], ["--patch"]):
        return True
    args = [a for a in rest if not a.startswith("-")]
    return bool(args) and len(args) == len(rest) and all((Path(where) / a).expanduser().exists() for a in args)

HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*([\"']?)(\w+)\1")

def without_heredoc_bodies(cmd):
    """`cmd` minus the text of its heredocs: that text is data for the command, never shell, so a `>` in it is no redirection."""
    kept, end = [], None
    for line in cmd.split("\n"):
        if end is not None:
            end = None if line.strip() == end else end
            continue
        kept.append(line)
        if m := HEREDOC.search(line):
            end = m.group(2)
    return "\n".join(kept)

ASSIGN = re.compile(r"([A-Za-z_]\w*)=(.*)", re.S)
SEPARATORS = ("&&", "||", ";", "|", "&", "\n", "(", ")")  # the tokens a new command starts after
VAR = re.compile(r"\$(\w+)|\$\{(\w+)\}")

def expand(word, assigned):
    """`word` as the shell reads it: a leading ~, then each $NAME and ${NAME} from the command's own assignments, else the
    environment. A name set nowhere stays as written."""
    return VAR.sub(lambda m: assigned.get(n := m.group(1) or m.group(2), os.environ.get(n, m.group(0))), os.path.expanduser(word))

def edit_paths(ev):
    """The paths a tool call writes, relative ones resolved against the event's cwd, moved by any `cd` before them in the command."""
    ti = ev.get("tool_input") or {}
    cmd = ti.get("command") or ""
    found = [ti.get("file_path") or ti.get("notebook_path")]
    if ev.get("tool_name") == "apply_patch":
        found += re.findall(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", cmd, re.M)
    elif ev.get("tool_name") == "Bash":
        lex = shlex.shlex(without_heredoc_bodies(cmd), posix=True, punctuation_chars="();<>|&\n")  # a newline is a separator, never blank
        lex.whitespace, lex.whitespace_split = " \t\r", True
        try:
            words = list(lex)
        except ValueError:  # an unclosed quote: the shell does not run it either
            words = []
        assigned, here, at_start = {}, Path(ev.get("cwd") or "."), True
        for i, w in enumerate(words):
            if m := ASSIGN.fullmatch(w):
                assigned[m.group(1)] = expand(m.group(2), assigned)
            elif at_start and w == "cd" and i + 1 < len(words) and words[i + 1] not in SEPARATORS:  # a `cd` moves every later relative target
                here = here / expand(words[i + 1], assigned)
            elif w in (">", ">>", ">|", "&>", "&>>") and i + 1 < len(words):
                found.append(str(here / expand(words[i + 1], assigned)))
            at_start = w in SEPARATORS
    return [str(Path(ev.get("cwd") or ".") / p) for p in found if p]

def simple_commands(cmd):
    """Each simple command of a Bash `cmd` as its words, with leading assignments (`BP_HOST= bp ...`) dropped."""
    lex = shlex.shlex(without_heredoc_bodies(cmd), posix=True, punctuation_chars="();<>|&\n")
    lex.whitespace, lex.whitespace_split = " \t\r", True
    try:
        words = list(lex)
    except ValueError:  # an unclosed quote: the shell does not run it either
        return []
    found, cur = [], []
    for w in words + [";"]:
        if w in SEPARATORS:
            found += [cur] if cur else []
            cur = []
        elif cur or not ASSIGN.fullmatch(w):
            cur.append(w)
    return found

DUMPS = ("cat", "less", "more", "bat")  # whole-file dumps: several skill files in one overflow into a tool-results file that is then Read again (#634)

def skill_file(path):
    """Whether `path` is one of compose's skill files (SKILL_FILES), in the skill folder or the compose checkout."""
    p = Path(path).resolve()
    for root in {SKILL_DIR.resolve(), Path(fc_core.CLI_CHECKOUT).resolve()}:
        try:
            rel = p.relative_to(root)
        except ValueError:
            continue
        if any(rel.match(g) and len(rel.parts) == len(Path(g).parts) for g in SKILL_FILES):
            return True
    return False

def bash_decision(command, cwd, role):
    """None to allow, else why not, for a compose session's Bash call: every token it reads stays in its context for every later
    turn (#634). A team lead never drives the browser, and no session dumps compose's skill files whole."""
    if not role or not command:
        return None
    here = Path(cwd or ".")
    for words in simple_commands(command):
        prog = Path(words[0]).name
        if prog == "cd" and len(words) > 1:  # a `cd` moves every later relative path
            here = here / expand(words[1], {})
        if role == "orchestrator" and prog == "bp":
            return ("A team lead never drives the browser: every snapshot and screenshot would stay in your context and be paid again on each later turn. "
                    "The hand test is `compose handtest` (6b); for other browser work (reproducing a ticket, checking a page) start a teammate with "
                    "`compose crew start --project <slug> --role browser --title browser --brief -`, naming what to open and what to report, and read its report.")
        if prog in DUMPS and any(skill_file(here / expand(w, {})) for w in words[1:] if not w.startswith("-")):
            return ("Read compose's skill files with the Read tool, one file at a time and only the section your step needs, never with "
                    f"{prog}: a dump of several overflows into a file that is then read again, and all of it is paid again on every later turn.")
    return None

FIGMA_SERVERS = ("plugin_figma_figma", "claude_ai_Figma")  # the official Figma connector, under either of its names
FIGMA_WRITES = ("use_figma", "create_session")  # its write, and the session a write needs: every other call on it is a read

def figma_decision(tool, role):
    """None to allow, else why not: in a compose session (any role) the official Figma connector takes writes only, `use_figma` and
    the `create_session` it needs; every read goes through Framelink, whose REST calls stay off the connector's daily cap."""
    m = re.fullmatch(r"mcp__(%s)__(\w+)" % "|".join(map(re.escape, FIGMA_SERVERS)), tool or "")
    if not role or not m or m.group(2) in FIGMA_WRITES:
        return None
    return (f"compose: the Figma connector is for writes only (`use_figma`, and the `create_session` it needs); `{m.group(2)}` is a read. "
            "Read through Framelink: `mcp__framelink-figma__get_figma_data` for a node tree, `mcp__framelink-figma__download_figma_images` for images, "
            "or `compose figma tree`.")

LINEAR_USE = {  # a Linear MCP tool's `compose linear` equivalent: what the deny says to run instead ({id} is the call's own id when it names one)
    "get_issue": "compose linear get {id} --body --comments",
    "list_issues": 'compose linear list --search "<terms>" (or --parent <id>, --assignee me, --state <name>, --label <name>; --any-project for every project, --json for a script)',
    "save_issue": ('compose linear create --title "<t>" --file <body.md> to make one, compose linear update {id} (--title, --state, --priority, --add-label, --drop-label, '
                   '--parent, --milestone <name|id|none>, --add-blocked-by, --section|--append|--description with --file) to change one, compose linear assign {id} <me|name|email|none> to set the assignee'),
    "whoami": "compose linear whoami", "get_workspace": "compose linear whoami",
    "list_users": 'compose linear users [--search "<name>"]', "get_user": 'compose linear users --search "<name>"',
    "list_teams": "compose linear teams", "get_team": "compose linear teams", "list_milestones": "compose linear milestones", "get_milestone": "compose linear milestones",
    "list_issue_statuses": "compose linear states [<team key>]", "get_issue_status": "compose linear states [<team key>]",
    "list_issue_labels": "compose linear labels", "create_issue_label": 'compose linear labels --create "<name>"',
    "list_projects": 'compose linear projects [--search "<name>"]', "get_project": 'compose linear projects "<name, slug or url>" --body',
    "save_project": 'compose linear project --section "## <heading>" --file <path> (this repo\'s project only)',
    "list_comments": "compose linear get {id} --comments",
    "save_comment": "compose linear comment {id} --file <body.md> (a new comment; to change one, compose linear delete-comment <comment id> and comment again)",
    "delete_comment": "compose linear delete-comment <comment id> (compose linear get <issue> --comments prints each comment's id)",
    "list_documents": 'compose linear doc list (this repo\'s project) or compose linear doc search "<terms>" (every project)',
    "get_document": "compose linear doc get {id}",
    "save_document": 'compose linear doc create --title "<t>" --file <path>, or compose linear doc update <id> (--section|--append|--description with --file)',
    "extract_images": "compose linear attachments <issue id> lists its uploads, compose linear download <upload url> saves one to a file and prints the path to Read",
    "get_attachment": "compose linear attachments <issue id> (compose linear download <upload url> saves an uploaded file and prints its path)",
}
LINEAR_SAME = {"create_issue": "save_issue", "update_issue": "save_issue", "list_my_issues": "list_issues", "search_issues": "list_issues", "create_comment": "save_comment",
               "update_comment": "save_comment", "list_issue_comments": "list_comments", "get_issue_comments": "list_comments", "create_document": "save_document", "update_document": "save_document"}

def linear_key_set():
    """Whether the active workspace (its own Linear key, else default's) has a key: the one thing `compose linear` needs. Read from the files,
    not through apply_config, which moves keys and exits on a bad config: a hook never stops a tool call for compose's own trouble."""
    try:
        cfg = json.loads(fc_config.CONFIG_PATH.read_text()) if fc_config.CONFIG_PATH.exists() else {}
        return bool(fc_auth.workspace_key(fc_auth.read_auth(fc_config.AUTH_PATH), cfg.get("workspace") or "default", "linear"))
    except (OSError, ValueError, AttributeError):
        return False

def linear_decision(tool, tool_input=None):
    """None to allow, else why not: a tool of a Linear MCP server (the claude.ai connector `mcp__claude_ai_Linear__*`, `mcp__linear__*`, a plugin's) in any
    session, with or without a role, where the workspace has a Linear key, so `compose linear` can do the work. Without a key, or with
    COMPOSE_ALLOW_LINEAR_MCP set in the session's environment, it stands. The reason names the equivalent command."""
    m = re.fullmatch(r"mcp__(.+?)__(.+)", tool or "")
    if not m or "linear" not in m.group(1).lower() or os.environ.get("COMPOSE_ALLOW_LINEAR_MCP") or not linear_key_set():
        return None
    name = m.group(2).lower().replace("-", "_")
    ti = tool_input if isinstance(tool_input, dict) else {}
    ident = next((v for v in (ti.get("id"), ti.get("issueId"), ti.get("issue")) if isinstance(v, str) and re.fullmatch(r"[\w:./-]{1,80}", v)), "<id>")
    use = LINEAR_USE.get(LINEAR_SAME.get(name, name))
    how = (f"Instead: {use.replace('{id}', ident)}" if use else f"compose linear has no verb for `{m.group(2)}`: `compose linear --help` lists what it has, and for the rest ask the product owner instead of using the MCP")
    return (f"compose: this machine's Linear work goes through `compose linear`, never the Linear MCP (`{m.group(2)}`): it uses the workspace's own key, prints one line "
            f"per item instead of the whole issue into your context, and keeps the fleet's one rate limit. {how}."
            + (" Add --any-project for an issue outside this repo's Linear project; `compose linear --help` lists every verb." if use else ""))

def cmd_guard(a):
    """Claude Code PreToolUse hook (the plugin's hooks.json): deny the team lead's file edits inside a repository, a crew
    session's branch switch in the shared project worktree, a team lead's `bp` and a dump of the skill files (bash_decision), any compose session's read on the Figma connector, and every session's Linear MCP tool."""
    try:
        ev = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    ti = ev.get("tool_input") or {}
    restore_pane_env(ev.get("cwd"))  # a restored pane has lost its env (compose.py does the same for commands)
    role = os.environ.get("COMPOSE_ROLE")
    bash = ev.get("tool_name") == "Bash"
    why = (switch_decision(ti.get("command"), ev.get("cwd"), role, os.environ.get("COMPOSE_REPO")) or bash_decision(ti.get("command"), ev.get("cwd"), role)) if bash else None
    why = why or next(filter(None, (guard_decision(ev.get("tool_name"), p, role) for p in edit_paths(ev))), None)
    why = why or figma_decision(ev.get("tool_name"), role) or linear_decision(ev.get("tool_name"), ti)
    if why:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": why}}))

SKILL_DIR = Path.home() / ".claude" / "skills" / "compose"  # the main checkout every live session reads: a merge changes it
SKILL_SEEN = fc_config.CONFIG_PATH.parent / "skill-seen"  # one file per session: the skill files' blob hashes it last saw
# ponytail: never pruned, a few hundred bytes per session; prune by mtime if the directory grows
SKILL_FILES = ("SKILL.md", "sections/*.md", "commands/*.md")

def skill_hashes():
    """Each skill file's git blob hash, by absolute path."""
    files = sorted(f for g in SKILL_FILES for f in SKILL_DIR.resolve().glob(g))
    if not files:
        raise FileNotFoundError(SKILL_DIR)
    return {str(f): hashlib.sha1(b"blob %d\0" % len(b := f.read_bytes()) + b).hexdigest() for f in files}

def skill_changed(seen, cur):
    """The skill files whose hash differs between two skill_hashes() results: changed, added, or removed."""
    return sorted(p for p in cur.keys() | seen.keys() if cur.get(p) != seen.get(p))

def skill_notice(session):
    """Record the skill version this session sees; the notice naming what changed since it last saw one, else None."""
    if not session:  # no session id: every such caller would share one file
        return None
    cur, f = skill_hashes(), SKILL_SEEN / f"{session}.json"
    seen = json.loads(f.read_text()) if f.exists() else None
    if seen != cur:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(cur))
    changed = skill_changed(seen or {}, cur)
    if seen is None or not changed:
        return None
    return f"compose's skill changed since you read it: {', '.join(changed)}. Re-read only those files before acting; nothing else changed."

AWAY_SECONDS = 1800  # the product owner's prompt after this long a silence, or after a compaction, opens with what happened meanwhile

def _stamp(at):
    try:
        return datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None

def return_note(ev, now=None):
    """For a session the product owner prompts (one without a role): the note that makes their first prompt after AWAY_SECONDS of silence,
    or after a compaction, open with what happened meanwhile and what waits on them; None otherwise, and on any failure. The silence is
    measured from their previous prompt in the transcript, not counting what compose typed into the pane (the handoff, compact and resume
    prompts), and a prompt compose typed gets no note itself."""
    try:
        if os.environ.get("COMPOSE_ROLE") or not ev.get("transcript_path"):
            return None
        rows = fc_transcript.records(Path(ev["transcript_path"]))
        prompts = [p for p in fc_transcript.owner_prompts(rows) if _stamp(p["at"]) is not None]
        if prompts and prompts[-1]["text"] == ev.get("prompt", ""):
            prompts.pop()  # the prompt being submitted, when the transcript already holds it
        pane = fc_core.session_id()
        if pane and fc_compactlog.was_typed(pane, ev.get("prompt", ""), None):
            return None
        last = next((p for p in reversed(prompts) if not (pane and fc_compactlog.was_typed(pane, p["text"], None))), None)
        if last is None:
            return None
        gap = (time.time() if now is None else now) - _stamp(last["at"])
        compacted = sum(1 for c in fc_transcript.compactions(rows) if isinstance(c["at"], str) and c["at"] > last["at"])
        if gap < AWAY_SECONDS and not compacted:
            return None
        ago = f"{int(gap // 3600)}h {int(gap % 3600 // 60)}m" if gap >= 3600 else f"{int(gap // 60)}m"
        return (f"The product owner's previous prompt was {ago} ago" + (f", and your context compacted {compacted} time(s) since" if compacted else "")
                + ". Open with what happened while they were away and what waits on them, in a few lines from your handoff, `compose status`, "
                "`compose waiting` and `compose decisions`; then answer this prompt.")
    except Exception:
        return None

FOOTER_RERUN = ("If you ran `compose decide`, `compose ack`, `compose waiting no`, a push or `compose resume`, or cleared an agent's prompt in this turn, run `compose waiting --footer` "
                "again and end with what it prints (nothing printed means no footer).")  # the lines handed at the turn's start are stale once it closes an item

def waiting_note(ev):
    """For the engineering manager's session (one without COMPOSE_ROLE): the note that hands it the waiting footer to end its message to the
    product owner with, unchanged (read without asking the terminal host: a prompt never waits on it); None for a teammate, when nothing unseen stops work, and on any failure."""
    try:
        if os.environ.get("COMPOSE_ROLE"):
            return None
        lines = fc_waiting.footer(fc_waiting.gather(ev.get("cwd") or os.getcwd(), probe=False))
        return ("These wait on the product owner. End your message to them with these lines, unchanged, and do not put the asks in your own words again. "
                f"{FOOTER_RERUN}\n" + "\n".join(lines)) if lines else None
    except Exception:  # noqa: BLE001 - the waiting list never stops a hook
        return None

def _notes(*makers):
    """What each maker returns, the empty ones and the ones that raise left out: a note that cannot be made never costs the session the others
    (the skill's files cannot be read while a merge or an update rewrites them)."""
    notes = []
    for make in makers:
        try:
            notes.append(make())
        except Exception:  # noqa: BLE001
            pass
    return [n for n in notes if n]

def wake_notes(session, repo):
    """What a parked watch's wake tells the session (a wake is a prompt the UserPromptSubmit hook never sees): the skill notice and the
    waiting note, the empty ones left out; never raises, and a note that fails leaves the other."""
    return _notes(lambda: skill_notice(session), lambda: waiting_note({"cwd": str(repo)}))

def cmd_skillcheck(a):
    """Claude Code UserPromptSubmit and PostToolUse(Skill) hook: a session with a role, or one that loaded the compose skill
    (the Skill tool, or a typed /compose command), hears once when the skill's files changed, and a session the product owner prompts
    hears when that prompt comes after a while away (return_note) and what waits on them (waiting_note). A note that fails leaves the others;
    any other error prints nothing."""
    try:
        ev = json.load(sys.stdin)
        session = re.sub(r"[^\w-]", "", ev.get("session_id") or "")
        if not session:
            return
        loads = "/" + (ev.get("tool_input") or {}).get("skill", "") if ev.get("hook_event_name") == "PostToolUse" else ev.get("prompt", "")
        sigils = "|".join(re.escape(h["sigil"]) for h in fc_harness.HARNESSES.values() if h.get("sigil"))
        prompted, notes = ev.get("hook_event_name") == "UserPromptSubmit", []
        if re.match(rf"/compose(:|\s|$)|(?:{sigils or '(?!)'})compose(-|\s|$)", loads):
            _notes(lambda: skill_notice(session))  # the version it loads now is the one it read
            notes = _notes(lambda: waiting_note(ev)) if prompted else []  # what waits on the product owner opens a new session's first message
        elif os.environ.get("COMPOSE_ROLE") or (SKILL_SEEN / f"{session}.json").exists():
            notes = _notes(lambda: skill_notice(session), lambda: return_note(ev), lambda: waiting_note(ev)) if prompted else []
        if notes:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "\n".join(notes)}}))
    except Exception:
        pass
