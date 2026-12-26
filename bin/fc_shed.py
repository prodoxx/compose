import fcntl, json, os, signal, subprocess, time
from pathlib import Path
import fc_worktree, fc_crew, fc_fleet, fc_load, fc_started

EMPTY = {"hold": None, "freed": [], "hot": None, "paused": []}
STUCK_EVERY = 600  # seconds between two tells that memory pressure holds sessions paused
PAUSE_STEP, RESUME_STEP = 60, 10  # seconds between two pauses, and between two resumes: a session paused for load comes back soon after it falls

def home():
    return Path(os.path.expanduser("~")) / ".compose"

def state():
    try:
        return json.loads((home() / "shed.json").read_text())
    except (OSError, ValueError):
        return {**EMPTY, "freed": [], "paused": []}

def table(timeout=None):
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pcpu=,command="], capture_output=True, text=True, timeout=timeout).stdout
    rows = []
    for line in out.splitlines():
        p = line.split(None, 3)
        if len(p) == 4:
            rows.append((int(p[0]), int(p[1]), float(p[2]), p[3]))
    return rows

def tree(pid, table):
    found = [pid]
    for p, pp, _, _ in table:
        if pp in found and p not in found:
            found.append(p)
    return found

def hottest(table, ours):
    rows = [r for r in table if r[0] not in ours]
    return max(rows, key=lambda r: r[2]) if rows else None

