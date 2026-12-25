"""What spec-check asks of one task for its proof labels: that its `files:` and `test:` agree with them, and that it stays small enough for one fast turn."""
import re

import fc_reads, fc_worktree


def label_gaps(meta, proofs, at_base=None):
    """Where a task's `files:` and `test:` disagree with its criteria's labels `proofs`; [] for an unlabelled task, one with a protected test and one that only deletes.
    A task with no `test` label owns no new test file. One that `at_base(path)` says is already at the task's base it may own: a rename, a delete or
    reworded copy has to update the test that pins it. With no `at_base` every test file counts as new."""
    if proofs is None or meta["protected"] or not meta["files"]:
        return []
    if tested := [str(n) for n, p in enumerate(proofs, 1) if p == "test"]:
        return [] if fc_reads.tests_run(meta["files"], meta["test"]) else [
            f"criteri{'on' if len(tested) == 1 else 'a'} {', '.join(tested)} {'is' if len(tested) == 1 else 'are'} labelled `test`: name the unit's test file in `files:` and run it in `test:`"]
    own = [f for f in meta["files"] if fc_reads.test_file(f) and not (at_base and at_base(f))]
    new_case = re.match(r"grep\s+-q", meta["test"]) and any(fc_reads.test_file(w.strip("'\"")) for w in meta["test"].split())
    drop = f"drop {', '.join(own)} from `files:` and " if own else ""
    return [f"no criterion of this task is labelled `test`: {drop}make `test:` an existing check"] if own or new_case else []


MAX_TASK_FILES, MAX_TASK_BRIEF = 2, 2500  # the size the fast implementers pass first try; bigger ones are where they miss

def too_big(meta, proofs=None):
    """Why a task is too big for one fast turn, or None. Cheap signals only: files it owns and the length of its brief.
    A lockfile it names is regenerated, not written, so it counts toward neither the cap nor the branch's lines. The test file a `test` label in `proofs` asks for is outside the cap too.
    A hand task is never dispatched, so no implementer reads its brief or misses on its size."""
    if meta.get("kind") == "hand":
        return None
    why = []
    owned = [f for f in meta["files"] if not fc_worktree.GENERATED_RE.search(f) and f not in (fc_reads.tests_run(meta["files"], meta["test"])[:1] if "test" in (proofs or ()) else ())]
    if len(owned) > MAX_TASK_FILES:
        why.append(f"owns {len(owned)} files (max {MAX_TASK_FILES})")
    if len(meta.get("body") or "") > MAX_TASK_BRIEF:
        why.append(f"brief is {len(meta['body'])} chars (max {MAX_TASK_BRIEF})")
    return "; ".join(why) or None
