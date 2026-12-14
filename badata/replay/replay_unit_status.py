"""Read observations from native UnitInitData (stock build 27085931)."""
from dataclasses import dataclass
from math import isfinite
from struct import unpack
from typing import Literal

from badata.replay.replay_reader import ReplayError
from badata.replay.replay_transport import _fields


@dataclass(frozen=True, slots=True)
class ReplayUnitStatus:
    """Recorded values at creation or a checkpoint, with no live extrapolation."""

    health_points: float | None = None
    # An empty tuple means WeaponsInfo was recorded without any AmmoContainer
    # entries. Omitted ammunition IDs (including all IDs here) remain unknown.
    ammo: tuple[tuple[int, int], ...] | None = None
    recorded_at_ms: int | None = None
    source: Literal['checkpoint', 'creation'] | None = None


def _ammo_container(weapons_info):
    # UnitWeaponsInfo.AmmoContainer is protobuf dictionary field 3. Its keys
    # and quantities are passed to AmmunitionContainer.OverrideAmmo (RVA 6B0EF0).
    ammo = {}
    for number, wire, entry in _fields(weapons_info):
        if number != 3:
            continue
        if wire != 2:
            return None
        pair = {}
        for number, wire, value in _fields(entry):
            if number in (1, 2):
                if wire != 0 or number in pair:
                    return None
                pair[number] = value
        ammo_id, count = pair.get(1), pair.get(2)
        if (ammo_id is None or count is None or not 0 < ammo_id <= 0x7fffffff
                or count > 0x7fff or ammo_id in ammo):
            return None
        ammo[ammo_id] = count
    return tuple(sorted(ammo.items()))


def decode_creation_status(custom_data, *, recorded_at_ms, source):
    """Read explicit health and ammo without substituting configuration defaults."""
    health = weapons_info = None
    seen_health = seen_weapons = False
    try:
        for number, wire, value in _fields(custom_data):
            if number == 6:  # UnitInitData.Health (property token 0x17000375).
                health = unpack('<f', value)[0] if not seen_health and wire == 5 else None
                seen_health = True
            elif number == 33:  # UnitInitData.WeaponsInfo (property token 0x17000390).
                weapons_info = value if not seen_weapons and wire == 2 else None
                seen_weapons = True
    except ReplayError:
        return ReplayUnitStatus()
    if health is not None and not isfinite(health):
        health = None
    try:
        ammo = _ammo_container(weapons_info) if weapons_info is not None else None
    except ReplayError:
        ammo = None
    if health is None and ammo is None:
        return ReplayUnitStatus()
    return ReplayUnitStatus(health_points=health, ammo=ammo, recorded_at_ms=recorded_at_ms, source=source)
