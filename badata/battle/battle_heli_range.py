"""Read Freedom Arrow's per-ammunition helicopter range overrides."""

import hashlib
import json
import re
from math import isfinite
from pathlib import Path


_HELICOPTER_RANGES_KEY = 'UserData/FreedomArrow/helicopter-range.json'
_MAX_PAYLOAD_BYTES = 256 * 1024
_SHA256 = re.compile(r'[0-9a-fA-F]{64}')
_AMMO_ID = re.compile(r'[1-9][0-9]*')


def _unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate JSON key: {key}')
        result[key] = value
    return result


def load_helicopter_ranges(root: Path, hashes: dict) -> tuple[tuple[int, float], ...]:
    """Return sorted (ammo ID, raw game range) pairs, or () on invalid input.

    ``root`` is the installed mod directory and ``hashes`` is the manifest's
    SHA-256 dictionary. The hash checks consistency with the supplied manifest,
    not its authenticity. Sensor, radar and unit metadata are not imported.
    """
    if not isinstance(hashes, dict):
        return ()
    digest = hashes.get(_HELICOPTER_RANGES_KEY)
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        return ()

    try:
        path = root / 'helicopter-range.json'
        if path.is_symlink() or not path.is_file():
            return ()
        with path.open('rb') as stream:
            data = stream.read(_MAX_PAYLOAD_BYTES + 1)
        if len(data) > _MAX_PAYLOAD_BYTES or hashlib.sha256(data).hexdigest() != digest.lower():
            return ()
        payload = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_unique_object)
        ammo = payload.get('ammo') if isinstance(payload, dict) else None
        if not isinstance(ammo, dict):
            return ()

        ranges = []
        for key, value in ammo.items():
            if not _AMMO_ID.fullmatch(key) or type(value) not in (int, float):
                return ()
            distance = float(value)
            if not isfinite(distance) or distance < 0:
                return ()
            ranges.append((int(key), distance))
        return tuple(sorted(ranges))
    except (OSError, ValueError, OverflowError, RecursionError):
        return ()
