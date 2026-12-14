"""Offline native replay entity reduction, independent of the rendering style."""
from collections import deque
from dataclasses import dataclass
from math import dist, isfinite

from badata.replay.replay_buildings import BuildingPlayback, BuildingState, decode_building_change, decode_building_snapshot
from badata.replay.replay_designation import creation_designation
from badata.replay.replay_firing_events import FiringEvents, decode_firing_record
from badata.replay.replay_projectile_tracks import ProjectileTracks
from badata.replay.replay_reader import ReplayError, _length_end, _varint, iter_native_packets, iter_session_messages
from badata.replay.replay_transforms import _signed, _uint32, decode_creation_batch, decode_single_creation, decode_transform_frame
from badata.replay.replay_transport import creation_container, decode_transport_message
from badata.replay.replay_unit_status import ReplayUnitStatus, decode_creation_status


@dataclass(frozen=True, slots=True)
class SceneUnit:
    net_id: int
    position: tuple[float, float, float]
    rotation: tuple[float, float, float, float] | None
    custom_data: bytes  # Exact creation payload; not a resolved model identity.
    scale: tuple[float, float, float] | None = (1.0, 1.0, 1.0)
    status: ReplayUnitStatus = ReplayUnitStatus()


@dataclass(slots=True)
class _UnitState:
    rooted: bool | None
    position: tuple[float | None, float | None, float | None]
    rotation: tuple[float | None, float | None, float | None, float | None]
    custom_data: bytes
    parent_frame: int | None = None
    position_frame: int | None = None
    rotation_frame: int | None = None
    scale: tuple[float, float, float] | None = None
    scale_frame: int | None = None
    visual_samples: tuple = ()
    status: ReplayUnitStatus = ReplayUnitStatus()


@dataclass(frozen=True, slots=True)
class AppliedUnitPose:
    time_ms: int
    frame_id: int
    unit: SceneUnit


_TRAIL_DISTANCE = 500.0
_TRAIL_MAX_STEP = 40.0
# Moving units can have roughly one second between recorded position updates.
_TRAIL_MAX_GAP_MS = 1200


def _newer(frame, previous):
    return previous is None or 0 < ((frame - previous) & 0xffffffff) < 0x80000000


