"""Offline geometry for verified replay building instances.

No decision about runtime damage state or mesh visibility is made here.
"""
from collections import Counter
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from os import environ
from hashlib import sha256
from math import hypot, isfinite
from struct import error as StructError, pack, unpack_from
from types import MappingProxyType, SimpleNamespace

from badata.catalog.ba_icons import _addressables
from badata.replay.replay_building_manifests import ADDITIONAL_BUILDING_MAPS, ADDITIONAL_BUILDING_PREFABS
from badata.replay.replay_building_map import _bank_transforms, _building_id, _read_placements, _remnant_slot_ids, _scene_banks
from badata.replay.replay_unit_mesh import UnitMesh, _convert, merge_unit_meshes


@dataclass(frozen=True, slots=True)
class BuildingPreviewMesh(UnitMesh):
    draw_mesh: UnitMesh | None


@dataclass(frozen=True, slots=True)
class MergedBuildingMesh(BuildingPreviewMesh):
    """Scene-bank ID to (first triangle, count) spans for each index buffer."""

    pick_ranges: Mapping[int, tuple[tuple[int, int], ...]]
    draw_ranges: Mapping[int, tuple[tuple[int, int], ...]]


class _IntactSceneInstances(tuple):
    """Unchanged draw rows with exact, scene-bank-derived placement metadata."""

    def __new__(cls, rows, garrison_placements):
        result = super().__new__(cls, rows)
        result.garrison_placements = garrison_placements
        return result

_ROOTS = {False: 2912149221373074007, True: -1156272465978444556}
_RENDERERS = {
    False: (6774566707657071191, 2256007423740172887),
    True: (5553704373159539956, 7719079769334428916, -814852717341690636,
           7537720966977041652, 3860300331367871732),
}


def _verify_preview_refs(objects, intact, damaged_id, *, slot=2):
    initializers = [objects[p.component.path_id] for p in intact.m_Component
                    if p.component.type.name == 'MonoBehaviour' and not p.component.file_id]
    initializer = next((obj for obj in initializers
                        if unpack_from('<iq', obj.get_raw_data(), 16) == (1, -2309987005828486782)), None)
    slots = _remnant_slot_ids(initializer, objects) if initializer is not None else None
    if not slots or not 0 <= slot < len(slots) or slots[slot] != damaged_id:
        raise ValueError(f'Unverified D{slot + 1} slot for building preview')


def _lod0_refs(root, *, root_lod=0, direct_child=None):
    pending, visited, refs = [(root, 0)], set(), []
    while pending:
        go, depth = pending.pop()
        if not go.m_IsActive:
            continue
        for item in go.m_Component:
            ptr = item.component
            if ptr.file_id:
                raise ValueError('External building preview component')
            if ptr.type.name == 'Transform':
                if ptr.path_id in visited:
                    raise ValueError('Repeated building preview transform')
                visited.add(ptr.path_id)
                for child in ptr.read().m_Children:
                    if child.file_id or not child.path_id:
                        raise ValueError('Unverified building preview child')
                    pending.append((child.read().m_GameObject.read(), depth + 1))
            elif ptr.type.name == 'MeshRenderer' and direct_child is not None:
                renderer = ptr.read()
                owner = renderer.m_GameObject
                if (depth != 1 or go.m_Name != direct_child or not renderer.m_Enabled
                        or owner.file_id or owner.path_id != go.object_reader.path_id):
                    raise ValueError('Unverified non-LOD building child')
                refs.append(ptr.path_id)
            elif ptr.type.name == 'LODGroup':
                if direct_child is not None:
                    raise ValueError('Unexpected LODGroup in non-LOD building')
                lods = ptr.read().m_LODs
                level = root_lod if go is root else 0
                if level >= len(lods):
                    raise ValueError('Missing building preview LOD')
                for item in lods[level].renderers:
                    renderer = item.renderer
                    if renderer.file_id or not renderer.path_id:
                        raise ValueError('Unverified building preview LOD0')
                    obj = renderer.read()
                    if obj.m_Enabled and obj.m_GameObject.read().m_IsActive:
                        refs.append(renderer.path_id)
    return tuple(refs)


def _verify_lod0(root, expected, *, root_lod=0):
    if sorted(_lod0_refs(root, root_lod=root_lod)) != sorted(expected):
        raise ValueError(f'Unverified building preview LOD{root_lod} renderers')


def _trs(values):
    p, (a, b, c, d), s = values[:3], values[3:7], values[7:]
    length = hypot(a, b, c, d)
    if not length or not all(isfinite(v) for v in values) or not all(v != 0 for v in s):
        raise ValueError(f'Unsupported building preview transform: {tuple(values)}')
    a, b, c, d = (v / length for v in (a, b, c, d))
    return p, s, (
        (1 - 2*(b*b+c*c), 2*(a*b-c*d), 2*(a*c+b*d)),
        (2*(a*b+c*d), 1 - 2*(a*a+c*c), 2*(b*c-a*d)),
        (2*(a*c-b*d), 2*(b*c+a*d), 1 - 2*(a*a+b*b)),
    )


def _place(vector, transforms, *, normal=False, center=4500):
    x, y, z = vector
    for (px, py, pz), (sx, sy, sz), (a, b, c) in transforms:
        if normal:
            x, y, z = x / sx, y / sy, z / sz
            px = py = pz = 0.0
        else:
            x, y, z = x * sx, y * sy, z * sz
        x, y, z = (sum((a[0]*x, a[1]*y, a[2]*z)) + px,
                   sum((b[0]*x, b[1]*y, b[2]*z)) + py,
                   sum((c[0]*x, c[1]*y, c[2]*z)) + pz)
    vector = (x, y, z)
    if normal:
        length = hypot(*vector)
        return tuple(v / length for v in vector) if length else vector
    x, y, z = vector
    return x - center, y, z - center  # _convert reflects Z and reverses winding.


def read_city_panel_preview(*, damaged):
    """Return world-placed geometry for the manual intact/D3 comparison."""
    return _read_preview(-866053524, 'cityb_panel_2', _ROOTS[damaged],
                         'CityB_Panel_2_D3' if damaged else 'CityB_Panel_2',
                         _RENDERERS[damaged], intact_id=_ROOTS[False] if damaged else None)


