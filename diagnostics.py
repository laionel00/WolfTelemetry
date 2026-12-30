"""Bounded local diagnostics. Never query SQLite from the sampler."""
import atexit
import logging
from logging.handlers import RotatingFileHandler
from functools import wraps
from pathlib import Path
import shutil
from collections import deque
import sys
import threading
import time

try:
    import psutil
except ImportError:
    psutil = None

_last = None
MiB = 1024 ** 2


class Stalls:
    """Single producer. Keep only the worst delay each second off the hot path."""
    def __init__(self):
        self.pending = deque(maxlen=256)
        self.previous = None

    def check(self, stage, seconds, budget=0):
        if seconds - budget >= .050:
            self.pending.append((time.time(), stage, seconds, budget))

    def tick(self, now, budget):
        if self.previous is not None:
            self.check("interval", now - self.previous, budget)
        self.previous = now

    def report(self, log):
        events = []
        for _ in range(len(self.pending)):
            try:
                events.append(self.pending.popleft())
            except IndexError:
                break
        if events:
            stamp, stage, seconds, budget = max(events, key=lambda e: e[2]-e[3])
            log.warning("stall peak_at=%.3f stage=%s ms=%.1f budget_ms=%.1f observations=%d stages=%s",
                        stamp, stage, seconds*1000, budget*1000, len(events),
                        ",".join(sorted({e[1] for e in events})))


stalls = Stalls()


def timed(fn):
    @wraps(fn)
    def wrapper(self, *args, **kwargs):
        before = time.monotonic()
        try:
            return fn(self, *args, **kwargs)
        finally:
            elapsed = time.monotonic() - before
            if elapsed >= 2:
                route = getattr(self, "path", "").split("?")[0][:100]
                logging.getLogger("wolf.health").warning(
                    "slow operation=%s path=%r seconds=%.2f", fn.__name__, route, elapsed)
    return wrapper


def beat():
    global _last
    _last = time.monotonic()


class LocalLog(RotatingFileHandler):
    def handleError(self, record):
        # stderr may itself be redirected here, including on a full drive.
        pass


def output(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = LocalLog(path, maxBytes=2 * MiB, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(process)d %(levelname)s %(message)s"))
    return handler


class Console:
    encoding = "utf-8"

    def __init__(self, path):
        self.logger = logging.Logger("console")
        self.logger.addHandler(output(path))
        self.local = threading.local()

    def write(self, text):
        lines = (getattr(self.local, "partial", "") + text).split("\n")
        self.local.partial = lines.pop()[-4096:]
        for line in lines:
            if line:
                self.logger.info("%s", line[:4096])
        return len(text)

    def flush(self):
        if getattr(self.local, "partial", ""):
            self.write("\n")

    def isatty(self):
        return False


def size(path):
    try:
        return path.stat().st_size // MiB
    except OSError:
        return -1


def sample(db, proc):
    age = None if _last is None else int(time.monotonic() - _last)
    fields = dict(beat_age_s=age, db_mb=size(db), wal_mb=size(Path(str(db) + "-wal")),
                  free_mb=shutil.disk_usage(db.parent).free // MiB)
    if proc:
        ram = psutil.virtual_memory()
        mem = proc.memory_info()
        fields.update(rss_mb=mem.rss // MiB, private_mb=getattr(mem, "private", mem.vms) // MiB,
                      threads=proc.num_threads(), cpu_pct=proc.cpu_percent(),
                      system_cpu_pct=psutil.cpu_percent(), ram_pct=ram.percent,
                      available_mb=ram.available // MiB)
        if hasattr(proc, "num_handles"):
            fields["handles"] = proc.num_handles()
        children = proc.children(recursive=True)
        total = 0
        for child in children:
            try:
                total += child.memory_info().rss
            except psutil.Error:
                continue
        fields.update(children=len(children), children_rss_mb=total // MiB)
    return fields


def start(db, role):
    db = Path(db)
    try:
        handler = output(db.parent / "logs" / (role + "-health.log"))
    except OSError:
        return
    root = logging.getLogger()
    root.addHandler(handler)
    log = logging.getLogger("wolf.health")
    log.setLevel(logging.INFO)
    stop = threading.Event()
    begin = time.monotonic()
    log.info("start role=%s psutil=%s", role, bool(psutil))

    def monitor():
        proc = None
        while not stop.is_set():
            try:
                if psutil and proc is None:
                    proc = psutil.Process()
                fields = sample(db, proc)
                warn = ((fields["beat_age_s"] or 0) >= 30 or fields.get("ram_pct", 0) >= 90
                        or fields["free_mb"] < 1024)
                log.log(logging.WARNING if warn else logging.INFO, "uptime_s=%d %s",
                        time.monotonic() - begin, " ".join(f"{k}={v}" for k, v in fields.items()))
            except Exception:
                log.exception("sample failed")
            for _ in range(30):
                if stop.wait(1):
                    return
                stalls.report(log)

    def finish():
        stop.set()
        stalls.report(log)
        log.info("exit uptime_s=%d", time.monotonic() - begin)

    previous = sys.excepthook
    def failure(*exc):
        log.critical("unhandled", exc_info=exc)
        previous(*exc)

    previous_thread = threading.excepthook
    def thread_failure(args):
        if args.exc_type is not SystemExit:
            log.error("thread failure", exc_info=args[:3])
        previous_thread(args)

    sys.excepthook = failure
    threading.excepthook = thread_failure
    atexit.register(finish)
    threading.Thread(target=monitor, daemon=True, name="wolf-health").start()
