"""Read verified stock HDRP water draw inputs, not rendered water surfaces."""
from array import array
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from struct import unpack_from

from badata.replay.replay_scenery import _read_streamed_mesh


@dataclass(frozen=True, slots=True)
class WaterDrawInput:
    """Serialized mesh and draw placement before HDRP vertex processing (Unity axes)."""

    surface_name: str
    renderer_id: int
    mesh_id: int
    world_translation: tuple[float, float, float]
    local_vertices: tuple[tuple[float, float, float], ...]
    triangles: tuple[tuple[int, int, int], ...]

    @property
    def pre_shader_world_vertices(self) -> tuple[tuple[float, float, float], ...]:
        dx, dy, dz = self.world_translation
        return tuple((x + dx, y + dy, z + dz) for x, y, z in self.local_vertices)


def water_geometry(surface: WaterDrawInput, *, center=4500):
    """Pack nominal water in reflected replay coordinates without height correction."""
    vertices, indices = array('f'), array('I')
    for x, y, z in surface.pre_shader_world_vertices:
        vertices.extend((x - center, y, center - z, 0, 1, 0))
    for a, b, c in surface.triangles:
        indices.extend((a, c, b))
    bounds = tuple(tuple(limit(vertices[axis::6]) for axis in range(3)) for limit in (min, max))
    return vertices.tobytes(), indices.tobytes(), bounds


_ASSET = 'sharedassets23.assets'
_SCRIPT = 'globalgamemanagers.assets'
# Build 27085931: WaterSurface -> MeshRenderer -> sibling MeshFilter -> streamed Mesh.
_SUWALKI = (
    ('Water_Ponds', 6, 1320, 336, '00f51e862b841c2e4083b5fc1ced6e3fda8e7e8aa48b7590893eeb4efc850893',
     'water_1_bakedClone', 27, 711, 884, 531, 140, 822, 274,
     '70db2771af921de73dc6f443c341b955628a518d7dfaa7d6be2fc1015ca6e27a',
     '0a86ad90a2f05a750823db428ffa569e8b8fac28a14cad3aaff4adc18a27fe5e'),
    ('Water_Lakes', 8, 1322, 338, 'f48954855a608eb462276b6dddd86b06bc9c8c96979d6fdbbd786e0937723136',
     'water_0_bakedClone', 264, 851, 902, 540, 178, 17520, 5840,
     '75e0692d4d075108b6bf6d4eb6c3675e2fc8e235b9ce19d1abe9b32cf5b3bd2a',
     '7af61338135fe27abe0656dd33313c5d555c9ff07af26f6e08d0f83d9e96f155'),
)


def _pointer(pointer):
    return pointer.m_FileID, pointer.m_PathID


def _object(objects, path_id, kind):
    obj = objects.get(path_id)
    if obj is None or obj.type.name != kind:
        raise ValueError(f'Unverified water {kind} {path_id}')
    return obj


def _owner(objects, owner_id, name, *components, require_active=False):
    go = _object(objects, owner_id, 'GameObject').parse_as_object()
    refs = {_pointer(item.component) for item in go.m_Component}
    if (go.m_Name != name or (require_active and not go.m_IsActive)
            or any((0, component_id) not in refs for component_id in components)):
        raise ValueError(f'Unverified water owner {name}')


def _translation(objects, transform_id, owner_id, parent_id, height, *, scale=(1, 1, 1)):
    t = _object(objects, transform_id, 'Transform').parse_as_object()
    p, q, s = t.m_LocalPosition, t.m_LocalRotation, t.m_LocalScale
    if (_pointer(t.m_GameObject) != (0, owner_id) or _pointer(t.m_Father) != (0, parent_id)
            or (q.x, q.y, q.z, abs(q.w)) != (0, 0, 0, 1)
            or (p.x, p.y, p.z) != (0, height, 0) or (s.x, s.y, s.z) != scale):
        raise ValueError(f'Unverified water transform {transform_id}')
    return p.x, p.y, p.z


def _verify_surface(component, digest, owner_id, renderer_id):
    if (sha256(component).hexdigest() != digest
            or unpack_from('<iqB', component) != (0, owner_id, 1)
            or unpack_from('<iq', component, 16) != (1, 12819)
            or unpack_from('<iiiq', component, 484) != (1, 1, 0, renderer_id)):
        raise ValueError(f'Unverified HDRP custom water surface {owner_id}')