def read_city_panel_d3_instance():
    """Return (building ID, local mesh, Qt pose) for the verified D3 preview.

    The root pose is the original scene-bank placement, not a simulated fall pose.
    """
    building_id = -866053524
    rows = _read_previews(((building_id, 'cityb_panel_2', _ROOTS[True], 'CityB_Panel_2_D3',
                            _RENDERERS[True], _ROOTS[False]),), shared_instances=True)
    if rows is None:
        return None
    [row] = rows
    return building_id, *row


def read_city_panel_d2_instances():
    """Load the exact D2 slot once for the three verified sample placements."""
    ids = (-878501333, -873968269, -861621827)
    refs = (-8101057596391731524, -4183959391500808516, 7265102729813446332,
            -8361517470623379780, -4433024665327415620, -1440505668420743492,
            7722391350148222652)
    rows = _read_previews(((ids, 'cityb_panel_2', -1396529311153172804,
                            'CityB_Panel_2_D2', refs, _ROOTS[False]),),
                          shared_instances=True, remnant_slot=1)
    return None if rows is None else tuple((key, *row) for key, row in zip(ids, rows, strict=True))


def read_city_panel_1_d2_instance():
    """Load the verified D2 preview for the ordinary Panel_1 placement."""
    key = -866892430
    refs = (8086037067685726411, -427967226742404917, -8188525350533429045,
            -1935022313454073653, 8619743632903932107, -6942307653868025653)
    rows = _read_previews(((key, 'cityb_panel_1', 4191041019370113227,
                            'CityB_Panel_1_D2', refs, 1660126945099282514),),
                          shared_instances=True, remnant_slot=1)
    if rows is None:
        return None
    [row] = rows
    return key, *row


def read_cyrillic_panel_remnant_instance(*, slot):
    """Keep the Cyrillic-prefixed prefab distinct from the ordinary Panel_1."""
    key, pid, refs = {
        1: (-880703074, -2699485150419593617,
            (3116946719798875759, 8525211792358463087, -2031609555453127057,
             -8811368758425266577, -1133473897214290321, 790302876975978095)),
        2: (-818744125, 2919680123656445547,
            (7997954681284501099, -1867307570123596181, 3532278352997097067,
             -8357311819193082261, 8225836531715448427, -2219917390829019541)),
    }[slot]
    rows = _read_previews(((key, '\u0421cityb_panel_1', pid, f'\u0421CityB_Panel_1_D{slot + 1}',
                            refs, -3731783368955502925),),
                          shared_instances=True, remnant_slot=slot)
    if rows is None:
        return None
    [row] = rows
    return key, *row


def read_construction_2_preview(*, damaged):
    """Load the intact or D3 mesh at the verified sample construction site."""
    key = -972037169
    intact = -2006222388907485137
    pid, name, refs = ((5341628420979865979, 'Building_construction_2D3', (-952867995370800773,))
                       if damaged else (intact, 'Building_construction_2',
                                        (3272477040521697327, -2837689226733561809)))
    rows = _read_previews(((key, 'building_construction_2', pid, name, refs, intact if damaged else None),),
                          shared_instances=True)
    if rows is None:
        return None
    [row] = rows
    return key, *row


def read_air_control_tower_preview():
    """Preview the authored tower at its scene-bank pose; no damage state inferred."""
    return _read_previews(((-500708743, 'air_control_tower_2', -1183769064254047132,
                            'Air_Control_Tower_2', (-8574869351988036508,), None),),
                          authored_draw=True, merged_ranges=True)


def _decode_mesh(bundle, nodes, obj):
    from UnityPy.helpers.MeshHelper import MeshHandler
    from badata.resources.unity_bundle import NodeStream

    mesh = obj.parse_as_object()
    stream = mesh.m_StreamData
    if stream and stream.size:
        reader = NodeStream(bundle, nodes[stream.path.rsplit('/', 1)[-1]])
        reader.seek(stream.offset)
        raw = reader.read(stream.size)
        if len(raw) != stream.size:
            raise EOFError('Truncated building preview vertices')
        mesh.m_VertexData.m_DataSize, mesh.m_StreamData = raw, None
    handler = MeshHandler(mesh)
    handler.process()
    return handler


def _component(go, kind):
    return next(p.component for p in go.m_Component if p.component.type.name == kind)


def _relative_transforms(go, root_id):
    pointer = _component(go, 'Transform')
    transforms, visited = [], set()
    while True:
        if pointer.file_id or not pointer.path_id or pointer.path_id in visited:
            raise ValueError('Unverified building preview hierarchy')
        if pointer.path_id == root_id:
            return tuple(transforms)
        visited.add(pointer.path_id)
        t = pointer.read()
        if not t.m_GameObject.read().m_IsActive:
            raise ValueError('Inactive building preview object')
        p, q, s = t.m_LocalPosition, t.m_LocalRotation, t.m_LocalScale
        transforms.append(_trs((p.x, p.y, p.z, q.x, q.y, q.z, q.w, s.x, s.y, s.z)))
        pointer = t.m_Father


def _placed_mesh(handler, transforms, *, center=4500):
    mirrored = sum(axis < 0 for _, scale, _ in transforms for axis in scale) % 2

    def triangles():
        for submesh in handler.get_triangles():
            yield ((a, c, b) for a, b, c in submesh) if mirrored else submesh

    return _convert(SimpleNamespace(
        m_Vertices=[_place(p, transforms, center=center) for p in handler.m_Vertices],
        m_Normals=[_place(n[:3], transforms, normal=True) for n in handler.m_Normals],
        get_triangles=triangles,
    ))


_FARM_LOD0 = (
    (None, 'farm_barno_l', 6781951655916946864, 'Farm_BarnO_L', (-7706460788210186832,), None),
    (None, 'farm_barno_t', 5974800910760852538, 'Farm_BarnO_T', (-8851955435012965318,), None),
    (None, 'farm_barno_u', 2501128453000906245, 'Farm_BarnO_U', (7603795794186847749,), None),
    (None, 'farm_barnn_u', -7492123201276546054, 'Farm_BarnN_U', (1532414173849318394,), None),
)
# Renderer, owner GameObject, and mesh for the same four prefab roots (Steam build 27085931).
_FARM_LOD1 = {
    'farm_barno_l': (7279455266076837296, -1618571780416649808, 5902482114617784100),
    'farm_barno_t': (-1433847154351752134, 2892979156203715642, -37890102166374620),
    'farm_barno_u': (424357892539205125, -5549331645271587323, 3430015252183430948),
    'farm_barnn_u': (-3417393941114457094, -1711592023834889222, -4551112627760023772),
}


