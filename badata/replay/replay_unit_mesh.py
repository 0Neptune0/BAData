"""Verified static body meshes from the local stock unit bundles."""
from array import array
from dataclasses import dataclass
from math import cos, isfinite, sin
from types import SimpleNamespace
from struct import Struct, error as StructError
from sys import byteorder

from badata.catalog.ba_icons import _addressables


_BASE = 'units_assets_all_0b3f2674b82c04fa7872a761bd2142f4.bundle'
_DLC = 'dlc_3_defenceforce_assets_assets_all_b33f29305dadf99b93b3a323e519d84c.bundle'
# Build 27085931: resolved from exact stock prefabs to verified static body meshes.
_BODIES = {
    unit: (bundle, mesh)
    for bundle, models in (
        (_BASE, {
            210: -2275700679901000776, 235: 8895521098955509231, 208: 3893169468094872362,
            92: -2300591346927307275, 217: -628513394501864195, 212: 7969072277733567762,
            425: -3088380640520635976, 1: 8787608783214577669, 211: 4376629481850886707,
            226: -794067092869634440, 232: -8955623551740748751, 254: -6118410284563312502,
            4: 3744797112905397944, 476: 9115842220795028909, 458: 8089726467353136533,
            230: 7521896528199356959, 466: -3097249215443152193, 13: 5714496037314200600,
            255: 3782893503584947213, 238: -2803783190619669856, 237: -2401314008406421588,
            31: 721249622958096784, 455: -206618079589170792, 228: 7918247419564114299,
            221: 3863237876978238039, 78: -3839614835502194519, 391: -2948584188263732203,
            180: -5754556443758717776, 41: -4153981693043069038, 2: -3661087855717895431,
            49: 3402430473266622165,  # US_m1288_base/Chassis/Base, LOD0; turret excluded.
            48: -5453806488378060466, 34: -9057702678625148518, 154: -8237602733121962312,
            392: -6416228486444668389, 164: -4763893593654849902, 453: -310854925437480110,
            189: 2044352298505606476, 185: 4531061575759838391, 82: 7292718986693075963,
            54: -3631467352600879543, 245: -1247860210314650795, 191: -8186599091378010536,
            243: -8179780264458711237, 16: -8727459045483851830, 26: 7161466692438528409,
            246: -7930847745183122219, 14: 4835639433465104267, 27: -1392231593051111485,
            183: -1822937999938184700, 390: 8251813028349108523, 163: -6561985159992927130,
            251: -6561985159992927130, 448: -6561985159992927130, 241: -8252568349837482887,
            22: -4341488514988521579, 20: -7433709919835041005,
            311: 6346602308612686492, 306: 3292566092423148038, 301: -6193017678938114618,
            377: -1697282661522706807, 298: 3115831294290790326, 297: -2129356546691128154,
            395: -1872126035675805108, 271: 791137977049445362, 268: -3219332695580877573,
            80: 5856155112562044465,
            # Exact LOD0 airframes; omit animated doors, payloads and crew.
            264: -7254727441008001561, 294: 1402401395395063267, 319: 2532897612895504317,
            # US_MH6 and US_AH6 share the exact LOD0 Chassis, not variant attachments.
            79: -1880198147108953047, 106: -1880198147108953047,
            8: 4390120619868490510, 270: 8892551591170059046, 364: -769595199000995974,
            259: -4525329469265460379,
            379: (677641779940591052, 2838483329010402764),
            160: -756934529782458126, 288: 6957137349780003256, 289: 3895486708240762479,
        }),
        (_DLC, {
            635: 7168296940306731237, 95: -1130874591309013471, 12: 8143208296963645418,
            97: -5552993584967163888, 227: 6476660503286614555, 627: -4977751294217705140,
            602: -1583820983599089987, 615: -4733770798349798623, 195: 7574736655023235467,
            224: -1767011996210551449, 194: 3042420159132025233, 96: 1471589607544353902,
            628: -1050644154664745708, 105: -3759728748024806638, 257: -4395043463066906180,
            315: 5058246343574242479, 143: -2621351631824295280,
            258: -4439175527702762125,
            331: (-4825159744349436468, 2838483329010402764, 314800863249270220),
        }),
    )
    for unit, mesh in models.items()
}


@dataclass(frozen=True, slots=True)
class UnitMesh:
    vertices: bytes  # XYZ + normal, float32; right-handed, Z reflected from Unity.
    indices: bytes  # Uint32 triangle indices.
    bounds: tuple[tuple[float, float, float], tuple[float, float, float]]


# LOD2 of the same stock prefab and Chassis skin as LOD0; not cross-unit substitutes.
_LOW_LOD_BODIES = {
    297: (-8375538453536958942, (1026, 709)),  # Aircraft/US_F22
    270: (9220327917299612228, (2778, 1902)),  # Aircraft/US_AH64E; body bone only
}

