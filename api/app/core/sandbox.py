"""Run risky parsing (PDF, image) in killable child processes (audit 13, DP-09).

pikepdf, pypdfium2 and Pillow are native code fed with files a stranger made. In a worker thread a page that
hangs or balloons cannot be stopped and takes the whole worker with it. Here each call runs in a child of a small
pool (fresh `python -m app.core.sandbox_child` processes, so a child shares nothing with the worker), with a
wall-clock timeout and an address-space limit; a child that overruns, dies or leaks is killed and replaced,
and the worker carries on.

    from app.core.sandbox import run, SandboxError

    pages = await run(count_pages, pdf_bytes)            # count_pages is a top-level function, bytes in, int out
    try: ...
    except SandboxError as exc: exc.code                 # see below

Codes. The input's fault, so a caller may mark the file or page: `timed_out`, `out_of_memory`, `crashed` (the child
died while it had the call) and `failed` (its result or an exception could not cross the pipe, or the arguments could
not be pickled). Not the input's fault, so a caller should retry the job and not mark the file: `unavailable` (a child
could not be started, did not become ready, or was already gone when the call was sent) and `stopped` (the pool was
stopped while the call waited or ran).

`fn` must be an importable top-level function; its arguments and result must be picklable. An exception `fn`
raises comes back as its own type when it can be pickled (so `pikepdf.PasswordError` still arrives as such); one
that cannot becomes `SandboxError("failed")`. A `SandboxError` carries a code and nothing else: never the child's
exception text or the arguments (rule 6). A child gets only the socket to its parent (every other descriptor is
closed), an allow-listed environment (no keys or database URLs), stdout and stderr on /dev/null, logging disabled
and core dumps off. A child is replaced after
`recycle_after` tasks, and on a timeout, a cancelled call, or any death. The replacement is started and warmed in
the background before the old child is given up, so no call waits for a child to start; `start(prewarm=[...])` names
modules every child imports as it starts (the worker passes the pipeline's parsing module: core never imports a
feature). Demo mode (`SANDBOX_LAZY`, `SANDBOX_IDLE_SECONDS`): with `lazy` no child starts until a call needs one, and
with `idle_seconds` every child (and any replacement still starting) ends after that long with no call; the next call
starts a child again and waits for it (about 2 s with the parsing modules).

`start` and `stop` are called by the worker; `run` starts a pool with the environment's settings if nobody did.
Each running event loop has its own slots.

The address-space limit is enforced on Linux, the production platform, and is a no-op on macOS. A child exits
when its parent does (the socket closes), and the parent kills any left at exit.
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import logging
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from typing import Any

from app.core import case_files
from app.core.config import SandboxSettings, sandbox_settings

logger = logging.getLogger("app.sandbox")

STARTUP_SECONDS = 60.0
_STOP_GRACE_SECONDS = 2.0


class SandboxError(Exception):
    """A sandboxed call did not complete. `code` is `timed_out`, `out_of_memory`, `crashed`, `failed` (this input's
    doing) or `unavailable`, `stopped` (not its doing); there is no other text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

    def __reduce__(self) -> tuple[type[SandboxError], tuple[str]]:
        return (SandboxError, (self.code,))


# --- the pool --------------------------------------------------------------------------------------------

_ENV_KEPT = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "VIRTUAL_ENV", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH")
# A child handles one page at a time. Left alone, numpy's and scipy's OpenBLAS each start a thread per host CPU and
# reserve address space for every one, which on a many-CPU host passes the child's limit and ends it mid-call.
_ONE_THREAD = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")
_live: set[subprocess.Popen[bytes]] = set()


def _child_env() -> dict[str, str]:
    """A child sees no secrets: a short allow-list of the worker's variables, and its import path."""
    env = {name: os.environ[name] for name in _ENV_KEPT if name in os.environ}
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.update(dict.fromkeys(_ONE_THREAD, "1"))
    return env


@atexit.register
def _kill_leftovers() -> None:
    for process in list(_live):
        try:
            process.kill()
            process.wait(_STOP_GRACE_SECONDS)
        except (OSError, subprocess.SubprocessError):
            pass


CPU_FACTOR = 4  # a call may use this many cores' worth of its wall-clock timeout before the child's own limit ends it
CPU_MARGIN_SECONDS = 5


