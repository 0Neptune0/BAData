"""Read verified stock tree terrain, not forest constraints or grass density.

The result is authored placements and serialized LOD0 geometry, not a replay
of GPU Instancer activation, culling, terrain holes, or destruction.
"""
from array import array
from dataclasses import dataclass
from hashlib import sha256
from math import cos, hypot, isfinite, sin, sqrt, tau
from struct import Struct, unpack_from

from badata.catalog.ba_icons import _addressables
from badata.replay.replay_building_mesh import _decode_mesh, _placed_mesh, _trs
from badata.replay.replay_scene_scripts import checked_component
from badata.replay.replay_tree_manifests import TREE_LAYOUTS, TREE_PREFAB_DIGESTS, TREE_PREFAB_TRANSLATIONS, TREE_PROTOTYPES
from badata.replay.replay_unit_mesh import UnitMesh


_RECORD = Struct('<6f2Ii')  # position XYZ, width, height, yaw, color, lightmap color, slot
_TREE_OFFSET = 92
_TREE_COUNT = 434_851
_TREE_TERRAIN_HASHES = (
    '19e49e050182b5d17dd05f8c8ab3e7a643d88004c75f4e83bf9c19e60240946c',
    'f677d01f5852ec0c5e925ab304544146104c774617b259d7dd7749583af1a7ef',
)
# The typetree has m_Heightmap.m_Resolution at this offset, followed by
# m_Levels and m_Scale. TerrainData.size uses the full horizontal span.
_HEIGHTMAP_RESOLUTION = 50_274_348
# TerrainData external index, prefab name and PathID, root LOD0 renderer and mesh PathIDs.
_PROTOTYPES = (
    (5, 'Forest_Oak_3', 843, 1364, 504, 'd473b298c112aed124186b2765c1f383459f3d0ab4e4c29c50d83d2e12f563bc'),
    (6, 'Forest_Conifer', 235, 269, 157, 'caec12bb058bbb9ef1400aedeb7e89286e0ffc15d1d407599a6427f5164da34f'),
    (5, 'Forest_Spruce_3', 934, 1299, 506, '48d9bf29a7abeb3fc8b2f54ad6aed9f49b0d09b4aa9e0c0a0229d65df87a6732'),
    (5, 'City_Apple', 951, 1286, 498, '148dd933fe50f8d9d7fbbb5ee78b866699cab96ecec6acabf77677c76032994d'),
    (5, 'City_Spruce_Small', 897, 1371, 502, '5713c04751af1737a030bd1299b7bcb9dcff33ed24784ec5de2f90646a8a07c1'),
    (5, 'City_Maple_Small', 845, 1268, 500, '4b808653e5e66316213bc6e4bc9173a88feb0b68724d7eeefdf15562b2ab27a1'),
    (5, 'Bush_4', 850, 1265, 494, 'a94ab804ab587265473614616f1b45f7af000548077227a4d05315d5524d4abf'),
    (5, 'Bush_5', 1029, 1290, 496, '1ec8ce395681d35c413694fa655f74845cafc06f714cb4ab5787778821a7b239'),
)


@dataclass(frozen=True, slots=True)
class TreePlacement:
    normalized_position: tuple[float, float, float]
    width_scale: float
    height_scale: float
    yaw_radians: float
    color_rgba: int
    lightmap_color_rgba: int
    prototype_index: int


@dataclass(frozen=True, slots=True)
class TreePrototype:
    name: str
    assets: str
    prefab_id: int
    renderer_id: int
    mesh_id: int
    mesh: UnitMesh  # Reflected, prefab-root-local geometry, including the child's authored TRS.


