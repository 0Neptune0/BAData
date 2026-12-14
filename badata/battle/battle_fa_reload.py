"""Read-only Freedom Arrow 0.9.12 weapon-timing configuration.

Call the loader only after recognizing a supported Freedom Arrow package. Each
optional file is checked independently; an invalid file cannot enable its rule.
"""

from bisect import bisect_left
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re


_PREFIX = 'UserData/FreedomArrow/'
_MAX_BYTES = 64 * 1024
_DIGEST = re.compile(r'[0-9a-fA-F]{64}')
_ID = re.compile(r'[1-9][0-9]*')
_SQUAD_KEY = re.compile(r'([1-9][0-9]*):([1-9][0-9]*)')


@dataclass(frozen=True, slots=True)
class FaReloadRules:
    squad_reloads: tuple[tuple[int, int, int, float], ...] = ()  # unit, weapon, owners, seconds
    sniper_rates: tuple[tuple[int, float, float, float], ...] = ()  # weapon, range, card RPM, cap RPM
    spaag_weapons: frozenset[int] = frozenset()
    spaag_idle_seconds: float | None = None

    def squad_reload(self, unit_id, weapon_id, configured_carriers):
        """Return the listed per-squad interval, not per-carrier reload work."""
        if any(type(value) is not int for value in (unit_id, weapon_id, configured_carriers)):
            return None
        key = (unit_id, weapon_id, configured_carriers)
        index = bisect_left(self.squad_reloads, key)
        if index < len(self.squad_reloads) and self.squad_reloads[index][:3] == key:
            return self.squad_reloads[index][3]
        return None

    def sniper_burst_multiplier(self, weapon_id, distance, ground_range=None):
        """Rate multiplier; divide the sampled between-burst pause by this value."""
        if type(weapon_id) is not int or not self.sniper_rates:
            return 1.0
        index = bisect_left(self.sniper_rates, (weapon_id,))
        if index >= len(self.sniper_rates) or self.sniper_rates[index][0] != weapon_id:
            return 1.0
        _, reference_range, card_rate, cap = self.sniper_rates[index]
        distance = _finite(distance, minimum=0)
        if distance is None:
            return 1.0
        span = reference_range if ground_range is None else _finite(ground_range)
        if span is None:
            return 1.0
        return max(0.5, min(cap / card_rate, 1 + (0.6 - distance / span) * 1.25))

    def spaag_refills(self, weapon_id, idle_seconds, *, partial_burst, in_burst_pause):
        """True only on resuming a part-used burst after the listed idle delay.

        This concerns the burst counter, not magazine stock, inter-burst pause
        duration, ammunition reserves, or time since firing continuously.
        """
        if (self.spaag_idle_seconds is None or type(weapon_id) is not int
                or weapon_id not in self.spaag_weapons or not partial_burst or in_burst_pause):
            return False
        idle_seconds = _finite(idle_seconds, minimum=0)
        return idle_seconds is not None and idle_seconds >= self.spaag_idle_seconds


EMPTY_FA_RELOAD_RULES = FaReloadRules()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate JSON key: {key}')
        result[key] = value
    return result


def _read_verified(root, hashes, name):
    expected = hashes.get(_PREFIX + name)
    if not isinstance(expected, str) or not _DIGEST.fullmatch(expected):
        return None
    path = root / name
    if path.is_symlink() or not path.is_file():
        return None
    with path.open('rb') as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES or sha256(raw).hexdigest() != expected.lower():
        return None
    payload = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_object)
    return payload if isinstance(payload, dict) else None


def _finite(value, *, minimum=None):
    if type(value) not in (int, float):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    if not isfinite(value) or (value <= 0 if minimum is None else value < minimum):
        return None
    return value


def _squad(payload):
    rows = payload.get('squads')
    if type(payload.get('disposableType')) is not int or payload['disposableType'] != 63 or not isinstance(rows, dict):
        return ()
    result = []
    for key, info in rows.items():
        ids = _SQUAD_KEY.fullmatch(key)
        if not ids or not isinstance(info, dict):
            return ()
        carriers = info.get('carriers')
        reload = _finite(info.get('reload'))
        if type(carriers) is not int or carriers <= 0 or reload is None or not isfinite(reload * 1_000_000):
            return ()
        result.append((int(ids[1]), int(ids[2]), carriers, reload))
    return tuple(sorted(result))


def _sniper(payload):
    rows = payload.get('weapons')
    if not isinstance(rows, dict):
        return ()
    result = []
    for key, info in rows.items():
        if not _ID.fullmatch(key) or not isinstance(info, dict):
            return ()
        span = _finite(info.get('rangeRaw'))
        rate = _finite(info.get('cardRate'))
        cap = _finite(info.get('cap'))
        if span is None or rate is None or cap is None or not 0.5 <= cap / rate < float('inf'):
            return ()
        result.append((int(key), span, rate, cap))
    return tuple(sorted(result))


def _spaag(payload):
    rows = payload.get('weapons')
    idle = _finite(payload.get('burstRefillIdleSeconds'))
    if (idle is None or not isinstance(rows, list) or not rows
            or any(type(weapon) is not int or weapon <= 0 for weapon in rows)
            or len(set(rows)) != len(rows)):
        return frozenset(), None
    return frozenset(rows), idle


def load_fa_reload_rules(root: Path, hashes: dict) -> FaReloadRules:
    """Load supported timing tables from bytes matching the package manifest."""
    if not isinstance(hashes, dict):
        return EMPTY_FA_RELOAD_RULES

    def read(name, parser, default):
        try:
            payload = _read_verified(root, hashes, name)
            return default if payload is None else parser(payload)
        except (OSError, ValueError, OverflowError, RecursionError):
            return default

    squads = read('squad-reload.json', _squad, ())
    snipers = read('sniper-rof.json', _sniper, ())
    weapons, idle = read('spaag-weapons.json', _spaag, (frozenset(), None))
    return FaReloadRules(squads, snipers, weapons, idle)
