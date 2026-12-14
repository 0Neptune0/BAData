"""Read verified ground heightfields from the installed game, offline."""
from array import array
from bisect import bisect_right
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from math import isfinite
import os
from struct import Struct
import sys

from badata.replay.replay_asset_cache import asset_cache_key, read_asset_cache, write_asset_cache

from badata.catalog.ba_icons import _addressables


@dataclass(frozen=True, slots=True)
class TerrainTile:
    origin: tuple[float, float, float]
    spacing: tuple[float, float]
    side: int
    elevations: tuple[float, ...]  # World Y, row-major with X varying fastest.


def _sample_tile(heightmap, origin, stride=16):
    side = heightmap['m_Resolution']
    heights = heightmap['m_Heights']
    scale = tuple(heightmap['m_Scale'][axis] for axis in 'xyz')
    if side != 2049 or len(heights) != side * side or not all(isfinite(v) and v > 0 for v in scale):
        raise ValueError('Unverified terrain grid')
    if not all(isfinite(v) for v in origin) or stride <= 0 or (side - 1) % stride:
        raise ValueError('Invalid terrain origin or sampling stride')
    step_x, span_y, step_z = scale
    # 32766 matches the range and near-edge elevations of the stock ground tiles.
    # Keep original sample positions and tile overlaps rather than welding seams.
    elevations = tuple(origin[1] + heights[z * side + x] * span_y / 32766
                       for z in range(0, side, stride) for x in range(0, side, stride))
    return TerrainTile(origin, (step_x * stride, step_z * stride), (side - 1) // stride + 1, elevations)


def _origin(objects, terrain, *, collider=False):
    pointer = terrain['m_GameObject']
    if pointer['m_FileID'] != 0:
        raise ValueError('External terrain GameObject')
    go = objects[pointer['m_PathID']].parse_as_dict()
    if collider:
        # Central Village's ground is authored as collider-only tiles.
        if (not go['m_IsActive'] or not terrain['m_Enabled'] or go['m_Layer'] != 8
                or not go['m_Name'].startswith('tile_terrain_')
                or not go['m_Name'].endswith('_bakedClone')):
            raise ValueError('Unverified ground heightfield collider')
    # Other stock maps serialize the Terrain renderer components disabled;
    # draw intent, not their m_Enabled flag, identifies those ground tiles.
    elif not go['m_IsActive'] or not terrain['m_DrawHeightmap']:
        raise ValueError('Unverified ground heightmap visibility flags')
    transforms = [p['m_PathID'] for row in go['m_Component'] if (p := row['component'])['m_FileID'] == 0
                  and objects[p['m_PathID']].type.name == 'Transform']
    if len(transforms) != 1:
        raise ValueError('Missing or ambiguous terrain Transform')
    path_id = transforms[0]
    seen = set()
    origin = [0.0] * 3
    while path_id:
        if path_id in seen or len(seen) >= 32:
            raise ValueError('Invalid terrain Transform hierarchy')
        seen.add(path_id)
        transform = objects[path_id].parse_as_dict()
        rotation = transform['m_LocalRotation']
        if (tuple(rotation[axis] for axis in 'xyzw') != (0, 0, 0, 1)
                or tuple(transform['m_LocalScale'][axis] for axis in 'xyz') != (1, 1, 1)):
            raise ValueError('Unverified terrain rotation or scale')
        for i, axis in enumerate('xyz'):
            origin[i] += transform['m_LocalPosition'][axis]
        father = transform['m_Father']
        if father['m_FileID'] != 0:
            raise ValueError('External terrain Transform')
        path_id = father['m_PathID']
    return tuple(origin)


_TILE_HEADER = Struct('<5d')


def _source_stamp(file):
    info = os.fstat(file.fileno())
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _terrain_source_parts(bundle, nodes, names):
    # Hash every packed block intersecting each relevant node, including its
    # decompression descriptors; no metadata-only fingerprint or full bundle read.
    block_ids = set()
    for name in names:
        node = nodes[name]
        offset, size = node['offset'], node['size']
        if offset < 0 or size <= 0 or not bundle.starts:
            raise ValueError('Invalid terrain bundle node range')
        first = bisect_right(bundle.starts, offset) - 1
        last = bisect_right(bundle.starts, offset + size - 1) - 1
        if first < 0 or offset + size > bundle.starts[last] + bundle.blocks[last][2]:
            raise ValueError('Terrain bundle node exceeds block range')
        block_ids.update(range(first, last + 1))
    for i in sorted(block_ids):
        offset, packed, unpacked, flags = bundle.blocks[i]
        if packed <= 0 or offset < 0:
            raise ValueError('Invalid terrain bundle block')
        yield Struct('<QQQQQ').pack(i, bundle.starts[i], packed, unpacked, flags)
        bundle.file.seek(offset)
        while packed:
            count = min(packed, 1024 * 1024)
            block = bundle.file.read(count)
            if len(block) != count:
                raise EOFError('Truncated terrain bundle block')
            yield block
            packed -= count


def _encode_tiles(tiles):
    payload = bytearray()
    for tile in tiles:
        payload.extend(_TILE_HEADER.pack(*tile.origin, *tile.spacing))
        values = array('d', tile.elevations)
        if sys.byteorder != 'little':
            values.byteswap()
        payload.extend(values.tobytes())
    return bytes(payload)


def _decode_tiles(payload, side, tile_count):
    values_size = side * side * 8
    record_size = _TILE_HEADER.size + values_size
    if payload is None or len(payload) != tile_count * record_size:
        return None
    result = []
    for offset in range(0, len(payload), record_size):
        x, y, z, dx, dz = _TILE_HEADER.unpack_from(payload, offset)
        if (not all(isfinite(v) and abs(v) <= 1e7 for v in (x,y,z,dx,dz))
                or not 0 < dx <= 1e5 or not 0 < dz <= 1e5):
            return None
        heights = array('d')
        heights.frombytes(payload[offset + _TILE_HEADER.size: offset + record_size])
        if sys.byteorder != 'little':
            heights.byteswap()
        if not all(isfinite(v) and abs(v) <= 1e7 for v in heights):
            return None
        result.append(TerrainTile((x,y,z), (dx,dz), side, tuple(heights)))
    return tuple(result)


def read_stock_terrain(scene, *, stride=16):
    """Return verified stock heightfields; an optional stride supports offline comparison."""
    if type(stride) is not int or stride < 8 or 2048 % stride:
        raise ValueError('Terrain sampling stride must divide 2048 and be at least 8')
    layouts = {'suwalki': ('Suwalki', 23, 198, 9), 'airbase': ('Airbase', 6, 1766, 9),
               'airport': ('Airport', 7, 321, 9), 'ruda': ('Ruda', 22, 196, 9),
               'jelgava': ('Jelgava', 15, 206, 9), 'narva': ('Narva', 18, 405, 9),
               'dam': ('Dam', 12, 170, 6), 'baltiisk': ('Baltiisk', 8, 186, 9),
               'central village': ('Central Village', 9, 239, 9),
               'chernyakhovsk': ('Chernyakhovsk', 10, 259, 6),
               'coast': ('Coast', 11, 278, 6), 'frontiers': ('Frontiers', 13, 237, 9),
               'ignalina powerplant': ('Ignalina Powerplant', 14, 154, 6),
               'kaliningrad': ('Kaliningrad', 16, 153, 6), 'klaipeda': ('Klaipeda', 17, 160, 8),
               'oil refinery': ('Oil refinery', 19, 183, 9), 'parnu': ('Parnu', 20, 224, 8),
               'river': ('River', 21, 200, 9), 'tallinn harbour': ('Tallinn Harbour', 24, 253, 9),
               'kadaga military base': ('Kadaga Military Base', 25, 188, 9),
               'coal mountain': ('Coal Mountain', 26, 209, 9), 'daugavpils': ('Daugavpils', 27, 214, 9)}
    spec = layouts.get((scene or '').casefold())
    if spec is None:
        return ()
    name, level, first_tile, tile_count = spec
    collider = name == 'Central Village'
    component_type = 'TerrainCollider' if collider else 'Terrain'
    asset_name = f'sharedassets{level}.assets'
    root = _addressables(None)
    if root is None:
        return ()
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    bundle = Bundle(root.parents[1] / 'data.unity3d')
    try:
        env = Environment()
        nodes = {node['name']: node for node in bundle.nodes}

        def load(name):
            return SerializedFile(EndianBinaryReader(NodeStream(bundle, nodes[name])), env, name)

        cache_key = None
        side = 2048 // stride + 1
        max_bytes = tile_count * (_TILE_HEADER.size + side * side * 8)
        source_stamp = None
        try:
            source_stamp = _source_stamp(bundle.file)
            names = ('globalgamemanagers', f'level{level}', asset_name)
            cache_key = asset_cache_key('stock-terrain', _terrain_source_parts(bundle, nodes, names), {
                'decoder': 2 if collider else 1, 'stride': stride, 'layout': spec, 'unitypy': version('UnityPy'),
                'bundle': (bundle.format, bundle.engine),
                'nodes': [(n, nodes[n]['offset'], nodes[n]['size'], nodes[n]['flags']) for n in names],
            })
            cached = _decode_tiles(read_asset_cache(cache_key, max_bytes=max_bytes), side, tile_count)
            if cached is not None and source_stamp == _source_stamp(bundle.file):
                return cached
        except (OSError, ValueError, KeyError, EOFError, PackageNotFoundError):
            cache_key = None  # Fingerprinting is optional; keep the stock decoder.

        scenes = load('globalgamemanagers').objects[11].parse_as_dict()['scenes']
        if len(scenes) <= level or scenes[level] != f'Assets/Scenes/{name}.unity':
            raise ValueError(f'Unverified {name} scene layout')
        layout = load(f'level{level}')
        assets = load(asset_name)
        tiles = {}
        for obj in layout.objects.values():
            if obj.type.name != component_type:
                continue
            terrain = obj.parse_as_dict()
            data = terrain['m_TerrainData']
            key = data['m_PathID']
            if not first_tile <= key < first_tile + tile_count:
                continue  # The other layers are not verified ground tiles.
            external = data['m_FileID']
            if (not 0 < external <= len(layout.externals)
                    or layout.externals[external - 1].path != asset_name
                    or key in tiles or assets.objects[key].type.name != 'TerrainData'):
                raise ValueError(f'Unverified {name} terrain reference')
            tiles[key] = _sample_tile(assets.objects[key].parse_as_dict()['m_Heightmap'],
                                      _origin(layout.objects, terrain, collider=collider), stride=stride)
        if len(tiles) != tile_count:
            raise ValueError(f'Incomplete {name} ground tile set')
        result = tuple(tiles[key] for key in sorted(tiles))
        if cache_key is not None:
            try:
                if source_stamp == _source_stamp(bundle.file):
                    write_asset_cache(cache_key, _encode_tiles(result), max_bytes=max_bytes)
            except (OSError, ValueError):
                pass
        return result
    finally:
        bundle.file.close()