@dataclass(frozen=True, slots=True)
class TreeTerrain:
    origin: tuple[float, float, float]  # Unity world axes before the BAData viewport origin/reflection.
    size: tuple[float, float, float]
    prototypes: tuple[TreePrototype, ...]
    _records: bytes

    def __len__(self):
        return len(self._records) // _RECORD.size

    def placement(self, index):
        """Access a serialized instance by terrain row number, not a network or GPU ID."""
        if not 0 <= index < len(self):
            raise IndexError(index)
        x, y, z, *fields = _RECORD.unpack_from(self._records, index * _RECORD.size)
        return TreePlacement((x, y, z), *fields)

    def rows_in_region(self, x_range, z_range):
        """Yield source rows in order within half-open Unity world X/Z ranges."""
        x_min, x_max = x_range
        z_min, z_max = z_range
        if not all(map(isfinite, (x_min, x_max, z_min, z_max))) or x_min > x_max or z_min > z_max:
            raise ValueError('Invalid authored vegetation region')
        ox, _, oz = self.origin
        sx, _, sz = self.size
        for index, (x, _, z, *_) in enumerate(_RECORD.iter_unpack(self._records)):
            if x_min <= ox + x * sx < x_max and z_min <= oz + z * sz < z_max:
                yield index

    def instance_triangle_count(self, rows):
        """Count submitted instance triangles before any visibility or culling."""
        counts = tuple(len(proto.mesh.indices) // 12 for proto in self.prototypes)
        return sum(counts[self.placement(index).prototype_index] for index in rows)

    def authored_pose(self, index):
        """Return Unity world origin and three TRS columns with authored yaw/scale.

        Reconstructs the base transform of the no-offset GPUI tree kernels with
        the serialized yaw and size applied; does not assert the active runtime
        shader keywords or which trees survive culling and terrain holes.
        """
        row = self.placement(index)
        origin = tuple(o + p * s for p, o, s in zip(row.normalized_position, self.origin, self.size))
        c, s = cos(row.yaw_radians), sin(row.yaw_radians)
        w, h = row.width_scale, row.height_scale
        return origin, ((w*c, 0.0, -w*s), (0.0, h, 0.0), (w*s, 0.0, w*c))


# (profile of height fraction and crown radius, trunk radius and height, yaw, sides)
# These are intentional stylizations, not measurements of stock crown or stem parts.
_FACET_PROFILES = {
    'Forest_Oak_3': (((.24, .35), (.52, 1), (.78, .82), (1, 0)), (.055, .55), .1, 7),
    'Forest_Conifer': (((.16, .7), (.32, 1), (.56, .68), (.78, .37), (1, 0)), (.085, .42), .3, 6),
    'Forest_Spruce_3': (((.10, .72), (.24, 1), (.47, .77), (.70, .46), (1, 0)), (.074, .37), .47, 7),
    'Forest_Spruce_4': (((.13, .72), (.31, 1), (.53, .75), (.77, .38), (1, 0)), (.072, .42), .36, 7),
    'Forest_Birch_2': (((.29, .26), (.55, 1), (.79, .74), (1, 0)), (.035, .59), .26, 7),
    'Forest_Aspen': (((.36, .32), (.57, 1), (.82, .68), (1, 0)), (.053, .63), .34, 6),
    'City_Maple_2': (((.32, .42), (.55, 1), (.77, .79), (1, 0)), (.07, .64), .45, 7),
    'City_Apple': (((.32, .35), (.53, 1), (.77, .92), (1, 0)), (.064, .63), .2, 6),
    'City_Spruce_Small': (((.08, .76), (.24, 1), (.53, .68), (1, 0)), (.075, .35), .1, 5),
    'City_Maple_Small': (((.32, .48), (.56, 1), (.8, .73), (1, 0)), (.073, .65), .45, 7),
    'Bush_4': (((.03, .62), (.43, 1), (.73, .67), (1, 0)), None, .31, 7),
    'Bush_5': (((.03, .58), (.43, 1), (.82, .56), (1, 0)), None, .6, 6),
}

# Related stock variants share a proxy silhouette, but use their own mesh bounds.
_FACET_PROFILES.update({name: _FACET_PROFILES[profile] for name, profile in (
    ('Forest_Birch_1', 'Forest_Birch_2'),
    ('Forest_Broadleaf_1', 'Forest_Oak_3'),
    ('Forest_Broadleaf_5', 'Forest_Oak_3'),
    ('Forest_Brodleaf_Fall', 'Forest_Oak_3'),
    ('Forest_Oak_1', 'Forest_Oak_3'),
    ('Forest_Spruce_2', 'Forest_Spruce_4'),
    ('Forest_Spruce_6', 'Forest_Spruce_4'),
    ('City_Apple_Fall', 'City_Apple'),
    ('City_Birch', 'Forest_Birch_2'),
    ('City_Broadleaf_Naked', 'City_Maple_2'),
    ('City_Brooadleaf_Fall', 'City_Maple_2'),
    ('City_Maple_1', 'City_Maple_2'),
    ('Forest_Broadleaf_4_Snow', 'Forest_Oak_3'),
    ('Forest_Spruce_2_Snow', 'Forest_Spruce_4'),
    ('Forest_Spruce_3_Snow', 'Forest_Spruce_3'),
    ('City_Broadleaf_Naked_Snow', 'City_Maple_2'),
    ('City_Birch_Snow', 'Forest_Birch_2'),
    ('Bush_Flat_4_Fall_Snow', 'Bush_4'),
    ('Bush_5_Fall_Snow', 'Bush_5'),
)})


def _faceted_prototype(prototype):
    profile, stem, angle, sides = _FACET_PROFILES[prototype.name]
    (x0, _, z0), (x1, height, z1) = prototype.mesh.bounds
    if not all(map(isfinite, (x0, x1, z0, z1, height))) or not (x0 < 0 < x1 and z0 < 0 < z1 and height > 0):
        raise ValueError(f'Invalid faceted vegetation dimensions: {prototype.name}')
    vertices, indices = array('f'), array('I')

    def face(a, b, c):
        u, v = ([q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)])
        normal = (u[1]*v[2] - u[2]*v[1], u[2]*v[0] - u[0]*v[2], u[0]*v[1] - u[1]*v[0])
        length = hypot(*normal)
        i = len(vertices) // 6
        for point in (a, b, c):
            vertices.extend((*point, *(n / length for n in normal)))
        indices.extend((i, i + 1, i + 2))

    def shell(rings, count, phase, *, crown):
        def ring(y, radius):
            result = []
            for k in range(count):
                t = phase + tau * k / count
                x, z = cos(t), sin(t)
                # Crown can be asymmetric like the source envelope; trunk stays at the root.
                rx = (x1 if x >= 0 else -x0) if crown else min(-x0, x1)
                rz = (z1 if z >= 0 else -z0) if crown else min(-z0, z1)
                result.append((x * radius * rx, y * height, z * radius * rz))
            return result

        low = ring(*rings[0])
        base = (0, rings[0][0] * height, 0)
        for i in range(count):
            face(base, low[i], low[(i + 1) % count])
        for y, radius in rings[1:]:
            high = ring(y, radius)
            for i in range(count):
                j = (i + 1) % count
                face(low[i], high[i], low[j])
                if radius:
                    face(low[j], high[i], high[j])
            low = high
        if rings[-1][1]:
            cap = (0, rings[-1][0] * height, 0)
            for i in range(count):
                face(cap, low[(i + 1) % count], low[i])

    if stem is not None:
        radius, top = stem
        shell(((0, radius), (top, .65 * radius)), 5, angle, crown=False)
    shell(profile, sides, angle, crown=True)
    bounds = tuple(tuple(limit(vertices[i::6]) for i in range(3)) for limit in (min, max))
    return UnitMesh(vertices.tobytes(), indices.tobytes(), bounds)