@dataclass
class _Child:
    """One running child process and the socket to it.

    Only the thread that is inside `send` or `recv` on the connection may close it: another thread closing it would
    free the descriptor number under a running call, and the next socket made in the process could get that number
    (a stale send would then reach the wrong child). So `retire` kills the process and closes the connection only
    when no thread is using it; otherwise the user closes it in `end_io`."""

    process: subprocess.Popen[bytes]
    conn: Connection
    tasks: int = 0
    in_io: bool = False
    retired: bool = False
    state: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def alive(self) -> bool:
        return self.process.poll() is None

    def begin_io(self) -> None:
        """The calling thread is about to use the connection. `unavailable` if the child was retired meanwhile."""
        with self.state:
            if self.retired:
                raise SandboxError("unavailable")
            self.in_io = True

    def end_io(self) -> None:
        with self.state:
            self.in_io = False
            close = self.retired
        if close:
            self._close_conn()

    def retire(self) -> None:
        """End the child now (blocking, short) and forget it. Safe from any thread."""
        try:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(_STOP_GRACE_SECONDS)
        except (OSError, subprocess.SubprocessError):
            pass
        _live.discard(self.process)
        with self.state:
            self.retired = True
            close = not self.in_io
        if close:
            self._close_conn()

    kill = retire

    def _close_conn(self) -> None:
        try:
            self.conn.close()
        except OSError:
            pass


def _start_child(
    memory_bytes: int, prewarm: tuple[str, ...], seen: Callable[[subprocess.Popen[bytes]], None]
) -> _Child:
    """Start a child and wait until it is ready (modules imported). Blocking: call it in a thread."""
    mine, theirs = socket.socketpair()
    try:
        process = subprocess.Popen(  # noqa: S603 - our own interpreter and module, no shell
            [sys.executable, "-m", "app.core.sandbox_child", str(theirs.fileno()), str(memory_bytes), *prewarm],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=[theirs.fileno()],
            close_fds=True,
            env=_child_env(),
            start_new_session=True,  # a Ctrl-C meant for the worker does not reach the children
        )
    except OSError:
        mine.close()
        theirs.close()
        raise SandboxError("unavailable") from None
    theirs.close()
    child = _Child(process, Connection(mine.detach()))
    _live.add(process)
    seen(process)
    try:
        if not child.conn.poll(STARTUP_SECONDS) or child.conn.recv() != "ready":
            raise SandboxError("unavailable")
    except (EOFError, OSError):
        child.kill()
        raise SandboxError("unavailable") from None
    except SandboxError:
        child.kill()
        raise
    return child


class _Warm:
    """A child being started in a background thread, so that nobody has to wait for it when it is needed."""

    def __init__(self, memory_bytes: int, prewarm: tuple[str, ...]) -> None:
        self._lock = threading.Lock()
        self._closed = False
        self._process: subprocess.Popen[bytes] | None = None
        self._child: _Child | None = None
        self.error: SandboxError | None = None
        self.done = threading.Event()
        threading.Thread(target=self._run, args=(memory_bytes, prewarm), daemon=True, name="sandbox-warm").start()

    def _seen(self, process: subprocess.Popen[bytes]) -> None:
        with self._lock:
            self._process = process
            if self._closed:
                process.kill()

    def _run(self, memory_bytes: int, prewarm: tuple[str, ...]) -> None:
        try:
            child = _start_child(memory_bytes, prewarm, self._seen)
        except SandboxError as exc:
            self.error = exc
        else:
            with self._lock:
                if not self._closed:
                    self._child = child
                    child = None  # type: ignore[assignment]
            if child is not None:
                child.kill()
        finally:
            self.done.set()

    def take(self, timeout: float | None = None) -> _Child:
        """The ready child (waiting for it if need be); `SandboxError("unavailable")` if it could not start."""
        self.done.wait(timeout)
        with self._lock:
            child, self._child = self._child, None
        if child is None:
            raise self.error or SandboxError("unavailable")
        return child

    def cancel(self) -> None:
        """Do not wait for it: the child, started or not, is killed."""
        with self._lock:
            self._closed = True
            process, child, self._child = self._process, self._child, None
        if child is not None:
            child.kill()
        elif process is not None:
            try:
                process.kill()
            except OSError:
                pass


