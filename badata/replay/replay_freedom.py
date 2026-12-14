"""Decode the optional Freedom Arrow match sidecar (not the session clock)."""
from dataclasses import dataclass
from math import isfinite
import re
from struct import Struct


MATCH_MEMBER = 'freedom-arrow/match.json'
MAX_MATCH_BYTES = 256 * 1024
OWN_MEMBER = 'aa/own.bin'
MAX_OWN_BYTES = 32 * 1024 * 1024
_OWN_HEADER = Struct('<iiBi')
_VERSION = re.compile(r'[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:[-+][A-Za-z0-9._-]{1,24})?')


@dataclass(frozen=True, slots=True)
class FreedomReadySample:
    elapsed_seconds: float
    ready: int
    required: int
    countdown: int  # 1 starts, -1 cancels, 0 is an ordinary observation


@dataclass(frozen=True, slots=True)
class FreedomReplayMatch:
    fight_id: int
    version: str | None
    deployment_seconds: float | None
    ready_samples: tuple[FreedomReadySample, ...]
    scores: tuple[int | None, int | None] = (None, None)


@dataclass(frozen=True, slots=True)
class FreedomOwnSummary:
    count: int
    first_ms: int | None
    last_ms: int | None
    # (session ms, sorted zone/owner pairs, sorted team/side pairs), not raw packets.
    objective_seed: tuple | None = None


def summarize_own_stream(raw):
    """Validate AAO1 framing; do not retain outgoing payloads or network IDs."""
    if len(raw) > MAX_OWN_BYTES or not raw.startswith(b'AAO1'):
        raise ValueError('invalid AAO1 header or length')
    offset, count = 4, 0
    first = last = seed = None
    invalid_seed = False
    while offset < len(raw):
        if len(raw) - offset < _OWN_HEADER.size or count >= 500_000:
            raise ValueError('truncated or oversized AAO1 stream')
        time_ms, sender, code, length = _OWN_HEADER.unpack_from(raw, offset)
        offset += _OWN_HEADER.size
        if time_ms < 0 or not 0 <= length <= len(raw) - offset:
            raise ValueError('invalid AAO1 record')
        if (not invalid_seed and sender == -1 and code == 0x51 and length >= 2
                and raw.startswith(b'\x08\x04', offset)):
            from badata.replay.replay_objectives import observer_seed
            from badata.replay.replay_reader import ReplayError
            try:
                if length > 65536:
                    raise ValueError('oversized objective seed')
                value = observer_seed(raw[offset:offset + length])
                if seed is None:
                    seed = (time_ms, *value)
                elif seed[1:] != value or time_ms < seed[0]:
                    invalid_seed = True
            except (ReplayError, ValueError):
                invalid_seed = True
        if first is None:
            first = time_ms
        last = time_ms
        count += 1
        offset += length
    return FreedomOwnSummary(count, first, last, None if invalid_seed else seed)


def _seconds(value):
    return type(value) in (float, int) and 0 <= value <= 7 * 86400 and isfinite(value)


def parse_freedom_match(raw, *, expected_fight=None):
    """Keep recorder order; seconds may reset, and do not correspond to seek positions."""
    if not isinstance(raw, dict):
        raise ValueError('not an object')
    fight = raw.get('fight')
    if type(fight) is not int or not 0 < fight < 2**63:
        raise ValueError('invalid fight ID')
    if type(expected_fight) is int and fight != expected_fight:
        raise ValueError('fight ID mismatch')
    version = raw.get('fa')
    if version is not None and (not isinstance(version, str) or not _VERSION.fullmatch(version)):
        raise ValueError('invalid mod version')
    seconds = raw.get('deploySeconds')
    if not _seconds(seconds):
        raise ValueError('invalid deployment duration')
    ready = raw.get('ready')
    if ready is None:
        ready = []
    if not isinstance(ready, list) or len(ready) > 2048:
        raise ValueError('invalid readiness list')
    rows = []
    for row in ready:
        if not isinstance(row, dict):
            raise ValueError('invalid readiness row')
        t, n, need, c = (row.get(k) for k in ('t', 'n', 'need', 'c'))
        if (not _seconds(t) or any(type(v) is not int for v in (n, need, c))
                or not 0 <= n <= 128 or not 0 <= need <= 128 or c not in (-1, 0, 1)):
            raise ValueError('invalid readiness sample')
        rows.append(FreedomReadySample(float(t), n, need, c))
    scores = raw.get('alpha'), raw.get('bravo')
    if any(v is not None and (type(v) is not int or not 0 <= v < 2**31) for v in scores):
        raise ValueError('invalid final score')
    return FreedomReplayMatch(fight, version, float(seconds) if seconds else None, tuple(rows), scores)