def build_faceted_tree_meshes(terrain: TreeTerrain) -> tuple[UnitMesh, ...]:
    """Build one shared Suwalki proxy per verified slot; do not touch authored rows.

    Leaves/crowns and stems approximate style, not original shape, materials,
    LOD, or visibility. A caller can turn this off by using the stock meshes.
    """
    expected = tuple((name, prefab, renderer, mesh) for _, name, prefab, renderer, mesh, _ in _PROTOTYPES)
    if tuple((p.name, p.prefab_id, p.renderer_id, p.mesh_id) for p in terrain.prototypes) != expected:
        raise ValueError('Faceted vegetation requires verified Suwalki LOD0 prototype slots')
    return tuple(_faceted_prototype(p) for p in terrain.prototypes)


def _read_tree_records(obj):
    raw = obj.get_raw_data()
    if obj.type.name != 'TerrainData' or sha256(raw).hexdigest() not in _TREE_TERRAIN_HASHES:
        raise ValueError('Unverified Suwalki tree TerrainData')
    count, = unpack_from('<I', raw, _TREE_OFFSET - 4)
    if count != _TREE_COUNT:
        raise ValueError('Unexpected Suwalki tree count')
    end = _TREE_OFFSET + count * _RECORD.size
    slots, = unpack_from('<I', raw, end)
    expected = tuple((fid, prefab) for fid, _, prefab, *_ in _PROTOTYPES)
    if slots != len(expected) or tuple(unpack_from('<iq', raw, end + 4 + i * 20)
                                       for i in range(slots)) != expected:
        raise ValueError('Unverified Suwalki TerrainData prototype references')
    side, _, step_x, span_y, step_z = unpack_from('<II3f', raw, _HEIGHTMAP_RESOLUTION)
    if side != 4097:
        raise ValueError('Unverified Suwalki tree terrain resolution')
    return raw[_TREE_OFFSET:end], (step_x * (side - 1), span_y, step_z * (side - 1))