class _Slot:
    """One place in the pool: a child, and the next child already starting. A child is replaced after
    `recycle_after` tasks, or when it dies; the replacement is started in the background BEFORE the old one is given
    up, so a call never waits for a start (a start costs about 2 s once the parsing modules are imported)."""

    def __init__(self, cfg: SandboxSettings, prewarm: tuple[str, ...]) -> None:
        self.cfg, self.prewarm = cfg, prewarm
        self.lock = threading.Lock()
        self.child: _Child | None = None
        self.warm: _Warm | None = None
        self.closed = False

    def _begin_warm(self) -> None:  # lock held
        if self.warm is None and not self.closed:
            self.warm = _Warm(self.cfg.memory_bytes, self.prewarm)

    def prepare(self) -> None:
        with self.lock:
            if self.child is None:
                self._begin_warm()

    def acquire(self) -> _Child:
        """The child for the next call: the current one, or (when it is due or gone) the warmed replacement."""
        with self.lock:
            if self.closed:
                raise SandboxError("stopped")
            child = self.child
            if child is not None and not child.alive():
                child.kill()
                child = self.child = None
            due = child is not None and child.tasks >= self.cfg.recycle_after
            if child is None or due:
                self._begin_warm()
            warm = self.warm
            if child is not None:
                if due and warm is not None and warm.done.is_set():
                    self.warm = None
                    try:
                        replacement = warm.take()
                    except SandboxError:
                        return child  # the replacement did not start; keep the old child, try again next time
                    child.kill()
                    self.child = replacement
                    return replacement
                return child  # due but the replacement is still starting: the old child goes on serving
        assert warm is not None
        try:
            fresh = warm.take()
        except SandboxError:
            with self.lock:
                if self.warm is warm:
                    self.warm = None
                closed = self.closed
            raise SandboxError("stopped" if closed else "unavailable") from None
        with self.lock:
            if self.warm is warm:
                self.warm = None
            if self.closed:
                fresh.kill()
                raise SandboxError("stopped")
            self.child = fresh
        return fresh

    def finished(self, child: _Child) -> None:
        """A call ended well: if the child is due, start its replacement now, while nobody is waiting."""
        with self.lock:
            if self.child is child and child.tasks >= self.cfg.recycle_after:
                self._begin_warm()

    def discard(self, child: _Child | None) -> None:
        """The child timed out, died, leaked or was cancelled: end it, and start another in the background."""
        if child is None:
            return
        with self.lock:
            if self.child is child:
                self.child = None
                self._begin_warm()
        child.kill()

    def discard_current(self) -> None:
        with self.lock:
            child = self.child
        self.discard(child)

    def release(self) -> None:
        """Idle: end the child and any replacement still starting. The slot stays open; the next call starts one.
        Only for a slot nobody holds (it is out of the idle queue while this runs)."""
        with self.lock:
            child, self.child = self.child, None
            warm, self.warm = self.warm, None
        if child is not None:
            child.kill()
        if warm is not None:
            warm.cancel()

    def close(self) -> None:
        with self.lock:
            self.closed = True
            child, self.child = self.child, None
            warm, self.warm = self.warm, None
        if child is not None:
            child.kill()
        if warm is not None:
            warm.cancel()


def _call(
    slot: _Slot, fn: Callable[..., Any], args: tuple[Any, ...], timeout: float, cancelled: threading.Event
) -> Any:
    """One call in a worker thread: take the child, send, wait with a deadline, read the reply. Every request
    carries a fresh nonce and the reply must carry it back; anything else means the child is not trusted."""
    child = slot.acquire()
    if cancelled.is_set():  # the caller gave up while this waited for a child
        return None
    child.begin_io()
    try:
        return _exchange(slot, child, fn, args, timeout)
    finally:
        child.end_io()


def _exchange(slot: _Slot, child: _Child, fn: Callable[..., Any], args: tuple[Any, ...], timeout: float) -> Any:
    conn = child.conn
    nonce = secrets.token_bytes(8)
    cpu_seconds = int(timeout * CPU_FACTOR) + CPU_MARGIN_SECONDS
    try:
        conn.send((nonce, cpu_seconds, fn, args))
    except (OSError, ValueError):  # the child was gone before it had the call: not this input's doing
        slot.discard(child)
        raise SandboxError("unavailable") from None
    except BaseException:  # noqa: BLE001 - arguments that cannot be pickled; their text stays out of the error
        slot.discard(child)
        raise SandboxError("failed") from None
    child.tasks += 1
    try:
        if not conn.poll(timeout):
            logger.warning("sandboxed call timed out after %.1f s", timeout)
            slot.discard(child)
            raise SandboxError("timed_out")
        reply = conn.recv()
    except (EOFError, OSError):
        code = "stopped" if slot.closed else _death_code(child)
        slot.discard(child)
        logger.warning("sandboxed call ended: %s", code)
        raise SandboxError(code) from None
    except SandboxError:
        raise
    except Exception:  # noqa: BLE001 - a reply that cannot be unpickled here (its text stays out of the error)
        slot.discard(child)
        raise SandboxError("failed") from None
    if not (isinstance(reply, tuple) and len(reply) == 3 and reply[0] == nonce):
        slot.discard(child)  # an answer that is not to this call: never hand it to a caller
        logger.warning("sandboxed call ended: reply out of turn")
        raise SandboxError("crashed")
    _, kind, value = reply
    if kind == "ok":
        slot.finished(child)
        return value
    if kind == "raised":
        slot.finished(child)
        raise value
    slot.discard(child)  # a child that ran out of memory is not trusted again
    raise SandboxError("out_of_memory" if kind == "memory" else "failed")


