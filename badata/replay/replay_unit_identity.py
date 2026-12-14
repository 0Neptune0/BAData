"""Read the stock database unit ID, distinct from the replay network entity ID."""
from badata.replay.replay_reader import ReplayError, iter_native_packets, iter_session_messages
from badata.replay.replay_transforms import _counted_bytes, _signed, _uint32, decode_creation_batch, decode_single_creation
from badata.replay.replay_transport import _fields


def creation_unit_id(custom_data):
    """Read UnitInitData.UnitId (protobuf field 1; plain int32, not ZigZag)."""
    unit_id = None
    for number, wire, value in _fields(custom_data):
        if number != 1:
            continue
        if unit_id is not None or wire != 0 or value > 0x7fffffff:
            raise ReplayError('单位数据库 ID 无效或重复。')
        unit_id = value
    return unit_id


def creation_option_ids(custom_data):
    """Read the recorded UnitInitData.OptionIds (repeated unpacked int32 field 7)."""
    options = []
    for number, wire, value in _fields(custom_data):
        if number == 7:
            if wire != 0 or value > 0x7fffffff:
                raise ReplayError('单位配装选项 ID 格式未验证。')
            options.append(value)
    return tuple(options)


def d2_creation_player_id(payload):
    """Read the signed player ID after NetId in an already validated D2."""
    mask = int.from_bytes(payload[:2], 'little')
    _, pos = _counted_bytes(payload, 2)
    if mask & 2:
        _, pos = _uint32(payload, pos)
    _, pos = _uint32(payload, pos)  # NetId
    player, _ = _uint32(payload, pos)
    return _signed(player)


def creation_owner_id(custom_data):
    """Read optional UnitInitData.OwnerId; absence is not an ownership claim."""
    owner = None
    for number, wire, value in _fields(custom_data):
        if number == 4:
            if owner is not None or wire != 0 or value > 0x7fffffff:
                raise ReplayError('单位创建所属玩家 ID 无效或重复。')
            owner = value
    return owner


def model_key(unit_id, custom_data, *, infantry_ids=()):
    """Include recorded options for model families with verified variant mappings."""
    if unit_id in (49, 84, 158, 389, 393) or unit_id in infantry_ids:
        return unit_id, tuple(sorted(creation_option_ids(custom_data)))
    return unit_id


def iter_replay_unit_ids(streams):
    """Read unit IDs without interpreting configuration details."""
    for custom_data in _iter_creation_payloads(streams):
        try:
            unit_id = creation_unit_id(custom_data)
        except ReplayError:
            continue
        if unit_id is not None:
            yield unit_id


def iter_replay_model_keys(streams, *, infantry_ids=()):
    """Collect asset requests separately from playback, including variant keys."""
    for custom_data in _iter_creation_payloads(streams):
        try:
            unit_id = creation_unit_id(custom_data)
            if unit_id is not None:
                yield model_key(unit_id, custom_data, infantry_ids=infantry_ids)
        except ReplayError:
            continue


def _iter_creation_payloads(streams):
    for raw in (streams.session, *(data for _, data in streams.snapshots)):
        try:
            for _, _, packet in iter_session_messages(raw, validate_envelope=False):
                for code, _, payload in iter_native_packets(packet):
                    if code == 0xcb:
                        records = decode_creation_batch(bytes(payload))
                    elif code == 0xd2:
                        records = (decode_single_creation(bytes(payload)),)
                    else:
                        continue
                    for entity in records:
                        if entity.type_name == 'Unit':
                            yield entity.custom_data
        except ValueError:
            continue  # A bad main-stream prefix must not block independent snapshots.