def _component(go, kind):
    component, = (r.component for r in go.m_Component if not r.component.file_id and r.component.type.name == kind)
    return component


def _transform(row):
    p, q, s = row.m_LocalPosition, row.m_LocalRotation, row.m_LocalScale
    return (p.x, p.y, p.z, q.x, q.y, q.z, q.w, s.x, s.y, s.z)


_LOD1 = (
    (1347, 505, '3b846f5f332ba9077d9fe9f83b31fd566716d9ab6f1b6aac28b390b322a2413a'),
    (268, 158, '00c5a84dd35854f66a252801c0d7dcbe8bcadb509aca521ab44113e44b7c8194'),
    (1305, 507, '07f30382b4ccdb0be79465fe675dd70d4c9fbb6649089228ecd4105e7b6fc567'),
    (1349, 499, '492a2d853ed0e5b12a213d3f04e150225ca6ddeb5f77852476a54b67345d510c'),
    (1285, 503, '3178492eec09e2b2d7103885697c52346291a9e5a9123771c287bf0a654e20a6'),
    (1348, 501, '4b1b2c6eb89b277582cf9f6699cc46493693e4371c2a508afd9c29c5c70ba76e'),
    (1277, 495, '05efd1d313fcffb314a45a034a17396a9788734385aad84895c75dc912b4100f'),
    (1339, 497, 'b83a57c1cb9f38c19b2ebaae65ca762fae9c3e9e0c63b405c98712c6de94bdba'),
)


# Exact root-space LOD0 envelopes from the eight pinned serialized meshes.
# Their vertex payloads are inline in those SHA-256-checked objects; the
# proxy reader additionally verifies the child transforms used for these bounds.
_FACET_BOUNDS = (
    ((-9.039661407470703, -3.1032246994300294e-08, -10.50103759765625), (7.479864120483398, 20.220611572265625, 8.366111755371094)),
    ((-4.194307327270508, -0.012203093618154526, -4.344208240509033), (3.716418743133545, 20.49854850769043, 3.703413963317871)),
    ((-3.2404754161834717, -0.004225047770887613, -3.805222749710083), (3.956336498260498, 20.20603370666504, 4.571377754211426)),
    ((-5.09489107131958, -0.3761683404445648, -5.774048328399658), (5.524154186248779, 9.45954704284668, 6.3179121017456055)),
    ((-1.7782961130142212, -0.00018006408936344087, -1.9363148212432861), (1.912766456604004, 7.591486930847168, 1.5885212421417236)),
    ((-2.6979808807373047, -0.048767995089292526, -2.458683967590332), (2.46707820892334, 6.903568744659424, 3.068805694580078)),
    ((-6.722715854644775, -1.017887830734253, -6.610180377960205), (7.433777809143066, 4.189614295959473, 6.748076915740967)),
    ((-5.073990821838379, -0.8921377062797546, -4.927620887756348), (5.503357887268066, 4.75253438949585, 5.874833106994629)),
)


