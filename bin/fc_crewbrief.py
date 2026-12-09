"""`crew start --brief`: the brief text, from stdin, from a file the value names, or the value itself."""
import re, sys
from pathlib import Path

# what `crew start` itself puts before the task: the preamble, then a worktree line
OWN = re.compile(r"\AYou are [^\n]*, teammate on compose project .*?before you report done\.\n\n"
                 r"(?:(?:Your session runs in the project worktree|You work in your own worktree)[^\n]*\n\n)?", re.S)

def brief_text(value, target):
    """`-` reads stdin, a value naming an existing file is that file's text, anything else is the text. `target` is the file the start
    writes the brief to: when the lead wrote its task there, the file is read before it is rewritten, minus a preamble an earlier start put in."""
    if value == "-":
        return sys.stdin.read()
    try:
        f = Path(value.strip()) if value and "\n" not in value else None
        if not (f and f.is_file()):
            return value
        text = f.read_text()
        return OWN.sub("", text) if f.resolve() == Path(target).resolve() else text
    except (OSError, UnicodeDecodeError):
        return value
