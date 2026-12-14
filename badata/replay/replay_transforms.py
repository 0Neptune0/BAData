"""Offline decoding of verified Broken Arrow 27085931 D6 transform records."""
from dataclasses import dataclass
from struct import unpack_from


@dataclass(frozen=True, slots=True)
class TransformDelta:
    net_id: int
    position: tuple[float | None, float | None, float | None]
    rotation: tuple[float | None, float | None, float | None, float | None]
    scale: tuple[float, float, float] | None
    parent_id: int | None
    extension: int | None  # None for a nonzero inline mask; otherwise the wire extension.


@dataclass(frozen=True, slots=True)
class TransformFrame:
    frame_id: int
    server_time_ms: int
    deltas: tuple[TransformDelta, ...]


def _uint32(data, offset):
    value = 0
    for shift in range(0, 35, 7):
        if offset >= len(data):
            break
        byte = data[offset]
        offset += 1
        if shift == 28 and byte > 15:
            break
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
    raise ValueError('Invalid transform varuint32')


def _signed(value):
    return (value >> 1) ^ -(value & 1)


def decode_transform_frame(payload: bytes) -> TransformFrame:
    """Decode the body after the D6 envelope header; timestamps here are server time."""
    frame_id, offset = _uint32(payload, 0)
    server_time, offset = _uint32(payload, offset)
    count, offset = _uint32(payload, offset)
    if count > (len(payload) - offset) // 2:
        raise ValueError('Transform entity count exceeds payload')
    deltas = []
    for _ in range(count):
        raw_id, offset = _uint32(payload, offset)
        if offset >= len(payload):
            raise ValueError('Truncated transform mask')
        mask = payload[offset]
        offset += 1
        extension = None
        parent_id = None
        if mask == 0:
            if offset >= len(payload):
                raise ValueError('Truncated transform extension')
            extension = payload[offset]
            offset += 1
            if extension not in (0, 1, 2):
                raise ValueError('Unknown transform extension')
            if extension:
                mask = 255
                parent, offset = _uint32(payload, offset)
                parent_id = _signed(parent)
        size = 4 * (mask.bit_count() + (2 if mask & 128 else 0))
        if size > len(payload) - offset:
            raise ValueError('Truncated transform values')
        values = [None] * 7
        cursor = offset
        for component in range(7):
            if mask & (1 << component):
                values[component] = unpack_from('<f', payload, cursor)[0]
                cursor += 4
        scale = unpack_from('<3f', payload, cursor) if mask & 128 else None
        deltas.append(TransformDelta(_signed(raw_id), tuple(values[:3]), tuple(values[3:]),
                                     scale, parent_id, extension))
        offset += size
    if offset != len(payload):
        raise ValueError('Trailing bytes in transform payload')
    return TransformFrame(frame_id, server_time, tuple(deltas))


@dataclass(frozen=True, slots=True)
class EntityCreation:
    net_id: int
    type_name: str
    position: tuple[float, float, float]
    rotation: tuple[float, float, float, float]
    parent_id: int | None = None
    custom_data: bytes = b''
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)


def _counted_bytes(data, offset):
    length, offset = _uint32(data, offset)
    end = offset + length
    if end > len(data):
        raise ValueError('Truncated creation field')
    return data[offset:end], end


def _read_creation(item, pos, has_local_id, has_custom, parent_id=None):
    name, pos = _counted_bytes(item, pos)
    if has_local_id:
        _, pos = _uint32(item, pos)
    net_id, pos = _uint32(item, pos)
    _, pos = _uint32(item, pos)
    custom = b''
    if has_custom:
        custom, pos = _counted_bytes(item, pos)
    if len(item) - pos < 28:
        raise ValueError('Truncated creation transform')
    values = unpack_from('<7f', item, pos)
    _, pos = _counted_bytes(item, pos + 28)
    if len(item) - pos != 12:
        raise ValueError('Unexpected creation item tail')
    return EntityCreation(_signed(net_id), name.decode('ascii'), values[:3], values[3:], parent_id, custom,
                          unpack_from('<3f', item, pos))


def decode_single_creation(payload: bytes) -> EntityCreation:
    """Read a sample-verified D2 creation record including its trailing scale vector."""
    mask = int.from_bytes(payload[:2], 'little')
    if mask not in (0x05fd, 0x05ff, 0x05ef):
        raise ValueError('Unsupported single creation mask')
    # Supported contracts omit member 8 (ParentNetId): native default(int) is zero.
    return _read_creation(payload, 2, mask & 2, mask & 16, parent_id=0)


def decode_creation_batch(payload: bytes) -> tuple[EntityCreation, ...]:
    """Read the sample-verified CB layout with default-zero parent."""
    version, offset = _uint32(payload, 0)
    count, offset = _uint32(payload, offset)
    if version != 1 or count > (len(payload) - offset) // 4:
        raise ValueError('Unsupported creation batch header')
    creations = []
    for _ in range(count):
        if len(payload) - offset < 4:
            raise ValueError('Truncated creation item header')
        header = int.from_bytes(payload[offset:offset + 4], 'little')
        item_bits = 25 + ((header >> 1) & 0xffffff)
        # The supported records occupy whole bytes, including presence and length.
        end = offset + item_bits // 8
        if not header & 1 or item_bits % 8 or end > len(payload):
            raise ValueError('Invalid creation item length')
        item = payload[offset + 3:end]
        offset = end
        mask = int.from_bytes(item[:3], 'little')
        if mask not in (0x0bfa, 0x0bfe, 0x0bde):
            raise ValueError('Unsupported creation item mask')
        creations.append(_read_creation(item, 3, mask & 4, mask & 32, parent_id=0))
    if offset != len(payload):
        raise ValueError('Trailing bytes in creation batch')
    return tuple(creations)