def _read_prototype(bundle, nodes, assets, spec, *, lod_index, facet_bounds=None):
    _, name, prefab_id, renderer_id, mesh_id, mesh_hash = spec
    key = (assets.name, prefab_id)
    root_obj = assets.objects[prefab_id]
    if (root_obj.type.name != 'GameObject'
            or sha256(root_obj.get_raw_data()).hexdigest() != TREE_PREFAB_DIGESTS[key]):
        raise ValueError(f'Unverified tree prefab digest: {name}')
    root = root_obj.parse_as_object()
    root_transform = _component(root, 'Transform')
    root_trs = root_transform.read()
    root_translation = TREE_PREFAB_TRANSLATIONS.get(key, (0, 0, 0))
    lod = _component(root, 'LODGroup').read()
    renderer_ptr, = (row.renderer for row in lod.m_LODs[lod_index].renderers)
    if (root.m_Name != name or not root.m_IsActive or root_trs.m_Father.path_id
            or _transform(root_trs) != (*root_translation, 0, 0, 0, 1, 1, 1, 1)
            or not lod.m_Enabled or (renderer_ptr.file_id, renderer_ptr.path_id) != (0, renderer_id)):
        raise ValueError(f'Unverified tree prefab: {name}')
    renderer = renderer_ptr.read()
    child = renderer.m_GameObject.read()
    child_transform = _component(child, 'Transform').read()
    mesh_ptr = _component(child, 'MeshFilter').read().m_Mesh
    if (renderer_ptr.type.name != 'MeshRenderer' or not renderer.m_Enabled or not child.m_IsActive
            or (child_transform.m_Father.file_id, child_transform.m_Father.path_id) != (0, root_transform.path_id)
            or (mesh_ptr.file_id, mesh_ptr.path_id) != (0, mesh_id)
            or mesh_ptr.type.name != 'Mesh' or sha256(assets.objects[mesh_id].get_raw_data()).hexdigest() != mesh_hash):
        raise ValueError(f'Unverified tree LOD{lod_index} renderer or mesh: {name}')
    trs = _transform(child_transform)
    if not all(map(isfinite, trs)) or trs[3:7] != (0, 0, 0, 1) or any(s <= 0 for s in trs[7:]):
        raise ValueError(f'Unverified tree renderer transform: {name}')
    if lod_index == 1:
        bush = name in ('Bush_4', 'Bush_5')
        scale = .75 if name == 'Bush_5' else 1
        if trs != (0, -0.10000000149011612 if bush else 0, 0, 0, 0, 0, 1, scale, scale, scale):
            raise ValueError(f'Unverified tree LOD1 child transform: {name}')
    if facet_bounds is not None:
        bush = name in ('Bush_4', 'Bush_5')
        scale = .75 if name == 'Bush_5' else 1
        if lod_index != 0 or trs != (0, -0.10000000149011612 if bush else 0, 0, 0, 0, 0, 1, scale, scale, scale):
            raise ValueError(f'Unverified faceted vegetation transform: {name}')
        source = TreePrototype(name, assets.name, prefab_id, renderer_id, mesh_id, UnitMesh(b'', b'', facet_bounds))
        mesh = _faceted_prototype(source)
    else:
        mesh = _placed_mesh(_decode_mesh(bundle, nodes, assets.objects[mesh_id]), (_trs(trs),), center=0)
    return TreePrototype(name, assets.name, prefab_id, renderer_id, mesh_id, mesh)


def _check_tree_links(load, layout, name, links):
    # GPUI components lack typetrees. Validate each referenced script by name
    # and pin every byte except its build-local PathID, including slot order.
    module = 'GPUInstancerPro.TerrainModule'
    identities = (('GPUITerrainBuiltin', module, module), ('GPUITreeManager', module, module),
                  ('GPUInstancerInstaller', 'MapLoadingServices.GPUIPrefabManager', 'Assembly-CSharp'))
    scripts = load('globalgamemanagers.assets')
    for (path_id, digest), identity in zip(links, identities, strict=True):
        raw = checked_component(layout.objects[path_id], scripts, identity)
        if sha256(raw[:20] + raw[28:]).hexdigest() != digest:
            raise ValueError(f'Unverified {name} GPUI component {path_id}')


def _read_suwalki(bundle, nodes, load, *, lod_index, faceted=False):
    scenes = load('globalgamemanagers').objects[11].parse_as_dict()['scenes']
    if scenes[23] != 'Assets/Scenes/Suwalki.unity':
        raise ValueError('Unverified Suwalki scene index')
    layout = load('level23')
    terrain = layout.objects[1292].parse_as_dict()
    pointer = terrain['m_TerrainData']
    if (pointer != {'m_FileID': 5, 'm_PathID': 207} or layout.externals[4].path != 'sharedassets23.assets'
            or terrain['m_GameObject'] != {'m_FileID': 0, 'm_PathID': 61}):
        raise ValueError('Unverified Suwalki tree terrain reference')
    go = layout.objects[61].parse_as_object()
    child = _component(go, 'Transform')
    parent = child.read().m_Father
    if (go.m_Name != 'tree_terrain_0_bakedClone' or child.path_id != 477 or
            (parent.file_id, parent.path_id) != (0, 456) or parent.read().m_Father.path_id):
        raise ValueError('Unverified Suwalki tree terrain hierarchy')
    child_trs, parent_trs = _transform(child.read()), _transform(parent.read())
    if (child_trs != (-1003.0478515625, 65.00001525878906, -1003.65087890625, 0, 0, 0, 1, 1, 1, 1)
            or parent_trs != (0, 0, 0, 0, 0, 0, 1, 1, 1, 1)):
        raise ValueError('Unverified Suwalki tree terrain transform')
    _check_tree_links(load, layout, 'Suwalki', (
        (1296, 'da63938cf28ba3d9795815f05898ec113ede0d641400ed6ea7fd1cb05f38f766'),
        (1553, '3b07218f0814588eb5ef649173ca89c1113d5390939af916c5461b27c01ebcee'),
        (1400, 'f996fcf27b46ab60de56ffe3a9faae6bfae443347cb8c97159910200cf9014a4'),
    ))
    terrain_assets = load('sharedassets23.assets')
    records, size = _read_tree_records(terrain_assets.objects[207])
    prototypes = []
    for slot, spec in enumerate(_PROTOTYPES):
        assets = terrain_assets.externals[spec[0] - 1].path
        if assets != ('sharedassets6.assets' if spec[0] == 5 else 'sharedassets7.assets'):
            raise ValueError('Unverified Suwalki tree prototype asset file')
        if lod_index == 1:
            spec = (*spec[:3], *_LOD1[slot])
        prototypes.append(_read_prototype(bundle, nodes, load(assets), spec, lod_index=lod_index,
                                          facet_bounds=_FACET_BOUNDS[slot] if faceted else None))
    return TreeTerrain(child_trs[:3], size, tuple(prototypes), records)


