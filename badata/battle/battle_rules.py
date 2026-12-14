"""Data-only battle rules for vanilla and Freedom Arrow data sources."""

from bisect import bisect_left
import hashlib
import json
import re
from dataclasses import dataclass
from math import isfinite
from os import PathLike
from pathlib import Path

from badata.battle.battle_heli_range import load_helicopter_ranges
from badata.battle.battle_fa_contact import load_spotting_caps
from badata.battle.battle_fa_reload import EMPTY_FA_RELOAD_RULES, FaReloadRules, load_fa_reload_rules


@dataclass(frozen=True, slots=True)
class BattleRules:
    """Optional overrides leave the corresponding vanilla behavior unchanged."""

    stress_recovery_multiplier: float = 1.0
    shocked_move_speed: float | None = None
    panicked_move_speed: float | None = None
    forest_damage_taken: float | None = None
    building_damage_floor: float | None = None
    building_damage_per_soldier: float | None = None
    building_collapse_percent: float | None = None  # Percentage points, not a fraction.
    overpressure_blend: bool = False
    helicopter_ranges: tuple[tuple[int, float], ...] = ()
    spotting_caps: tuple[tuple[float, float], ...] = ()
    fa_reload: FaReloadRules = EMPTY_FA_RELOAD_RULES
    air_stun: bool = False
    flare_reroll_cap: int | None = None
    projectile_hp: float = 0.0

    def helicopter_range(self, ammo_id):
        if not self.helicopter_ranges or type(ammo_id) is not int:
            return None
        rows = self.helicopter_ranges
        index = bisect_left(rows, (ammo_id,))
        return rows[index][1] if index < len(rows) and rows[index][0] == ammo_id else None


VANILLA_RULES = BattleRules()
_RUNTIME_KEY = 'Mods/FreedomArrow.Runtime.dll'
_CONFIG_KEY = 'UserData/FreedomArrow/game-config.json'
_SHA256 = re.compile(r'[0-9a-fA-F]{64}')
_SUPPORTED_VERSION = '0.9.12'


def _read_payload(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'Not a regular payload file: {path}')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f'Payload file exceeds its size limit: {path}')
    return data


def _unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate JSON key: {key}')
        result[key] = value
    return result


def _json_object(data: bytes) -> dict:
    value = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object')
    return value


def _number(config: dict, key: str, *, maximum: float = float('inf')) -> float | None:
    value = config.get(key)
    if type(value) not in (int, float):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if isfinite(value) and 0 <= value <= maximum else None


def _flare_cap(config):
    value = config.get('FlareRerollCap')
    return value if type(value) is int and 0 <= value <= 16 else None


def load_battle_rules(mod_dir: str | PathLike[str] | None) -> BattleRules:
    """Load supported overrides from a Freedom Arrow payload, or return vanilla.

    The manifest identifies the package by its exact payload keys, not by the
    local folder name. Only the manifest and its associated JSON config are
    read; the runtime DLL is never opened. This is not signature verification.
    """
    if mod_dir is None:
        return VANILLA_RULES
    try:
        root = Path(mod_dir)
        manifest = _json_object(_read_payload(root / 'payload-manifest.json', 4 * 1024 * 1024))
        version, hashes = manifest.get('version'), manifest.get('sha256')
        if version != _SUPPORTED_VERSION or not isinstance(hashes, dict):
            return VANILLA_RULES
        for key in (_RUNTIME_KEY, _CONFIG_KEY):
            digest = hashes.get(key)
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                return VANILLA_RULES
        config_bytes = _read_payload(root / 'game-config.json', 64 * 1024)
        if hashlib.sha256(config_bytes).hexdigest() != hashes[_CONFIG_KEY].lower():
            return VANILLA_RULES
        config = _json_object(config_bytes)
    except (OSError, ValueError, RecursionError):
        return VANILLA_RULES

    recovery = _number(config, 'StressRecoveryMultiplier')
    return BattleRules(
        stress_recovery_multiplier=1.0 if recovery is None else recovery,
        shocked_move_speed=_number(config, 'ShockedMoveSpeed', maximum=1),
        panicked_move_speed=_number(config, 'PanickedMoveSpeed', maximum=1),
        forest_damage_taken=_number(config, 'ForestDamageTaken', maximum=1),
        building_damage_floor=_number(config, 'BuildingDamageFloor', maximum=1),
        building_damage_per_soldier=_number(config, 'BuildingDamagePerSoldier', maximum=1),
        building_collapse_percent=_number(config, 'BuildingCollapseKillPercent', maximum=100),
        overpressure_blend=True,
        helicopter_ranges=load_helicopter_ranges(root, hashes),
        spotting_caps=load_spotting_caps(root, hashes),
        fa_reload=load_fa_reload_rules(root, hashes),
        air_stun=True,
        flare_reroll_cap=_flare_cap(config),
        projectile_hp=5.0,
    )