def read_suwalki_farm_layer():
    """Prefer the four verified same-prefab LOD1s; keep the original layer on failure."""
    specs = tuple((*row[:4], (_FARM_LOD1[row[1]][0],), row[5]) for row in _FARM_LOD0)
    try:
        layer = _read_previews(specs, root_lod=1, premerge_draw=True, merged_ranges=True,
                               mesh_bindings={key: {renderer: mesh} for key, (renderer, _, mesh) in _FARM_LOD1.items()},
                               renderer_owners={renderer: owner for renderer, owner, _ in _FARM_LOD1.values()})
        if layer is not None:
            return layer
    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
            TypeError, OverflowError, EOFError, StructError, StopIteration):
        pass  # Retry the original verified LOD0 path; its failures reach the caller.
    return _read_previews(_FARM_LOD0, premerge_draw=True, merged_ranges=True)


def read_suwalki_large_barn_layer():
    """Use the authored root LOD1, not the LOD2 impostor or a substitute mesh."""
    return _read_previews(((None, 'farm_barnn', 3472676842803615755, 'Farm_BarnN',
                            (4843588680678889483, -2930011311198840821), None),), root_lod=1, premerge_draw=True, merged_ranges=True)


def read_suwalki_service_building_layer():
    """Load verified airport and industrial LOD0 geometry as a static layer."""
    return _read_previews((
        (None, 'air_warehouse', 9090011854241295418, 'Air_Warehouse', (582960903379250234,), None),
        (None, 'oil_hangar_1', 3578209797194144311, 'Oil_Hangar_1', (-306058811550770633,), None),
        (None, 'oil_hangar_2', -4581139119883140482, 'Oil_Hangar_2', (458882318860173950,), None),
        (None, 'material', -2174860518154471401, 'Material', (-2383174610071881705,), None),
        (None, 'station', -8178916088168041678, 'station', (3809961522549437234,), None),
        (None, 'elevator', -6262545857102154700, 'Elevator', (3936458739322647604,), None),
        (None, 'cementfactorynew', -2836196394576620652, 'CementFactoryNew', (-5654837830822243436,), None),
        (None, 'elevator_tower', 2719049953086933722, 'Elevator_Tower', (2653783993620630234,), None),
    ), authored_draw=True, merged_ranges=True)


def read_suwalki_commercial_layer():
    """Use authored LOD0 meshes for the verified commercial placements."""
    return _read_previews((
        (None, 'comm_depo_2line', -8694624025139070652, 'comm_depo_2line', (-1650556080964814524,), None),
        (None, 'comm_mallparking_6565', 6224233291542572393, 'comm_mallparking_6565', (-400102672173879959,), None),
        (None, 'comm_megamall_6565', -5398569094060823941, 'comm_megamall_6565', (2460744060476009083,), None),
        (None, 'office', -4344995306349847266, 'Office', (374626394786766110,), None),
    ), authored_draw=True, merged_ranges=True)


def _read_preview(building_id, bank_name, prefab_id, prefab_name, renderers, *, intact_id=None):
    return _read_previews(((building_id, bank_name, prefab_id, prefab_name, renderers, intact_id),))


def read_suwalki_brick_instances():
    """Return shared root-local LOD1 meshes and original placement poses in Qt coordinates."""
    return _read_previews((
        (None, 'cityb_brick_1', -9222795943306342087, 'CityB_Brick_1', (-2436750434238475975, -2837389158719631047), None),
        (None, 'cityb_brick_2', 6085708044681298171, 'CityB_Brick_2', (822316028923429115, -1702838040517328645), None),
        (None, 'cityb_brick_3', -4977983828507268159, 'CityB_Brick_3', (-6569603546766283839, 6297721274910141377), None),
    ), root_lod=1, shared_instances=True)


def read_suwalki_panel_instances():
    """Return the authored intact LOD1 panel buildings; damage is not applied here."""
    return _read_previews((
        (None, 'cityb_panel_1', 1660126945099282514, 'CityB_Panel_1', (3153055955445708882, -674160330972563374), None),
        (None, 'cityb_panel_2', 2912149221373074007, 'CityB_Panel_2', (4686337724157352535, -2444793820238751145), None),
        (None, 'cityb_panel_3', 3500691966612049602, 'CityB_Panel_3', (7520851120095661762, 2783785154315128514), None),
        (None, '\u0421cityb_panel_1', -3731783368955502925, '\u0421CityB_Panel_1',
         (8248954245949447859, -6045541080886059341), None),
    ), root_lod=1, shared_instances=True)


def read_suwalki_vapp_instances():
    """Load the two authored VApp LOD1 meshes and their scene-bank placements."""
    return _read_previews((
        (None, 'vapp_01', -6986448690695309710, 'VApp_01', (1349031882866685554, 1482767601524536946), None),
        (None, 'vapp_02', 796384743640962851, 'VApp_02', (4782865413277325091, -6571538354967177437), None),
    ), root_lod=1, shared_instances=True)


def read_suwalki_voo_instances():
    """Load the two authored VOO LOD1 meshes and their scene-bank placements."""
    return _read_previews((
        (None, 'voo_01', -189573645895909603, 'VOO_01', (-6092413931238375651, -7851760901872861411), None),
        (None, 'voo_02', 5977799763830119520, 'VOO_02', (-2538718477198222240, -325005120808084384), None),
    ), root_lod=1, shared_instances=True)


def read_suwalki_vbig_instances():
    """Load the three authored intact VBig LOD1 meshes and their scene-bank placements."""
    return _read_previews((
        (None, 'vbig_01', 5410986525713545158, 'VBig_01', (7158759688715483078, 4011538930827114438), None),
        (None, 'vbig_02', -860892262463667877, 'VBig_02', (2735207081952248155, -7100577552118087333), None),
        (None, 'vbig_03', -3912107205799209910, 'VBig_03', (-9189838624496839606, 327845154234143818), None),
    ), root_lod=1, shared_instances=True)


