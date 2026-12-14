"""Read selected data from a local Broken Arrow replay package, without extraction."""

from __future__ import annotations

from array import array
from bisect import bisect_right
from dataclasses import dataclass, replace
import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
import stat
import struct
import zipfile
import zlib

from badata.replay.replay_freedom import (FreedomOwnSummary, FreedomReplayMatch, MATCH_MEMBER, MAX_MATCH_BYTES,
                            MAX_OWN_BYTES, OWN_MEMBER, parse_freedom_match, summarize_own_stream)


_MODEL = 'replay_model.json'
_INDEX = 'checkpoints/index.json'
_STREAM = 'stream/session.bin'
_ROOM = 'bootstrap/room-state.bin'
_NAME = 'rename.txt'
_MAX_ARCHIVE = 512 * 1024**2
_MAX_DIRECTORY = 4 * 1024**2
_MAX_ENTRIES = 8192
_MAX_JSON = 8 * 1024**2
_MAX_NAME = 16 * 1024
_MAX_STREAM = 128 * 1024**2
_MAX_SNAPSHOTS = 64 * 1024**2
_MAX_MESSAGES = 2_000_000
_MAX_TIME = 2**31 - 1
_END = struct.Struct('<4s4H2LH')
# Steam 27085931 RoomStatus enum. ReadRecordedMatchEvents selects 00 98
# and reads the first byte after the validated 4-byte message header.
_ROOM_PHASE = {0: '等待客户端', 1: '客户端已连接', 10: '部署阶段',
               20: '对局进行中', 30: '对局结束', 100: '对局失败'}


class ReplayError(ValueError):
    """Invalid, unreadable, or unsupported local replay package."""


@dataclass(frozen=True, slots=True)
class ReplayCheckpoint:
    time_ms: int
    path: str
    index: int | None
    message_count: int | None
    stream_message_index: int | None = None


@dataclass(frozen=True, slots=True)
class ReplayMarker:
    time_ms: int
    source: str
    label: str
    is_room_phase: bool = False
    is_checkpoint: bool = False


@dataclass(frozen=True, slots=True)
class ReplayData:
    name: str
    summary: dict | None
    details: dict | None
    checkpoints: tuple[ReplayCheckpoint, ...]
    timeline: tuple[ReplayMarker, ...]
    duration_ms: int | None
    duration_source: str | None
    coverage_end_ms: int | None
    warnings: tuple[str, ...]
    session_message_times_ms: memoryview | None
    map_name: str | None = None
    map_scene: str | None = None
    player_sides: tuple[tuple[int, str], ...] = ()
    player_names: tuple[tuple[int, str], ...] = ()
    freedom_match: FreedomReplayMatch | None = None
    freedom_own: FreedomOwnSummary | None = None
    # Raw Freedom Arrow report Country codes; independent of Alpha/Bravo.
    player_country_codes: tuple[tuple[int, int], ...] = ()
    has_freedom_sidecar: bool = False
    stock_network_mission: bool = False
    fa_scenario: tuple[str, str] | None = None

    @property
    def session_message_count(self) -> int | None:
        times = self.session_message_times_ms
        return len(times) if times is not None else None


def _preflight(file) -> int:
    """Bound the central directory before ZipFile allocates entry objects."""
    info = os.fstat(file.fileno())
    if not stat.S_ISREG(info.st_mode) or not _END.size <= info.st_size <= _MAX_ARCHIVE:
        raise ReplayError('回放不是普通文件、已截断或超过包大小上限。')
    size = info.st_size
    tail_size = min(size, 65535 + _END.size)
    file.seek(size - tail_size)
    tail = file.read(tail_size)
    at = tail.rfind(b'PK\x05\x06')
    if at < 0 or at + _END.size > len(tail):
        raise ReplayError('缺少 ZIP 中央目录结束记录。')
    _, disk, directory_disk, count_disk, count, length, offset, comment = _END.unpack_from(tail, at)
    if (at + _END.size + comment != len(tail) or disk or directory_disk or count_disk != count
            or not 1 <= count <= _MAX_ENTRIES or not 46 * count <= length <= _MAX_DIRECTORY
            or offset + length != size - tail_size + at):
        raise ReplayError('不支持此 ZIP 中央目录布局或大小。')
    # Reject ZIP64 locators: ZipFile would otherwise take sizes from a different record.
    if offset + length >= 20:
        file.seek(offset + length - 20)
        if file.read(4) == b'PK\x06\x07':
            raise ReplayError('不支持 ZIP64 或分卷回放包。')
    return count


