"""Exact Suwalki building-ID registration from the installed scene banks."""
from functools import lru_cache
from math import atan2, cos, isfinite, radians, sin
from struct import error as StructError, pack, unpack, unpack_from

from badata.catalog.ba_icons import _addressables
from badata.replay.replay_scene_scripts import checked_component


_BANK_SCRIPT = ('SceneCompressorBank', 'SceneCompressor', 'Assembly-CSharp')
_BANK_MANIFEST_ID = 10874


def _f32(value):
    return unpack('<f', pack('<f', value))[0]


def _i32(value):
    return ((value + 0x80000000) & 0xffffffff) - 0x80000000


def _hash(value):
    return unpack('<i', pack('<f', value))[0] if value else 0


def _building_id(values):
    x, y, z, qx, qy, qz, qw, *_ = values
    if qx or qz or not all(map(isfinite, values)):
        raise ValueError('Unsupported building bank transform')
    yaw = _f32(_f32(atan2(_f32(2 * _f32(qy * qw)), _f32(_f32(qw * qw) - _f32(qy * qy)))) * _f32(57.295780181884766))
    if yaw < -0.005729577969759703:
        yaw = _f32(yaw + 360)
    elif yaw > 359.9942626953125:
        yaw = _f32(yaw - 360)
    return _i32(31 * (_hash(x) ^ _i32(_hash(y) << 2) ^ (_hash(z) >> 2)) + _hash(yaw) + 0x5657), yaw


def _bank_transforms(raw):
    if unpack_from('<iq', raw, 16) != (1, _BANK_MANIFEST_ID):
        raise ValueError('Unexpected scene bank script')
    offset = 28
    for _ in range(2):
        size, = unpack_from('<I', raw, offset)
        offset = (offset + 4 + size + 3) & ~3
    count, = unpack_from('<I', raw, offset)
    offset += 4
    if offset + 40 * count + 4 != len(raw) or raw[-4:] != b'\x01\0\0\0':
        raise ValueError('Invalid scene bank placement array')
    for i in range(count):
        yield unpack_from('<10f', raw, offset + 40 * i)


def _bank_placements(raw):
    for values in _bank_transforms(raw):
        key, yaw = _building_id(values)
        yield key, (*values[:3], yaw), values


def _read_placements(scene):
    """Return exact ID → (origin and yaw, prefab key, raw transform)."""
    if not scene or scene.casefold() != 'suwalki':
        return {}
    root = _addressables(None)
    if root is None:
        return {}
    path = root.parents[1] / 'data.unity3d'
    stamp = path.stat()
    return dict(_read_placement_entries(path, stamp.st_size, stamp.st_mtime_ns, stamp.st_ctime_ns))


@lru_cache(maxsize=2)
def _read_placement_entries(path, _size, _modified, _created):
    """Cache immutable placement entries keyed by the local bundle version."""
    result = {}
    for prefab, raw in _scene_banks(path, 'suwalki'):
        for key, placement, values in _bank_placements(raw):
            if key in result:
                raise ValueError('Ambiguous building ID')
            result[key] = placement, prefab, values
    return tuple(result.items())


def _scene_banks(path, scene):
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    bundle = Bundle(path)
    try:
        env = Environment()
        files = {n['name']: SerializedFile(EndianBinaryReader(NodeStream(bundle, n)), env, n['name'])
                 for n in bundle.nodes if n['name'] in ('globalgamemanagers', 'resources.assets',
                                                        'globalgamemanagers.assets')}
        manager = files['globalgamemanagers']
        assets = files['resources.assets']
        prefix = f'scenecompressor/{scene}/buildings/'
        seen = set()
        for name, ptr in manager.objects[13].parse_as_dict()['m_Container']:
            if not name.startswith(prefix):
                continue
            suffix = name[len(prefix):]
            if not suffix.startswith('building_') or '/' in suffix or suffix in seen:
                raise ValueError('Unexpected or duplicate building bank name')
            seen.add(suffix)
            external = ptr['m_FileID']
            if not 0 < external <= len(manager.externals) or manager.externals[external - 1].path != 'resources.assets':
                raise ValueError('Unexpected scene bank reference')
            raw = checked_component(assets.objects[ptr['m_PathID']], files['globalgamemanagers.assets'], _BANK_SCRIPT)
            # The placement manifests cover the entire bank, including the build-local
            # script PathID. Canonicalize only this verified reference for those digests.
            yield suffix.removeprefix('building_'), raw[:20] + pack('<q', _BANK_MANIFEST_ID) + raw[28:]
    finally:
        bundle.file.close()


def read_building_origins(scene):
    """Read authored origins by exact native building ID, without loading meshes."""
    key = (scene or '').casefold()
    if key == 'suwalki':
        return {uid: origin for uid, (origin, _, _) in _read_placements(scene).items()}
    if not key or '/' in key or '\\' in key:
        return {}
    root = _addressables(None)
    if root is None:
        return {}
    origins = {}
    ambiguous = set()
    for _, raw in _scene_banks(root.parents[1] / 'data.unity3d', key):
        for uid, origin, _ in _bank_placements(raw):
            if uid in origins:
                ambiguous.add(uid)
            origins[uid] = origin
    return {uid: origin for uid, origin in origins.items() if uid not in ambiguous}


