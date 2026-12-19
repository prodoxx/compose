import hermetic  # first: no test sees the real home
import subprocess
from unittest import mock


class Git:
    """A repository as a commit graph that answers the git calls fc_drift makes. `commits`: {name: {"parents": [...], "who": email,
    "at": author date, "subject": text, "ct": committer date}} (all but parents optional); `refs`: {branch or remote-tracking ref: commit}.
    A commit name is its hash. Compose runs no git in a test (tests/hermetic.py), so every call lands here and is kept in `calls`."""
    def __init__(self, commits, refs, on="main"):
        self.commits = {c: {"parents": [], "who": "dev@x", "at": 0, "ct": 0, "subject": c, "patch": c.rstrip("'"), **m} for c, m in commits.items()}
        self.refs, self.on, self.calls, self.refuse, self.remote = dict(refs), on, [], set(), {}  # remote: {"refs/heads/b": commit} on origin

    def anc(self, c):
        out, todo = set(), [self.refs.get(c, c)]
        while todo:
            x = todo.pop()
            if x and x not in out:
                out.add(x)
                todo += self.commits[x]["parents"]
        return out

    def base(self, a, b):
        common = self.anc(a) & self.anc(b)
        return max(common, key=lambda c: len(self.anc(c))) if common else ""

    def span(self, spec):
        """The commits of `a..b`, oldest first."""
        a, _, b = spec.partition("..")
        return sorted(self.anc(b) - self.anc(a), key=lambda c: len(self.anc(c)))

    def sh(self, cmd, cwd=None, check=True, env=None, **kw):
        self.calls.append(cmd[1:])
        g, out, rc = cmd[1:], "", 0
        if g[0] == "merge-base" and g[1] == "--is-ancestor":
            rc = 0 if self.refs.get(g[2], g[2]) in self.anc(g[3]) else 1
        elif g[0] == "merge-base":
            out = self.base(g[1], g[2])
        elif g[0] == "merge-tree":  # a commit's "squashed_in": the commit that holds its whole change already, so merging it there changes nothing
            out = f"tree-{g[-2]}" if self.commits[g[-1]].get("squashed_in") == g[-2] else "tree-merged"
        elif g[0] == "for-each-ref":  # the local branches the patterns name, as `<branch> <tip>`
            out = "\n".join(f"{b} {c}" for p in g if p.startswith("refs/heads/") for b, c in self.refs.items() if b == p.removeprefix("refs/heads/") and not b.startswith("origin/"))
        elif g[0] == "rev-parse" and g[-1].endswith("^{tree}"):
            out = f"tree-{g[-1].removesuffix('^{tree}')}"
        elif g[0] == "show" and ("--numstat" in g or "--name-only" in g):
            out = "" if "--diff-filter=D" in g else f"1\t0\t{self.commits[g[-1]].get('file', 'app.ts')}"
        elif g[0] == "rev-parse":
            want = [a for a in g[1:] if not a.startswith("-")][0]
            out = self.refs.get(want, want if want in self.commits else "")
            rc = 0 if out else 1
        elif g[0] == "rev-list" and "--count" in g:
            out = str(len(self.span(g[-1])))
        elif g[0] == "rev-list":
            out = "\n".join(reversed(self.span(g[-1])) if "--reverse" not in g else self.span(g[-1]))
        elif g[0] == "branch" and g[1] == "--show-current":
            out = self.on
        elif g[0] == "update-ref":
            self.refs[g[-2].removeprefix("refs/heads/")] = g[-1]
        elif g[0] == "reset":
            rc = 1 if "reset" in self.refuse else 0
            if not rc:
                self.refs[self.on] = self.refs.get(g[-1], g[-1])
        elif g[0] == "branch" and g[1] == "-f":
            rc = 1 if "branch" in self.refuse else 0
            if not rc:
                self.refs[g[2]] = self.refs.get(g[3], g[3])
        elif g[0] == "log":  # `log [--reverse|-1] --format=... a..b`, or `--cherry-pick --right-only a...b ^c`: patch-equal commits cancel
            revs = [a for a in g[1:] if not a.startswith("-")]
            spec, gone = [a for a in revs if not a.startswith("^")][0], set().union(*(self.anc(a[1:]) for a in revs if a.startswith("^")))
            if "-1" in g:
                found = [self.refs.get(spec, spec)]
            elif "..." in spec:
                left, _, right = spec.partition("...")
                theirs = {self.commits[c]["patch"] for c in self.anc(left) - self.anc(right) - gone}
                found = [c for c in self.span(f"{left}..{right}") if c not in gone and self.commits[c]["patch"] not in theirs]
            else:
                found = [c for c in self.span(spec) if c not in gone]
            tab = "--format=%H%x09%ae%x09%at%x09%s" in g  # else `%h %s`
            out = "\n".join((f"{c}\t{self.commits[c]['who']}\t{self.commits[c]['at']}\t{self.commits[c]['subject']}" if tab else f"{c} {self.commits[c]['subject']}") for c in found)
        elif g[0] == "show":
            out = f"{g[-1]} {self.commits[g[-1]]['subject']}"
        elif g[0] == "fetch":
            rc = 1 if "fetch" in self.refuse else 0
            for spec in g:
                src, _, dst = spec.lstrip("+").partition(":")
                if not rc and dst.startswith("refs/remotes/") and src in self.remote:
                    self.refs[dst.removeprefix("refs/remotes/")] = self.remote[src]
        elif g[0] == "ls-remote":
            out = "\n".join(f"{sha}\t{ref}" for ref, sha in self.remote.items() if ref in g)
            rc = 1 if "ls-remote" in self.refuse else 0
        r = subprocess.CompletedProcess(cmd, rc, out + ("\n" if out else ""), "git said no" if rc else "")
        if rc and check:
            raise RuntimeError(f"{cmd}")
        return r

    def patched(self, test, *modules):
        """Patch fc_core.sh of every module that holds one with this repository's, for the test's length."""
        for m in modules:
            p = mock.patch.object(m, "sh", self.sh)
            p.start(); test.addCleanup(p.stop)
        return self