def _safe_entry_name(name: str) -> bool:
    return (len(name) <= 1024 and '\\' not in name and ':' not in name
            and all(ord(ch) >= 32 and ord(ch) != 127 for ch in name)
            and all(part not in ('', '.', '..') for part in name.removesuffix('/').split('/')))


def _entries(archive: zipfile.ZipFile, count: int) -> dict[str, zipfile.ZipInfo]:
    entries = {}
    folded = set()
    infos = archive.infolist()
    if len(infos) != count:
        raise ReplayError('ZIP 条目计数不符。')
    for member in infos:
        name = member.orig_filename
        if not _safe_entry_name(name) or name != member.filename or name.casefold() in folded:
            raise ReplayError('ZIP 存在无效或重复的条目路径。')
        if stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ReplayError('ZIP 不允许符号链接或其他特殊条目。')
        if member.flag_bits & 0x1:
            raise ReplayError('不支持加密的 ZIP 条目。')
        folded.add(name.casefold())
        if not member.is_dir():
            entries[name] = member
    return entries


def _read(archive: zipfile.ZipFile, member: zipfile.ZipInfo, limit: int) -> bytes:
    if member.file_size > limit or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ReplayError(f'{member.filename} 超过大小上限或使用不支持的压缩方法。')
    with archive.open(member, 'r') as file:
        data = file.read(limit + 1)
    if len(data) != member.file_size or len(data) > limit:
        raise ReplayError(f'{member.filename} 的内容大小不符。')
    return data


def _json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('JSON 存在重复字段')
        result[key] = value
    return result


def _json_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('JSON 不支持非有限数字')
    return number


def _read_json(archive, member, limit=None):
    try:
        return json.loads(_read(archive, member, _MAX_JSON if limit is None else limit).decode('utf-8-sig'),
                          object_pairs_hook=_json_object, parse_float=_json_float, parse_constant=_json_float)
    except (ValueError, RecursionError) as exc:
        raise ReplayError(f'{member.filename} 不是有效的回放 JSON：{exc}') from exc


def _unsigned(value) -> bool:
    return type(value) is int and 0 <= value <= _MAX_TIME


def _one_of(item, name, alternate):
    if name in item and alternate in item:
        raise ReplayError(f'检查点字段 {name} 重复。')
    return item[name] if name in item else item.get(alternate)


def _read_checkpoints(archive, member) -> tuple[ReplayCheckpoint, ...]:
    raw = _read_json(archive, member)
    points = raw.get('checkpoints') if isinstance(raw, dict) else None
    if not isinstance(points, list) or len(points) > _MAX_ENTRIES:
        raise ReplayError('检查点索引缺少有效的 checkpoints 数组。')
    checkpoints = []
    times = set()
    for item in points:
        if not isinstance(item, dict):
            raise ReplayError('检查点必须是对象。')
        time = _one_of(item, 'TimeMs', 'timeMs')
        path = _one_of(item, 'Path', 'path')
        index = item.get('Index')
        count = item.get('MessageCount')
        if (not _unsigned(time) or time in times
                or not isinstance(path, str) or not _safe_entry_name(path) or path.endswith('/')
                or path in {_INDEX, _MODEL, _STREAM, _ROOM, _NAME}
                or ('Index' in item and not _unsigned(index))
                or ('MessageCount' in item and not _unsigned(count))):
            raise ReplayError('检查点时间、路径、索引或消息数无效。')
        times.add(time)
        checkpoints.append(ReplayCheckpoint(time, path, index, count))
    return tuple(sorted(checkpoints, key=lambda point: point.time_ms))


def _varint(data, offset, end):
    value = 0
    for shift in range(0, 70, 7):
        if offset >= end:
            break
        byte = data[offset]
        offset += 1
        if byte < 0x80:
            if shift == 63 and byte > 1:
                break
            return value | (byte << shift), offset
        value |= (byte & 0x7f) << shift
    raise ReplayError('会话 protobuf 整数无效或已截断。')