class SceneReducer:
    """Track only explicitly identified Units and positions safe to interpret."""

    def __init__(self, *, measure=False, track_visual_poses=False):
        self._units = {}
        self._located_units = None
        self._measure = measure
        self._track_visual_poses = track_visual_poses and not measure
        self._trail_unit = None
        self._trail = deque()
        self._trail_length = 0.0
        self.bounds = None

    def _clear_trail(self):
        self._trail.clear()
        self._trail_length = 0.0

    def select_trail_unit(self, net_id):
        if net_id != self._trail_unit:
            self._clear_trail()
            self._trail_unit = net_id

    def _observe_trail(self, time_ms, state):
        position = state.position
        if state.rooted is not True or not all(v is not None and isfinite(v) for v in position):
            self._clear_trail()
            return
        if self._trail:
            previous_ms, previous = self._trail[-1]
            # Do not draw across gaps or unverified large jumps.
            if (not 0 <= time_ms - previous_ms <= _TRAIL_MAX_GAP_MS
                    or dist(previous, position) > _TRAIL_MAX_STEP):
                self._clear_trail()
            elif time_ms == previous_ms:
                self._trail.pop()
                if self._trail:
                    self._trail_length -= dist(self._trail[-1][1], previous)
                    if dist(self._trail[-1][1], position) > _TRAIL_MAX_STEP:
                        self._clear_trail()
        if self._trail:
            segment = dist(self._trail[-1][1], position)
            if segment == 0:
                self._trail[-1] = (time_ms, position)
                return
            self._trail_length += segment
        self._trail.append((time_ms, position))
        # Keep one extra step in case another record replaces the endpoint at this timestamp.
        while len(self._trail) > 1:
            oldest = dist(self._trail[0][1], self._trail[1][1])
            if self._trail_length - oldest < _TRAIL_DISTANCE + _TRAIL_MAX_STEP:
                break
            self._trail.popleft()
            self._trail_length -= oldest

    def selected_unit_trail(self):
        if not self._trail:
            return ()
        positions = []
        remaining = _TRAIL_DISTANCE
        for _, position in reversed(self._trail):
            if positions:
                newer = positions[-1]
                segment = dist(position, newer)
                if segment >= remaining:
                    fraction = remaining / segment
                    positions.append(tuple(end + fraction * (start - end) for start, end in zip(position, newer)))
                    break
                remaining -= segment
            positions.append(position)
        return tuple(reversed(positions))

    def _include(self, position):
        if not all(value is not None and isfinite(value) for value in position):
            return
        x, _, z = position
        a, b, c, d = self.bounds or (x, z, x, z)
        self.bounds = min(a, x), min(b, z), max(c, x), max(d, z)

    def apply(self, code, records, *, time_ms=None, checkpoint_ms=None):
        if code in (0xcb, 0xd2):
            for entity in records:
                if self._units.pop(entity.net_id, None) is not None or entity.type_name == 'Unit':
                    self._located_units = None
                if entity.net_id == self._trail_unit:
                    self._clear_trail()
                if entity.type_name == 'Unit':
                    rooted = None if entity.parent_id is None else entity.parent_id == 0
                    position = entity.position if rooted else (None, None, None)
                    rotation = entity.rotation if rooted else (None,) * 4
                    recorded_at_ms = checkpoint_ms if checkpoint_ms is not None else time_ms
                    status = ReplayUnitStatus()
                    if not self._measure and recorded_at_ms is not None:
                        status = decode_creation_status(
                            entity.custom_data, recorded_at_ms=recorded_at_ms,
                            source='checkpoint' if checkpoint_ms is not None else 'creation',
                        )
                    self._units[entity.net_id] = _UnitState(rooted, position, rotation, entity.custom_data,
                                                            status=status,
                                                                  scale=entity.scale if rooted else None)
                    if self._measure and rooted:
                        self._include(position)
        elif code in (0xd1, 0xd4):
            for net_id in records:
                if self._units.pop(net_id, None) is not None:
                    self._located_units = None
                if net_id == self._trail_unit:
                    self._clear_trail()
        elif code == 0xd6:
            track = self._track_visual_poses and time_ms is not None
            seen = set()
            ambiguous = set()
            if track:
                for delta in records.deltas:
                    if delta.net_id in seen:
                        ambiguous.add(delta.net_id)
                    seen.add(delta.net_id)
            for delta in records.deltas:
                if delta.net_id not in self._units:
                    continue
                state = self._units[delta.net_id]
                # This delta can affect authoritative coordinates or render pose.
                # Visual samples still update independently in record order below.
                self._located_units = None
                frame = records.frame_id
                barrier = (delta.net_id in ambiguous or delta.parent_id is not None
                           or delta.extension is not None or delta.scale is not None)
                if track and barrier:
                    state.visual_samples = ()
                trail_selected = track and delta.net_id == self._trail_unit
                # Full keyframes can reaffirm the same world-space parent and pose.
                # They still end visual interpolation, but do not break the path.
                root_keyframe = (state.rooted is True and delta.parent_id == 0
                                 and delta.net_id not in ambiguous)
                trail_barrier = barrier and not root_keyframe
                if trail_selected and trail_barrier:
                    self._clear_trail()
                accepted = False
                if delta.parent_id is not None and _newer(frame, state.parent_frame):
                    now_rooted = delta.parent_id == 0
                    if state.rooted != now_rooted:
                        state.position = (None,) * 3
                        state.rotation = (None,) * 4
                        state.scale = None
                    state.rooted, state.parent_frame = now_rooted, frame
                if any(v is not None for v in delta.position) and _newer(frame, state.position_frame):
                    accepted = True
                    state.position_frame = frame
                    if state.rooted is True:
                        state.position = tuple(old if new is None else new
                                               for old, new in zip(state.position, delta.position))
                        if self._measure:
                            self._include(state.position)
                        if trail_selected and not trail_barrier:
                            self._observe_trail(time_ms, state)
                if not self._measure and any(v is not None for v in delta.rotation) and _newer(frame, state.rotation_frame):
                    accepted = True
                    state.rotation_frame = frame
                    if state.rooted is True:
                        state.rotation = tuple(old if new is None else new
                                               for old, new in zip(state.rotation, delta.rotation))

                if not self._measure and delta.scale is not None and _newer(frame, state.scale_frame):
                    state.scale_frame = frame
                    if state.rooted is True:
                        state.scale = delta.scale

                if track and not barrier and accepted:
                    unit = self._located_unit(delta.net_id, state)
                    if unit is None or unit.rotation is None:
                        state.visual_samples = ()
                    else:
                        state.visual_samples = (*state.visual_samples[-1:], AppliedUnitPose(time_ms, frame, unit))

    @staticmethod
    def _located_unit(net_id, state):
        if state.rooted is not True or not all(v is not None and isfinite(v) for v in state.position):
            return None
        rotation, scale = state.rotation, state.scale
        return SceneUnit(net_id, state.position,
                         rotation if all(v is not None and isfinite(v) for v in rotation)
                         and any(rotation) else None, state.custom_data,
                         scale if scale is not None and all(isfinite(v) for v in scale) else None, state.status)

    def visual_pose_samples(self):
        # Creation replaces the state object even for byte-identical NetId reuse.
        return {key: state.visual_samples for key, state in self._units.items() if state.visual_samples}

    def units(self):
        if self._located_units is None:
            self._located_units = tuple(unit for net_id, state in self._units.items()
                                        if (unit := self._located_unit(net_id, state)) is not None)
        return self._located_units