def read_suwalki_commercial_hub_instances():
    """Load the three authored commercial hub LOD1 meshes and placements."""
    return _read_previews((
        (None, 'comm_hub1_3055', 1989986804238094732, 'comm_hub1_3055',
         (815060110732988812, 1143880349538554252), None),
        (None, 'comm_hub2_3060', -6626489645083792253, 'comm_hub2_3060',
         (1587582214086651011, 3169753078590598275), None),
        (None, 'comm_hub3_3055', 2276970883730940945, 'comm_hub3_3055',
         (40030415893472273, -5748930851589741551), None),
    ), root_lod=1, shared_instances=True)


def read_suwalki_additional_building_instances():
    """Load authored intact meshes for three of the remaining Suwalki prefabs."""
    return _read_previews((
        (None, 'farm_admin', 6474498808463951597, 'Farm_Admin',
         (-6351218349344356627, -4276741673621584147), None),
        (None, 'comm_storage_2035', 578876820735477576, 'comm_storage_2035',
         (103230375159482184, -3456448153862322360), None),
        (None, '\u0421cityb_panel_2', 2711783519647713375, '\u0421CityB_Panel_2',
         (4211991273109080159, 35033358600915039), None),
    ), root_lod=1, shared_instances=True)


def read_suwalki_remaining_building_instances():
    """Load the remaining intact LOD1 buildings, excluding the existing D3 site."""
    placements = _read_placements('Suwalki')
    if not placements:
        return None
    construction = tuple(key for key, (_, name, _) in sorted(placements.items())
                         if name == 'building_construction_2' and key != -972037169)
    return _read_previews((
        (None, 'building_construction_1', 7864652462442385514, 'Building_construction_1',
         (-6946149970564444054, -3992100680281452438), None),
        (construction, 'building_construction_2', -2006222388907485137, 'Building_construction_2',
         (-4933406291188656081, -2900682102995429329), None),
        (None, 'comm_mall2_5565', -5488203534758712508, 'comm_mall2_5565', (-5529684505169827004,), None),
        (None, 'domna', 2834546612685571129, 'Domna', (2578513674485957689,), None),
        (None, 'elevator_block', 997611311117887855, 'Elevator_Block', (6513469543627876719,), None),
        (None, 'foundry', -1235094178011480946, 'Foundry', (1486492509402037390,), None),
        (None, 'high_powerplant', 4329423053883898486, 'High_Powerplant', (4576420855293934198,), None),
        (None, 'low_powerplant', 1997254570404425229, 'Low_Powerplant', (-3056296771360313843,), None),
        (None, 'temple', 6700230417433978631, 'temple', (5014343018743949063,), None),
        (None, 'warehouse', -105258185759414671, 'Warehouse', (3332061694629750385,), None),
        (None, 'workshop', -8187633835240225336, 'Workshop', (1236614100614481352,), None),
    ), root_lod=1, shared_instances=True)


def _instance_pose(pose):
    x, y, z, a, b, c, d, sx, sy, sz = pose
    _trs(pose)  # Validate before handing the pose to the renderer.
    if (sx, sy, sz) != (1, 1, 1):
        raise ValueError('Unverified shared brick scale')
    length = hypot(a, b, c, d)
    return (x-4500, y, 4500-z), (d/length, -a/length, -b/length, c/length), (sx, sy, sz)


_FRONTIERS_INTACT = (
        ('cityb_brick_1', -9222795943306342087, 'CityB_Brick_1', (-2436750434238475975, -2837389158719631047)),
        ('comm_hub1_3055', 1989986804238094732, 'comm_hub1_3055', (815060110732988812, 1143880349538554252)),
        ('comm_hub2_3060', -6626489645083792253, 'comm_hub2_3060', (1587582214086651011, 3169753078590598275)),
        ('comm_hub3_3055', 2276970883730940945, 'comm_hub3_3055', (40030415893472273, -5748930851589741551)),
        ('comm_storage_2035', 578876820735477576, 'comm_storage_2035', (103230375159482184, -3456448153862322360)),
        ('farm_admin', 6474498808463951597, 'Farm_Admin', (-6351218349344356627, -4276741673621584147)),
        ('farm_barnn', 3472676842803615755, 'Farm_BarnN', (4843588680678889483, -2930011311198840821)),
        ('farm_barnn_u', -7492123201276546054, 'Farm_BarnN_U', (-3417393941114457094,)),
        ('farm_barno_l', 6781951655916946864, 'Farm_BarnO_L', (7279455266076837296,)),
        ('farm_barno_t', 5974800910760852538, 'Farm_BarnO_T', (-1433847154351752134,)),
        ('farm_barno_u', 2501128453000906245, 'Farm_BarnO_U', (424357892539205125,)),
        ('station', -8178916088168041678, 'station', (-4482025037600378062,)),
        ('temple', 6700230417433978631, 'temple', (5014343018743949063,)),
        ('vapp_01', -6986448690695309710, 'VApp_01', (1349031882866685554, 1482767601524536946)),
        ('vapp_02', 796384743640962851, 'VApp_02', (4782865413277325091, -6571538354967177437)),
        ('vbig_01', 5410986525713545158, 'VBig_01', (7158759688715483078, 4011538930827114438)),
        ('vbig_02', -860892262463667877, 'VBig_02', (2735207081952248155, -7100577552118087333)),
        ('vbig_03', -3912107205799209910, 'VBig_03', (-9189838624496839606, 327845154234143818)),
        ('voo_01', -189573645895909603, 'VOO_01', (-6092413931238375651, -7851760901872861411)),
        ('voo_02', 5977799763830119520, 'VOO_02', (-2538718477198222240, -325005120808084384)),
    )


def read_frontiers_building_instances(ground):
    return _read_intact_scene_instances('frontiers', ground, _FRONTIERS_INTACT, expected_count=721)


