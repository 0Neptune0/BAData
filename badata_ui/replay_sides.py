"""Map recorded creation affiliation to replay display colors, not control or vision."""
from collections import Counter

from badata.replay.replay_reader import ReplayError
from badata.replay.replay_transport import _fields


_COLORS = {'Alpha': 'blue', 'Bravo': 'red'}


def _creation_owner(payload):
    owner = None
    try:
        for number, wire, value in _fields(payload):
            if number == 4:
                if owner is not None or wire != 0 or value <= 0:
                    return None
                owner = value
    except ReplayError:
        return None
    return owner


def confirmed_spawn_sides(units, player_sides):
    """Return confirmed display colors for unique IDs in the current frame."""
    if not player_sides:
        return {}
    counts = Counter(str(unit.net_id) for unit in units)
    result = {}
    for unit in units:
        net_id = str(unit.net_id)
        if counts[net_id] == 1:
            side = player_sides.get(_creation_owner(unit.custom_data))
            if side in _COLORS:
                result[net_id] = _COLORS[side]
    return result
