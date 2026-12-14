"""Read recorded aim anchors for the offline game's estimated shot preview."""
from collections import deque
from dataclasses import dataclass
from math import isfinite
from struct import unpack

from badata.replay.replay_transforms import _signed, _uint32
from badata.replay.replay_transport import _fields


FIRING_EVENT_WINDOW_MS = 1000
_MAX_EVENTS = 256
_Position = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class _FiringRecord:
    source_net_id: int
    ammunition_id: int
    ground_aim: _Position | None
    target_net_id: int | None
    is_missile: bool = False
    sync_missile_transform: bool = False


@dataclass(frozen=True, slots=True)
class SceneFiringEvent:
    event_id: int
    time_ms: int
    source_net_id: int
    ammunition_id: int
    start: _Position
    aim: _Position
    target_net_id: int | None = None
    target_instance_id: int | None = None


def _message(data, schema):
    fields = {}
    for number, wire, value in _fields(data):
        if schema.get(number) != wire or number in fields:
            raise ValueError('Unexpected game firing field')
        fields[number] = value
    return fields


def decode_firing_record(payload, *, include_missiles=False):
    """Decode the verified 02 64 event layout and skip unsupported variants."""
    if len(payload) > 256:
        return None
    try:
        raw_id, offset = _uint32(payload, 0)
        source = _signed(raw_id)
        size, offset = _uint32(payload, offset + 1)  # Skip the sequence byte.
        if source <= 0 or size <= 1 or size - 1 != len(payload) - offset:
            return None
        message = _message(payload[offset:], {1: 0, 2: 0, 3: 2})
        if message.get(1) != 101 or 3 not in message:
            return None
        subtype = _message(message[3], {1: 2})
        shot = _message(subtype.get(1, b''), {1: 5, 2: 5, 3: 0, 4: 0, 5: 2, 6: 0, 7: 0, 8: 0, 9: 0})
        ammo = shot.get(3, 0)
        missile, sync = shot.get(7, 0), shot.get(8, 0)
        if not 0 < ammo <= 0x7fffffff or missile not in (0, 1) or sync not in (0, 1):
            return None
        if not include_missiles and (missile or sync):
            return None  # Limit ordinary preview to unflagged rounds.
        target = shot.get(6, 0)
        ground = _message(shot.get(5, b''), {1: 5, 2: 5, 3: 5})
        if ground:
            if target != 0 or len(ground) != 3:
                return None
            aim = tuple(unpack('<f', ground[axis])[0] for axis in (1, 2, 3))
            if all(isfinite(value) for value in aim):
                return _FiringRecord(source, ammo, aim, None, bool(missile), bool(sync))
        elif 0 < target <= 0x7fffffff:
            return _FiringRecord(source, ammo, None, target, bool(missile), bool(sync))
    except ValueError:
        pass  # Optional shot previews must not interrupt scene playback.
    return None


class FiringEvents:
    def __init__(self):
        self._events = deque(maxlen=_MAX_EVENTS)
        self._last_id = 0

    def capture(self, time_ms, record, position_for):
        start = position_for(record.source_net_id)
        if start is None:
            return
        aim = record.ground_aim
        if aim is None:
            aim = position_for(record.target_net_id)
        if aim is None or aim == start:
            return
        self._last_id += 1
        self._events.append(SceneFiringEvent(self._last_id, time_ms, record.source_net_id,
                                            record.ammunition_id, start, aim))

    def recent(self, time_ms):
        while self._events and time_ms - self._events[0].time_ms >= FIRING_EVENT_WINDOW_MS:
            self._events.popleft()
        return tuple(self._events)
