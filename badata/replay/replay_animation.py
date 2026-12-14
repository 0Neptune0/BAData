"""Read build 27085931 aircraft compensation and stock Apache rotor evidence.

Aircraft compensation carries local aircraft-model transform targets, not bone
frames. The two stock Torque behaviours describe an asset configuration, not
recorded rotor phase or whether the behaviour ran on a particular replay frame.
"""
from dataclasses import dataclass
from math import isfinite
from struct import unpack_from

from badata.replay.replay_reader import ReplayError, iter_native_packets, iter_session_messages
from badata.replay.replay_transforms import _signed, _uint32


@dataclass(frozen=True, slots=True)
class AircraftCompensation:
    net_id: int
    prefix_scalar: float
    prefix_vector: tuple[float, float, float] | None
    flags: int
    local_rotation: tuple[float, float, float, float] | None
    local_position: tuple[float, float, float] | None
    model_scalar: float | None
    zero_tail: bytes


def decode_aircraft_compensation(net_id, payload):
    """Decode a framed D1/28 body without applying or normalizing its targets."""
    # AircraftExtraCompensation.Remote 0x6F3B11–0x6F3C2D.
    offset = 0

    def floats(count):
        nonlocal offset
        end = offset + count * 4
        if end > len(payload):
            raise ReplayError('Truncated aircraft compensation floats')
        values = unpack_from(f'<{count}f', payload, offset)
        if not all(map(isfinite, values)):
            raise ReplayError('Non-finite aircraft compensation floats')
        offset = end
        return values

    scalar, = floats(1)
    vector = floats(3) if scalar > -1.0 else None
    if offset == len(payload):
        raise ReplayError('Missing aircraft compensation flags')
    flags = payload[offset]
    offset += 1
    if flags & ~7:
        raise ReplayError('Unverified aircraft compensation flags')
    rotation = floats(4) if flags & 4 else None
    position = floats(3) if flags & 2 else None
    model_scalar = floats(1)[0] if flags & 1 else None
    tail = bytes(payload[offset:])
    # Native receiver does not consume a tail; Suwalki also has four zero bytes here.
    if tail not in (b'', b'\0' * 4):
        raise ReplayError('Unverified aircraft compensation tail')
    return AircraftCompensation(net_id, scalar, vector, flags, rotation, position, model_scalar, tail)


def _aircraft_in_group(payload):
    groups, offset = _uint32(payload, 0)
    if groups > (len(payload) - offset) // 2:
        raise ReplayError('Invalid entity message group count')
    for _ in range(groups):
        raw_id, offset = _uint32(payload, offset)
        count, offset = _uint32(payload, offset)
        if count > (len(payload) - offset) // 2:
            raise ReplayError('Invalid entity message count')
        for _ in range(count):
            code = payload[offset]
            offset += 1
            if code == 0xff:
                if len(payload) - offset < 2:
                    raise ReplayError('Truncated entity message escape')
                mode = payload[offset]
                offset += 1
                if mode == 0:
                    code = payload[offset]
                    offset += 1
                elif mode == 1:
                    _, offset = _uint32(payload, offset)
                    code = None  # Extended integer ID is not a byte-code message.
                else:
                    raise ReplayError('Unsupported entity message escape')
            size, offset = _uint32(payload, offset)
            end = offset + size
            if end > len(payload):
                raise ReplayError('Truncated entity message body')
            if code == 0x28:
                yield decode_aircraft_compensation(_signed(raw_id), payload[offset:end])
            offset = end
    if offset != len(payload):
        raise ReplayError('Trailing data in entity message group')


def iter_aircraft_compensation(session):
    """Yield (outer session time in ms, compensation) in archived order."""
    for time_ms, _, packet in iter_session_messages(session, validate_envelope=False):
        for code, subtype, payload in iter_native_packets(packet):
            if (code, subtype) == (0xd1, 0):
                for item in _aircraft_in_group(payload):
                    yield time_ms, item


@dataclass(frozen=True, slots=True)
class F22Pivot:
    position: tuple[float, float, float]
    rotation_xyzw: tuple[float, float, float, float]
    bone_count: int