def _length_end(data, offset, end):
    length, offset = _varint(data, offset, end)
    if length > end - offset:
        raise ReplayError('会话 protobuf 字段已截断。')
    return offset, offset + length


def _message(data, offset, end, *, validate_envelope=True):
    # SessionRecordMessage.TimeMs is a default-zero protobuf int32.
    time_ms = 0
    room_phase = None
    got_time = got_data = False
    while offset < end:
        tag, offset = _varint(data, offset, end)
        if tag == 0x10 and not got_time:
            time_ms, offset = _varint(data, offset, end)
            if time_ms > _MAX_TIME:
                raise ReplayError('会话消息的毫秒时间无效。')
            got_time = True
        elif tag == 0x1a and not got_data:
            start, offset = _length_end(data, offset, end)
            packet_end = offset
            if validate_envelope:
                if start == offset:
                    raise ReplayError('会话消息缺少分包数据。')
                # The D6 form uses a 3-byte header; the other form uses 4 bytes.
                flagged = data[start] == 0xd6
                header_size = 3 if flagged else 4
                if offset - start < header_size:
                    raise ReplayError('会话消息的分包头已截断。')
                size = data[start + header_size - 2] | (data[start + header_size - 1] << 8)
                if size > offset - start - header_size or (flagged and size > 0x7fff):
                    raise ReplayError('会话消息的分包负载已截断或大小无效。')
                if size and data[start] == 0 and data[start + 1] == 0x98:
                    room_phase = _ROOM_PHASE.get(data[start + 4])
                next_packet = start + header_size + size
                if next_packet < packet_end:
                    # Summarize the last recognized phase in a valid suffix.
                    # Leave malformed secondary envelopes to the due scene cursor.
                    suffix_phase = None
                    try:
                        for code, kind, payload in iter_native_packets(memoryview(data)[next_packet:packet_end]):
                            if code == 0 and kind == 0x98 and payload:
                                suffix_phase = _ROOM_PHASE.get(payload[0], suffix_phase)
                    except ReplayError:
                        pass
                    else:
                        if suffix_phase is not None:
                            room_phase = suffix_phase
            got_data = True
        else:
            raise ReplayError('会话消息含未知或重复的 protobuf 字段。')
    if not got_data:
        raise ReplayError('会话消息缺少分包数据。')
    return time_ms, room_phase, start, packet_end


def iter_session_messages(data: bytes, *, record_offset=0, validate_envelope=True):
    """Yield replay time, optional room phase and a read-only packet view."""
    for _, time, phase, packet in _iter_session_records(data, record_offset, validate_envelope=validate_envelope):
        yield time, phase, packet


def _iter_session_records(data, record_offset=0, *, validate_envelope=True):
    # Steam 27085931: GalaxyCoreCommon SessionRecord metadata ProtoMember
    # tags 1/10 (Messages/MetaData), SessionRecordMessage tags 2/3 (TimeMs/Data).
    # GameAssembly RVAs C929BE/C92A77: deserialize and validate ordered times.
    if not 0 <= record_offset <= len(data):
        raise ReplayError('会话记录偏移无效。')
    offset, count = record_offset, 0
    previous = 0
    view = memoryview(data).toreadonly()
    got_metadata = False
    while offset < len(data):
        record_start = offset
        tag, offset = _varint(data, offset, len(data))
        start, offset = _length_end(data, offset, len(data))
        if tag == 0x52 and not got_metadata:
            got_metadata = True  # bytes; not timing data
        elif tag == 0x0a:
            if count >= _MAX_MESSAGES:
                raise ReplayError('会话消息数超过上限。')
            time, phase, packet_start, packet_end = _message(data, start, offset, validate_envelope=validate_envelope)
            if time < previous:
                raise ReplayError('会话消息时间不是非递减顺序。')
            count += 1
            previous = time
            yield record_start, time, phase, view[packet_start:packet_end]
        else:
            raise ReplayError('不支持会话记录的 protobuf 字段。')