# Composite meshes: verified rigid body bone and resulting vertex/triangle counts.
_RIGID_BODIES = {
    4390120619868490510: (0, (18856, 17905)),
    8892551591170059046: (0, (18528, 17799)),
    9220327917299612228: (0, _LOW_LOD_BODIES[270][1]),
    -769595199000995974: (1, (6689, 5756)),
    # Ka-226T: checked root-space body skin transform, X rotation and Y translation.
    -4439175527702762125: (0, (7329, 6763), -7.54979013e-8, 0.018143892288209007),
    # CV-22: single UInt32 bone index per vertex, no separate weights.
    -4525329469265460379: (0, (17112, 17809), -4.33126203e-7, 1.86264515e-7, 100.0, True),
    # Tu-142's two LOD0 body pieces share the same root-space skin transform.
    677641779940591052: (0, (2627, 3476), 5.20113231e-7, 4.95419904e-7, 1.0, True),
    2838483329010402764: (0, (13566, 15084), 5.20113231e-7, 4.95419904e-7, 1.0, True),
    # Tu-95's shell and closed wheel use the same root-space transform as body_main.
    # AnimationHub hides the open wheel and keeps this closed LOD0 mesh.
    -4825159744349436468: (0, (1646, 2163), 5.20113231e-7, 4.95419904e-7, 1.0, True),
    314800863249270220: (0, (1512, 1352), 5.20113231e-7, 4.95419904e-7, 1.0, True),
    -756934529782458126: (0, (9917, 9774), 0.0, 0.0, 1.0, True),
    6957137349780003256: (0, (9737, 9619), 0.0, 0.0, 1.0, True),
    3895486708240762479: (0, (12608, 11125), -7.54979013e-8),
    # The two LMTV chassis are at rest in root space to within a few micrometers.
    -3704575565602742155: (1, (33274, 24653), -1.62920671e-7, 0.0, 1.0, True),
    1302534070075131859: (1, (30105, 22521), -1.62920671e-7),
}


def _rigid_body(mesh, bone, expected, angle_x=0.0, offset_y=0.0, scale=1.0, single_index=False):
    points, normals = mesh.m_Vertices, mesh.m_Normals
    joints, weights = mesh.m_BoneIndices, mesh.m_BoneWeights
    if not points or not joints or not normals or len(points) != len(joints) or len(points) != len(normals):
        raise ValueError('Incomplete rigid body skin data')
    if single_index:
        if weights is not None or any(len(row) != 1 for row in joints):
            raise ValueError('Unverified single-index skin layout')
        body = [row[0] == bone for row in joints]
    else:
        if not weights or len(points) != len(weights):
            raise ValueError('Incomplete rigid body skin weights')
        body = [{j for j, w in zip(row, wts) if w > 0} == {bone} for row, wts in zip(joints, weights)]
    remap, triangles = {}, []
    for submesh in mesh.get_triangles():
        for tri in submesh:
            if not all(0 <= i < len(points) for i in tri):
                raise ValueError('Rigid body triangle index outside vertices')
            if all(body[i] for i in tri):
                triangles.append(tuple(remap.setdefault(i, len(remap)) for i in tri))
    if (len(remap), len(triangles)) != expected:
        raise ValueError('Unverified rigid body subset')
    points = [points[i] for i in remap]
    normals = [normals[i] for i in remap]
    if angle_x or offset_y or scale != 1.0:
        c, s = cos(angle_x), sin(angle_x)
        points = [(scale*x, scale*(c*y - s*z) + offset_y, scale*(s*y + c*z)) for x, y, z in points]
        normals = [(x, c*y - s*z, s*y + c*z) for x, y, z in normals]
    return _convert(SimpleNamespace(m_Vertices=points, m_Normals=normals,
                                    get_triangles=lambda: (triangles,)))


# Qt geometry stores IEEE 754 single-precision components.
_FLOAT32_MAX = float.fromhex('0x1.fffffep127')


def _convert(mesh):
    vertices, indices = array('f'), array('I')
    points, normals = mesh.m_Vertices, mesh.m_Normals
    if not points or not normals or len(normals) != len(points):
        raise ValueError('Unit mesh has no complete vertex normals')
    count = len(points)
    for (x, y, z), (nx, ny, nz) in zip(points, normals):
        if not (abs(x) <= _FLOAT32_MAX and abs(y) <= _FLOAT32_MAX and abs(z) <= _FLOAT32_MAX
                and abs(nx) <= _FLOAT32_MAX and abs(ny) <= _FLOAT32_MAX and abs(nz) <= _FLOAT32_MAX):
            raise ValueError('Nonfinite or out-of-range float32 unit geometry')
        vertices.extend((x, y, -z, nx, ny, -nz))
    for submesh in mesh.get_triangles():
        for a, b, c in submesh:
            if not (0 <= a < count and 0 <= b < count and 0 <= c < count):
                raise ValueError('Unit triangle index outside vertices')
            indices.extend((a, c, b))
    if not indices:
        raise ValueError('Unit mesh has no triangles')
    bounds = tuple(tuple(limit(vertices[axis::6]) for axis in range(3)) for limit in (min, max))
    return UnitMesh(vertices.tobytes(), indices.tobytes(), bounds)


