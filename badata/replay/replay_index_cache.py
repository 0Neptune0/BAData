"""Bounded cache of validated session indices, never replay objects or packets."""

from collections import OrderedDict
import hashlib
import hmac
import os
from pathlib import Path
import stat
import tempfile
import threading


_MEMORY_BYTES = 16 * 1024**2
_MEMORY_ITEMS = 16
_ENTRY_BYTES = 8 * 1024**2
_SLOTS = 32
_memory = OrderedDict()
_lock = threading.Lock()


def _root():
    base = os.environ.get('LOCALAPPDATA' if os.name == 'nt' else 'XDG_CACHE_HOME')
    if base and Path(base).is_absolute():
        return Path(base) / 'BAData' / 'replay-index'
    return Path.home() / '.cache' / 'BAData' / 'replay-index'


def _read_file(path, limit):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        return None
    with path.open('rb') as stream:
        data = stream.read(info.st_size + 1)
    return data if len(data) == info.st_size else None


def _secret(root):
    # Trust the current user's private directory, not individual index files.
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or (os.name != 'nt' and (
            info.st_uid != os.getuid() or info.st_mode & 0o077)):
        return None
    path = root / 'secret'
    try:
        with path.open('xb') as stream:
            stream.write(os.urandom(32))
    except FileExistsError:
        pass
    secret = _read_file(path, 32)
    return secret if secret and len(secret) == 32 else None


def _slot(root, key):
    # Direct mapping keeps the on-disk bound even across concurrent processes.
    return root / f'{key[0] % _SLOTS:02x}.idx'


def _remember(key, data):
    with _lock:
        _memory[key] = data
        _memory.move_to_end(key)
        while len(_memory) > _MEMORY_ITEMS or sum(map(len, _memory.values())) > _MEMORY_BYTES:
            _memory.popitem(last=False)


def get(key):
    with _lock:
        data = _memory.get(key)
        if data is not None:
            _memory.move_to_end(key)
            return data
    try:
        root = _root()
        path = _slot(root, key)
        # Most slots contain unrelated sessions. Avoid reading the whole index.
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with path.open('rb') as stream:
            if stream.read(32) != key:
                return None
            tag = stream.read(32)
            size = os.fstat(stream.fileno()).st_size - 64
            if not 0 < size <= _ENTRY_BYTES:
                return None
            data = stream.read(size + 1)
        secret = _secret(root)
        if not secret or len(data) != size:
            return None
        mac = hmac.new(secret, key, 'sha256')
        mac.update(data)
        if not hmac.compare_digest(tag, mac.digest()):
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    _remember(key, data)
    return data


def put(key, data):
    if not 0 < len(data) <= _ENTRY_BYTES:
        return
    _remember(key, data)
    try:
        root = _root()
        secret = _secret(root)
        if not secret:
            return
        mac = hmac.new(secret, key, hashlib.sha256)
        mac.update(data)
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(key)
                stream.write(mac.digest())
                stream.write(data)
                stream.close()
                os.replace(temporary, _slot(root, key))
            finally:
                stream.close()
                temporary.unlink(missing_ok=True)
    except (OSError, RuntimeError, ValueError):
        pass  # Unwritable caches must not prevent playback.