def _death_code(child: _Child) -> str:
    try:
        code = child.process.wait(1.0)
    except subprocess.SubprocessError:
        return "crashed"
    if code == -signal.SIGXCPU:  # the child's own CPU limit ended it (see `CPU_FACTOR`)
        return "timed_out"
    return "out_of_memory" if code == -signal.SIGKILL else "crashed"


class _LoopSlots:
    """The slots one event loop uses. An `asyncio.Queue` belongs to the loop it first waits in, so each running loop
    gets its own slots (and children); in the worker there is one loop and so one set."""

    def __init__(self, cfg: SandboxSettings, prewarm: tuple[str, ...]) -> None:
        self.cfg = cfg
        self.slots = [_Slot(cfg, prewarm) for _ in range(cfg.pool_size)]
        self.idle: asyncio.Queue[_Slot] = asyncio.Queue()
        for slot in self.slots:
            self.idle.put_nowait(slot)
            if prewarm and not cfg.lazy:  # the worker names modules: its children start now, not at the first page
                slot.prepare()
        self.stopped = False
        self.reaping: asyncio.Task[None] | None = None
        self._timer: asyncio.TimerHandle | None = None
        self.touch()

    def touch(self) -> None:
        """A call ended (or the slots were made): the idle window starts again. Runs on this loop."""
        self.last_call = time.monotonic()
        if self.cfg.idle_seconds > 0 and self._timer is None and not self.stopped:
            self._timer = asyncio.get_running_loop().call_later(self.cfg.idle_seconds, self._check_idle)

    def _check_idle(self) -> None:
        self._timer = None
        if self.stopped:
            return
        busy = self.idle.qsize() < len(self.slots)  # a call holds a slot (or a cancelled call's thread still does)
        wait = self.cfg.idle_seconds if busy else self.cfg.idle_seconds - (time.monotonic() - self.last_call)
        if wait > 0:
            self._timer = asyncio.get_running_loop().call_later(wait, self._check_idle)
            return
        # Not busy, and nothing awaited since that check: every slot is in the queue, so take them all and no call
        # can take one while its child ends.
        held = [self.idle.get_nowait() for _ in self.slots]
        self.reaping = asyncio.create_task(self._release(held))

    async def _release(self, held: list[_Slot]) -> None:
        try:
            await asyncio.gather(*(asyncio.to_thread(slot.release) for slot in held))
        finally:
            for slot in held:
                self.idle.put_nowait(slot)

    def hand_back(self, slot: _Slot) -> None:
        """A call is done with its slot (also a cancelled call's thread, via the loop): the idle window restarts."""
        self.idle.put_nowait(slot)
        self.touch()

    def stop_watching(self) -> None:
        self.stopped = True
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def close(self) -> None:
        self.stop_watching()
        for slot in self.slots:
            slot.close()