_DAM_INTACT = _FRONTIERS_INTACT + (
    ('cementfactorynew', -2836196394576620652, 'CementFactoryNew', (4289198726475109268,)),
    ('cityb_brick_2', 6085708044681298171, 'CityB_Brick_2', (822316028923429115, -1702838040517328645)),
    ('cityb_brick_3', -4977983828507268159, 'CityB_Brick_3', (-6569603546766283839, 6297721274910141377)),
    ('cityb_panel_1', 1660126945099282514, 'CityB_Panel_1', (3153055955445708882, -674160330972563374)),
    ('cityb_panel_2', 2912149221373074007, 'CityB_Panel_2', (4686337724157352535, -2444793820238751145)),
    ('cityb_panel_3', 3500691966612049602, 'CityB_Panel_3', (7520851120095661762, 2783785154315128514)),
    ('comm_depo_2line', -8694624025139070652, 'comm_depo_2line', (-1650556080964814524,)),
    ('comm_depo_3line', -8298166180801481403, 'comm_depo_3line', (7030078700254852421,)),
    ('comm_mall1_50100', 2705495864854249193, 'comm_mall1_50100', (5857127404161793769,)),
    ('comm_mall2_5565', -5488203534758712508, 'comm_mall2_5565', (-5529684505169827004,)),
    ('comm_mallparking_6565', 6224233291542572393, 'comm_mallparking_6565', (-8486827449744478871,)),
    ('comm_megamall_6565', -5398569094060823941, 'comm_megamall_6565', (-5649894066052781445,)),
    ('domna', 2834546612685571129, 'Domna', (2578513674485957689,)),
    ('elevator', -6262545857102154700, 'Elevator', (-7310905897941208012,)),
    ('elevator_block', 997611311117887855, 'Elevator_Block', (6513469543627876719,)),
    ('foundry', -1235094178011480946, 'Foundry', (1486492509402037390,)),
    ('high_powerplant', 4329423053883898486, 'High_Powerplant', (4576420855293934198,)),
    ('low_powerplant', 1997254570404425229, 'Low_Powerplant', (-3056296771360313843,)),
    ('material', -2174860518154471401, 'Material', (-1243066975839750121,)),
    ('office', -4344995306349847266, 'Office', (-7765971306322977506,)),
    ('warehouse', -105258185759414671, 'Warehouse', (3332061694629750385,)),
    ('workshop', -8187633835240225336, 'Workshop', (1236614100614481352,)),
    ('\u0421cityb_panel_1', -3731783368955502925, '\u0421CityB_Panel_1', (8248954245949447859, -6045541080886059341)),
    ('\u0421cityb_panel_2', 2711783519647713375, '\u0421CityB_Panel_2', (4211991273109080159, 35033358600915039)),
)


def read_dam_building_instances(ground):
    return _read_intact_scene_instances('dam', ground, _DAM_INTACT, expected_count=4213)


_AIRBASE_INTACT = tuple(spec for spec in _DAM_INTACT if spec[0] not in ('comm_depo_2line', 'comm_depo_3line')) + (
    ('air_76', -1215157504198848832, 'Air_76', (3714041242559237824,)),
    ('air_admin', -6312349789306978736, 'Air_Admin', (4425023379810582096,)),
    ('air_big_hangar_1', 2381602132417028437, 'Air_Big_Hangar_1', (6253022778747494741,)),
    ('air_big_hangar_2', -2200682438613422983, 'Air_Big_Hangar_2', (6976378586605005945,)),
    ('air_control_tower_1', 4450844250989537882, 'Air_Control_Tower_1', (5935566868072507994,)),
    ('air_control_tower_2', -1183769064254047132, 'Air_Control_Tower_2', (2757986846046190692,)),
    ('air_m_hangar_1', 4435958014991839814, 'Air_M_Hangar_1', (3539535382151475782,)),
    ('air_terminal_1', -5460906435396848841, 'Air_Terminal_1', (-5988933458037918921,)),
    ('air_warehouse', 9090011854241295418, 'Air_Warehouse', (-7042142220797973446,)),
    ('barrak', 925198737514405034, 'Barrak', (-9203283492803339094,)),
    ('barraklong', -4204203062747483159, 'BarrakLong', (-2680841574779145239,)),
    ('building_construction_1', 7864652462442385514, 'Building_construction_1', (-6946149970564444054, -3992100680281452438)),
    ('building_construction_2', -2006222388907485137, 'Building_construction_2', (-4933406291188656081, -2900682102995429329)),
    ('bunker', -2113093798231407788, 'Bunker', (-5832188487065599148,)),
    ('elevator_tower', 2719049953086933722, 'Elevator_Tower', (-5540902099851015462,)),
    ('hangar', -3290624229220138949, 'Hangar', (-4387283800867389381,)),
)


def read_airbase_building_instances(ground):
    return _read_intact_scene_instances('airbase', ground, _AIRBASE_INTACT, expected_count=3253)


_RUDA_OMIT = frozenset((
    'air_76', 'air_big_hangar_1', 'air_control_tower_1', 'air_m_hangar_1', 'air_terminal_1',
    'bunker', 'cementfactorynew', 'comm_mall1_50100', 'comm_mall2_5565', 'domna', 'elevator',
    'elevator_block', 'elevator_tower', 'foundry', 'high_powerplant', 'low_powerplant', 'material',
    'warehouse', 'workshop',
))
_RUDA_INTACT = tuple(spec for spec in _AIRBASE_INTACT if spec[0] not in _RUDA_OMIT) + (
    ('air_130', 2469020077663068747, 'Air_130', (-4661752232501829045,)),
    ('air_17', 4336083291294284099, 'Air_17', (-5093418430877648573,)),
)


def read_ruda_building_instances(ground):
    return _read_intact_scene_instances('ruda', ground, _RUDA_INTACT, expected_count=861)


_IGNALINA_INTACT = tuple(spec for spec in _DAM_INTACT if spec[0] != 'comm_mallparking_6565'
                         and spec[0] != 'comm_megamall_6565') + (
    ('elevator_tower', 2719049953086933722, 'Elevator_Tower', (-5540902099851015462,)),
    ('npp', -5094126975678923914, 'NPP', (-4289586539665474698,)),
    ('npp_hangar', 7270312892861756989, 'NPP_Hangar', (6230469737443735101,)),
    ('oil_factory_2', 6964506865681330311, 'Oil_Factory_2', (-6931201876468273017,)),
)


def read_ignalina_powerplant_building_instances(ground):
    return _read_intact_scene_instances('ignalina powerplant', ground, _IGNALINA_INTACT, expected_count=919)