def _prefab_assets(root, names, *, include_remnants=False):
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    paths = list((root / 'PC').glob('mapresources_assets_all_*.bundle'))
    if len(paths) != 1:
        return {}
    bundle = Bundle(paths[0])
    try:
        node = bundle.nodes[0]
        assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), node['name'])
        objects = assets.objects
        catalog = next(o for o in objects.values() if o.type.name == 'AssetBundle')
        roots = {entry['asset']['m_PathID'] for _, entry in catalog.parse_as_dict()['m_Container']
                 if entry['asset']['m_FileID'] == 0}
        result = {}
        for path_id in roots:
            obj = objects[path_id]
            if obj.type.name != 'GameObject':
                continue
            name = obj.peek_name().casefold()
            if name not in names:
                continue
            components = [objects[p['component']['m_PathID']] for p in obj.parse_as_dict()['m_Component']]
            boxes = [o for o in components if o.type.name == 'BoxCollider']
            initializer = next((o for o in components if o.type.name == 'MonoBehaviour' and
                                unpack_from('<iq', o.get_raw_data(), 16) == (1, -2309987005828486782)), None)
            if name in result or len(boxes) != 1 or not initializer:
                raise ValueError('Unverified building prefab collider')
            data = boxes[0].parse_as_dict()
            slots = _remnant_slots(initializer, objects) if include_remnants else None
            result[name] = data['m_Center'], data['m_Size'], slots
        if result.keys() != names:
            raise ValueError('Missing stock building collider')
        return result
    finally:
        bundle.file.close()


def _remnant_slot_ids(initializer, objects):
    """Resolve local GameObject references in native slot order."""
    try:
        ref = initializer.parse_as_dict()['_remainInitializer']
        if ref['m_FileID'] != 0:
            return None
        if not ref['m_PathID']:
            return ()
        remain = objects[ref['m_PathID']].parse_as_dict()
        script = remain['m_Script']
        if (script['m_FileID'], script['m_PathID']) != (1, 3240431161655445472):
            return None
        return tuple(ptr['m_PathID']
                     if ptr['m_FileID'] == 0 and ptr['m_PathID'] in objects
                     and objects[ptr['m_PathID']].type.name == 'GameObject' else None
                     for ptr in remain['_buildingRemains'])
    except (ValueError, LookupError, AttributeError, TypeError, RuntimeError, EOFError, StructError):
        return None


def _remnant_slots(initializer, objects):
    ids = _remnant_slot_ids(initializer, objects)
    if ids is None:
        return None
    try:
        return tuple(objects[i].peek_name() if i is not None else None for i in ids)
    except (ValueError, LookupError, AttributeError, TypeError, RuntimeError, EOFError, StructError):
        return None


def read_building_remnant_slots(scene):
    """Return stock prefab slot names in native order, without selecting a live mesh."""
    placements = _read_placements(scene)
    if not placements:
        return {}
    assets = _prefab_assets(_addressables(None), {name.casefold() for _, name, _ in placements.values()},
                            include_remnants=True)
    return {key: assets[name.casefold()][2] for key, (_, name, _) in placements.items()} if assets else {}


def read_building_colliders(scene):
    """Return exact ID → four world X/Z corners of the original BoxCollider."""
    placements = _read_placements(scene)
    if not placements:
        return {}
    shapes = _prefab_assets(_addressables(None), {name.casefold() for _, name, _ in placements.values()})
    if not shapes:
        return {}
    return _project_colliders(placements, shapes)


def read_building_layers(scene):
    """Load collider geometry and optional remnant slots in one scene-bank pass."""
    placements = _read_placements(scene)
    if not placements:
        return {}, {}
    root = _addressables(None)
    names = {name.casefold() for _, name, _ in placements.values()}
    shapes = _prefab_assets(root, names, include_remnants=True)
    if not shapes:
        return {}, {}
    return (_project_colliders(placements, shapes),
            {key: shapes[name.casefold()][2] for key, (_, name, _) in placements.items()})


def _project_colliders(placements, shapes):
    result = {}
    for key, ((x, _, z, yaw), name, values) in placements.items():
        center, size, _ = shapes[name.casefold()]
        c, s = cos(radians(yaw)), sin(radians(yaw))
        corners = []
        for a, b in ((-1, -1), (-1, 1), (1, 1), (1, -1)):
            dx = (center['x'] + a * size['x'] / 2) * values[7]
            dz = (center['z'] + b * size['z'] / 2) * values[9]
            corners.append((x + c * dx + s * dz, z - s * dx + c * dz))
        result[key] = tuple(corners)
    return result