def _session_times(data, *, checkpoints=()):
    # The UI already collects times and byte offsets together. Record message
    # indices at the same boundary, after all equal-time records.
    times = array('I')
    phase_markers = []
    phases_truncated = False
    last_phase = pending_phase = None
    pending_time = None
    offsets = {}

    def flush_phase():
        nonlocal last_phase, phases_truncated
        if pending_phase is None or pending_phase == last_phase:
            return
        last_phase = pending_phase
        if len(phase_markers) < _MAX_ENTRIES:
            phase_markers.append(ReplayMarker(pending_time, _STREAM, pending_phase, is_room_phase=True))
        else:
            phases_truncated = True

    remaining = iter(checkpoints)
    point = next(remaining, None)
    for offset, time, phase, _ in _iter_session_records(data):
        while point is not None and time > point.time_ms:
            offsets[point.time_ms] = (offset, len(times))
            point = next(remaining, None)
        times.append(time)
        if phase is not None:
            if time != pending_time:
                flush_phase()
                pending_time = time
            pending_phase = phase
    flush_phase()
    while point is not None:
        offsets[point.time_ms] = (len(data), len(times))
        point = next(remaining, None)
    # A partial phase list would show stale status after its final marker.
    return memoryview(times.tobytes()).cast('I'), offsets, None if phases_truncated else phase_markers


def _playback_index(data, checkpoints):
    from badata.replay import replay_index_cache as cache

    if len(data) < 64 * 1024 or array('I').itemsize != 4:
        return _session_times(data, checkpoints=checkpoints)
    # Bump the schema when session validation or marker semantics change.
    key = hashlib.sha256(b'BAData-session-v1' + struct.pack('=4I', 1, _MAX_MESSAGES, _MAX_ENTRIES, _MAX_TIME))
    key.update(array('I', (point.time_ms for point in checkpoints)))
    key.update(hashlib.sha256(data).digest())
    digest = key.digest()
    payload = cache.get(digest)
    if payload is not None:
        try:
            words = memoryview(payload).cast('I')
            count, phase_count = words[:2]
            start = 2 + 2 * len(checkpoints)
            end = start + 2 * (phase_count if phase_count <= _MAX_ENTRIES else 0)
            if count > _MAX_MESSAGES or phase_count > _MAX_ENTRIES + 1 or len(words) != end + count:
                raise ValueError
            offsets = {}
            for i, point in enumerate(checkpoints, 1):
                offset, index = words[2 * i:2 * i + 2]
                if offset > len(data) or index > count:
                    raise ValueError
                offsets[point.time_ms] = (offset, index)
            phases = None if phase_count > _MAX_ENTRIES else [
                ReplayMarker(words[i], _STREAM, _ROOM_PHASE[words[i + 1]], is_room_phase=True)
                for i in range(start, end, 2)]
            return words[end:], offsets, phases
        except (ValueError, TypeError, KeyError):
            pass
    times, offsets, phases = _session_times(data, checkpoints=checkpoints)
    header = array('I', (len(times), _MAX_ENTRIES + 1 if phases is None else len(phases)))
    for point in checkpoints:
        header.extend(offsets[point.time_ms])
    codes = {name: code for code, name in _ROOM_PHASE.items()}
    for marker in phases or ():
        header.extend((marker.time_ms, codes[marker.label]))
    cache.put(digest, header.tobytes() + times.tobytes())
    return times, offsets, phases


def read_replay(path: str | os.PathLike[str]) -> ReplayData:
    """Read report and timeline data without opening game connections or restoring snapshots.

    ``coverage_end_ms`` is the last known point on the replay clock, not a claim
    that every moment or event before it is decoded. ``duration_ms`` is distinct
    from the last checkpoint and from wall-clock dates in the battle report.
    """
    source = Path(path)
    try:
        with source.open('rb') as file:
            count = _preflight(file)
            with zipfile.ZipFile(file, 'r') as archive:
                data, _ = _read_package(source, archive, _entries(archive, count))
                return data
    except ReplayError:
        raise
    except (OSError, zipfile.BadZipFile, NotImplementedError, UnicodeError,
            EOFError, RuntimeError, ValueError, struct.error, zlib.error) as exc:
        raise ReplayError(f'无法读取回放包：{exc}') from exc


@dataclass(frozen=True, slots=True)
class ReplayEntityStreams:
    session: bytes
    snapshots: tuple[tuple[ReplayCheckpoint, bytes], ...]
    resume_offsets: tuple[tuple[int, int], ...] = ()
    # (network ID, client ID, stock unit ID, options); None is an omitted Options field.
    report_loadouts: tuple[tuple[int, int, int, tuple[int, ...] | None], ...] = ()


