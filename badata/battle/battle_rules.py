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
from badata.core.freedom_arrow import FA_0914_BUILD, FA_0914_RUNTIME_SHA256, FA_0914_VERSION


_FA_0912_VERSION = '0.9.12'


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
    fa_build: int | None = None

    @property
    def fa_version(self):
        if self.fa_build == FA_0914_BUILD:
            return FA_0914_VERSION
        # The 0.9.12 profile has no build identifier.
        return _FA_0912_VERSION if self.fa_build is None and self.overpressure_blend else None

    @property
    def is_freedom_arrow(self):
        return self.fa_version is not None

    def helicopter_range(self, ammo_id):
        if not self.helicopter_ranges or type(ammo_id) is not int:
            return None
        rows = self.helicopter_ranges
        index = bisect_left(rows, (ammo_id,))
        return rows[index][1] if index < len(rows) and rows[index][0] == ammo_id else None


VANILLA_RULES = BattleRules()
_RUNTIME_KEY = 'Mods/FreedomArrow.Runtime.dll'
_PREFIX = 'UserData/FreedomArrow/'
_SHA256 = re.compile(r'[0-9a-fA-F]{64}')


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


def _verified_config(root, hashes, name):
    expected = hashes.get(_PREFIX + name)
    data = _read_payload(root / name, 64 * 1024)
    if not isinstance(expected, str) or hashlib.sha256(data).hexdigest() != expected.lower():
        raise ValueError(f'Unverified Freedom Arrow configuration: {name}')
    return _json_object(data)


def _live_hashes(root, payload, hashes):
    """Require build 532's package-to-payload link and both declarations per rule file."""
    package = _json_object(_read_payload(root / 'pla-package-manifest.json', 8 * 1024 * 1024))
    declared = package.get('sha256')
    if (type(package.get('build')) is not int or package['build'] != FA_0914_BUILD
            or package.get('label') != f'Freedom Arrow {FA_0914_VERSION}' or not isinstance(declared, dict)
            or declared.get(_PREFIX + 'payload-manifest.json') != hashlib.sha256(payload).hexdigest()):
        raise ValueError('Unrecognized Freedom Arrow package')
    shared = {key: value for key, value in hashes.items()
              if isinstance(value, str) and _SHA256.fullmatch(value) and declared.get(key) == value}
    if shared.get(_RUNTIME_KEY) != FA_0914_RUNTIME_SHA256:
        raise ValueError('Unrecognized Freedom Arrow runtime declaration')
    channel = _verified_config(root, shared, 'channel.json')
    if (channel.get('package_version') != FA_0914_VERSION or channel.get('channel') != 'live'
            or channel.get('deployment_status') != 'live' or channel.get('spotting') != 'vanilla'):
        raise ValueError('Unrecognized Freedom Arrow channel')
    return shared


def _projectile_hp(root, hashes):
    try:
        health = _verified_config(root, hashes, 'projectile-health.json')
        if health.get('scope') == 'every CanBeTargeted projectile (MakeShellTargetable)':
            return _number(health, 'health') or 0.0
    except (OSError, ValueError, RecursionError):
        pass
    return 0.0


def load_battle_rules(mod_dir: str | PathLike[str] | None) -> BattleRules:
    """Load supported overrides from a Freedom Arrow payload, or return vanilla.

    Identify packages through manifests and associated JSON configuration.
    The runtime DLL is never opened. Hashes establish internal consistency only.
    """
    if mod_dir is None:
        return VANILLA_RULES
    try:
        root = Path(mod_dir)
        payload = _read_payload(root / 'payload-manifest.json', 4 * 1024 * 1024)
        manifest = _json_object(payload)
        version, hashes = manifest.get('version'), manifest.get('sha256')
        if not isinstance(hashes, dict):
            return VANILLA_RULES
        if version == FA_0914_VERSION:
            hashes = _live_hashes(root, payload, hashes)
            build = FA_0914_BUILD
            projectile_hp = _projectile_hp(root, hashes)
        elif version == _FA_0912_VERSION:
            runtime = hashes.get(_RUNTIME_KEY)
            if not isinstance(runtime, str) or not _SHA256.fullmatch(runtime):
                return VANILLA_RULES
            build = None
            projectile_hp = 5.0
        else:
            return VANILLA_RULES
        config = _verified_config(root, hashes, 'game-config.json')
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
        projectile_hp=projectile_hp,
        fa_build=build,
    )