def merge_unit_meshes(parts):
    """Combine body pieces already expressed in the same unit-local frame."""
    parts = tuple(parts)
    if not parts:
        raise ValueError('No unit mesh pieces to combine')
    offset = 0
    indices = array('I')
    for part in parts:
        indices.extend(index + offset for index in memoryview(part.indices).cast('I'))
        offset += len(part.vertices) // 24
    vertices = b''.join(part.vertices for part in parts)
    bounds = tuple(tuple(extreme(part.bounds[side][axis] for part in parts) for axis in range(3))
                   for side, extreme in enumerate((min, max)))
    return UnitMesh(vertices, indices.tobytes(), bounds)


_CACHE_HEADER = Struct('<II6f')
_CACHE_LIMIT = 16 << 20


def _read_cached_mesh(payload, expected):
    if payload is None or not _CACHE_HEADER.size <= len(payload) <= _CACHE_LIMIT:
        return None
    n, t, *bounds = _CACHE_HEADER.unpack_from(payload)
    split = _CACHE_HEADER.size + n * 24
    if not n or not t or len(payload) != split + t * 12 or (expected is not None and (n, t) != expected):
        return None
    vertices, indices = payload[_CACHE_HEADER.size:split], payload[split:]
    v = memoryview(vertices).cast('f')
    if not all(map(isfinite, v)) or max(memoryview(indices).cast('I')) >= n:
        return None
    box = tuple(tuple(limit(v[axis::6]) for axis in range(3)) for limit in (min, max))
    if (*box[0], *box[1]) != tuple(bounds):
        return None
    return UnitMesh(vertices, indices, box)


def _encode_cached_mesh(mesh):
    size = _CACHE_HEADER.size + len(mesh.vertices) + len(mesh.indices)
    if size > _CACHE_LIMIT:
        return None
    header = _CACHE_HEADER.pack(len(mesh.vertices) // 24, len(mesh.indices) // 12,
                                *mesh.bounds[0], *mesh.bounds[1])
    return b''.join((header, mesh.vertices, mesh.indices))


def _rest_mesh_handler(bundle, source):
    from UnityPy.helpers.MeshHelper import MeshHandler
    from badata.resources.unity_bundle import NodeStream

    stream = source.m_StreamData
    if stream and stream.size:
        name = stream.path.rsplit('/', 1)[-1]
        node, = (node for node in bundle.nodes if node['name'] == name)
        reader = NodeStream(bundle, node)
        reader.seek(stream.offset)
        raw = reader.read(stream.size)
        if len(raw) != stream.size:
            raise EOFError('Truncated mounted mesh vertex stream')
        source.m_VertexData.m_DataSize, source.m_StreamData = raw, None
    return MeshHandler(source)


