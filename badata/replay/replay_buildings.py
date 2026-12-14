"""Decode native building checkpoint state, without assigning map geometry."""
from dataclasses import dataclass
from math import isfinite
from struct import pack, unpack_from

from badata.replay.replay_reader import ReplayError, _length_end, _varint


@dataclass(frozen=True, slots=True)
class BuildingState:
    health: float
    remain_index: int | None  # Wire value; None means the field was omitted.
    applied_indexes: tuple[int, ...]

    @property
    def native_remain_index(self) -> int:
        """Index after the native BuildingData constructor default, not a mesh choice."""
        return -1 if self.remain_index is None else self.remain_index

    def checkpoint_remnant_candidate(self, slots: tuple[str | None, ...] | None) -> str | None:
        """Resolve a 55 snapshot candidate against stock slots, not a live replacement."""
        if not slots:
            return None
        index = self.native_remain_index
        if index == -1 and self.health <= 0:
            index = 0
        return slots[index] if 0 <= index < len(slots) else None


def _int32(data, offset, end):
    value, offset = _varint(data, offset, end)
    if value <= 0x7fffffff:
        return value, offset
    if value >= 0xffffffff80000000:
        return value - (1 << 64), offset
    raise ReplayError('建筑状态含无效 int32。')


def _state(data, offset, end):
    health = 0.0
    remain = None
    applied = []
    seen = set()
    while offset < end:
        tag, offset = _varint(data, offset, end)
        if tag in (13, 16) and tag in seen:
            raise ReplayError('建筑状态存在重复字段。')
        seen.add(tag)
        if tag == 13 and end - offset >= 4:
            health = unpack_from('<f', data, offset)[0]
            offset += 4
            if not isfinite(health):
                raise ReplayError('建筑生命值不是有限值。')
        elif tag == 16:
            remain, offset = _int32(data, offset, end)
        elif tag == 24:
            value, offset = _int32(data, offset, end)
            applied.append(value)
        elif tag == 26:
            offset, packed_end = _length_end(data, offset, end)
            while offset < packed_end:
                value, offset = _int32(data, offset, packed_end)
                applied.append(value)
        else:
            raise ReplayError('建筑状态字段无效或已截断。')
    return BuildingState(health, remain, tuple(applied))


def decode_building_snapshot(payload):
    """Return building ID → native state from a 00 55 packet body."""
    states = {}
    offset = 0
    while offset < len(payload):
        tag, offset = _varint(payload, offset, len(payload))
        if tag != 10:
            raise ReplayError('建筑快照索引字段无效。')
        cursor, offset = _length_end(payload, offset, len(payload))
        key = state = None
        while cursor < offset:
            tag, cursor = _varint(payload, cursor, offset)
            if tag == 8 and key is None:
                key, cursor = _int32(payload, cursor, offset)
            elif tag == 18 and state is None:
                start, cursor = _length_end(payload, cursor, offset)
                state = _state(payload, start, cursor)
            else:
                raise ReplayError('建筑快照条目字段无效或重复。')
        if key is None or state is None or key in states:
            raise ReplayError('建筑快照条目缺失或重复。')
        states[key] = state
    return states


@dataclass(frozen=True, slots=True)
class BuildingChange:
    building_id: int
    damage: float | None
    remain_index: int | None = None

    @property
    def native_remain_index(self) -> int:
        """Index after the native BuildingDamageData constructor default."""
        return 0 if self.remain_index is None else self.remain_index

    def destruction_remnant_candidates(self, slots: tuple[str | None, ...] | None) -> tuple[str, ...]:
        """Return stock resources the 54 request could select, without choosing at random."""
        if not slots:
            return ()
        index = self.native_remain_index
        if index == -1:
            return tuple(slot for slot in slots if slot is not None)
        if 0 <= index < len(slots) and (slot := slots[index]) is not None:
            return (slot,)
        return ()


def decode_building_change(payload):
    """Read BuildingDamageData, shared by the damage and destruction routes."""
    fields = {}
    offset = 0
    while offset < len(payload):
        tag, offset = _varint(payload, offset, len(payload))
        if tag in fields:
            raise ReplayError('建筑变化包含重复字段。')
        if tag in (8, 24, 40):
            fields[tag], offset = _int32(payload, offset, len(payload))
        elif tag in (21, 37) and len(payload) - offset >= 4:
            value = unpack_from('<f', payload, offset)[0]
            if not isfinite(value):
                raise ReplayError('建筑变化包含无效浮点数。')
            fields[tag] = value
            offset += 4
        else:
            raise ReplayError('建筑变化字段无效或已截断。')
    if 8 not in fields:
        raise ReplayError('建筑变化缺少建筑 ID。')
    return BuildingChange(fields[8], fields.get(37), fields.get(40))


def _confirmed_checkpoint_index(state: BuildingState | None) -> int | None:
    if state is None or not isfinite(state.health) or state.health > 0 or not state.applied_indexes:
        return None
    index = state.remain_index
    if index is None or index < 0 or any(applied != index for applied in state.applied_indexes):
        return None
    return index


def confirmed_checkpoint_remnant(state: BuildingState | None,
                                 slots: tuple[str | None, ...] | None) -> str | None:
    """Resolve explicit checkpoint destruction evidence to a verified stock slot.

    Unlike checkpoint_remnant_candidate, do not infer a slot from HP alone,
    interpret mixed histories, or treat a live request as a completed replacement.
    """
    index = _confirmed_checkpoint_index(state)
    return slots[index] if slots and index is not None and index < len(slots) else None


class BuildingPlayback:
    """Sparse health estimates seeded only by exact checkpoint values."""

    def __init__(self):
        self._health = {}
        self._markers = {}
        self._checkpoint_states = {}
        self._destruction_requests = {}
        self._appearance = {}

    def sync(self, states):
        self._health.update((key, state.health) for key, state in states.items())
        self._markers.update((key, 'snapshot') for key in states)
        self._checkpoint_states.update(states)
        for key, state in states.items():
            self._destruction_requests.pop(key, None)
            if _confirmed_checkpoint_index(state) is not None:
                self._appearance[key] = (False, state)
            else:
                self._appearance.pop(key, None)

    def change(self, change, *, destroyed):
        key = change.building_id
        self._markers[key] = 'destroy' if destroyed else 'damage'
        if destroyed:
            # The destruction path changes the scene segment, not a verified HP value.
            self._health.pop(key, None)
            self._destruction_requests[key] = change
            # A request cannot supersede confirmed checkpoint evidence.
            self._appearance.setdefault(key, (True, self._checkpoint_states.get(key)))
        elif key in self._health:
            try:
                self._health[key] = unpack_from('<f', pack('<f', self._health[key] - (change.damage or 0.0)))[0]
            except OverflowError:
                self._health.pop(key)

    def appearance_evidence(self) -> tuple[tuple[int, bool, BuildingState | None], ...]:
        """Return (ID, pending destruction request, latest checkpoint state) rows."""
        return tuple((key, pending, state) for key, (pending, state) in self._appearance.items())

    def markers(self):
        """Last observed replay message kind; not the current collision state."""
        return self._markers.items()

    def checkpoint_state(self, key):
        """Return the last synchronized record, not live geometry or health."""
        return self._checkpoint_states.get(key)

    def destruction_request(self, key):
        """Return the last request since synchronization, if any."""
        return self._destruction_requests.get(key)

    def health(self, key):
        return self._health.get(key)
