"""How wide a verify fans out, and the one loop every fan-out runs through. A verify used to walk a stack one task, one layer, one
e2e case and one fixer at a time; each of those loops now calls `each`, which runs up to WIDTH of them at once. WIDTH is 1 until a
command sets it (`verify`, `stack --submit`), so every other caller of the same code keeps its plain loop, in order, on its own thread.
Imports only lower modules."""
import threading
from concurrent.futures import ThreadPoolExecutor
import fc_config

DEFAULT_WIDTH = 6  # how many run at once when neither --parallel, verify.json nor the config says
WIDTH = 1  # set by `widen`; 1 is a plain loop
LOCK = threading.RLock()  # held around a read-change-write of a file two of a fan-out's threads share (a project's Linear cache, a results file)


def width(cfg=None, flag=None):
    """How many of a verify's tasks, layers, e2e shards and fixers run at once: --parallel, else verify.json `verify_parallel`,
    else the config's `verify_parallel`, else its `parallel`, else DEFAULT_WIDTH."""
    for v in (flag, (cfg or {}).get("verify_parallel"), fc_config.VERIFY_PARALLEL, fc_config.PARALLEL):
        if v is not None:
            if type(v) is not int or v < 1:
                raise SystemExit(f"verify_parallel must be a whole number of 1 or more, not {v!r}")
            return v
    return DEFAULT_WIDTH


def widen(cfg=None, flag=None):
    """Set WIDTH for this process from `width` and return it."""
    global WIDTH
    WIDTH = width(cfg, flag)
    return WIDTH


def each(fn, items, width=None):
    """[fn(item) for item in items], in the items' order, up to `width` (else WIDTH) of them at once on threads. With a width of 1,
    or one item, it is the plain loop on the caller's thread. Every item runs even when one raises; the first to raise, in the
    items' order, is raised once all have ended, so a PaymentRequired or a sys.exit from one reaches the caller as it did."""
    items = list(items)
    n = min(width or WIDTH, len(items))
    if n <= 1:
        return [fn(i) for i in items]
    with ThreadPoolExecutor(max_workers=n) as pool:
        futures = [pool.submit(fn, i) for i in items]
    return [f.result() for f in futures]
