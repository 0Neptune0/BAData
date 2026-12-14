"""Best-effort bounded disk cache for derived replay assets (never pickle)."""
from contextlib import contextmanager
from hashlib import sha256
import itertools
import json
import os
from pathlib import Path
import re
import stat
from struct import Struct
from tempfile import NamedTemporaryFile


_HEADER = Struct('<8s32sQ32s')
_MAGIC = b'BARAC01\0'
_MAX_BYTES = 256 * 1024**2
_MAX_ENTRY = 64 * 1024**2
_MAX_ENTRIES = 512
_MAX_SCAN = 4096
_NAME = re.compile(r'[0-9a-f]{64}\.bin\Z')
_TEMP = re.compile(r'pending-[a-z0-9_]+\.tmp\Z')


def asset_cache_key(namespace, source_parts, config):
    """Hash exact, ordered, independently length-prefixed source parts and decoder config."""
    h = sha256(b'BA replay derived cache v1\0')
    settings = json.dumps([namespace, config], sort_keys=True, separators=(',', ':'),
                          ensure_ascii=True, allow_nan=False).encode('ascii')
    for data in itertools.chain((settings,), source_parts):
        view = memoryview(data).cast('B')
        h.update(len(view).to_bytes(8, 'little'))
        h.update(view)
    return h.hexdigest()


def _root():
    preferred = os.environ.get('LOCALAPPDATA') if os.name == 'nt' else os.environ.get('XDG_CACHE_HOME')
    base = Path(preferred) if preferred and Path(preferred).is_absolute() else Path.home() / '.cache'
    return base / 'BAData' / 'replay-derived-v1'


def _path(root, key):
    name = f'{key}.bin'
    if type(key) is not str or _NAME.fullmatch(name) is None:
        raise ValueError('Invalid derived cache key')
    return root / name


def _limit(max_bytes):
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ValueError('Invalid derived cache size')
    return min(max_bytes, _MAX_ENTRY)


def _plain(info, kind):
    return kind(info.st_mode) and not (getattr(info, 'st_file_attributes', 0)
                                      & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def read_asset_cache(key, *, max_bytes):
    """Read a bounded entry, treating wrong format, digest or IO as a miss."""
    try:
        root = _root()
        path = _path(root, key)
        limit = _limit(max_bytes)
        if not _plain(root.lstat(), stat.S_ISDIR) or not _plain(root.parent.lstat(), stat.S_ISDIR):
            return None
        info = path.lstat()
        if not _plain(info, stat.S_ISREG) or not _HEADER.size <= info.st_size <= _HEADER.size + limit:
            return None
        with path.open('rb') as f:
            actual = os.fstat(f.fileno())
            if not stat.S_ISREG(actual.st_mode) or actual.st_size != info.st_size:
                return None
            raw = f.read(_HEADER.size)
            if len(raw) != _HEADER.size:
                return None
            magic, stored_key, size, digest = _HEADER.unpack(raw)
            if (magic != _MAGIC or stored_key.hex() != key or size > limit
                    or actual.st_size != _HEADER.size + size):
                return None
            data = f.read(size + 1)
        return data if len(data) == size and sha256(data).digest() == digest else None
    except (OSError, ValueError):
        return None


@contextmanager
def _write_lock(root):
    # OS-backed locks are released on process exit. Do not delete the lock file.
    path = root / '.lock'
    try:
        info = path.lstat()
    except FileNotFoundError:
        pass
    else:
        if not _plain(info, stat.S_ISREG):
            raise OSError('Unexpected cache lock file type')
    with path.open('a+b') as f:
        if not _plain(os.fstat(f.fileno()), stat.S_ISREG):
            raise OSError('Unexpected cache lock handle type')
        if os.name == 'nt':
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _make_room(root, keep, need):
    rows = []
    with os.scandir(root) as scan:
        for i, entry in enumerate(scan):
            if i >= _MAX_SCAN:
                return False
            pending = _TEMP.fullmatch(entry.name) is not None
            if not pending and _NAME.fullmatch(entry.name) is None:
                continue
            info = entry.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                continue
            if pending:  # No active writer while the directory lock is held.
                Path(entry.path).unlink()
            else:
                rows.append((info.st_mtime_ns, info.st_size, Path(entry.path)))
    used = sum(size for _, size, _ in rows)
    count = len(rows)
    replacing = any(path == keep for _, _, path in rows)
    # Reserve staging bytes as well as the final count.
    for _, size, path in sorted(rows):
        if used + need <= _MAX_BYTES and count + int(not replacing) <= _MAX_ENTRIES:
            break
        if path == keep:
            continue
        path.unlink()
        used -= size
        count -= 1
    return used + need <= _MAX_BYTES and count + int(not replacing) <= _MAX_ENTRIES


def write_asset_cache(key, payload, *, max_bytes):
    """Atomically publish a best-effort entry, never replacing source data."""
    pending = None
    try:
        root = _root()
        path = _path(root, key)
        if not isinstance(payload, bytes) or len(payload) > _limit(max_bytes):
            return False
        root.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not _plain(root.parent.lstat(), stat.S_ISDIR):
            return False
        root.mkdir(mode=0o700, exist_ok=True)
        if not _plain(root.lstat(), stat.S_ISDIR):
            return False
        with _write_lock(root):
            if not _make_room(root, path, _HEADER.size + len(payload)):
                return False
            try:
                with NamedTemporaryFile(mode='wb', dir=root, prefix='pending-', suffix='.tmp', delete=False) as f:
                    pending = Path(f.name)
                    f.write(_HEADER.pack(_MAGIC, bytes.fromhex(key), len(payload), sha256(payload).digest()))
                    f.write(payload)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(pending, path)
                pending = None
            finally:
                if pending is not None:
                    pending.unlink(missing_ok=True)
        return True
    except (OSError, ValueError):
        return False
