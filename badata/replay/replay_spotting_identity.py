"""Replay-local checkpoint identity evidence for spotting only."""
from collections import Counter
from types import MappingProxyType

from badata.replay.replay_reader import ReplayError
from badata.replay.replay_transport import _fields


def _token(unit):
    # Tag 19 is an opaque instance discriminator observed in both creation
    # routes of the verified archive, not a globally defined or trusted ID.
    values = {}
    try:
        for field, wire, value in _fields(unit.custom_data):
            if field in (1, 4, 19):
                if field in values or wire != 0 or type(value) is not int or value <= 0:
                    return None
                values[field] = value
    except ReplayError:
        return None
    if len(values) == 3:
        return values[1], values[4], values[19]
    return None


def _inventory(units):
    rows = [(unit, _token(unit)) for unit in units]
    ids = Counter(unit.net_id for unit, _ in rows)
    serials = Counter(token[2] for _, token in rows if token is not None)
    return {unit.net_id: (unit, token) for unit, token in rows
            if ids[unit.net_id] == 1 and token is not None and serials[token[2]] == 1}


def join_checkpoint_units(history, checkpoint_ms, live_units, checkpoint_units, *, ambiguous_ids=()):
    """Bind a unique same-time wire identity and pin the exact snapshot bytes."""
    current = _inventory(live_units)
    result = {}
    for net_id, (unit, token) in _inventory(checkpoint_units).items():
        if net_id in ambiguous_ids or net_id not in current or current[net_id][1] != token:
            continue
        lifetime = history.lifetime_key(net_id, checkpoint_ms)
        if lifetime is not None:
            result[net_id] = lifetime, unit.custom_data
    return MappingProxyType(result)


def spotting_lifetime(history, unit, ms, seed, checkpoint_join):
    """Do not let a binding survive removal, ambiguous boundaries or ID reuse."""
    if seed is not None and ms < seed:
        return None
    restored = checkpoint_join.get(unit.net_id)
    life = history.lifetime_key(unit.net_id, ms, checkpoint_ms=seed)
    if life is not None:
        # A newly born lifetime cannot borrow the exact saved creation bytes
        # of another previously joined lifetime under the same network ID.
        if restored is not None and restored[1] == unit.custom_data and restored[0] != life:
            return None
        return life
    if seed is None:
        return None
    life = history.lifetime_key(unit.net_id, ms)
    if life is not None and restored == (life, unit.custom_data):
        return life
    return None
