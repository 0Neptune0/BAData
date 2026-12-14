"""Read checkpoint UnitInitData.Container independently of transform parenting."""
from dataclasses import dataclass

from badata.replay.replay_reader import ReplayError, _length_end, _varint
from badata.replay.replay_transforms import _signed, _uint32


def _fields(data):
    offset = 0
    while offset < len(data):
        tag, offset = _varint(data, offset, len(data))
        number, wire = divmod(tag, 8)
        if not 0 < number < (1 << 29):
            raise ReplayError('无效的运输 protobuf 字段。')
        if wire == 0:
            value, offset = _varint(data, offset, len(data))
        elif wire == 2:
            start, offset = _length_end(data, offset, len(data))
            value = memoryview(data)[start:offset]
        elif wire in (1, 5):
            start = offset
            offset += 8 if wire == 1 else 4
            if offset > len(data):
                raise ReplayError('运输 protobuf 字段已截断。')
            value = memoryview(data)[start:offset]
        else:
            raise ReplayError('不支持的运输 protobuf 字段。')
        yield number, wire, value


def creation_container(custom_data):
    """Return the recorded (container type, signed ID) from UnitInitData."""
    container = None
    for number, wire, value in _fields(custom_data):
        if number == 9:
            if wire != 2 or container is not None:
                raise ReplayError('单位运输容器字段无效或重复。')
            container = value
    return (None, None) if container is None else _container(container)


def _container(container):
    fields = {}
    for number, wire, value in _fields(container):
        if number in (1, 2):
            if wire != 0 or number in fields:
                raise ReplayError('运输目标字段无效或重复。')
            fields[number] = value
    target = fields.get(1, 0)
    if target >= 0xffffffff80000000:
        target -= 1 << 64
    if not -0x80000000 <= target <= 0x7fffffff:
        raise ReplayError('运输目标 ID 超出 int32 范围。')
    return fields.get(2, 0), target or None


@dataclass(frozen=True, slots=True)
class TransportMessage:
    load: bool
    target: int | None
    passengers: tuple[int, ...]
    container_kind: int | None = None
    container_id: int | None = None


def decode_transport_message(payload, *, load):
    raw_id, offset = _uint32(payload, 0)
    if offset >= len(payload):
        raise ReplayError('装卸消息缺少序号。')
    size, offset = _uint32(payload, offset + 1)
    if max(0, size - 1) != len(payload) - offset:
        raise ReplayError('装卸消息长度不符。')
    addressed = _signed(raw_id)
    seen_container = False
    kind = container_id = None
    cargo = []
    for number, wire, value in _fields(payload[offset:]):
        if number == 1:
            if seen_container or wire != 2:
                raise ReplayError('装卸容器字段无效。')
            seen_container = True
            kind, container_id = _container(value)
        elif number == 2:
            if wire != 0 or not 0 < value <= 0x7fffffff:
                raise ReplayError('装卸乘员 ID 无效或格式未验证。')
            cargo.append(value)
    target = container_id if kind == 0 and container_id is not None and container_id > 0 else None
    return TransportMessage(load, target, tuple(cargo) if load else (addressed,), kind, container_id)