def read_stock_f22_pivot(bundle_path):
    """Verify the prefab-local PlaneRoot binding, not its runtime pose on seek."""
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    bundle = Bundle(bundle_path)
    with bundle.file:
        node, = (n for n in bundle.nodes if n['name'].startswith('CAB-') and '.' not in n['name'])
        assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), node['name'])
        prefab = assets.container['Assets/Resources_moved/ModelPrefabs/Aircraft/US_F22.prefab']
        root = prefab.deref().parse_as_object()
        components = {(c.component.file_id, c.component.path_id) for c in root.m_Component}
        top_id, pivot_id, chassis_id = -849075497852371185, -2195975731574702321, -1324307373122879729
        hub_id, renderer_id = 5046920151963369231, 2686483978355965711
        if (prefab.file_id or root.m_Name != 'US_F22' or prefab.path_id != 6538007399517028111
                or not {(0, top_id), (0, hub_id)} <= components):
            raise ValueError('Unverified F-22 root')

        def binding(ptr):
            return ptr.file_id, ptr.path_id

        hub = assets.objects[hub_id].parse_as_dict()
        if (not hub['m_Enabled'] or hub['m_GameObject'] != {'m_FileID': 0, 'm_PathID': prefab.path_id}
                or hub['PrefabRoot'] != {'m_FileID': 0, 'm_PathID': pivot_id}):
            raise ValueError('Unverified F-22 PrefabRoot binding')
        pivot, chassis = (assets.objects[i].parse_as_object() for i in (pivot_id, chassis_id))
        for transform, name in ((pivot, 'root'), (chassis, 'Chassis')):
            if (binding(transform.m_Father) != (0, top_id) or transform.m_GameObject.file_id
                    or transform.m_GameObject.read().m_Name != name):
                raise ValueError('Unverified F-22 pivot hierarchy')
        renderer = assets.objects[renderer_id].parse_as_object()
        body_id = -6705932128487244017
        if (binding(renderer.m_GameObject) != binding(chassis.m_GameObject)
                or binding(renderer.m_Mesh) != (0, -2129356546691128154)
                or binding(renderer.m_RootBone) != (0, body_id)
                or len({binding(bone) for bone in renderer.m_Bones}) != 15
                or len(renderer.m_Bones) != 15):
            raise ValueError('Unverified F-22 stock renderer')
        for bone in renderer.m_Bones:
            seen = set()
            while binding(bone) != (0, body_id):
                if bone.file_id or not bone.path_id or bone.path_id in seen:
                    raise ValueError('Unverified F-22 skin hierarchy')
                seen.add(bone.path_id)
                bone = bone.read().m_Father
        if binding(assets.objects[body_id].parse_as_object().m_Father) != (0, pivot_id):
            raise ValueError('Unverified F-22 skin pivot')
        pos, rot, scale = pivot.m_LocalPosition, pivot.m_LocalRotation, pivot.m_LocalScale
        if (scale.x, scale.y, scale.z) != (1.0, 1.0, 1.0):
            raise ValueError('Unexpected F-22 pivot scale')
        return F22Pivot((pos.x, pos.y, pos.z), (rot.x, rot.y, rot.z, rot.w), len(renderer.m_Bones))


@dataclass(frozen=True, slots=True)
class ApacheRotor:
    bone_index: int
    bone_name: str
    transform_path_id: int
    axis: tuple[float, float, float]  # Serialized Unity axis, not reflected to Qt.
    speed_degrees_per_second: float
    lod_group: int


_APACHE = {
    8: ('US_AH64L', -2080373244836808254, 4361350042687535554, 4390120619868490510),
    270: ('US_AH64E', 6618455376978321629, -8013874375433576227, 8892551591170059046),
}


def read_stock_apache_rotors(unit_id, bundle_path):
    """Read the two game-state Torque targets of an exact stock Apache prefab."""
    if unit_id not in _APACHE:
        return ()
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    model, hub_id, renderer_id, mesh_id = _APACHE[unit_id]
    bundle = Bundle(bundle_path)
    try:
        node, = (n for n in bundle.nodes if n['name'].startswith('CAB-') and '.' not in n['name'])
        assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), node['name'])
        prefab = assets.container[f'Assets/Resources_moved/ModelPrefabs/Helicopters/{model}.prefab']
        root = prefab.deref().parse_as_object()
        components = [entry.component.deref() for entry in root.m_Component]
        hub, = (c for c in components if c.path_id == hub_id and c.type.name == 'MonoBehaviour')
        lod, = (c.parse_as_object() for c in components if c.type.name == 'LODGroup')
        renderer_ref, = (entry.renderer for entry in lod.m_LODs[0].renderers
                         if entry.renderer.file_id == 0 and entry.renderer.path_id == renderer_id)
        renderer = renderer_ref.deref().parse_as_object()
        if renderer.m_Mesh.file_id != 0 or renderer.m_Mesh.path_id != mesh_id:
            raise ValueError('Unverified Apache LOD0 mesh')
        data = hub.parse_as_dict()
        if not data['m_Enabled'] or data['m_GameObject'] != {'m_FileID': 0, 'm_PathID': prefab.path_id}:
            raise ValueError('Unverified Apache animation hub')
        active = {entry['rid'] for entry in data['_gameState']}
        torque = [ref['data'] for ref in data['references']['RefIds']
                  if ref['rid'] in active and ref['type'] == {
                      'class': 'Torque', 'ns': 'BrokenArrow.Client.Ecs.AnimationBehaviors', 'asm': 'BrokenArrow'}]
        result = []
        for index, name, axis_index in ((3, 'rot_blade_1', 1), (8, 'tail', 0)):
            bone = renderer.m_Bones[index]
            target, = (entry for entry in torque if entry['_target'] == {
                'm_FileID': 0, 'm_PathID': bone.path_id})
            obj = bone.deref().parse_as_object().m_GameObject.deref().parse_as_object()
            axis = tuple(target['_direction'][key] for key in 'xyz')
            sign = 1.0 if unit_id == 8 else -1.0
            if (bone.file_id != 0 or obj.m_Name != name or len(torque) != 2
                    or axis != tuple(sign if i == axis_index else 0.0 for i in range(3))
                    or target['_speed'] != 1080.0 or target['_lodGroup'] != 2):
                raise ValueError('Unverified Apache rotor behaviour')
            result.append(ApacheRotor(index, name, bone.path_id, axis, target['_speed'], target['_lodGroup']))
        return tuple(result)
    finally:
        bundle.file.close()
