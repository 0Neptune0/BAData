"""Nuitka heartbeat. Tree CPU is interval usage, with 100% per logical core."""
from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
import os
from threading import Event, Thread
import time


class _ProcessEntry(ct.Structure):
    _fields_ = [('size', wt.DWORD), ('usage', wt.DWORD), ('pid', wt.DWORD),
                ('heap', ct.c_size_t), ('module', wt.DWORD), ('threads', wt.DWORD),
                ('parent', wt.DWORD), ('priority', wt.LONG), ('flags', wt.DWORD),
                ('name', wt.WCHAR * 260)]


class _MemoryCounters(ct.Structure):
    _fields_ = [('size', wt.DWORD), ('faults', wt.DWORD), ('peak', ct.c_size_t),
                ('working_set', ct.c_size_t), ('other', ct.c_size_t * 6)]


class _MemoryStatus(ct.Structure):
    _fields_ = [('size', wt.DWORD), ('load', wt.DWORD), ('total', ct.c_uint64),
                ('available', ct.c_uint64), ('other', ct.c_uint64 * 5)]


def _windows_api():
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    handle, dword, boolean = wt.HANDLE, wt.DWORD, wt.BOOL
    entry, ticks = ct.POINTER(_ProcessEntry), ct.POINTER(ct.c_uint64)
    for name, result, args in (
        ('CreateToolhelp32Snapshot', handle, [dword, dword]),
        ('Process32FirstW', boolean, [handle, entry]),
        ('Process32NextW', boolean, [handle, entry]),
        ('OpenProcess', handle, [dword, boolean, dword]),
        ('CloseHandle', boolean, [handle]),
        ('GetProcessTimes', boolean, [handle, ticks, ticks, ticks, ticks]),
        ('K32GetProcessMemoryInfo', boolean, [handle, ct.POINTER(_MemoryCounters), dword]),
        ('GlobalMemoryStatusEx', boolean, [ct.POINTER(_MemoryStatus)]),
    ):
        fn = getattr(kernel, name)
        fn.restype, fn.argtypes = result, args
    return kernel


def _children(api):
    snapshot = api.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if snapshot == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        children = {}
        row = _ProcessEntry(ct.sizeof(_ProcessEntry))
        more = api.Process32FirstW(snapshot, ct.byref(row))
        while more:
            children.setdefault(row.parent, []).append(row.pid)
            more = api.Process32NextW(snapshot, ct.byref(row))
        if ct.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise ct.WinError(ct.get_last_error())
        return children
    finally:
        api.CloseHandle(snapshot)


def _process(api, pid):
    handle = api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        times = [ct.c_uint64() for _ in range(4)]
        if not api.GetProcessTimes(handle, *(ct.byref(t) for t in times)):
            return None
        mem = _MemoryCounters(ct.sizeof(_MemoryCounters))
        ws = mem.working_set if api.K32GetProcessMemoryInfo(handle, ct.byref(mem), mem.size) else None
        return times[0].value, (times[2].value + times[3].value) / 10_000_000, ws
    finally:
        api.CloseHandle(handle)


def _tree(api, root):
    children = _children(api)
    pending = [(root, 0)]
    seen, result = set(), {}
    partial = False
    while pending:
        pid, parent_birth = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        info = _process(api, pid)
        if info is None:
            partial = True
            continue
        birth, cpu, ws = info
        if birth < parent_birth:  # Parent PID recycled since this process was born.
            continue
        result[pid, birth] = (cpu, ws)
        pending.extend((child, birth) for child in children.get(pid, ()))
    return result, partial


class _Monitor:
    def __init__(self, pid):
        self.pid = pid
        self.previous = None

    def sample(self):
        fields = []
        if os.name != 'nt':
            return 'tree_cpu=n/a tree_ws=n/a available=n/a'
        try:
            api = _windows_api()
            memory = _MemoryStatus(ct.sizeof(_MemoryStatus))
            if api.GlobalMemoryStatusEx(ct.byref(memory)):
                fields.append(f'available={memory.available / 2**30:.2f}GiB')
            current, partial = _tree(api, self.pid)
            if not current:
                raise OSError('Tree unavailable')
            now = time.monotonic()
            usage = 'n/a'
            if self.previous and now > self.previous[0]:
                before, old = self.previous
                # Each live process contributes its own delta. Exited children cannot
                # contribute their final ticks; never subtract them from the total.
                delta = sum(max(0, cpu - old.get(key, (0,))[0]) for key, (cpu, _) in current.items())
                usage = f'{100 * delta / (now - before):.1f}%'
            self.previous = now, current
            sizes = [ws for _, ws in current.values() if ws is not None]
            ws = f'{sum(sizes) / 2**20:.0f}MiB' if sizes else 'n/a'
            fields.extend((f'processes={len(current)}', f'tree_cpu={usage}', f'tree_ws={ws}'))
            if partial or len(sizes) != len(current):
                fields.append('partial')
        except Exception:  # Monitoring must never interrupt a build.
            self.previous = None
            fields.append('tree_cpu=n/a tree_ws=n/a')
        return ' '.join(fields)


def _stage(line, previous):
    text = line.strip().lower()
    for prefix, stage in (
        ('nuitka: starting python', 'python-analysis'),
        ('nuitka-inclusion: including windows runtime', 'dll-dependencies'),
        ('nuitka-inclusion: analyzing dependencies', 'dll-dependencies'),
        ('nuitka: generating source code', 'c-generation'),
        ('nuitka: running data composer', 'data-composer'),
        ('nuitka: running c compilation', 'c-compilation'),
        ('nuitka-scons: backend c compiler', 'c-compilation'),
        ('nuitka-scons: backend c linking', 'linking'),
        ('nuitka: including data file', 'resources'),
        ('nuitka-onefile:', 'onefile'),
        ('nuitka: successfully created', 'complete'),
    ):
        if text.startswith(prefix):
            return stage
    return previous


@contextmanager
def heartbeat(process, started, interval=30):
    stop = Event()
    state = started, 'starting'

    def output_received(line=''):
        nonlocal state
        state = time.monotonic(), _stage(line, state[1])

    def report():
        monitor = _Monitor(process.pid)
        monitor.sample()  # establish baseline before the first reporting interval
        while not stop.wait(interval):
            if process.poll() is not None:
                return
            metrics = monitor.sample()
            if stop.is_set() or process.poll() is not None:
                return
            last_output, stage = state
            now = time.monotonic()
            minutes, seconds = divmod(max(0, int(now - started)), 60)
            quiet = max(0, int(now - last_output))
            print(f'[Heartbeat] elapsed={minutes:02d}:{seconds:02d} PID={process.pid} '
                  f'status=running stage={stage} last_output={quiet}s ago {metrics}', flush=True)

    worker = Thread(target=report, name='build-heartbeat', daemon=True)
    worker.start()
    try:
        yield output_received
    finally:
        stop.set()
        worker.join()