def _resume_offsets(session, points):
    remaining = iter(points)
    point = next(remaining, None)
    offsets = []
    if point is not None:
        # Offsets depend on outer record timestamps, not skipped packet contents.
        for offset, time, _, _ in _iter_session_records(session, validate_envelope=False):
            while point is not None and time > point.time_ms:
                offsets.append((point.time_ms, offset))
                point = next(remaining, None)
            if point is None:
                break
        while point is not None:
            offsets.append((point.time_ms, len(session)))
            point = next(remaining, None)
    return tuple(offsets)


def iter_native_packets(packet):
    """Yield (outer code, subtype, payload) from a complete session message."""
    if not packet:
        raise ReplayError('会话消息缺少分包数据。')
    offset = 0
    while offset < len(packet):
        code = packet[offset]
        head = 3 if code == 0xd6 else 4
        if len(packet) - offset < head:
            raise ReplayError('实体分包头已截断。')
        start = offset + head
        size = packet[start - 2] | (packet[start - 1] << 8)
        end = start + size
        if end > len(packet) or (code == 0xd6 and size > 0x7fff):
            raise ReplayError('实体分包负载已截断或大小无效。')
        yield code, packet[offset + 1] if head == 4 else None, packet[start:end]
        offset = end


def _read_snapshot(archive, member, point):
    if member is None:
        raise ReplayError('ZIP 缺少索引所指向的快照条目。')
    data = _read(archive, member, _MAX_SNAPSHOTS)
    if not data:
        raise ReplayError('快照条目为空；不能确认已记录的场景。')
    count = 0
    for _, _, packet in iter_session_messages(data, validate_envelope=False):
        for _ in iter_native_packets(packet):
            pass
        count += 1
    if point.message_count is not None and count != point.message_count:
        raise ReplayError('快照消息数与索引不符。')
    return data


def read_entity_streams(path: str | os.PathLike[str]) -> ReplayEntityStreams:
    """Load bounded native streams for offline scene reconstruction, not for execution."""
    try:
        with Path(path).open('rb') as file:
            count = _preflight(file)
            with zipfile.ZipFile(file, 'r') as archive:
                return _read_entity_streams(archive, _entries(archive, count))
    except ReplayError:
        raise
    except (OSError, zipfile.BadZipFile, NotImplementedError, UnicodeError,
            EOFError, RuntimeError, ValueError, struct.error, zlib.error) as exc:
        raise ReplayError(f'无法读取实体回放流：{exc}') from exc


def read_playback(path: str | os.PathLike[str], *, verified_candidate=None):
    """Load playback; optional (size, SHA-256) pins bytes and returns a match flag."""
    source = Path(path)
    try:
        with source.open('rb') as file:
            count = _preflight(file)
            matched = False
            archive_file = file
            if verified_candidate is not None:
                size, digest = verified_candidate
                if os.fstat(file.fileno()).st_size == size:
                    file.seek(0)
                    raw = file.read(size + 1)
                    matched = len(raw) == size and hashlib.sha256(raw).hexdigest() == digest
                    if matched:
                        archive_file = BytesIO(raw)
            with zipfile.ZipFile(archive_file, 'r') as archive:
                entries = _entries(archive, count)
                playback = _read_package(source, archive, entries, keep_streams=True)
                return (*playback, matched) if verified_candidate is not None else playback
    except ReplayError:
        raise
    except (OSError, zipfile.BadZipFile, NotImplementedError, UnicodeError,
            EOFError, RuntimeError, ValueError, struct.error, zlib.error) as exc:
        raise ReplayError(f'无法读取回放包：{exc}') from exc