_KALININGRAD_INTACT = _DAM_INTACT + (
    *tuple(spec for spec in _AIRBASE_INTACT if spec[0] in (
        'building_construction_1', 'building_construction_2', 'elevator_tower',
    )),
    *tuple(spec for spec in _IGNALINA_INTACT if spec[0] == 'oil_factory_2'),
    ('dom_sovetov', -1952013226168457416, 'Dom_Sovetov', (4642096779971946296,)),
    ('kathedral', -2065162811280297358, 'Kathedral', (5036381844664840818,)),
    ('oil_factory_1', -4493801268859601790, 'Oil_Factory_1', (-660974882596881278,)),
    ('oil_factory_3', -716983875394609807, 'Oil_Factory_3', (-6340640033509745295,)),
    ('oil_hangar_1', 3578209797194144311, 'Oil_Hangar_1', (-6558947175491151305,)),
    ('oil_hangar_2', -4581139119883140482, 'Oil_Hangar_2', (-9212991916003933570,)),
    ('oil_reftower', -3892457163653194095, 'Oil_RefTower', (-501712449960354159,)),
    ('ship_1', -8291204357816029300, 'Ship_1', (7601694693539147660,)),
    ('ship_2', 2089269706272857606, 'Ship_2', (-294222708414030330,)),
    ('ship_3', 7204618749035879845, 'Ship_3', (3009878979676085669,)),
    ('stadium_kaliningrad_part0', -5791890245485086509, 'Stadium_Kaliningrad_Part0', (-7963098885240932141,)),
    ('stadium_kaliningrad_part1', 8870702272155722813, 'Stadium_Kaliningrad_Part1', (-2323584301022927811,)),
)
_KALININGRAD_LOD0 = frozenset(('stadium_kaliningrad_part0', 'stadium_kaliningrad_part1'))


def read_kaliningrad_building_instances(ground):
    return _read_intact_scene_instances('kaliningrad', ground, _KALININGRAD_INTACT,
                                        expected_count=4668, lod0_keys=_KALININGRAD_LOD0)


_NARVA_OMIT = frozenset((
    'comm_depo_3line', 'dom_sovetov', 'kathedral', 'oil_factory_1', 'oil_factory_3',
    'oil_hangar_1', 'oil_reftower', 'ship_1', 'ship_2', 'ship_3',
    'stadium_kaliningrad_part0', 'stadium_kaliningrad_part1',
))
_NARVA_SPECIAL = (
    ('tower_ivangorod', 978404936267172394, 'Tower_Ivangorod', (8605010762307504682,)),
    ('tower_roof_ivangorod', -8413414897365785385, 'Tower_Roof_Ivangorod', (-6118155658395097897,)),
    ('\u0421astle_narva', -166351506626345994, '\u0421astle_Narva', (-8052324731198405642,)),
)
_NARVA_INTACT = (
    *(spec for spec in _KALININGRAD_INTACT if spec[0] not in _NARVA_OMIT),
    *(spec for spec in _AIRBASE_INTACT if spec[0] in ('barrak', 'barraklong', 'hangar')),
    *_NARVA_SPECIAL,
)


def read_narva_building_instances(ground):
    return _read_intact_scene_instances('narva', ground, _NARVA_INTACT, expected_count=2147,
                                        lod0_keys=frozenset(spec[0] for spec in _NARVA_SPECIAL))


_OIL_UNGROUPED = {
    'stadiumoil_0': ('part0', 6931428180413234731, 'StadiumOil_0', (-2276427542989783509,)),
    'stadiumoil_1': ('part1', 1204269999487007785, 'StadiumOil_1', (-2963439157881848791,)),
    'stadiumoil_2': ('part2', 1145207819261246552, 'StadiumOil_2', (6631811397147425880,)),
}
_OIL_OMIT = frozenset((
    'building_construction_1', 'dom_sovetov', 'elevator', 'elevator_block', 'kathedral',
    'ship_2', 'ship_3', 'stadium_kaliningrad_part0', 'stadium_kaliningrad_part1',
))
_OIL_INTACT = (
    *(spec for spec in _KALININGRAD_INTACT if spec[0] not in _OIL_OMIT),
    ('oil_bfactory', 1587453412643435923, 'Oil_BFactory', (1968734758978909587,)),
    *((key, *value[1:]) for key, value in _OIL_UNGROUPED.items()),
)


def read_oil_refinery_building_instances(ground):
    return _read_intact_scene_instances('oil refinery', ground, _OIL_INTACT, expected_count=2669,
                                        direct_children={key: value[0] for key, value in _OIL_UNGROUPED.items()})


def read_additional_building_instances(scene, ground):
    """Return (intact instances, outside count) for the pinned additional maps.

    Ground must contain only the viewport's loaded terrain meshes, in the
    usual 4500-centered Qt coordinates. Keep original poses, including tilt.
    """
    key = (scene or '').casefold()
    manifest = ADDITIONAL_BUILDING_MAPS.get(key)
    if manifest is None:
        return (), 0
    expected_count, bank_digest = manifest
    return _read_intact_scene_instances(key, ground, expected_count=expected_count, bank_digest=bank_digest)


def _verify_direct_renderer(root, expected, child_name):
    # These prefabs have no LODGroup; require the exact enabled renderer on
    # the authored immediate child, not a guessed renderer from the bundle.
    if not root.m_IsActive or _lod0_refs(root, direct_child=child_name) != expected:
        raise ValueError('Unverified non-LOD building renderer')