class ScenePlayback:
    """Apply a selected checkpoint once, then consume the main stream incrementally."""

    def __init__(self, streams, checkpoint_ms: int, *, measure=False, track_visual_poses=False,
                 track_projectiles=False, track_firing_events=False):
        if checkpoint_ms < 0:
            raise ValueError('Invalid scene checkpoint')
        self._reducer = SceneReducer(measure=measure, track_visual_poses=track_visual_poses)
        self._buildings = BuildingPlayback()
        self._building_revision = 0
        self._projectiles = ProjectileTracks() if track_projectiles and not measure else None
        self._firing_events = FiringEvents() if track_firing_events and not measure else None
        self._time = checkpoint_ms
        self._checkpoint_identity_ambiguities = set()
        self._checkpoint_transports = {}
        self._checkpoint_designations = {}
        self._checkpoint_unit_designations = {}
        self._transport_links = {}
        self._building_occupants = {}
        self._load_checkpoint(streams, checkpoint_ms)
        self._transport_links = self._checkpoint_transports.copy()
        offset = dict(streams.resume_offsets).get(checkpoint_ms, 0) if checkpoint_ms else 0
        self._events = iter_entity_events(streams.session, after_ms=checkpoint_ms or -1,
                                          record_offset=offset, record_boundaries=True,
                                          firing_events=self._firing_events is not None,
                                          projectile_terminals=self._projectiles is not None)
        self._pending = None
        self._stream_exhausted = False
        self._stream_error = None

    @property
    def stream_exhausted(self):
        """Whether the offline cursor consumed the entire suffix, without an error."""
        return self._stream_exhausted

    def _load_checkpoint(self, streams, checkpoint_ms):
        if not checkpoint_ms:
            return
        snapshot = next(((point, data) for point, data in streams.snapshots
                         if point.time_ms == checkpoint_ms), None)
        if snapshot is None:
            raise ReplayError('没有对应的实体检查点。')
        point, data = snapshot
        if not data:
            raise ReplayError('快照条目为空；不能确认已记录的场景。')
        count = 0
        units = {}
        seen_ids = set()
        for _, code, rows in iter_entity_events(data, record_boundaries=True):
            if code is None:
                count += 1
                if point.message_count is not None and count > point.message_count:
                    raise ReplayError('实体快照消息数与索引不符。')
                continue
            self._apply(code, rows, live=False)
            if code in (0xcb, 0xd2):
                for row in rows:
                    if row.net_id in seen_ids:
                        self._checkpoint_identity_ambiguities.add(row.net_id)
                    seen_ids.add(row.net_id)
                    if row.type_name == 'Unit':
                        units[row.net_id] = row
                    else:
                        units.pop(row.net_id, None)
            elif code in (0xd1, 0xd4):
                for net_id in rows:
                    self._checkpoint_identity_ambiguities.add(net_id)
                    units.pop(net_id, None)
        if point.message_count is not None and count != point.message_count:
            raise ReplayError('实体快照消息数与索引不符。')
        for net_id, row in units.items():
            designation = creation_designation(row.custom_data)
            if designation is not None:
                self._checkpoint_designations[net_id] = designation
                target_id = designation.target_net_id
                if target_id > 0 and target_id in units:
                    self._checkpoint_unit_designations[net_id] = target_id
            kind, target = creation_container(row.custom_data)
            if kind == 0 and target in units and target != net_id:
                self._checkpoint_transports[net_id] = target
            elif kind == 2 and target is not None:
                self._building_occupants[net_id] = target

    def checkpoint_identity_ambiguities(self):
        return frozenset(self._checkpoint_identity_ambiguities)

    def checkpoint_designations(self):
        """Recorded snapshot fields only; not a live lock or a resolved target."""
        return self._checkpoint_designations.copy()

    def checkpoint_unit_designations(self):
        """Snapshot source/target Unit IDs, not a live lock or world-space geometry."""
        return self._checkpoint_unit_designations.copy()

    def checkpoint_transports(self):
        """Return ground transport links at the selected snapshot, not live membership."""
        return self._checkpoint_transports.copy()

    def transport_links(self):
        """Observed ground links between tracked units, not a physics simulation."""
        return self._transport_links.copy()

    def building_occupants(self):
        """Observed unit-to-building links; not an interior position or visibility state."""
        return self._building_occupants.copy()

    def building_occupant_creations(self):
        """Observed links and current creation payloads, including unlocated units."""
        return tuple((net_id, building_id, unit.custom_data)
                     for net_id, building_id in self._building_occupants.items()
                     if (unit := self._reducer._units.get(net_id)) is not None)

    def _forget_transport_unit(self, net_id):
        self._building_occupants.pop(net_id, None)
        self._transport_links.pop(net_id, None)
        for passenger, carrier in tuple(self._transport_links.items()):
            if carrier == net_id:
                del self._transport_links[passenger]

    def visual_pose_samples(self):
        """The latest two eligible observations in each currently applied lifetime."""
        return self._reducer.visual_pose_samples()

    def select_trail_unit(self, net_id):
        self._reducer.select_trail_unit(net_id)

    def selected_unit_trail(self):
        """Return the newest 500 m of the selected unit’s uninterrupted world-space path."""
        return self._reducer.selected_unit_trail()

    def projectiles(self, *, sample_ms=None):
        """Sample located missiles active at the current cursor time.

        With no sample time, return the latest recorded position. For a delayed
        display clock, interpolate only across nearby observations already applied.
        """
        if self._projectiles is None:
            return ()
        return self._projectiles.samples(sample_ms)

    def projectile_terminal_trails(self, *, sample_ms=None):
        """Return fading trails ending at recorded Missile removal positions."""
        if self._projectiles is None:
            return ()
        return self._projectiles.terminal_trails(self._time, sample_ms)

    def firing_events(self):
        """Return recent firing anchors at the current replay cursor."""
        return self._firing_events.recent(self._time) if self._firing_events is not None else ()

    def _firing_position(self, net_id):
        state = self._reducer._units.get(net_id)
        if (state is not None and state.rooted is True
                and all(v is not None and isfinite(v) for v in state.position)):
            return state.position
        return None

    def _apply(self, code, rows, *, live=True, time_ms=None):
        if code == 0x64:
            if live and self._firing_events is not None:
                self._firing_events.capture(time_ms, rows, self._firing_position)
            return
        if self._projectiles is not None:
            if live and code == 0xd4:
                net_id, reason, payload = rows
                self._projectiles.terminate(net_id, reason, payload, time_ms)
                rows = (net_id,)
            else:
                self._projectiles.apply(code, rows, time_ms if live else self._time, checkpoint=not live)
        if code in (0x32, 0x33):
            if not live:
                return
            if self._reducer._track_visual_poses:
                for key in (*rows.passengers, rows.target):
                    state = self._reducer._units.get(key)
                    if state is not None:
                        state.visual_samples = ()
                    if key == self._reducer._trail_unit:
                        self._reducer._clear_trail()
            if rows.target is None:
                if rows.container_kind == 2 and rows.container_id is not None:
                    for passenger in rows.passengers:
                        if rows.load and passenger in self._reducer._units:
                            self._transport_links.pop(passenger, None)
                            self._building_occupants[passenger] = rows.container_id
                        elif not rows.load and self._building_occupants.get(passenger) == rows.container_id:
                            del self._building_occupants[passenger]
                return
            for passenger in rows.passengers:
                if rows.load:
                    self._transport_links.pop(passenger, None)
                    if (rows.target != passenger and rows.target in self._reducer._units
                            and passenger in self._reducer._units):
                        self._building_occupants.pop(passenger, None)
                        self._transport_links[passenger] = rows.target
                elif self._transport_links.get(passenger) == rows.target:
                    del self._transport_links[passenger]
        elif code == 0x55:
            self._buildings.sync(rows)
            self._building_revision += 1
        elif code in (0x53, 0x54):
            self._buildings.change(rows, destroyed=code == 0x54)
            self._building_revision += 1
        else:
            self._reducer.apply(code, rows, time_ms=time_ms if live else None,
                                checkpoint_ms=None if live else self._time)
            if not live:
                return
            if code in (0xcb, 0xd2):
                for row in rows:
                    self._forget_transport_unit(row.net_id)
                for row in rows:
                    if row.type_name == 'Unit':
                        kind, target = creation_container(row.custom_data)
                        if kind == 0 and target != row.net_id and target in self._reducer._units:
                            self._transport_links[row.net_id] = target
                        elif kind == 2 and target is not None:
                            self._building_occupants[row.net_id] = target
            elif code in (0xd1, 0xd4):
                # An endpoint is no longer tracked; this does not assert an unload.
                for net_id in rows:
                    self._forget_transport_unit(net_id)

    def building_markers(self):
        return self._buildings.markers()

    def building_appearance_evidence(self) -> tuple[tuple[int, bool, BuildingState | None], ...]:
        """Sparse pending or confirmed destruction evidence, not collision state."""
        return self._buildings.appearance_evidence()

    @property
    def building_revision(self):
        """Local to this cursor; advances after each applied building record."""
        return self._building_revision

    def building_checkpoint_state(self, building_id):
        return self._buildings.checkpoint_state(building_id)

    def building_destruction_request(self, building_id):
        return self._buildings.destruction_request(building_id)

    def building_health(self, building_id):
        """Return replay-derived health, or None where scene state is required."""
        return self._buildings.health(building_id)

    def advance(self, elapsed_ms: int, *, cancelled=None):
        if not isfinite(elapsed_ms):
            raise ValueError('Playback time must be finite')
        if elapsed_ms < self._time:
            raise ValueError('Backward playback requires a new scene checkpoint')
        if self._stream_error is not None:
            raise ReplayError(self._stream_error)
        try:
            self._consume_until(elapsed_ms, cancelled=cancelled)
        except ValueError as exc:
            self._stream_error = str(exc)
            raise
        self._time = elapsed_ms
        return self._reducer.units()

    def _consume_until(self, elapsed_ms, *, cancelled=None):
        records = 0
        while not self._stream_exhausted:
            if cancelled is not None and records % 256 == 0 and cancelled():
                raise InterruptedError
            records += 1
            if self._pending is None:
                self._pending = next(self._events, None)
                if self._pending is None:
                    self._stream_exhausted = True
                    break
            if self._pending[0] > elapsed_ms:
                break
            time_ms, code, rows = self._pending
            if code is not None:
                self._apply(code, rows, time_ms=time_ms)
            self._pending = None


