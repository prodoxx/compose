"""The machine-wide load hold: one state file under ~/.compose that every process reads and moves."""
import ctypes, ctypes.util, fcntl, json, os, threading, time
from pathlib import Path

import fc_config

WAIT_POLL = 2


def limits():
    cores = os.cpu_count() or 1
    cfg = fc_config.load_marks()
    high, low = fc_config.load_defaults(cfg)
    return {"cores": cores, "high": high, "low": low, "warn": cfg.get("warn", cores * 1.25)}


def reason(e, lim):
    """Why a `held` entry held, in the marks `lim` of the process that decided it."""
    return f"memory pressure level {e['level']}" if e.get("why") == "memory" else f"load {e['avg']:.1f} above {lim['high']:.1f}"


def ends(e, low):
    """What ends a hold, in the words of its line: the memory pressure clearing as well when the state or entry `e` says memory holds it (#585)."""
    return f"the memory pressure clears and the load is below {low:.1f}" if e.get("why") == "memory" or (e.get("memory") or 0) >= 2 else f"the load falls below {low:.1f}"


def off(force=False):
    return bool(force) or os.environ.get("COMPOSE_NO_LOAD") == "1"


def write(path, text):
    """Replace a state file whole: a reader in another process sees the old file or the new one, never half of it."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def _read(path):
    state = {"held": False, "since": None, "n": 0, "log": [], "warn": False, "claimed": []}
    try:
        state.update(json.loads(path.read_text()))
    except FileNotFoundError:
        pass
    return state


def kinds(state, avg, mem, lim):
    """What `avg` and the memory level `mem` change in `state`. A hold and a warning end below the `low` in the config now, whoever began them: every process reads the same marks, so a hold made under marks since edited does not outlive them."""
    out = []
    if (avg > lim["high"] or (mem or 0) >= 2) and not state["held"]:
        out.append("held")
    elif avg < lim["low"] and (mem or 0) < 2 and state["held"]:
        out.append("released")
    if lim["warn"] <= avg < lim["high"] and not state["warn"]:
        out.append("warn")
    elif avg < lim["low"] and state["warn"]:
        out.append("cleared")
    return out


def look(avg=None):
    """The hold and the warning as `update` would leave them, writing nothing: a panel that polls neither moves the hold nor adds an entry a watch tells."""
    if avg is None:
        avg = os.getloadavg()[0]
    mem, state = memory_level(), _read(Path.home() / ".compose" / "load.json")
    new = kinds(state, avg, mem, limits())
    held = "held" in new or state["held"] and "released" not in new
    return {"held": held, "warn": "warn" in new or state["warn"] and "cleared" not in new,
            "why": ("memory" if (mem or 0) >= 2 else "load") if held else None, "avg": avg, "memory": mem}


def update(avg=None):
    if avg is None:
        avg = os.getloadavg()[0]
    lim = limits()
    home = Path.home() / ".compose"
    path = home / "load.json"

    mem = memory_level()

    state = _read(path)
    new = []
    if kinds(state, avg, mem, lim):
        home.mkdir(parents=True, exist_ok=True)
        with open(home / "load.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = _read(path)
            state["memory"] = mem
            for kind in kinds(state, avg, mem, lim):
                state["n"] += 1
                entry = {"n": state["n"], "at": time.time(), "kind": kind, "avg": float(avg)}
                entry["limits"] = lim  # the marks that decided it, for the line that tells it
                if kind in ("held", "released"):
                    entry["why"] = "memory" if (mem or 0) >= 2 else "load"
                    if entry["why"] == "memory":
                        entry["level"] = mem
                    state["held"] = kind == "held"
                    state["since"] = entry["at"] if state["held"] else None
                else:
                    state["warn"] = kind == "warn"
                state["log"] = (state["log"] + [entry])[-50:]
                new.append(entry)
            write(path, json.dumps(state))
    return {**state, "avg": avg, "memory": mem, "new": new}


def held(force=False):
    return False if off(force) else update()["held"]


def since(n):
    path = Path.home() / ".compose" / "load.json"
    try:
        log = json.loads(path.read_text())["log"]
    except FileNotFoundError:
        return []
    return [e for e in log if e["n"] > n]


def wait(say, force=False, limit=None):
    """Wait until the hold ends; with a `limit` (seconds), give up at the limit: the return is then the limit or more. 0.0 when nothing held."""
    if off(force):
        return 0.0
    t0 = time.time()
    s = update()
    if not s["held"]:
        return 0.0
    lim = limits()
    why = f"memory pressure level {s['memory']}" if (s.get("memory") or 0) >= 2 else f"load {s['avg']:.1f} on {lim['cores']} cores is above {lim['high']:.1f}"
    say(f"{why}: waiting until {ends(s, lim['low'])}")
    while not limit or time.time() - t0 < limit:
        time.sleep(WAIT_POLL)
        if not update()["held"]:
            break
    return time.time() - t0


def claim(n):
    home = Path.home() / ".compose"
    home.mkdir(parents=True, exist_ok=True)
    with open(home / "load.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = home / "load.json"
        state = _read(path)
        if n in state["claimed"]:
            return False
        state["claimed"] = (state["claimed"] + [n])[-50:]
        write(path, json.dumps(state))
        return True


def memory_level():
    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c"))
        val, size = ctypes.c_int(0), ctypes.c_size_t(ctypes.sizeof(ctypes.c_int))
        if libc.sysctlbyname(b"kern.memorystatus_vm_pressure_level", ctypes.byref(val), ctypes.byref(size), None, 0) != 0:
            return None
        return val.value
    except Exception:
        return None
