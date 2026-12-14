"""Offline inspection of a recorded spawn flag, not a fog-of-war reconstruction."""
from dataclasses import dataclass
from collections.abc import Iterator

from badata.replay.replay_reader import ReplayError, iter_native_packets, iter_session_messages
from badata.replay.replay_transforms import decode_creation_batch, decode_single_creation
from badata.replay.replay_transport import _fields


# Steam 27085931, NetworkCommon.dll: UnitInitData.IsHidden property token
# 0x17000383 has ProtoMemberAttribute(20). No per-viewer visibility is implied.
_IS_HIDDEN = 20


def creation_is_hidden(custom_data: bytes) -> bool | None:
    """Read the raw UnitInitData.IsHidden field; None means omitted on the wire.

    This expects the custom data of a Unit, not the data of GhostRoot or UnitDeath.
    Neither omission nor an explicit false establishes in-game visibility.
    """
    result = None
    for number, wire, value in _fields(custom_data):
        if number != _IS_HIDDEN:
            continue
        if wire != 0 or value not in (0, 1) or result is not None:
            raise ReplayError('单位 IsHidden 字段无效或重复。')
        result = bool(value)
    return result


@dataclass(frozen=True, slots=True)
class UnitSpawnVisibilityEvidence:
    record_time_ms: int
    net_id: int
    is_hidden: bool | None


def iter_unit_spawn_visibility(session: bytes) -> Iterator[UnitSpawnVisibilityEvidence]:
    """Yield Unit creation evidence in archive order from one session member.

    For a snapshot the times are local to that member, not playback times.
    This does not reconcile lifetimes, apply any visibility state, or interpret
    other packet kinds. In particular, duplicate timestamps are not deduplicated.
    """
    for time_ms, _, record in iter_session_messages(session):
        for code, subtype, payload in iter_native_packets(record):
            if subtype != 0:
                continue
            if code == 0xcb:
                creations = decode_creation_batch(bytes(payload))
            elif code == 0xd2:
                creations = (decode_single_creation(bytes(payload)),)
            else:
                continue
            for unit in creations:
                if unit.type_name == 'Unit':
                    yield UnitSpawnVisibilityEvidence(
                        time_ms, unit.net_id, creation_is_hidden(unit.custom_data),
                    )