PREVIEW_X = (3552, 3648)
PREVIEW_Z = (1632, 1728)
PREVIEW_ROWS = (6750, 78039, 91915, 96311, 161704, 161935, 297704, 300835,
                307971, 308830, 313413, 318601, 325001, 333942, 344535, 352528)


def read_stock_vegetation_preview(scene):
    """Bake the bounded Suwalki sample using verified LOD1 and unchanged authored roots."""
    if (scene or '').casefold() != 'suwalki':
        return None
    terrain = read_stock_tree_terrain(scene, lod_index=1)
    if terrain is None:
        return None
    rows = tuple(terrain.rows_in_region(PREVIEW_X, PREVIEW_Z))
    if rows != PREVIEW_ROWS:
        raise ValueError('Unverified vegetation preview placement')
    return _bake_preview(terrain, rows)


def _bake_preview(terrain, rows):
    from badata.replay.replay_unit_mesh import merge_unit_meshes

    parts = []
    for index in rows:
        row = terrain.placement(index)
        (x, y, z), (right, up, forward) = terrain.authored_pose(index)
        mesh = terrain.prototypes[row.prototype_index].mesh
        vertices = array('f')
        values = memoryview(mesh.vertices).cast('f')
        for px, py, pz, nx, ny, nz in zip(*(iter(values),) * 6, strict=True):
            # The source mesh is already Z-reflected: apply S * TRS * S.
            a = nx * right[0] / row.width_scale**2 - nz * forward[0] / row.width_scale**2
            b = ny / row.height_scale
            c = -nx * right[2] / row.width_scale**2 + nz * forward[2] / row.width_scale**2
            n = sqrt(a*a + b*b + c*c) or 1.0
            vertices.extend((x - 4500 + px*right[0] - pz*forward[0], y + py*up[1],
                             4500 - z - px*right[2] + pz*forward[2], a/n, b/n, c/n))
        bounds = tuple(tuple(limit(vertices[axis::6]) for axis in range(3)) for limit in (min, max))
        parts.append(UnitMesh(vertices.tobytes(), mesh.indices, bounds))
    return merge_unit_meshes(parts)