def read_stock_unit_meshes(model_keys, *, stock_tables=None, on_error=None, prefer_low_lod=False,
                          cancelled=None, audit=None, artwork_model_keys=None):
    """Load fixed stock geometry by unit ID, with pinned same-unit fallbacks."""
    requests = {key for key in model_keys if type(key) is int}
    result = {}
    if stock_tables is not None and requests:
        from badata.replay.replay_stock_prefab_mesh import read_stock_prefab_meshes

        result = read_stock_prefab_meshes(requests, stock_tables, on_error=on_error,
                                          cancelled=cancelled, audit=audit)
    requests.difference_update(result)
    if artwork_model_keys and requests:
        from badata.replay.replay_stock_prefab_mesh import read_pinned_stock_artwork

        result.update(read_pinned_stock_artwork(requests, artwork_model_keys, on_error=on_error,
                                               cancelled=cancelled, audit=audit))
        requests.difference_update(result)
    grouped = {}
    for unit_id in sorted(requests & _BODIES.keys()):
        filename, mesh = _BODIES[unit_id]
        grouped.setdefault(filename, []).append((unit_id, mesh if isinstance(mesh, tuple) else (mesh,)))
    for key, mesh in ((389, -3704575565602742155), (393, 1302534070075131859)):
        if key in requests:
            grouped.setdefault(_BASE, []).append((key, (mesh,)))
    if not grouped:
        return result
    root = _addressables(None)
    if root is None:
        if on_error is not None:
            on_error('Stock unit asset directory not found')
        return result
    from UnityPy import Environment, __version__ as unitypy_version
    from UnityPy.files import SerializedFile
    from UnityPy.helpers.MeshHelper import MeshHandler
    from UnityPy.helpers.ResourceReader import get_resource_data
    try:
        from badata.replay.replay_asset_cache import asset_cache_key, read_asset_cache, write_asset_cache
    except ImportError:
        asset_cache_key = None
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    for filename, models in grouped.items():
        if cancelled is not None and cancelled():
            return result
        path = root / 'PC' / filename
        if not path.is_file():
            if on_error is not None:
                on_error(f'{filename}：缺少本机原版单位资源包。')
            continue
        errors = (OSError, ValueError, RuntimeError, LookupError, AttributeError, TypeError, EOFError, StructError)
        try:
            bundle = Bundle(path)
            try:
                node, = (n for n in bundle.nodes if n['name'].startswith('CAB-') and '.' not in n['name'])
                assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), node['name'])
                converted = {}
                typetrees = {}

                def load_mesh(mesh_id, expected=None):
                    if mesh_id not in converted:
                        try:
                            obj = assets.objects[mesh_id]
                            if obj.type.name != 'Mesh':
                                raise ValueError('Verified unit asset is not a Mesh')
                            source = obj.parse_as_object()
                            rigid = _RIGID_BODIES.get(mesh_id)
                            cache_key = None
                            if byteorder == 'little' and asset_cache_key is not None:
                                # Hash the exact mesh record and its referenced vertex bytes,
                                # never bundle filenames, mtimes or asset IDs alone.
                                try:
                                    parts = [obj.get_raw_data()]
                                    stream = source.m_StreamData
                                    if stream is not None and stream.path:
                                        data = get_resource_data(stream.path, obj.assets_file,
                                                                 stream.offset, stream.size)
                                        parts.append(data)
                                        source.m_VertexData.m_DataSize = data
                                        source.m_StreamData = None
                                    schema = id(obj.serialized_type)
                                    if schema not in typetrees:
                                        typetrees[schema] = obj.dump_typetree_structure()
                                    cache_key = asset_cache_key('stock-unit-mesh', parts, {
                                        'decoder': 1, 'unitypy': unitypy_version,
                                        'unity': tuple(obj.version), 'endian': obj.reader.endian,
                                        'typetree': typetrees[schema],
                                        'rigid': rigid, 'expected': expected,
                                    })
                                    body = _read_cached_mesh(read_asset_cache(cache_key, max_bytes=_CACHE_LIMIT), expected)
                                    if body is not None:
                                        converted[mesh_id] = body
                                        return body
                                except errors:
                                    cache_key = None
                            mesh = MeshHandler(source)
                            mesh.process()
                            body = _rigid_body(mesh, *rigid) if rigid else _convert(mesh)
                            if expected is not None and (len(body.vertices) // 24, len(body.indices) // 12) != expected:
                                raise ValueError('Unverified low LOD mesh dimensions')
                            converted[mesh_id] = body
                            if cache_key is not None and (cancelled is None or not cancelled()):
                                try:
                                    payload = _encode_cached_mesh(body)
                                    if payload is not None:
                                        write_asset_cache(cache_key, payload, max_bytes=_CACHE_LIMIT)
                                except errors:
                                    pass  # A cache failure must not change model availability.
                        except errors as exc:
                            if on_error is None and expected is None:
                                raise
                            converted[mesh_id] = None
                            if on_error is not None:
                                on_error(f'{filename} / Mesh {mesh_id}: {exc}')
                    return converted[mesh_id]

                for key, mesh_ids in models:
                    if cancelled is not None and cancelled():
                        return result
                    low = _LOW_LOD_BODIES.get(key) if prefer_low_lod else None
                    if low is not None:
                        body = load_mesh(*low)
                        if body is not None:
                            result[key] = body
                            if audit is not None:
                                audit(key, 'pinned-body-fallback', f'{filename}: low LOD')
                            continue
                    parts = [load_mesh(mesh_id) for mesh_id in mesh_ids]
                    if all(part is not None for part in parts):
                        try:
                            body = parts[0] if len(parts) == 1 else merge_unit_meshes(parts)
                            result[key] = body
                            if audit is not None:
                                audit(key, 'pinned-body-fallback', filename)
                        except InterruptedError:
                            raise
                        except errors as exc:
                            if on_error is None:
                                raise
                            on_error(f'{filename} / Model {key}: {exc}')
            finally:
                bundle.file.close()
        except InterruptedError:
            raise
        except errors as exc:
            if on_error is None:
                raise
            on_error(f'{filename}: {exc}')
    return result