def measure_scene(streams, *, on_stream_error=None, on_checkpoint_error=None):
    """Find a fixed viewport from verified world positions, not map boundaries."""
    prefix = ScenePlayback(streams, 0, measure=True)
    try:
        prefix._consume_until(float('inf'))
    except ValueError as exc:
        if on_stream_error is None:
            raise
        on_stream_error(exc)
    bounds = prefix._reducer.bounds
    # A checkpoint-only unit can move in the main stream without ever being created there.
    # ScenePlayback also supports streams without cached offsets: it skips records
    # through the checkpoint timestamp before applying the suffix.
    end = float('inf')
    for point, _ in reversed(streams.snapshots):
        if point.time_ms == 0:
            continue  # Session origin was already measured, without a snapshot.
        try:
            snapshot = ScenePlayback(streams, point.time_ms, measure=True)
        except ValueError as exc:
            if on_checkpoint_error is not None:
                on_checkpoint_error(point.time_ms, exc)
            continue  # A checkpoint that cannot restore cannot take over the suffix.
        try:
            snapshot._consume_until(end)
        except ValueError:
            pass  # The playback cursor reports this error when reached.
        end = point.time_ms
        extent = snapshot._reducer.bounds
        if extent is not None:
            a, b, c, d = extent
            x0, z0, x1, z1 = bounds or extent
            bounds = min(a, x0), min(b, z0), max(c, x1), max(d, z1)
    if bounds is None:
        return None
    x0, z0, x1, z1 = bounds
    padding = max(1.0, 0.05 * max(x1 - x0, z1 - z0))
    return x0 - padding, z0 - padding, x1 + padding, z1 + padding