def _read_stock_layout(bundle, nodes, load, *, spec, lod_index, faceted):
    identity, origin, links, data_check, slots = spec
    name, level, terrain_id, go_id, transform_id, parent_id, data_file, data_id = identity
    data_hashes, count, dimensions = data_check
    scenes = load('globalgamemanagers').objects[11].parse_as_dict()['scenes']
    if len(scenes) <= level or scenes[level] != f'Assets/Scenes/{name}.unity':
        raise ValueError(f'Unverified {name} scene index')
    layout = load(f'level{level}')
    asset_name = f'sharedassets{level}.assets'
    terrain = layout.objects[terrain_id].parse_as_object()
    go_ptr, data_ptr = terrain.m_GameObject, terrain.m_TerrainData
    if ((go_ptr.file_id, go_ptr.path_id) != (0, go_id)
            or (data_ptr.file_id, data_ptr.path_id) != (data_file, data_id)
            or layout.externals[data_file - 1].path != asset_name):
        raise ValueError(f'Unverified {name} tree terrain reference')
    go = go_ptr.read()
    child = _component(go, 'Transform')
    transform = child.read()
    parent = transform.m_Father
    identity_trs = (0, 0, 0, 0, 0, 0, 1, 1, 1, 1)
    if (go.m_Name != 'tree_terrain_0_bakedClone' or child.path_id != transform_id
            or (parent.file_id, parent.path_id) != (0, parent_id)
            or parent.read().m_Father.path_id or _transform(parent.read()) != identity_trs
            or _transform(transform) != (*origin, *identity_trs[3:])):
        raise ValueError(f'Unverified {name} tree terrain transform')
    _check_tree_links(load, layout, name, links)
    assets = load(asset_name)
    obj = assets.objects[data_id]
    raw = obj.get_raw_data()
    if obj.type.name != 'TerrainData' or sha256(raw).hexdigest() not in data_hashes:
        raise ValueError(f'Unverified {name} tree TerrainData')
    end = _TREE_OFFSET + count * _RECORD.size
    refs = tuple((file_id, key[1]) for file_id, key in slots)
    if (unpack_from('<I', raw, _TREE_OFFSET - 4) != (count,)
            or unpack_from('<I', raw, end) != (len(slots),)
            or tuple(unpack_from('<iq', raw, end + 4 + i * 20) for i in range(len(slots))) != refs):
        raise ValueError(f'Unverified {name} tree rows or prototype references')
    side, _, dx, height, dz = unpack_from('<II3f', raw, dimensions)
    if side != 4097 or not all(isfinite(v) and v > 0 for v in (dx, height, dz)):
        raise ValueError(f'Unverified {name} tree terrain dimensions')
    prototypes = []
    for file_id, key in slots:
        source, prefab = key
        if source != (assets.externals[file_id - 1].path if file_id else asset_name):
            raise ValueError(f'Unverified {name} tree prototype asset file')
        model, lod0, lod1, bounds = TREE_PROTOTYPES[key]
        lod = lod1 if lod_index else lod0
        prototypes.append(_read_prototype(bundle, nodes, load(source), (file_id, model, prefab, *lod),
                                          lod_index=lod_index, facet_bounds=bounds if faceted else None))
    return TreeTerrain(origin, (dx * (side - 1), height, dz * (side - 1)), tuple(prototypes), raw[_TREE_OFFSET:end])


def supports_stock_tree_terrain(scene):
    """Whether a replay scene has a verified authored-tree layout."""
    key = (scene or '').casefold()
    return key == 'suwalki' or key in TREE_LAYOUTS


def read_stock_tree_terrain(scene, *, lod_index=0, faceted=False):
    """Read the selected verified source LOD (or explicit faceted display meshes)."""
    if lod_index not in (0, 1):
        raise ValueError('Only verified LOD0 and LOD1 are supported')
    if not supports_stock_tree_terrain(scene):
        return None
    if faceted and lod_index != 0:
        raise ValueError('Faceted prototypes use the verified LOD0 identities')
    key = scene.casefold()
    if key == 'suwalki':
        return _with_stock_bundle(lambda bundle, nodes, load: _read_suwalki(
            bundle, nodes, load, lod_index=lod_index, faceted=faceted))
    return _with_stock_bundle(lambda bundle, nodes, load: _read_stock_layout(
        bundle, nodes, load, spec=TREE_LAYOUTS[key], lod_index=lod_index, faceted=faceted))


_RIVER_X = (8640, 8736)
_RIVER_Z = (960, 1056)
_RIVER_ROWS = (226657, 227420, 229460, 262242, 275135, 324338, 384434, 386009,
               393717, 397373, 398573, 399254)
_RIVER_SLOTS = (2, 0, 1, 7, 7, 6, 3, 4, 4, 3, 4, 5)
_RIVER_PROTOTYPES = (
    (6, 'Forest_Spruce_4', 906, 1338, 508, '7946d7f9048d1798d39a1ffc27b58adecda2dadab38f2a9d13e1b94bcea68526'),
    (6, *_PROTOTYPES[2][1:]),
    (7, *_PROTOTYPES[1][1:]),
    (8, 'Forest_Aspen', 205, 219, 129, '5d4973dda5d8fc57af4e1cbeec2d3caf75b20a7c4002771d9d47531dd4be7293'),
    (6, *_PROTOTYPES[4][1:]),
    (9, 'City_Maple_2', 182, 218, 116, '8246b2093dde0d57ae0a5576bf2ef961b1f1112ee190e9c4011e2bc716601342'),
    (6, *_PROTOTYPES[6][1:]),
    (6, *_PROTOTYPES[7][1:]),
)