def _read_intact_scene_instances(scene, ground, specs=(), *, expected_count, lod0_keys=(), direct_children=None,
                                 bank_digest=None):
    root = _addressables(None)
    if root is None:
        return (), 0
    raw_banks = dict(_scene_banks(root.parents[1] / 'data.unity3d', scene))
    options = {}
    if bank_digest is not None:
        digest = sha256()
        for name, raw in sorted(raw_banks.items()):
            digest.update(name.encode('utf-8') + b'\0' + pack('<I', len(raw)))
            digest.update(raw)
        if digest.hexdigest() != bank_digest:
            raise ValueError(f'Unverified {scene} building bank data')
        specs = []
        mesh_bindings = {}
        for name in sorted(raw_banks):
            prefab_id, prefab_name, bindings = ADDITIONAL_BUILDING_PREFABS[name]
            specs.append((name, prefab_id, prefab_name, tuple(renderer for renderer, _ in bindings)))
            mesh_bindings[name] = dict(bindings)
        options['mesh_bindings'] = mesh_bindings
    def identified(raw):
        for pose in _bank_transforms(raw):
            try:
                uid, _ = _building_id(pose)
            except ValueError:
                uid = None  # Preserve drawable placements whose exact ID cannot be derived.
            yield uid, pose

    banks = {name: tuple(identified(raw)) for name, raw in raw_banks.items()}
    id_counts = Counter(uid for rows in banks.values() for uid, _ in rows if uid is not None)
    if banks.keys() != {row[0] for row in specs} or sum(map(len, banks.values())) != expected_count:
        raise ValueError(f'Unverified {scene} building banks')
    placements, skipped = {}, 0
    anchors = {}
    bounds = tuple(layer[2] for layer in ground)
    for name, entries in banks.items():
        if len({pose for _, pose in entries}) != len(entries):
            raise ValueError(f'Duplicate {scene} placement: {name}')
        for uid, pose in entries:
            if id_counts[uid] == 1:
                anchors[uid] = pose[:3]
            (x, _, z), _, _ = _instance_pose(pose)
            if any(lo[0] <= x <= hi[0] and lo[2] <= z <= hi[2] for lo, hi in bounds):
                placements[len(placements)] = uid if id_counts[uid] == 1 else None, name, pose
            else:
                skipped += 1
    active = {row[1] for row in placements.values()}
    previews = ((None, *spec, None) for spec in specs if spec[0] in active)
    if lod0_keys:
        options['lod0_keys'] = lod0_keys
    if direct_children:
        options['direct_children'] = direct_children
    building_rows = {}
    instances = _read_previews(previews, root_lod=1, shared_instances=True, placements=placements,
                               building_rows=building_rows, **options) or ()
    return _IntactSceneInstances(instances, (building_rows, anchors)), skipped


_PREVIEW_READ = ContextVar('_PREVIEW_READ', default=None)


@contextmanager
def building_preview_read():
    """Reuse parsed stock metadata only within one synchronous replay load."""
    with ExitStack() as stack:
        token = _PREVIEW_READ.set((stack, {}))
        try:
            yield
        finally:
            _PREVIEW_READ.reset(token)


@contextmanager
def _preview_assets(path):
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    def open_assets(stack):
        bundle = Bundle(path)
        stack.enter_context(bundle.file)
        node = bundle.nodes[0]
        nodes = {n['name']: n for n in bundle.nodes}
        assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), node['name'])
        return bundle, nodes, assets

    scope = _PREVIEW_READ.get()
    if scope is None:
        with ExitStack() as stack:
            yield open_assets(stack)
    else:
        stack, opened = scope
        stamp = path.stat()
        key = path, stamp.st_dev, stamp.st_ino, stamp.st_size, stamp.st_mtime_ns, stamp.st_ctime_ns
        if key not in opened:
            with ExitStack() as pending:
                opened[key] = open_assets(pending)
                stack.enter_context(pending.pop_all())
        yield opened[key]


def _simplified_handler(handler):
    from badata.replay.replay_building_low_poly import simplify_building_mesh

    original = _placed_mesh(handler, (), center=0)
    draw = simplify_building_mesh(original)
    if draw is original:
        return None
    import numpy as np

    if draw.vertices is not original.vertices:
        return None  # Draw indices must address the unchanged source vertex stream.
    triangles = np.frombuffer(draw.indices, dtype='<u4').reshape(-1, 3)
    return draw.indices, triangles[:, [0, 2, 1]].tobytes()


def _placed_building_draw(candidate, original, transforms):
    if candidate is None:
        return original
    indices, mirrored = candidate
    winding = sum(axis < 0 for _, scale, _ in transforms for axis in scale) % 2
    return UnitMesh(original.vertices, mirrored if winding else indices, original.bounds)


_AUTHORED_DRAW_LODS = {
    # Exact LOD0 mesh, LOD1 renderer and mesh; audited against stock silhouettes.
    'air_control_tower_2': (5541784335252217010, 2757986846046190692, -311586053474657102),
    'air_warehouse': (-2996595612998280014, -7042142220797973446, -7672191357661258574),
    'oil_hangar_1': (-7317565307752988322, -6558947175491151305, -2206096515080109730),
    'oil_hangar_2': (-6321555180048531106, -9212991916003933570, -7662939348060192418),
    'material': (4717902248188174532, -1243066975839750121, -1067320393975930684),
    'station': (2715696284180999929, -4482025037600378062, -6041540956162822407),
    'elevator': (-797720818607726396, -7310905897941208012, -5395098804247666492),
    'cementfactorynew': (6260611258398118534, 4289198726475109268, -425241137529974138),
    'elevator_tower': (312212319633511046, -5540902099851015462, 6040315456887886470),
    'comm_mallparking_6565': (-5791285450989919796, -8486827449744478871, -3799245610120273460),
    'comm_megamall_6565': (4900305776944154473, -5649894066052781445, 4074838540537038697),
    'office': (3363988559112167620, -7765971306322977506, 3053144819863576772),
}


def _authored_draw_source(bundle, nodes, assets, root, root_id, key, source_id):
    spec = _AUTHORED_DRAW_LODS.get(key)
    if spec is None or spec[0] != source_id:
        return None
    _, renderer_id, mesh_id = spec
    try:
        _verify_lod0(root, (renderer_id,), root_lod=1)
        obj = assets.objects[renderer_id]
        if obj.type.name != 'MeshRenderer':
            return None
        renderer = obj.parse_as_object()
        if renderer.m_GameObject.file_id:
            return None
        go = renderer.m_GameObject.read()
        mesh_filter = _component(go, 'MeshFilter')
        ptr = mesh_filter.read().m_Mesh
        if mesh_filter.file_id or ptr.file_id or ptr.path_id != mesh_id or ptr.type.name != 'Mesh':
            return None
        source = _decode_mesh(bundle, nodes, assets.objects[mesh_id])
        return source, _relative_transforms(go, root_id)
    except (OSError, ValueError, LookupError, AttributeError, RuntimeError, TypeError, EOFError, StructError):
        return None


def _merged_triangle_ranges(building_ids, parts):
    ranges = {}
    offset = 0
    for uid, part in zip(building_ids, parts, strict=True):
        # The merge concatenates each part's uint32 triangle indices in order.
        count = len(part.indices) // 12
        if uid is not None and count:
            spans = ranges.setdefault(uid, [])
            if spans and sum(spans[-1]) == offset:
                first, previous = spans[-1]
                spans[-1] = (first, previous + count)
            else:
                spans.append((offset, count))
        offset += count
    return MappingProxyType({uid: tuple(spans) for uid, spans in ranges.items()})


