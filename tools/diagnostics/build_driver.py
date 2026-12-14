"""Incremental Nuitka driver. Invoked by build.ps1 after the database preflight."""
import argparse
import ctypes
from contextlib import contextmanager
import hashlib
import importlib.metadata as metadata
import json
import locale
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

from tools.diagnostics.build_heartbeat import heartbeat

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = Path(__file__).with_name('dll_scan_plugin.py')
SCAN_ERROR = "'depends.exe' failed to produce expected output for binary"
REPLAY_QML = 'badata_ui/replay_3d.qml'
_SHADERS = re.findall(r'''(?:fragment|vertex)Shader\s*:\s*["'](shaders/[\w.-]+\.(?:frag|vert))["']''',
                      (ROOT / REPLAY_QML).read_text(encoding='utf-8'))
ASSETS = (REPLAY_QML, *(f'badata_ui/{name}' for name in sorted(set(_SHADERS))))
MEMORY = re.compile(r'C1002|C1060|C1076|C3859|LNK1102|out of memory|MemoryError|not enough (?:memory|virtual memory)|堆空间不足|内存不足', re.I)
CACHE = re.compile(r'clcache|ccache: error|UnicodeDecodeError|UnicodeEncodeError', re.I)


def auto_jobs(gib, processors):
    return min(processors or 1, 1 + sum(gib >= n for n in (4, 6, 9, 12)))


def available():
    state = (ctypes.c_ulonglong * 8)()
    state[0] = ctypes.sizeof(state)
    return state[2] / 2**30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)) else 0


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def atomic_write(path, data):
    stage = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    stage.write_bytes(data)
    stage.replace(path)


def inputs(options, resources, previous):
    sources = sorted([*ROOT.glob('*.py'), *(p for name in ('badata', 'badata_ui')
                                           for p in (ROOT / name).rglob('*.py'))])
    hashes = {}
    checked = 0
    for path in sources:
        name = path.relative_to(ROOT).as_posix()
        data = path.read_bytes()
        hashes[name] = hashlib.sha256(data).hexdigest()
        if options.onefile or options.clean or previous.get(name) != hashes[name]:
            compile(data, str(path), 'exec', dont_inherit=True)
            checked += 1
    print(f'Syntax checked: {checked}/{len(sources)}')
    env = {k: os.environ.get(k) for k in ('_CL_', 'CL', 'LINK', 'VCToolsVersion', 'WindowsSDKVersion', 'PYTHONPATH')}
    deps = sorted((d.name, d.version) for d in metadata.distributions() if d.name)
    code = signature([hashes, sys.version, sys.executable, deps, env, options.onefile, options.optimize,
                      options.compress, digest(ROOT / 'build.ps1'), digest(Path(__file__)),
                      digest(PLUGIN), digest(ROOT / 'requirements-windows.txt')])
    return {'code': code, 'sources': hashes, 'assets': {k: digest(ROOT / v) for k, v in resources.items()}}


def inventory(exe, single):
    if not exe.is_file() or not exe.stat().st_size:
        return {}
    paths = [exe] if single else exe.parent.rglob('*')
    return {p.relative_to(exe.parent).as_posix(): digest(p) for p in paths if p.is_file()}


def action(old, now, files, single):
    if not files or old.get('files') != files or old.get('code') != now['code']:
        return 'compile'
    if old.get('assets') == now['assets']:
        return 'reuse'
    if single or not set(old.get('assets', {})) <= now['assets'].keys():
        return 'compile'
    return 'sync'


def sync(folder, resources, now, old):
    for key in sorted(resources, key=lambda k: k.endswith('database_manifest.json')):
        if old['assets'].get(key) == now['assets'][key]:
            continue
        dest = folder / key
        if dest.resolve() != dest or folder not in dest.parents:
            raise ValueError(f'Unsafe output path: {dest}')
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = (ROOT / resources[key]).read_bytes()
        if hashlib.sha256(data).hexdigest() != now['assets'][key]:
            raise ValueError(f'Input changed during sync: {key}')
        atomic_write(dest, data)
        print('Updated:', key)


@contextmanager
def compiler_console():
    # clcache decodes compiler bytes using mbcs, not necessarily the console CP.
    kernel = ctypes.windll.kernel32
    original, ansi = kernel.GetConsoleOutputCP(), kernel.GetACP()
    changed = original and original != ansi and kernel.SetConsoleOutputCP(ansi)
    try:
        yield
    finally:
        if changed:
            kernel.SetConsoleOutputCP(original)


def scanner_key(cache):
    tool = cache / 'downloads/depends/x86_64/depends.exe'
    return signature([sys.executable, sys.version, str(sys.getwindowsversion()),
                      metadata.version('Nuitka'), digest(tool) if tool.is_file() else None])


