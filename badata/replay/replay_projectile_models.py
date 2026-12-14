"""Load a bounded set of verified stock Broken Arrow projectile display meshes.

Only exact stock ModelFileName references are accepted. These are untextured
replay glyphs at display scale, not simulations of the original game objects.
"""
from dataclasses import dataclass
from math import hypot, isfinite
from struct import error as StructError
from types import SimpleNamespace

from badata.catalog.ba_icons import _addressables
from badata.replay.replay_unit_mesh import _convert


_BUNDLE = 'ammoprefabs_assets_all_3cddc32aa8da405e193779ed12227214.bundle'
_PREFIX = 'Assets/Resources_moved/Shared/Prefabs/'
_ERRORS = (ImportError, OSError, ValueError, RuntimeError, LookupError, AttributeError,
           TypeError, EOFError, StructError, OverflowError)


@dataclass(frozen=True, slots=True)
class _StockLOD:
    root: int
    renderer: int
    mesh: int
    counts: tuple[int, int]


# From the stock asset-container key -> prefab's only LOD renderer -> MeshFilter.
# These are the stock visuals, including cases where the game itself reuses a mesh.
_STOCK = {
    r'Ammo\Missile_Himars_M31_LOD': _StockLOD(7102236546630108316, -8723718276351114084,
                                             -719160692082959717, (1224, 1272)),
    r'Ammo\Missile_Kornet_LOD': _StockLOD(-7991595449565476991, 8373461308251735937,
                                         3301675216386670242, (517, 396)),
    r'Ammo\Ammo_Arty_shell_LOD': _StockLOD(3516644727050400886, -2560349731006974858,
                                           5523057188047911311, (238, 296)),
    r'Ammo\AGM-114_Hellfire_Main_LOD': _StockLOD(2567883111997322930, 742984475292874418,
                                                -4367890825079098054, (558, 510)),
    r'Ammo\Missle_FIM-92_LOD': _StockLOD(5948686291247038635, -6231283842759130965,
                                         -719160692082959717, (1224, 1272)),
}


def projectile_model_keys(stock_ammunition_rows):
    """Map unique stock ammo IDs to exact supported ModelFileName keys."""
    seen, keys = set(), {}
    for row in stock_ammunition_rows:
        ammo_id, key = row.get('Id'), row.get('ModelFileName')
        if type(ammo_id) is not int or ammo_id < 0:
            continue
        if ammo_id in seen:
            keys.pop(ammo_id, None)
        elif isinstance(key, str) and key in _STOCK:
            keys[ammo_id] = key
        seen.add(ammo_id)
    return keys


def _one_component(game_object, kind):
    obj, = (item.component.deref() for item in game_object.m_Component
            if item.component.file_id == 0 and item.component.deref().type.name == kind)
    return obj


def _mesh_and_scale(assets, root_id, lod):
    if root_id != lod.root:
        raise ValueError('Stock prefab association changed')
    root = assets.objects[root_id].read()
    group = _one_component(root, 'LODGroup').parse_as_dict()
    level, = group['m_LODs']
    renderer, = level['renderers']
    if renderer['renderer'] != {'m_FileID': 0, 'm_PathID': lod.renderer}:
        raise ValueError('Stock LOD renderer association changed')
    leaf_ref = assets.objects[lod.renderer].read().m_GameObject
    if leaf_ref.file_id != 0:
        raise ValueError('External LOD object is not supported')
    leaf = leaf_ref.read()
    transform = _one_component(leaf, 'Transform').parse_as_dict()
    root_transform_obj = _one_component(root, 'Transform')
    root_transform = root_transform_obj.parse_as_dict()
    if (transform['m_Father'] != {'m_FileID': 0, 'm_PathID': root_transform_obj.path_id}
            or root_transform['m_LocalScale'] != dict.fromkeys('xyz', 1.0)
            or any(t['m_LocalRotation'] != {'x': 0, 'y': 0, 'z': 0, 'w': 1}
                   for t in (transform, root_transform))):
        raise ValueError('Stock LOD transform is not supported')
    scale = tuple(transform['m_LocalScale'][axis] for axis in 'xyz')
    mesh = _one_component(leaf, 'MeshFilter').read().m_Mesh
    if mesh.file_id != 0 or mesh.path_id != lod.mesh:
        raise ValueError('Stock LOD mesh association changed')
    return mesh.read(), scale