def _read_previews(specs, *, root_lod=0, shared_instances=False, remnant_slot=2, placements=None,
                   lod0_keys=(), direct_children=None, mesh_bindings=None, renderer_owners=None,
                   premerge_draw=False, authored_draw=False, building_rows=None, merged_ranges=False):
    root = _addressables(None)
    paths = list((root / 'PC').glob('mapresources_assets_all_*.bundle')) if root else []
    if placements is None:
        placements = _read_placements('Suwalki') if paths else {}
    if len(paths) != 1 or not placements:
        return None
    low_poly = environ.get('BADATA_REPLAY_BUILDING_LOW_POLY', '1') == '1'
    premerge_draw = premerge_draw and low_poly
    authored_draw = authored_draw and low_poly and not shared_instances and root_lod == 0
    with _preview_assets(paths[0]) as (bundle, nodes, assets):
        parts = []
        part_ids = []
        draw_parts = []
        instances = []
        decoded, reduced = {}, {}
        changed = False
        for building_id, bank_name, prefab_id, prefab_name, renderers, intact_id in specs:
            if building_id is None:
                keys = tuple(key for key, row in sorted(placements.items()) if row[1] == bank_name)
            else:
                keys = building_id if isinstance(building_id, tuple) else (building_id,)
            rows = tuple(placements[key] for key in keys)
            if not rows or any(name != bank_name for _, name, _ in rows):
                raise ValueError(f'Unverified building preview placement: {bank_name}')
            placement_transforms = tuple(_trs(pose) for _, _, pose in rows)
            if intact_id is not None:
                intact = assets.objects[intact_id].parse_as_object()
                _verify_preview_refs(assets.objects, intact, prefab_id, slot=remnant_slot)
            root_go = assets.objects[prefab_id].parse_as_object()
            if root_go.m_Name != prefab_name:
                raise ValueError(f'Unverified building preview prefab: {prefab_name}')
            if direct_children and bank_name in direct_children:
                _verify_direct_renderer(root_go, renderers, direct_children[bank_name])
            else:
                _verify_lod0(root_go, renderers, root_lod=0 if bank_name in lod0_keys else root_lod)
            root_id = _component(root_go, 'Transform').path_id
            local_parts = []
            for renderer_id in renderers:
                renderer = assets.objects[renderer_id].parse_as_object()
                go = renderer.m_GameObject.read()
                if not renderer.m_Enabled:
                    raise ValueError('Disabled building preview renderer')
                relative = _relative_transforms(go, root_id)
                mesh_filter = _component(go, 'MeshFilter')
                ptr = mesh_filter.read().m_Mesh
                if ptr.file_id:
                    raise ValueError('Unexpected external building preview mesh')
                if renderer_owners is not None and (
                    renderer.m_GameObject.file_id or renderer.m_GameObject.path_id != renderer_owners[renderer_id]
                ):
                    raise ValueError(f'Unverified building renderer owner: {bank_name}')
                if mesh_bindings is not None and (
                    assets.objects[renderer_id].type.name != 'MeshRenderer'
                    or renderer.m_GameObject.file_id or mesh_filter.file_id
                    or ptr.path_id != mesh_bindings[bank_name][renderer_id] or ptr.type.name != 'Mesh'
                ):
                    raise ValueError(f'Unverified building mesh binding: {bank_name}')
                if ptr.path_id not in decoded:
                    decoded[ptr.path_id] = _decode_mesh(bundle, nodes, assets.objects[ptr.path_id])
                if shared_instances:
                    local_parts.append(_placed_mesh(decoded[ptr.path_id], relative, center=0))
                else:
                    source = decoded[ptr.path_id]
                    if premerge_draw and ptr.path_id not in reduced:
                        reduced[ptr.path_id] = _simplified_handler(source)
                    candidate = reduced.get(ptr.path_id)
                    authored = (_authored_draw_source(bundle, nodes, assets, root_go, root_id, bank_name, ptr.path_id)
                                if authored_draw else None)
                    for uid, placement in zip(keys, placement_transforms, strict=True):
                        transforms = (*relative, placement)
                        original = _placed_mesh(source, transforms)
                        parts.append(original)
                        if merged_ranges:
                            part_ids.append(uid)
                        if premerge_draw or authored_draw:
                            draw = _placed_building_draw(candidate, original, transforms)
                            if authored is not None:
                                try:
                                    alternate = _placed_mesh(authored[0], (*authored[1], placement))
                                    if 0 < len(alternate.indices) < len(draw.indices):
                                        draw = alternate
                                except (ValueError, TypeError, AttributeError, ArithmeticError, StructError):
                                    pass
                            draw_parts.append(draw)
                            changed |= draw is not original
            if shared_instances:
                mesh = merge_unit_meshes(local_parts)
                for uid, _, pose in rows:
                    if building_rows is not None and uid is not None:
                        building_rows[uid] = len(instances)
                    instances.append((mesh, *_instance_pose(pose)))
    if shared_instances:
        return tuple(instances)
    original = merge_unit_meshes(parts)
    final_draw = None
    if changed:
        if all(part.vertices is draw_part.vertices for part, draw_part in zip(parts, draw_parts)):
            # Keep one packed vertex buffer for both layers when only topology changed.
            from array import array

            indices = array('I')
            offset = 0
            for part in draw_parts:
                indices.extend(index + offset for index in memoryview(part.indices).cast('I'))
                offset += len(part.vertices) // 24
            draw = UnitMesh(original.vertices, indices.tobytes(), original.bounds)
        else:
            draw = merge_unit_meshes(draw_parts)
        if len(draw.indices) < len(original.indices) and (authored_draw or draw.bounds == original.bounds):
            # Pick metadata stays on LOD0; draw bounds describe the actual draw mesh.
            final_draw = draw
    if merged_ranges:
        pick_ranges = _merged_triangle_ranges(part_ids, parts)
        draw_ranges = _merged_triangle_ranges(part_ids, draw_parts) if final_draw is not None else pick_ranges
        return MergedBuildingMesh(original.vertices, original.indices, original.bounds,
                                  final_draw, pick_ranges, draw_ranges)
    if final_draw is not None:
        return BuildingPreviewMesh(original.vertices, original.indices, original.bounds, final_draw)
    return original
