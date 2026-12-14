"""Read recorded UnitInitData.LaserSpot without inferring live designation."""
from dataclasses import dataclass
from math import isfinite
from struct import Struct

from badata.replay.replay_reader import ReplayError
from badata.replay.replay_transport import _fields


_FLOAT = Struct('<f')


def _f32(value):
    try:
        return _FLOAT.unpack(_FLOAT.pack(value))[0]
    except OverflowError:
        return float('inf')


def _decode_point(data):
    values = {}
    for number, wire, value in _fields(data):
        if number in (1, 2, 3):
            if wire != 5 or number in values:
                raise ReplayError('激光指示坐标字段无效或重复。')
            coordinate, = _FLOAT.unpack(value)
            if not isfinite(coordinate):
                raise ReplayError('激光指示坐标不是有限值。')
            values[number] = coordinate
    return tuple(values.get(axis, 0.0) for axis in (1, 2, 3))


@dataclass(frozen=True, slots=True)
class CheckpointDesignation:
    target_net_id: int
    target_spot_data: bytes | None
    direct_lase: bool

    def checkpoint_ground_point(self):
        """Resolve only the nonpositive-ID point branch; never fall back from an entity."""
        if self.target_net_id > 0 or not self.target_spot_data:
            return None
        x, y, z = _decode_point(self.target_spot_data)
        squared = _f32(_f32(_f32(x * x) + _f32(y * y)) + _f32(z * z))
        return (x, y, z) if squared >= _f32(1e-10) else None


def creation_designation(custom_data):
    nested = None
    for number, wire, value in _fields(custom_data):
        if number == 14:
            if wire != 2 or nested is not None:
                raise ReplayError('单位激光指示字段无效或重复。')
            nested = value
    if nested is None:
        return None
    fields = {}
    for number, wire, value in _fields(nested):
        if number in (1, 2, 3):
            if number in fields or wire != (2 if number == 2 else 0):
                raise ReplayError('激光指示数据字段无效或重复。')
            fields[number] = value
    target = fields.get(1, 0)
    if target >= 0xffffffff80000000:
        target -= 1 << 64
    if not -0x80000000 <= target <= 0x7fffffff:
        raise ReplayError('激光指示目标 ID 超出 int32 范围。')
    spot = bytes(fields[2]) if 2 in fields else None
    return CheckpointDesignation(target, spot, bool(fields.get(3, 0)))