def _report_loadouts(details):
    if not isinstance(details, dict):
        return ()
    units, infos = details.get('Units'), details.get('UnitInfos')
    if not isinstance(units, dict) or not isinstance(infos, list):
        return ()
    result = []
    for key, row in units.items():
        if not isinstance(row, dict):
            continue
        net, client, index = row.get('NetId'), row.get('ClientId'), row.get('InfoIndex')
        if (type(net) is not int or not 0 < net <= 0x7fffffff or key != str(net)
                or type(client) is not int or not 0 < client <= 0x7fffffff
                or type(index) is not int or not 0 <= index < len(infos)):
            continue
        info = infos[index]
        unit = info.get('UnitId') if isinstance(info, dict) else None
        if type(unit) is not int or not 0 < unit <= 0x7fffffff:
            continue
        options = None
        if 'Options' in info:
            values = info['Options']
            if (not isinstance(values, list) or any(type(v) is not int or not 0 < v <= 0x7fffffff for v in values)
                    or len(set(values)) != len(values)):
                continue
            options = tuple(values)
        result.append((net, client, unit, options))
    return tuple(result)


def _read_entity_streams(archive, entries):
    if _STREAM not in entries:
        raise ReplayError('缺少实体回放所需的主会话流。')
    try:
        points = _read_checkpoints(archive, entries[_INDEX]) if _INDEX in entries else ()
    except (ReplayError, OSError, zipfile.BadZipFile, EOFError, zlib.error):
        points = ()  # The index is optional when playing the main stream.
    if sum(entries[point.path].file_size for point in points if point.path in entries) > _MAX_SNAPSHOTS:
        # Match timeline validation and retain the independent main stream.
        points = ()
    else:
        points = tuple(point for point in points if point.time_ms > 0)
    session = _read(archive, entries[_STREAM], _MAX_STREAM)
    snapshots = []
    for point in points:
        try:
            snapshot = _read_snapshot(archive, entries.get(point.path), point)
        except (ReplayError, OSError, zipfile.BadZipFile, EOFError, zlib.error):
            # read_replay reports the failed member and disables its jump target.
            continue
        snapshots.append((point, snapshot))
    loadouts = ()
    if _MODEL in entries:
        try:
            model = _read_json(archive, entries[_MODEL])
            if isinstance(model, dict):
                loadouts = _report_loadouts(model.get('Details'))
        except (ReplayError, OSError, zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error):
            pass  # An unavailable report cannot supply loadout evidence.
    return ReplayEntityStreams(
        session, tuple(snapshots), _resume_offsets(session, (point for point, _ in snapshots)), loadouts,
    )


def _freedom_report_roster(summary):
    # ArrowReplay .replay.zip can omit players.json. Its fight report uses
    # the native creation-owner ID and numeric TeamSide, not Country, for affiliation.
    participants = summary.get('Participants') if isinstance(summary, dict) else None
    if not isinstance(participants, list):
        return (), (), ()
    by_id = {}
    for row in participants:
        if not isinstance(row, dict):
            continue
        player_id = row.get('Id')
        if type(player_id) is not int or not 0 < player_id <= 0x7fffffff:
            continue
        if player_id in by_id:
            by_id[player_id] = (None, None, None)  # Repeated IDs are ambiguous.
            continue
        team, name, country = row.get('TeamSide'), row.get('Name'), row.get('Country')
        by_id[player_id] = (
            ('Alpha', 'Bravo')[team] if type(team) is int and 0 <= team <= 1 else None,
            name.strip() if isinstance(name, str) and name.strip().isprintable() else None,
            country if type(country) is int and 0 < country <= 0x7fffffff else None,
        )
    return tuple(tuple((key, row[i]) for key, row in by_id.items() if row[i] is not None) for i in range(3))