def _display_mesh(mesh, scale, expected):
    points, normals = mesh.m_Vertices, mesh.m_Normals
    if not points or not normals or len(points) != len(normals) or len(points) != expected[0]:
        raise ValueError('Unexpected stock LOD vertex layout')
    triangles = tuple(mesh.get_triangles())
    if sum(map(len, triangles)) != expected[1] or not all(isfinite(v) and v > 0 for v in scale):
        raise ValueError('Unexpected stock LOD layout or scale')
    # Preserve relative proportions and normalize length to the display glyph scale.
    # _convert flips Z; rotate 180° around Y first to keep Unity's +Z nose as Qt +Z.
    sx, sy, sz = scale
    transformed = [(-sx * x, sy * y, -sz * z) for x, y, z in points]
    if not all(isfinite(v) for point in transformed for v in point):
        raise ValueError('Non-finite stock LOD position')
    extents = [(min(col), max(col)) for col in zip(*transformed)]
    span = extents[2][1] - extents[2][0]
    if not isfinite(span) or not 0 < span or any(hi - lo > span for lo, hi in extents[:2]):
        raise ValueError('Unexpected stock LOD longitudinal axis')
    center = [(lo + hi) / 2 for lo, hi in extents]
    points = [tuple((v - c) / span * 4.8 for v, c in zip(point, center)) for point in transformed]
    normals_out = []
    for row in normals:
        x, y, z = row[:3]  # Some Unity vertex streams pad the normal to four components.
        normal = -x / sx, y / sy, -z / sz
        length = hypot(*normal)
        if not isfinite(length) or not length:
            raise ValueError('Invalid stock LOD normal')
        normals_out.append(tuple(v / length for v in normal))
    return _convert(SimpleNamespace(m_Vertices=points, m_Normals=normals_out,
                                    get_triangles=lambda: triangles))


def read_stock_projectile_models(model_keys):
    """Load only allowlisted display meshes, once per worker request, without Qt.

    Missing installations and unsupported/invalid models are omitted so the
    viewport continues displaying the generic marker for those samples.
    """
    requested = _STOCK.keys() & set(model_keys)
    if not requested:
        return {}
    try:
        root = _addressables(None)
        if root is None or not (path := root / 'PC' / _BUNDLE).is_file():
            return {}
        from UnityPy.environment import Environment
        from UnityPy.files import SerializedFile
        from UnityPy.helpers.MeshHelper import MeshHandler
        from UnityPy.streams import EndianBinaryReader
        from badata.resources.unity_bundle import Bundle, NodeStream

        bundle = Bundle(path)
        try:
            node, = (n for n in bundle.nodes if n['name'].startswith('CAB-') and '.' not in n['name'])
            env = Environment()
            assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), env, node['name'])
            for resource in bundle.nodes:
                if resource['name'] == node['name'] + '.resS':
                    env.register_cab(resource['name'], EndianBinaryReader(NodeStream(bundle, resource)))
            catalog, = (o.read() for o in assets.objects.values() if o.type.name == 'AssetBundle')
            paths = {}
            for name, entry in catalog.m_Container:
                paths.setdefault(name, []).append(entry.asset)
            results = {}
            for key in sorted(requested):
                try:
                    ref, = paths[_PREFIX + key.replace('\\', '/') + '.prefab']
                    if ref.file_id != 0:
                        continue
                    lod = _STOCK[key]
                    mesh, scale = _mesh_and_scale(assets, ref.path_id, lod)
                    handler = MeshHandler(mesh)
                    handler.process()
                    results[key] = _display_mesh(handler, scale, lod.counts)
                except _ERRORS:
                    continue
            return results
        finally:
            bundle.file.close()
    except _ERRORS:
        return {}