def restore_units(streams, checkpoint_ms: int, elapsed_ms: int):
    """Restore a fresh scene from a selected native point and apply its suffix."""
    return ScenePlayback(streams, checkpoint_ms).advance(elapsed_ms)


def decode_destroy_id(payload):
    return _decode_destroy_record(payload)[0]


def _decode_destroy_record(payload):
    offset = 0
    fields = {}
    while offset < len(payload):
        tag, offset = _varint(payload, offset, len(payload))
        if tag in fields or tag not in (8, 18, 24):
            raise ReplayError('不支持的实体销毁字段。')
        if tag == 18:
            start, offset = _length_end(payload, offset, len(payload))
            fields[tag] = payload[start:offset]
        else:
            fields[tag], offset = _varint(payload, offset, len(payload))
    if not 0 < fields.get(8, 0) <= 0x7fffffff or fields.get(24, 0) not in (0, 1, 2, 3, 4):
        raise ReplayError('不支持的实体销毁 ID 或原因。')
    return fields[8], fields.get(24, 0), fields.get(18, b'')


def decode_unit_deaths(payload):
    groups, offset = _uint32(payload, 0)
    if groups > (len(payload) - offset) // 2:
        raise ReplayError('实体消息组计数无效。')
    deaths = []
    for _ in range(groups):
        raw_id, offset = _uint32(payload, offset)
        count, offset = _uint32(payload, offset)
        if count > (len(payload) - offset) // 2:
            raise ReplayError('实体消息计数无效。')
        for _ in range(count):
            code = payload[offset] if offset < len(payload) else None
            if code is None:
                raise ReplayError('实体消息代码已截断。')
            offset += 1
            if code == 0xff:
                if offset + 1 >= len(payload):
                    raise ReplayError('实体消息扩展代码已截断。')
                mode = payload[offset]
                offset += 1
                if mode == 0:
                    code = payload[offset]
                    offset += 1
                elif mode == 1:
                    code = None
                    _, offset = _uint32(payload, offset)
                else:
                    raise ReplayError('实体消息扩展模式无效。')
            length, offset = _uint32(payload, offset)
            if length > len(payload) - offset:
                raise ReplayError('实体消息负载已截断。')
            if code == 0xff:
                if length < 7:
                    raise ReplayError('单位阵亡消息已截断。')
                deaths.append(_signed(raw_id))
            offset += length
    if offset != len(payload):
        raise ReplayError('实体消息组存在多余数据。')
    return tuple(deaths)