def _verify_water_script(scripts, scene):
    script = _object(scripts.objects, 12819, 'MonoScript').parse_as_object()
    if (script.m_ClassName, script.m_Namespace, script.m_AssemblyName) != (
            'WaterSurface', 'UnityEngine.Rendering.HighDefinition', 'Unity.RenderPipelines.HighDefinition.Runtime'):
        raise ValueError(f'Unverified {scene} HDRP water script')


def _water_draw_input(mesh, surface_name, renderer_id, mesh_id, world_translation, vertex_count, triangle_count):
    vertices = tuple(tuple(v) for v in mesh.m_Vertices)
    submeshes = mesh.get_triangles()
    if (len(vertices) != vertex_count or len(submeshes) != 1 or len(submeshes[0]) != triangle_count
            or any(len(v) != 3 or not all(map(isfinite, v)) for v in vertices)
            or any(len(t) != 3 or any(not 0 <= i < vertex_count for i in t) for t in submeshes[0])):
        raise ValueError(f'Invalid water mesh topology {mesh_id}')
    return WaterDrawInput(surface_name, renderer_id, mesh_id, world_translation,
                          vertices, tuple(tuple(t) for t in submeshes[0]))


def _read_suwalki(bundle, nodes, layout, assets, scripts):
    externals = layout.externals
    if len(externals) < 5 or (externals[0].path, externals[4].path) != (_SCRIPT, _ASSET):
        raise ValueError('Unverified Suwalki water externals')
    _verify_water_script(scripts, 'Suwalki')
    objects = layout.objects
    _owner(objects, 3, 'Water_System', 333, require_active=True)
    _translation(objects, 333, 3, 0, 0, scale=(0.0010000000474974513, 1, 0.0010000000474974513))
    _owner(objects, 25, 'Suwalki 012', 456)
    root_pos = _translation(objects, 456, 25, 0, 0)
    surfaces = []
    for (surface_name, surface_owner, component_id, surface_transform, component_hash,
         mesh_name, mesh_owner, renderer_id, filter_id, mesh_transform, mesh_id, vertex_count,
         triangle_count, mesh_hash, stream_hash) in _SUWALKI:
        _owner(objects, surface_owner, surface_name, surface_transform, component_id, require_active=True)
        _translation(objects, surface_transform, surface_owner, 333, 100)
        data = _object(objects, component_id, 'MonoBehaviour').get_raw_data()
        _verify_surface(data, component_hash, surface_owner, renderer_id)

        # DrawWaterSurface (0x56288D4, 0x5628921, 0x5628982) uses sharedMesh and
        # the MeshRenderer owner's localToWorldMatrix, not the WaterSurface owner's TRS.
        # The draw loop does not gate on the renderer's enabled/active state.
        _owner(objects, mesh_owner, mesh_name, renderer_id, filter_id, mesh_transform)
        renderer = _object(objects, renderer_id, 'MeshRenderer').parse_as_object()
        mesh_filter = _object(objects, filter_id, 'MeshFilter').parse_as_object()
        if (_pointer(renderer.m_GameObject) != (0, mesh_owner)
                or _pointer(mesh_filter.m_GameObject) != (0, mesh_owner)
                or _pointer(mesh_filter.m_Mesh) != (5, mesh_id)):
            raise ValueError(f'Unverified water renderer/mesh link {renderer_id}')
        local_pos = _translation(objects, mesh_transform, mesh_owner, 456, 100)
        world_translation = tuple(a + b for a, b in zip(root_pos, local_pos, strict=True))
        mesh = _read_streamed_mesh(bundle, nodes, _object(assets.objects, mesh_id, 'Mesh'), mesh_hash, stream_hash)
        surfaces.append(_water_draw_input(mesh, surface_name, renderer_id, mesh_id, world_translation,
                                          vertex_count, triangle_count))
    return tuple(surfaces)


_RIVER_ASSET = 'sharedassets21.assets'
_RIVER_WORLD_BOUNDS = (
    (-31346.3359375, 38976.9765625), (98.0, 98.0), (-20596.91015625, 38645.9296875),
)


@dataclass(frozen=True, slots=True)
class RiverWaterDiagnostic:
    """Static serialized facts only; renderer_enabled is not HDRP water visibility."""

    draw_input: WaterDrawInput
    renderer_enabled: bool
    world_bounds: tuple[tuple[float, float], ...]  # Unity X, Y, Z before shaders


