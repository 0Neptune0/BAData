"""Build-only Nuitka user plugin. Never imported into the application."""
import atexit
import ctypes
import gc
import hashlib
import os
from pathlib import Path
import time
from types import FunctionType, SimpleNamespace

from nuitka.plugins.PluginBase import NuitkaPluginBase
from nuitka.Version import getNuitkaVersion


PE_SHA = 'e092b5cf104ac0060d99b665ec07948362afe5a924e4e38616b99ffb4502dd0c'


def batch_size():
    state = (ctypes.c_ulonglong * 8)()
    state[0] = ctypes.sizeof(state)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
        return 8
    free = state[2] / 2**30
    return 8 if free < 2 else 16 if free < 4 else 32 if free < 8 else 64


class ScanStats:
    hits = misses = bypass = closes = collections = pending = 0
    seconds = 0.0
    scanned = False
    original = None

    def collect(self):
        self.closes += 1
        self.pending += 1
        if self.pending >= batch_size():
            self.flush()

    def flush(self):
        if self.pending:
            self.pending = 0
            self.collections += 1
            gc.collect()

    def enable_batch(self, pe):
        fn = pe.PE._close_data
        if (hashlib.sha256(Path(pe.__file__).read_bytes()).hexdigest() != PE_SHA or
                fn.__globals__.get('gc') is not gc or fn.__closure__ or 'collect' not in fn.__code__.co_names):
            print('[DLL] Unknown pefile implementation, original GC retained', flush=True)
            return
        # Preserve mmap closure and all other operations. Only this function sees the proxy.
        scope = dict(fn.__globals__, gc=SimpleNamespace(collect=self.collect))
        self.original = pe.PE, fn
        pe.PE._close_data = FunctionType(fn.__code__, scope, fn.__name__, fn.__defaults__)
        print('[DLL] Batched GC active (8..64 closes)', flush=True)

    def finish(self):
        if self.original:
            cls, cls._close_data = self.original
            self.original = None
            self.flush()
        print(f'[DLL] summary hits={self.hits} misses={self.misses} bypass={self.bypass} '
              f'close_calls={self.closes} batch_gc={self.collections} lookup_seconds={self.seconds:.2f}', flush=True)

    def install(self, standalone, win):
        lookup = standalone.detectBinaryPathDLLsWin32
        backend = {'depends_legacy': 'detectDLLsWithDependsExe', 'pefile': 'detectDLLsWithPEFile',
                   'win_depends': 'detectDLLsWithWinDepends'}[win._decideDependencyTool()]
        scan = getattr(win, backend)

        def counted_scan(*args, **kwargs):
            self.scanned = True
            return scan(*args, **kwargs)

        def measured(**kwargs):
            self.scanned = False
            start = time.monotonic()
            name = os.path.basename(kwargs['binary_filename'])
            try:
                result = lookup(**kwargs)
            except BaseException:
                self.flush()
                raise
            elapsed = time.monotonic() - start
            self.seconds += elapsed
            kind = ('misses' if kwargs['use_cache'] else 'bypass') if self.scanned else 'hits'
            setattr(self, kind, getattr(self, kind) + 1)
            print(f'[DLL] {kind} {name} {elapsed:.3f}s', flush=True)
            return result

        setattr(win, backend, counted_scan)
        standalone.detectBinaryPathDLLsWin32 = measured


class BADataDllPlugin(NuitkaPluginBase):
    plugin_name = 'badata-dll-stats'

    def onCompilationStartChecks(self):
        if getNuitkaVersion() != '4.2.2' or os.name != 'nt':
            print('[DLL] Unsupported Nuitka/platform, instrumentation disabled', flush=True)
            return
        from nuitka.freezer import Standalone, DllDependenciesWin32 as win
        from nuitka.utils.Importing import importFromInlineCopy
        stats = ScanStats()
        self.stats = stats
        stats.install(Standalone, win)
        atexit.register(stats.finish)
        if win._decideDependencyTool() == 'pefile' and os.environ.get('BADATA_DLL_GC') != 'original':
            stats.enable_batch(importFromInlineCopy('pefile', must_exist=True))

    def onModuleCompleteSet(self, module_set):
        if hasattr(self, 'stats'):
            self.stats.flush()