def iter_entity_events(session, *, after_ms=-1, until_ms=None, record_offset=0, buildings=True,
                       record_boundaries=False, firing_events=False, projectile_terminals=False, health_frames=False,
                       firing_missiles=False, building_changes=False):
    """Yield native entity events in session order within the requested interval."""
    for time, _, packet in iter_session_messages(session, record_offset=record_offset, validate_envelope=False):
        if until_ms is not None and time > until_ms:
            break
        if time <= after_ms:
            continue
        if record_boundaries:
            # Gate decoding on the outer timestamp, even for ignored packets.
            yield time, None, None
        for code, kind, payload in iter_native_packets(packet):
            if code == 0xd6:
                yield time, code, decode_transform_frame(payload)
            elif code == 0xcb:
                yield time, code, decode_creation_batch(bytes(payload))
            elif code == 0xd2:
                yield time, code, (decode_single_creation(bytes(payload)),)
            elif code == 0xd4:
                rows = _decode_destroy_record(payload) if projectile_terminals else (decode_destroy_id(payload),)
                yield time, code, rows
            elif code == 0xd1:
                deaths = decode_unit_deaths(payload)
                if deaths:
                    yield time, code, deaths
            elif health_frames and code == 0xdd and kind == 0:
                yield time, code, payload
            elif firing_events and code == 2 and kind == 0x64:
                record = decode_firing_record(payload, include_missiles=firing_missiles)
                if record is not None:
                    yield time, kind, record
            elif code == 2 and kind in (0x32, 0x33):
                yield time, kind, decode_transport_message(payload, load=kind == 0x32)
            elif code == 0 and kind in (0x53, 0x54) and (buildings or building_changes):
                yield time, kind, decode_building_change(payload)
            elif buildings and code == 0 and kind == 0x55:
                yield time, kind, decode_building_snapshot(payload)