def _read_river_diagnostic(bundle, nodes, layout, assets, scripts):
    externals = layout.externals
    if len(externals) < 3 or (externals[0].path, externals[2].path) != (_SCRIPT, _RIVER_ASSET):
        raise ValueError('Unverified River water externals')
    _verify_water_script(scripts, 'River')
    objects = layout.objects

    _owner(objects, 13, 'Water_System', 291, require_active=True)
    _translation(objects, 291, 13, 0, 0, scale=(0.0010000000474974513, 1, 0.0010000000474974513))
    _owner(objects, 15, 'Water_River', 293, 1133, require_active=True)
    _translation(objects, 293, 15, 291, 100)
    _verify_surface(_object(objects, 1133, 'MonoBehaviour').get_raw_data(),
                    '17b0b309daca27e7f2c7362909d67ec6e883fbbe699448f444b880f1ba392109', 15, 584)

    # The custom water draw follows the referenced renderer and its sibling filter,
    # not the component's scaled parent or the NAV/constrain meshes.
    _owner(objects, 236, 'River_006', 498, require_active=True)
    root_pos = _translation(objects, 498, 236, 0, 0)
    _owner(objects, 86, 'water_0_bakedClone', 316, 584, 798, require_active=True)
    renderer = _object(objects, 584, 'MeshRenderer').parse_as_object()
    mesh_filter = _object(objects, 798, 'MeshFilter').parse_as_object()
    if (_pointer(renderer.m_GameObject) != (0, 86) or _pointer(mesh_filter.m_GameObject) != (0, 86)
            or _pointer(mesh_filter.m_Mesh) != (3, 100) or renderer.m_Enabled):
        raise ValueError('Unverified River water renderer/mesh link or renderer state')
    local_pos = _translation(objects, 316, 86, 498, 100)
    world_translation = tuple(a + b for a, b in zip(root_pos, local_pos, strict=True))

    mesh = _read_streamed_mesh(
        bundle, nodes, _object(assets.objects, 100, 'Mesh'),
        'ea10678ad1bca507edf56c97adfd19b58546aee2dfd804857d8a4d38152a5abb',
        'dbe5ff8adb32731c1770372a455ca6d0ebc4df255f4fb60c3871239dd3ccb4df',
    )
    draw = _water_draw_input(mesh, 'Water_River', 584, 100, world_translation, 14322, 4774)
    bounds = tuple((min(axis), max(axis)) for axis in zip(*draw.pre_shader_world_vertices))
    if bounds != _RIVER_WORLD_BOUNDS:
        raise ValueError('Unverified River water pre-shader bounds')
    return RiverWaterDiagnostic(draw, renderer.m_Enabled, bounds)


def read_stock_river_water_diagnostic() -> RiverWaterDiagnostic | None:
    """Read River's verified nominal draw input, separate from the production reader.

    Missing installation returns None; asset mismatches raise. The disabled ordinary
    renderer is still referenced by the enabled WaterSurface. Neither the flag nor
    this geometry proves final HDRP visibility, displacement, or the waterline.
    """
    return _read_stock_water('level21', _RIVER_ASSET, _read_river_diagnostic)


def read_stock_water_draw_inputs(scene: str | None) -> tuple[WaterDrawInput, ...]:
    """Read stock Suwalki inputs only. Missing installation is empty; mismatches raise.

    The draw placement is not a waterline or visibility result. No shader flattening,
    displacement, terrain clipping, replay centering or substitute geometry is applied.
    """
    if (scene or '').casefold() != 'suwalki':
        return ()
    return _read_stock_water('level23', _ASSET, _read_suwalki) or ()


def _read_stock_water(level, asset, read):
    from badata.catalog.ba_icons import _addressables
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    root = _addressables(None)
    if root is None:
        return None
    path = root.parents[1] / 'data.unity3d'
    if not path.is_file():
        return None
    bundle = Bundle(path)
    with bundle.file:
        nodes = {node['name']: node for node in bundle.nodes}
        env = Environment()

        def load(name):
            return SerializedFile(EndianBinaryReader(NodeStream(bundle, nodes[name])), env, name)

        return read(bundle, nodes, load(level), load(asset), load(_SCRIPT))