def read_stock_river_vegetation_preview():
    """Bake only the 12 verified River LOD0 roots; source I/O and scan are not local."""
    return _with_stock_bundle(_read_river_preview)


def _read_river_preview(bundle, nodes, load):
    scenes = load('globalgamemanagers').objects[11].parse_as_dict()['scenes']
    if scenes[21] != 'Assets/Scenes/River.unity':
        raise ValueError('Unverified River scene index')
    layout = load('level21')
    terrain = layout.objects[1087].parse_as_dict()
    if (terrain['m_TerrainData'] != {'m_FileID': 3, 'm_PathID': 209}
            or layout.externals[2].path != 'sharedassets21.assets'
            or terrain['m_GameObject'] != {'m_FileID': 0, 'm_PathID': 141}):
        raise ValueError('Unverified River tree terrain reference')
    go = layout.objects[141].parse_as_object()
    child = _component(go, 'Transform')
    child_transform = child.read()
    parent = child_transform.m_Father
    origin = (-1003.0478515625, 74.38790130615234, -1003.65087890625)
    if (go.m_Name != 'tree_terrain_0_bakedClone' or go.m_IsActive or child.path_id != 426
            or (parent.file_id, parent.path_id) != (0, 498) or parent.read().m_Father.path_id
            or _transform(child_transform) != (*origin, 0, 0, 0, 1, 1, 1, 1)
            or _transform(parent.read()) != (0, 0, 0, 0, 0, 0, 1, 1, 1, 1)):
        raise ValueError('Unverified River tree terrain transform')
    _check_tree_links(load, layout, 'River', TREE_LAYOUTS['river'][2])
    assets = load('sharedassets21.assets')
    obj = assets.objects[209]
    raw = obj.get_raw_data()
    if (obj.type.name != 'TerrainData' or sha256(raw).hexdigest()
            not in TREE_LAYOUTS['river'][3][0]):
        raise ValueError('Unverified River tree TerrainData')
    count, = unpack_from('<I', raw, _TREE_OFFSET - 4)
    end = _TREE_OFFSET + count * _RECORD.size
    slots, = unpack_from('<I', raw, end)
    expected = tuple((fid, prefab) for fid, _, prefab, *_ in _RIVER_PROTOTYPES)
    if (count != 507_340 or slots != len(expected)
            or tuple(unpack_from('<iq', raw, end + 4 + i * 20) for i in range(slots)) != expected):
        raise ValueError('Unverified River placements or prototype references')
    side, _, step_x, span_y, step_z = unpack_from('<II3f', raw, 52_883_952)
    if side != 4097:
        raise ValueError('Unverified River tree terrain resolution')
    size = step_x * (side - 1), span_y, step_z * (side - 1)
    prototypes = []
    for spec in _RIVER_PROTOTYPES:
        file_id = spec[0]
        asset_name = assets.externals[file_id - 1].path
        if asset_name != {6: 'sharedassets6.assets', 7: 'sharedassets7.assets',
                          8: 'sharedassets9.assets', 9: 'sharedassets10.assets'}[file_id]:
            raise ValueError('Unverified River tree prototype asset file')
        prototypes.append(_read_prototype(bundle, nodes, load(asset_name), spec, lod_index=0))
    trees = TreeTerrain(origin, size, tuple(prototypes), raw[_TREE_OFFSET:end])
    rows = tuple(trees.rows_in_region(_RIVER_X, _RIVER_Z))
    if (rows != _RIVER_ROWS or tuple(trees.placement(i).prototype_index for i in rows) != _RIVER_SLOTS
            or trees.instance_triangle_count(rows) != 150_485):
        raise ValueError('Unverified River vegetation preview placement or geometry')
    return _bake_preview(trees, rows)


def _with_stock_bundle(reader):
    root = _addressables(None)
    if root is None or not (path := root.parents[1] / 'data.unity3d').is_file():
        return None
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    bundle = Bundle(path)
    with bundle.file:
        nodes = {node['name']: node for node in bundle.nodes}
        env = Environment()
        assets = {}

        def load(name):
            if name not in assets:
                assets[name] = SerializedFile(EndianBinaryReader(NodeStream(bundle, nodes[name])), env, name)
            return assets[name]

        return reader(bundle, nodes, load)