def _read_package(source, archive, entries, *, keep_streams=False):
    if not ({_MODEL, _INDEX, _STREAM} & entries.keys()):
        raise ReplayError('ZIP 不含已知的 Broken Arrow 回放条目。')
    warnings = []
    name = source.name.removesuffix('.zip').removesuffix('.replay') or source.name
    if _NAME in entries:
        try:
            name = _read(archive, entries[_NAME], _MAX_NAME).decode('utf-8-sig').strip() or name
        except (ReplayError, OSError, zipfile.BadZipFile, UnicodeError, EOFError, zlib.error) as exc:
            warnings.append(f'回放自定义名称不可用：{exc}')

    map_name = map_scene = None
    metadata_fight = None
    metadata = None
    if 'metadata.json' in entries:
        try:
            metadata = _read_json(archive, entries['metadata.json'])
            if isinstance(metadata, dict):
                metadata_fight = metadata.get('fightId')
            value = metadata.get('mapName') if isinstance(metadata, dict) else None
            if isinstance(value, str) and 0 < len(value) <= 128 and value.isprintable():
                map_name = value.strip() or None
            value = metadata.get('mapSceneName') if isinstance(metadata, dict) else None
            if isinstance(value, str) and 0 < len(value) <= 128 and value.isprintable():
                map_scene = value.strip() or None
        except (ReplayError, OSError, zipfile.BadZipFile, EOFError, zlib.error) as exc:
            warnings.append(f'回放地图信息不可用：{exc}')

    player_sides = player_names = ()
    if 'players.json' in entries:
        try:
            roster = _read_json(archive, entries['players.json'])
        except (ReplayError, OSError, zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error):
            pass  # Optional roster data must not invalidate the replay.
        else:
            players = roster.get('players') if isinstance(roster, dict) else None
            if isinstance(players, list):
                sides, names = {}, {}
                for player in players:
                    if not isinstance(player, dict):
                        continue
                    player_id = player.get('id')
                    if type(player_id) is not int or player_id <= 0:
                        continue
                    side = player.get('teamSide')
                    sides[player_id] = side if player_id not in sides and side in ('Alpha', 'Bravo') else None
                    nickname = player.get('name')
                    if player_id not in names and isinstance(nickname, str):
                        nickname = nickname.strip()
                        names[player_id] = nickname if nickname.isprintable() else None
                    else:
                        names[player_id] = None  # A repeated ID is ambiguous, even when its names agree.
                if keep_streams:
                    player_sides = tuple((key, side) for key, side in sides.items() if side is not None)
                player_names = tuple((key, nickname) for key, nickname in names.items() if nickname)

    summary = details = model_error = None
    if _MODEL in entries:
        try:
            model = _read_json(archive, entries[_MODEL])
            if not isinstance(model, dict):
                raise ReplayError('回放战报根节点必须是对象。')
            if model.get('Summary') is not None and not isinstance(model['Summary'], dict):
                raise ReplayError('回放 Summary 必须是对象。')
            if model.get('Details') is not None and not isinstance(model['Details'], dict):
                raise ReplayError('回放 Details 必须是对象。')
        except (ReplayError, OSError, zipfile.BadZipFile, EOFError, zlib.error) as exc:
            model_error = exc
            warnings.append(f'回放战报不可用：{exc}')
        else:
            summary, details = model.get('Summary'), model.get('Details')
    if model_error is None and (summary is None or details is None):
        warnings.append('未找到完整的最终战报（Summary / Details）。')
    report_available = _MODEL in entries and model_error is None

    checkpoints = ()
    index_error = None
    if _INDEX in entries:
        try:
            checkpoints = _read_checkpoints(archive, entries[_INDEX])
        except (ReplayError, OSError, zipfile.BadZipFile, EOFError, zlib.error) as exc:
            index_error = exc
            warnings.append(f'检查点索引不可用：{exc}')
    timeline = [ReplayMarker(point.time_ms, _INDEX, '检查点', is_checkpoint=True) for point in checkpoints]
    duration = duration_source = times = None
    has_record = False
    session = None
    snapshots = []
    if _STREAM in entries:
        try:
            raw_session = _read(archive, entries[_STREAM], _MAX_STREAM)
            if keep_streams:
                times, offsets, phases = _playback_index(raw_session, checkpoints)
            else:
                times, offsets, phases = _session_times(raw_session)
            has_record = bool(raw_session)
            if keep_streams:
                session = raw_session
            del raw_session
            if phases is None:
                warnings.append('会话房间状态切换数超过显示上限；不显示阶段标记。')
            else:
                timeline.extend(phases)
        except (ReplayError, OSError, zipfile.BadZipFile, EOFError, zlib.error) as exc:
            if not checkpoints and not report_available:
                raise
            warnings.append(f'会话流未解码：{exc}')
        else:
            if times:
                first, last = times[0], times[-1]
                timeline.append(ReplayMarker(first, _STREAM, '首条会话消息'))
                if len(times) > 1:
                    timeline.append(ReplayMarker(last, _STREAM, '末条会话消息'))
            elif not has_record:
                warnings.append('会话流为空；不能确认回放时长。')
            # GalaxyReplayPackageReader.Load (C92627–C92673) uses zero when
            # a decoded SessionRecord has no messages. A zero-byte ZIP member
            # alone is not evidence that the native reader got a record object.
            if has_record and index_error is None:
                last = times[-1] if times else 0
                duration, duration_source = last, _STREAM
                if checkpoints and checkpoints[-1].time_ms > last:
                    duration, duration_source = checkpoints[-1].time_ms, _INDEX
    else:
        warnings.append('缺少会话流；无法由会话确认时长。')
    if index_error is not None and not has_record and not report_available:
        raise index_error
    if model_error is not None and not has_record and not checkpoints:
        raise model_error
    if not checkpoints and index_error is None:
        warnings.append('没有可用的检查点。')
    if sum(entries[point.path].file_size for point in checkpoints if point.path in entries) > _MAX_SNAPSHOTS:
        warnings.append('检查点快照超过读取上限；未核验快照。')
    else:
        checked = []
        for point in checkpoints:
            try:
                snapshot = _read_snapshot(archive, entries.get(point.path), point)
            except (ReplayError, OSError, zipfile.BadZipFile, EOFError, zlib.error) as exc:
                warnings.append(f'检查点 {point.time_ms} ms 的快照未通过校验：{exc}')
                checked.append(point)
            else:
                resume = None
                if times is not None:
                    resume = offsets[point.time_ms][1] if keep_streams else bisect_right(times, point.time_ms)
                checked_point = replace(point, stream_message_index=resume)
                checked.append(checked_point)
                if session is not None and point.time_ms > 0:
                    snapshots.append((checked_point, snapshot))
                del snapshot
        checkpoints = tuple(checked)
    timeline.sort(key=lambda marker: marker.time_ms)
    coverage_end = timeline[-1].time_ms if timeline else None
    freedom_match = None
    if MATCH_MEMBER in entries:
        try:
            expected = model.get('Id') if _MODEL in entries and model_error is None else None
            match = parse_freedom_match(_read_json(archive, entries[MATCH_MEMBER], MAX_MATCH_BYTES),
                                        expected_fight=expected)
            if type(metadata_fight) is int and metadata_fight != match.fight_id:
                raise ValueError('fight ID mismatch')
            freedom_match = match
        except (ValueError, OSError, zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error):
            warnings.append('Freedom Arrow 部署记录无效或与战报不匹配。')
    freedom_own = None
    if freedom_match is not None and OWN_MEMBER in entries:
        try:
            freedom_own = summarize_own_stream(_read(archive, entries[OWN_MEMBER], MAX_OWN_BYTES))
        except (ValueError, OSError, zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error):
            warnings.append('Freedom Arrow 本方发送记录不可用。')
    player_country_codes = ()
    if (freedom_match is not None and report_available and 'players.json' not in entries
            and type(model.get('Id')) is int and model['Id'] == freedom_match.fight_id):
        player_sides, player_names, player_country_codes = _freedom_report_roster(summary)
    meta = metadata if isinstance(metadata, dict) else {}
    report = model if report_available else {}
    stock_network_mission = (
        meta.get('lobbyType') == 'Rating' and report.get('LobbyType', 0) == 0
        and not any(meta.get(key) for key in ('scenarioId', 'scenarioWorkshopId', 'scenarioGuid',
                                              'scenarioHash', 'scenarioName'))
        and not report.get('ScenarioName')
        and MATCH_MEMBER not in entries and OWN_MEMBER not in entries
    )
    scenario, guid = meta.get('scenarioName'), meta.get('scenarioGuid')
    fa_scenario = None
    if (freedom_match and meta.get('lobbyType') == 'Scenario' and isinstance(scenario, str)
            and isinstance(guid, str) and report.get('ScenarioName', scenario) == scenario):
        fa_scenario = (scenario, guid)
    data = ReplayData(name, summary, details, checkpoints, tuple(timeline), duration,
                      duration_source, coverage_end, tuple(warnings), times, map_name, map_scene, player_sides,
                      player_names, freedom_match, freedom_own, player_country_codes,
                       MATCH_MEMBER in entries or OWN_MEMBER in entries, stock_network_mission, fa_scenario)
    streams = None if session is None else ReplayEntityStreams(
        session, tuple(snapshots), tuple((point.time_ms, offsets[point.time_ms][0]) for point, _ in snapshots),
        _report_loadouts(details))
    return data, streams