def largest(ours, timeout=None):
    """(pid, GB, name) of the process outside `ours` that holds the most memory, else None: what to quit when memory pressure holds."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,rss=,comm="], capture_output=True, text=True, timeout=timeout).stdout
    rows = [(int(p[0]), int(p[1]) / 1048576, os.path.basename(p[2])) for p in (line.split(None, 2) for line in out.splitlines())
            if len(p) == 3 and int(p[0]) not in ours]
    return max(rows, key=lambda r: r[1]) if rows else None

def fold(lines):
    """`lines` with several `shed=resumed` ones told as one (#586): what resumed is a count, not a wake each."""
    back = [l for l in lines if l.startswith("event shed=resumed pid=")]
    if len(back) < 2:
        return lines
    names = ",".join(sorted({l.split(" project=", 1)[1] for l in back}))
    return [l for l in lines if l not in back] + [f"event shed=resumed n={len(back)} project={names}"]

def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

def signal_tree(pids, sig):
    for p in pids:
        try:
            os.kill(p, sig)
        except (ProcessLookupError, PermissionError):  # exited since the ps read, or not ours: the rest of the tree still gets it
            pass

def stopped(pid):
    """Whether `pid` is in the stopped state (ps shows T)."""
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip().startswith("T")

def holds(rows, pids, *cmds):
    """Whether a process of the tree `pids` runs one of `cmds` (a substring of its command line)."""
    return any(x in c for p, _, _, c in rows if p in pids for x in cmds)

def mid_turn(r):
    """Whether the teammate of record `r` is on a turn (#611): stopped while its reply streams, its API connection can be gone when it
    wakes, and it asks a person to resend. A record with no pane (an implementer, an older teammate) is not looked up."""
    return bool(r.get("pane")) and fc_fleet.agent_status(r["pane"]) == "working"

def quiet_from(slug, now):
    """The time before which a silence in project `slug` does not count (#627): now while the shed holds one of its sessions stopped,
    which can move nothing, and the moment the last one resumed, whose clock starts again then."""
    s = state()
    return now if any(e["project"] == slug for e in s["paused"]) else (s.get("resumed") or {}).get(slug, 0)

def stopped_in(proj):
    """The fc_started records of the live sessions of project directory `proj` that the shed holds stopped. Joined by pid: shed.json
    keeps only the slug, and slugs repeat across repos. Reads only; a damaged shed.json is nothing stopped."""
    try:
        pids = {e["pid"] for e in state()["paused"]}
    except (KeyError, TypeError):
        return []
    if not pids:
        return []
    here = Path(proj).resolve()
    return [r for r in fc_started.entries() if r["alive"] and r["pid"] in pids and r["project"] and Path(r["project"]).resolve() == here]

def why_freeable(r):
    if r["waiter"] and not alive(r["waiter"]):
        return "waiter gone"
    if r["project"] and not (Path(r["project"]) / "verify.json").exists():
        return "project ended"
    if r["until"] and r["until"] < time.time():
        return "past its limit"

def tick():
    if fc_load.off():  # the load gate switched off holds nothing, so there is nothing to shed
        return []
    d = home()
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "shed.lock", "a+") as lock:  # a+: a tick that finds it held must not wipe the holder's pid
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            holder = int(lock.read() or 0)
            if holder and stopped(holder):  # a stopped holder never lets go: let it finish its tick
                signal_tree([holder], signal.SIGCONT)
            return []
        lock.seek(0)
        lock.truncate()
        lock.write(str(os.getpid()))
        lock.flush()
        s = state()
        st = fc_load.update()
        held = bool(st and st["held"])
        if not held and not s["paused"]:
            s["hold"] = s["hot"] = None
            fc_load.write(d / "shed.json", json.dumps(s))
            return []
        lines = []
        if held:
            if s["hold"] is None:
                s["hold"] = {"n": st.get("n", 1), "at": st.get("at", time.time())}
            rows = table()
            me = os.getpid()  # never signal the tree this tick runs in: a SIGSTOP would freeze it holding the lock
            recs = fc_started.entries()
            ours = set()
            for r in recs:
                ours.update(tree(r["pid"], rows))
            for r in recs:
                name = os.path.basename(r["project"]) if r["project"] else "-"
                if not r["alive"]:
                    fc_started.forget(r["pid"])
                    cwd = r["cwd"]
                    if r["kind"] == "teammate" and cwd and not any(o["kind"] == "teammate" and o["alive"] and o["cwd"] == cwd for o in recs):
                        fc_worktree.stop_listeners_under(cwd)
                        why = "dev server of a done crew"
                        s["freed"].append({"pid": r["pid"], "kind": r["kind"], "project": name, "why": why, "at": time.time()})
                        lines.append(f"event shed=freed pid={r['pid']} kind={r['kind']} project={name} why={why}")
                    continue
                why = why_freeable(r)
                pids = tree(r["pid"], rows)
                if not why or me in pids or holds(rows, pids, "compose verify"):
                    continue
                signal_tree(pids, signal.SIGTERM)
                fc_started.forget(r["pid"])
                s["freed"].append({"pid": r["pid"], "kind": r["kind"], "project": name, "why": why, "at": time.time()})
                lines.append(f"event shed=freed pid={r['pid']} kind={r['kind']} project={name} why={why}")
            memory = (st["memory"] or 0) >= 2
            if s["hot"] is None and memory and (big := largest(ours)):
                s["hot"] = {"pid": big[0], "gb": round(big[1], 1), "command": big[2]}
                lines.append(f"event shed=hot pid={big[0]} memory={big[1]:.1f}GB command={big[2]} (not started by compose, left alone)")
            elif s["hot"] is None and (row := hottest(rows, ours)):
                cmd = os.path.basename(row[3].split()[0])
                s["hot"] = {"pid": row[0], "cpu": row[2], "command": cmd}
                lines.append(f"event shed=hot pid={row[0]} cpu={row[2]:.0f} command={cmd} (not started by compose, left alone)")
            now, step, low = time.time(), s.get("step_at"), fc_load.limits()["low"]
            if (st["memory"] == 4 or now - s["hold"]["at"] >= 120) and (step is None or now - step >= PAUSE_STEP):
                done, looked = {e["pid"] for e in s["paused"]}, False
                for r in sorted(recs, key=lambda r: r["at"], reverse=True):
                    pids = tree(r["pid"], rows)
                    # a `compose crew start` waiting at the load gate runs in its teammate's tree: stopped with it, it never sees the gate open (#610)
                    if (r["alive"] and r["kind"] in ("implementer", "teammate") and r["pid"] not in done
                            and me not in pids and not holds(rows, pids, "compose verify", "compose crew start")):
                        if mid_turn(r):
                            looked = True
                            continue
                        name = os.path.basename(r["project"]) if r["project"] else "-"
                        signal_tree(pids, signal.SIGSTOP)
                        s["paused"].append({"pid": r["pid"], "kind": r["kind"], "project": name, "at": now})
                        s["step_at"] = now
                        lines.append(f"event shed=paused pid={r['pid']} kind={r['kind']} project={name}  (resumes in reverse once {fc_load.ends(st, low)})")
                        break
                else:
                    if looked:  # every one that could be paused is on a turn: ask the host again next minute, not on every tick
                        s["step_at"] = now
            if memory and s["paused"] and now - (s.get("stuck_at") or 0) >= STUCK_EVERY:
                s["stuck_at"], big = now, largest(ours)
                tell = (f"memory pressure level {st['memory']} holds {len(s['paused'])} session(s) stopped: they are not working, and a stopped session keeps its memory, so this may not clear by itself. "
                        + (f"The largest process compose did not start is {big[2]} (pid {big[0]}, {big[1]:.1f} GB): quit it, or close finished teammates" if big else "Quit a large app, or close finished teammates"))
                fc_crew.desktop_notify("compose: memory", tell)
                lines.append(f"event tell={tell!r}")
        else:
            s["hold"] = s["hot"] = s["stuck_at"] = None
            now, step, low = time.time(), s.get("step_at"), fc_load.limits()["low"]
            if s["paused"] and st["avg"] < low and (step == s["paused"][-1]["at"] or now - step >= RESUME_STEP):
                e = s["paused"].pop()
                signal_tree(tree(e["pid"], table()), signal.SIGCONT)
                s["step_at"] = s.setdefault("resumed", {})[e["project"]] = now
                lines.append(f"event shed=resumed pid={e['pid']} kind={e['kind']} project={e['project']}")
        fc_load.write(d / "shed.json", json.dumps(s))
        return lines