class _Pool:
    def __init__(self, cfg: SandboxSettings, prewarm: tuple[str, ...]) -> None:
        self.cfg, self.prewarm = cfg, prewarm
        self.loops: dict[asyncio.AbstractEventLoop, _LoopSlots] = {}
        self.stopped = False

    def _slots(self) -> _LoopSlots:
        loop = asyncio.get_running_loop()
        mine = self.loops.get(loop)
        if mine is None:
            for gone in [other for other in self.loops if other.is_closed()]:  # children of finished loops end
                self.loops.pop(gone).close()
            mine = self.loops[loop] = _LoopSlots(self.cfg, self.prewarm)
        return mine

    async def run(self, fn: Callable[..., Any], args: tuple[Any, ...], timeout: float | None) -> Any:
        mine = self._slots()
        slot = await mine.idle.get()
        if self.stopped:
            mine.idle.put_nowait(slot)
            raise SandboxError("stopped")
        loop = asyncio.get_running_loop()
        cancelled = threading.Event()
        gate = threading.Lock()
        finished = False  # the thread has ended
        abandoned = False  # the caller was cancelled, so the thread gives the slot back when it ends

        def give_back() -> None:
            try:
                loop.call_soon_threadsafe(mine.hand_back, slot)
            except RuntimeError:  # the loop is closed: its slots go with it
                pass

        def work() -> Any:
            nonlocal finished
            try:
                return _call(slot, fn, args, timeout or self.cfg.timeout_seconds, cancelled)
            finally:
                with gate:
                    finished = True
                    hand_over = abandoned
                if hand_over:
                    give_back()

        try:
            result = await asyncio.to_thread(work)
        except asyncio.CancelledError:
            # The thread may still be waiting for a child to start. The slot stays out of the queue until it ends,
            # or the next caller would wait on the same starting child and one of them would lose it.
            cancelled.set()
            slot.discard_current()  # frees the thread that is waiting on the pipe
            with gate:
                abandoned = True
                done = finished
            if done:
                mine.hand_back(slot)
            raise
        except BaseException:
            mine.hand_back(slot)
            raise
        mine.hand_back(slot)
        return result

    async def stop(self) -> None:
        self.stopped = True
        for mine in self.loops.values():
            mine.stop_watching()
        everything = [slot for mine in self.loops.values() for slot in mine.slots]
        await asyncio.gather(*(asyncio.to_thread(slot.close) for slot in everything))
        here = asyncio.get_running_loop()  # a task of another loop cannot be awaited here; its slots are closed
        reaping = [m.reaping for loop, m in self.loops.items() if loop is here and m.reaping is not None]
        await asyncio.gather(*reaping, return_exceptions=True)


_pool: _Pool | None = None
_MODULE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")


async def start(cfg: SandboxSettings | None = None, *, prewarm: Sequence[str] = ()) -> None:
    """Make the pool. A second `start` replaces the first, which is stopped.

    `prewarm` names modules (dotted names) each child imports as it starts, before it is ready, so the first call
    does not pay for them (the worker names the pipeline's parsing module). With it, the children start at once, in
    the background (unless the settings say `lazy`); without it they start on first use. A module that cannot be
    imported is skipped."""
    global _pool
    names = tuple(prewarm)
    for name in names:
        if not _MODULE_NAME.fullmatch(name):
            raise ValueError("prewarm names must be dotted module names")
    if _pool is not None:
        await stop()
    _pool = _Pool(cfg or sandbox_settings(), names)
    if names and not _pool.cfg.lazy:
        _pool._slots()  # starts the children for this loop now


async def stop() -> None:
    """Kill every child, including ones mid-call (those calls get `SandboxError("stopped")`) and ones still starting,
    and drop the pool."""
    global _pool
    pool, _pool = _pool, None
    if pool is not None:
        await pool.stop()


class MemoryFile:
    """Bytes held in memory only, written as they arrive and readable by a parser child through `path`: nothing is
    written to disk. Linux (the production platform) uses an anonymous memory file; elsewhere (a developer's Mac) it
    is a private scratch file."""

    def __init__(self) -> None:
        self._scratch: contextlib.AbstractContextManager[str] | None = None
        self._fd: int | None = None
        if sys.platform == "linux":
            self._fd = os.memfd_create("parser-input", os.MFD_CLOEXEC)
            self.path = f"/proc/{os.getpid()}/fd/{self._fd}"
        else:  # pragma: no cover - not the production platform
            self._scratch = case_files.scratch_file()
            self.path = self._scratch.__enter__()
            self._fd = os.open(self.path, os.O_WRONLY)

    def write(self, data: bytes) -> None:
        assert self._fd is not None
        view = memoryview(data)
        while view:
            view = view[os.write(self._fd, view) :]

    def read(self, size: int = -1) -> bytes:
        with open(self.path, "rb") as handle:
            return handle.read(size)

    def close(self) -> None:
        """Gives the memory back. Safe to call twice."""
        fd, self._fd = self._fd, None
        if fd is None:
            return
        os.close(fd)
        if self._scratch is not None:  # pragma: no cover - not the production platform
            self._scratch.__exit__(None, None, None)


@contextlib.contextmanager
def memory_file(data: bytes) -> Iterator[str]:
    """A `MemoryFile` holding `data`, as its path."""
    file = MemoryFile()
    try:
        file.write(data)
        yield file.path
    finally:
        file.close()


async def run[T](fn: Callable[..., T], *args: Any, timeout: float | None = None) -> T:
    """Call `fn(*args)` in a pooled child; wait for a free one when all are busy. `timeout` (seconds) overrides
    the setting for this call. See the module docstring for the errors."""
    if _pool is None:
        await start()
    assert _pool is not None
    return await _pool.run(fn, args, timeout)  # type: ignore[no-any-return]


__all__ = ["SandboxError", "run", "start", "stop"]