def remember_scanner(cache, choice):
    record = {'key': scanner_key(cache), 'backend': choice}
    atomic_write(cache / 'badata-scanner.json', json.dumps(record).encode())


def choose_scanner(cache):
    import tempfile
    cache.mkdir(parents=True, exist_ok=True)
    try:
        saved = json.loads((cache / 'badata-scanner.json').read_bytes())
    except (OSError, ValueError):
        saved = None
    if (isinstance(saved, dict) and saved.get('key') == scanner_key(cache)
            and saved.get('backend') in ('default', 'pefile') and os.getenv('BADATA_REPROBE') != '1'):
        print('[DLL] cached capability:', saved['backend'], flush=True)
        return saved['backend']
    print('[DLL] probing default scanner with isolated standalone program', flush=True)
    with tempfile.TemporaryDirectory(dir=cache, prefix='probe-', ignore_cleanup_errors=True) as folder:
        Path(folder, 'probe.py').write_text('import _wmi\n', encoding='ascii')
        args = [sys.executable, '-B', '-m', 'nuitka', '--standalone', '--jobs=1', '--lto=no',
                '--disable-cache=ccache', '--assume-yes-for-downloads', 'probe.py']
        env = dict(os.environ, NUITKA_CACHE_DIR=str(cache), PYTHONIOENCODING='utf-8')
        with subprocess.Popen(args, cwd=folder, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as proc, heartbeat(proc, time.monotonic()) as notify:
            failed = False
            for raw in proc.stdout:
                text = raw.decode('utf8', 'replace').strip()
                notify(text)
                failed |= SCAN_ERROR in text
                if 'FATAL' in text:
                    print('[DLL] probe:', text)
        if proc.returncode and not failed:
            print('[DLL] inconclusive probe; not caching this result')
            return 'default'
        choice = 'pefile' if proc.returncode else 'default'
        remember_scanner(cache, choice)
        print('[DLL] selected:', choice, flush=True)
        return choice


def compile_app(options, resources, key, jobs, cache):
    args = [sys.executable, '-m', 'nuitka', '--enable-plugin=pyside6', '--include-qt-plugins=qml',
            '--include-package-data=UnityPy', '--assume-yes-for-downloads',
            '--low-memory', '--lto=no', '--windows-console-mode=disable', f'--output-dir={options.out}',
            '--output-filename=BAData.exe', f'--jobs={jobs}']
    if options.onefile:
        args += ['--onefile', '--onefile-cache-mode=cached', f'--onefile-tempdir-spec={{CACHE_DIR}}/BADataOnefile/{key}']
        if not options.compress:
            args.append('--onefile-no-compression')
    else:
        args.append('--standalone')
    args.append(f'--user-plugin={PLUGIN}')
    cache_root = ROOT / '.nuitka-cache'
    if not hasattr(options, 'scanner_fallback'):
        options.scanner_fallback = choose_scanner(cache_root) == 'pefile'
    fallback = getattr(options, 'scanner_fallback', False)
    if fallback:
        args.append('--experimental=force-dependencies-pefile')
    if not cache:
        args.append('--disable-cache=ccache')
    if options.clean:
        args.append('--remove-output')
    args.extend(f'--include-data-files={src}={dest}' for dest, src in resources.items())
    args.append('main.py')
    env = dict(os.environ, NUITKA_CACHE_DIR=str(ROOT / '.nuitka-cache'), PYTHONIOENCODING='utf-8')
    if cache:
        env['VSLANG'] = '1033'
    if not options.optimize:
        env['_CL_'] = (env.get('_CL_', '') + ' /Od').strip()
    scanner = 'pefile (fallback)' if fallback else 'default'
    print(f'Nuitka: DLL scanner={scanner}, jobs={jobs}, compiler cache={cache}', flush=True)
    memory = cache_error = scan_failed = False
    started = stage = time.monotonic()
    with (compiler_console(),
          subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process,
          heartbeat(process, started) as output_received):
        for raw in process.stdout:
            try:
                line = raw.decode('utf-8')
            except UnicodeDecodeError:
                line = raw.decode(locale.getencoding(), 'replace')
            output_received(line)
            if line.startswith(('Nuitka: Running C compilation', 'Nuitka-Scons: Backend C linking',
                                'Nuitka-Onefile: Creating single file', 'Nuitka: Successfully created')):
                print(f'Previous stage: {time.monotonic()-stage:.1f}s')
                stage = time.monotonic()
            print(line.rstrip(), flush=True)
            scan_failed |= SCAN_ERROR in line
            memory |= bool(MEMORY.search(line))
            cache_error |= bool(CACHE.search(line))
    print(f'Nuitka attempt: {time.monotonic()-started:.1f}s')
    if process.returncode and scan_failed and not fallback:
        print('Dependency Walker failed; retrying once with pefile.', flush=True)
        options.scanner_fallback = True
        remember_scanner(cache_root, 'pefile')
        return compile_app(options, resources, key, jobs, cache)
    return process.returncode, memory, cache_error


def verify_smoke(options, exe):
    start = time.monotonic()
    report = options.out / ('smoke-onefile.json' if options.onefile else 'smoke-standalone.json')
    temp = report.with_suffix(f'.{uuid.uuid4().hex}.tmp')
    subprocess.run([str(exe), '--smoke-report', str(temp)], check=True, timeout=120,
                   env=dict(os.environ, QT_QPA_PLATFORM='offscreen'))
    result = json.loads(temp.read_text(encoding='utf-8-sig'))
    if options.database and result.get('database_sha256') != options.database:
        raise RuntimeError('Packaged database differs from the verified input')
    for field in ('qml_loaded', 'geometry_loaded', 'static_variants_verified', 'geometry_released'):
        if result.get('replay_3d_' + field) is not True:
            raise RuntimeError('Replay startup check failed: ' + field)
    temp.replace(report)
    print(f'Smoke passed: {report} ({time.monotonic()-start:.2f}s)')


def run(options, resources, exe, state):
    try:
        old = json.loads(state.read_bytes())
        if not isinstance(old, dict) or not isinstance(old.get('sources'), dict) or not isinstance(old.get('assets'), dict):
            old = {}
    except (FileNotFoundError, ValueError):
        old = {}
    start = time.monotonic()
    now = inputs(options, resources, old.get('sources', {}))
    files = inventory(exe, options.onefile) if old and not options.clean else {}
    mode = action(old, now, files, options.onefile)
    ram = available()
    jobs = options.jobs or auto_jobs(ram, os.cpu_count())
    print(f'Fingerprint: {time.monotonic()-start:.2f}s; action={mode}; free={ram:.1f} GiB; jobs={jobs}')
    if options.plan:
        return 0
    if mode == 'reuse':
        if getattr(options, 'smoke', False):
            verify_smoke(options, exe)
        return 0
    if mode == 'sync':
        sync(exe.parent, resources, now, old)
    else:
        key = signature(now)[:32]
        cache = not options.no_cache
        if options.clean:
            # Force a fresh translation and object directory without deleting user files.
            for name in ('main.build', 'main.onefile-build'):
                target = options.out / name
                if target.exists():
                    if target.resolve() != target or not target.is_dir():
                        raise ValueError(f'Unexpected build directory: {target}')
                    target.rename(options.out / f'{name}.previous-{uuid.uuid4().hex}')
            cache = False
        while True:
            code, memory, cache_error = compile_app(options, resources, key, jobs, cache)
            if not code:
                break
            if memory and jobs > 1:
                print('Memory pressure: retry with one job')
                jobs = 1
            elif cache_error and cache:
                print('Compiler cache error: retry without compiler cache')
                cache = False
            else:
                return code
        if inputs(options, resources, now['sources']) != now:
            raise RuntimeError('Build inputs changed; rerun before publishing')
    now['files'] = inventory(exe, options.onefile)
    if not now['files'] or (not options.onefile and any(now['files'].get(k) != v for k, v in now['assets'].items())):
        raise RuntimeError('Missing executable or inconsistent packaged resources')
    if getattr(options, 'smoke', False):
        verify_smoke(options, exe)
    atomic_write(state, json.dumps(now, indent=2).encode())
    return 0


def main():
    import msvcrt
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--database')
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--jobs', type=int, default=0)
    for name in ('onefile', 'compress', 'optimize', 'no-cache', 'clean', 'plan'):
        parser.add_argument('--' + name, action='store_true')
    parser.add_argument('resources', nargs='+')
    options = parser.parse_args()
    options.out = options.out.resolve()
    options.out.mkdir(parents=True, exist_ok=True)
    resources = {k: k for k in ASSETS}
    for item in options.resources:
        dest, src = item.split('=', 1)
        for value in (dest, src):
            if Path(value).anchor or '..' in Path(value).parts or not value:
                raise ValueError(value)
        resources[dest] = src
    exe = options.out / ('BAData.exe' if options.onefile else 'main.dist/BAData.exe')
    state = options.out / ('.onefile.json' if options.onefile else '.standalone.json')
    with (options.out / '.build.lock').open('a+b') as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        return run(options, resources, exe, state)


if __name__ == '__main__':
    raise SystemExit(main())
