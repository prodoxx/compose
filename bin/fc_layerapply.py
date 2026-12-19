import hashlib, json, os, re, subprocess, tempfile
from pathlib import Path
import fc_core, fc_layercache


def applies_without(repo, c, drop, files):
    """Whether commit c applies to its parent with the earlier commits `drop` taken out of `files` first: what a cherry-pick of c
    meets in a layer below theirs. Checked on a scratch index, so the repo's own index and tree are untouched."""
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(d, "index")}
        git = lambda *a, patch=None: subprocess.run(["git", *a], cwd=repo, input=patch, capture_output=True, env=env).returncode == 0
        diff = lambda x, *paths: subprocess.run(["git", "diff", "--binary", f"{x}^", x, "--", *paths], cwd=repo, capture_output=True, check=True).stdout
        return git("read-tree", f"{c}^") and all(git("apply", "--cached", "-R", patch=diff(p, *sorted(files))) for p in reversed(drop)) \
            and git("apply", "--cached", patch=diff(c))

def supersedes(repo, c, earlier):
    """Whether commit c takes out a line that one of the `earlier` commits added: it rewrites what they put there, as opposed to adding
    beside it. Import lines and lines with no word in them (a closing bracket) are shared by unrelated edits and prove nothing."""
    lines = lambda x, sign: {l[1:].strip() for l in fc_core.sh(["git", "show", "--format=", "--no-renames", x], repo).stdout.splitlines()
                             if l[:1] == sign and l[:3] != sign * 3}
    meaningful = lambda l: re.search(r"\w", l) and not l.startswith(("import ", "from "))
    added = set().union(*(lines(x, "+") for x in earlier))
    return any(meaningful(l) and l in added for l in lines(c, "-"))

def commit_key(repo, c):
    """What names a commit across rebuilds and rebases, which change its hash: its author, author date, and the files it touches."""
    if known := fc_layercache.info(c):
        who, files = known["who"], " ".join(known["files"]).split()
    else:
        who = fc_core.sh(["git", "show", "-s", "--format=%an <%ae> %aI", c], repo).stdout.strip()
        files = fc_core.sh(["git", "show", "--name-only", "--no-renames", "--format=", c], repo).stdout.split()
    return hashlib.sha1("\0".join([who, *sorted(files)]).encode()).hexdigest()[:16]

def rewords(proj):
    """{commit_key: {"message", "was"}}: the messages `compose reword` chose, applied to the layers every time they are rebuilt."""
    f = Path(proj) / "rewords.json"
    return json.loads(f.read_text()) if f.exists() else {}
