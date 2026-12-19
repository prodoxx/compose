"""`crew start --brief`: the brief text, from stdin, from a file the value names, or the value itself; and `--cwd`, a folder that must exist."""
import os, re, sys
from pathlib import Path

# what `crew start` itself puts before the task: the preamble, then a worktree line
OWN = re.compile(r"\AYou are [^\n]*, teammate on compose project .*?before you report done\.\n\n"
                 r"(?:(?:Your session runs in the project worktree|You work in your own worktree)[^\n]*\n\n)?", re.S)

# a command that failed on its arguments, piped in with 2>&1: argparse's usage and error lines are all the brief would hold (#633)
USAGE_ERROR = re.compile(r"^usage: (\S+ \S+).*?^\1: error: ([^\n]+)$", re.S | re.M)

# one word that reads as a path: a slash in it, or a .md/.txt ending. A brief is a sentence, so a lone word like that is a file that is not there
PATH_LIKE = re.compile(r"\S*/\S*|\S+\.(?:md|markdown|txt)", re.I)

def folder(value, flag):
    """`value`, the `flag` folder of a crew start, or exit naming the folder looked for: a relative one is read from where the command runs, not from the project."""
    if value and not Path(value).expanduser().is_dir():
        sys.exit(f"{flag} {value} is not a folder (looked for {Path(value).expanduser().resolve()}, from {os.getcwd()}); pass an absolute path")
    return value

def brief_text(value, target):
    """`-` reads stdin, a value naming an existing file is that file's text, anything else is the text. `target` is the file the start
    writes the brief to: when the lead wrote its task there, the file is read before it is rewritten, minus a preamble an earlier start put in."""
    if value == "-":
        text = sys.stdin.read()
        if m := USAGE_ERROR.search(text):
            sys.exit(f"crew start: the brief on stdin is {m.group(1)}'s usage error ({m.group(2)}), not a task: fix that command and start again")
        return text
    try:
        f = Path(value.strip()) if value and "\n" not in value else None
        if not (f and f.is_file()):
            if f and PATH_LIKE.fullmatch(value.strip()):  # a relative path of the project's, run from another folder: its words must never become the task
                sys.exit(f"--brief {value} is not a file (looked for {f.resolve()}, from {os.getcwd()}): pass the file's absolute path, or the brief text itself")
            return value
        text = f.read_text()
        return OWN.sub("", text) if f.resolve() == Path(target).resolve() else text
    except (OSError, UnicodeDecodeError):
        return value
