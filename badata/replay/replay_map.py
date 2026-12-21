"""Load a registered stock minimap from the local game installation, if available."""
from contextlib import ExitStack
from dataclasses import dataclass
from math import isfinite
import re

from badata.catalog.ba_icons import _addressables


@dataclass(frozen=True, slots=True)
class ReplayMap:
    width: float
    depth: float
    pixels: bytes
    pixel_width: int
    pixel_height: int


def _is_full_texture_sprite(sprite, texture):
    """Only register sprites whose entire texture already matches the map UVs."""
    rd = sprite.m_RD
    if sprite.m_SpriteAtlas or rd.settingsRaw & 0x3d:  # packed bit or packing rotation
        return False
    if rd.textureRectOffset.x != 0 or rd.textureRectOffset.y != 0:
        return False
    expected = 0, 0, texture.m_Width, texture.m_Height
    return all((rect.x, rect.y, rect.width, rect.height) == expected
               for rect in (sprite.m_Rect, rd.textureRect))


# The three expansion maps keep the MapSettings object and the minimap sprite
# in different bundles. Resolve the exact external CAB and path ID in each pair.
_DLC = {
    'kadaga military base': ('dlc_2_baltic_assets_assets_all', 'mapsettings_assets_mapsettingskadagamilitarybase'),
    'coal mountain': ('dlc_3_defenceforce_assets_assets_all', 'defaultlocalgroup_assets_all'),
    'daugavpils': ('dlc_3_defenceforce_assets_assets_all', 'defaultlocalgroup_assets_all'),
}


def _bundles(directory, prefix):
    name = re.compile(rf'{re.escape(prefix)}_[0-9a-f]{{32}}\.bundle')
    return [path for path in directory.glob('*.bundle') if name.fullmatch(path.name.lower())]


def _map_bundles(directory, scene):
    # Only filenames lose spaces. Match the original asset path and scene below.
    key = scene.lower()
    prefix = _DLC[key][0] if key in _DLC else 'mapsettings_assets_mapsettings' + key.replace(' ', '')
    return _bundles(directory, prefix)


def _assets(stack, path, cab=None):
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    # Stream the object table and the requested texture, even for large DLCs.
    bundle = Bundle(path)
    stack.callback(bundle.file.close)
    env = Environment(path='')
    assets = []
    for node in bundle.nodes:
        name = node['name']
        reader = EndianBinaryReader(NodeStream(bundle, node))
        if name.endswith('.resS'):
            env.register_cab(name, reader)
        elif node['flags'] & 4 and (cab is None or cab == name):
            asset = SerializedFile(reader, parent=env, name=name)
            env.register_cab(name, asset)
            assets.append(asset)
    return assets


def _registered_image(sprite, texture, width, depth):
    size = texture.m_Width
    if not (0 < size == texture.m_Height <= 4096):
        return None
    if width == depth:
        return texture.image.convert('RGBA') if _is_full_texture_sprite(sprite, texture) else None

    # Rectangular stock maps use a square texture, centred vertically. Unity's
    # tight sprite mesh extends ~2 px past the visible image on each side.
    rd = sprite.m_RD
    rect = rd.textureRect
    logical = sprite.m_Rect
    if (sprite.m_SpriteAtlas or rd.settingsRaw & 0x3d
            or (logical.x, logical.y, logical.width, logical.height) != (0, 0, size, size)
            or rect.x != 0 or rect.width != size or rd.textureRectOffset.x != 0
            or rd.textureRectOffset.y != rect.y or not 0 < depth < width):
        return None
    height = size * (depth / width)
    if not height.is_integer() or not 0 < height < size or (size - height) % 2:
        return None
    margin = (size - int(height)) // 2
    if not (0 <= margin - rect.y <= 2 and 0 <= rect.y + rect.height - (size - margin) <= 2):
        return None
    image = texture.image.convert('RGBA')
    # Confirm the playable rectangle independently, ignoring faint compression
    # noise in transparent rows. Never stretch or infer an arbitrary crop.
    box = (0, margin, size, size - margin)
    if image.getchannel('A').point(lambda a: 255 if a > 10 else 0).getbbox() != box:
        return None
    return image.crop(box)


def read_stock_map(scene):
    if not scene or not re.fullmatch(r'[A-Za-z0-9_ -]{1,128}', scene):
        return None
    root = _addressables(None)
    if root is None:
        return None
    directory = root / 'PC'
    scene = scene.lower()
    bundles = _map_bundles(directory, scene)
    if len(bundles) != 1 or (scene not in _DLC and bundles[0].stat().st_size > 128 * 1024**2):
        return None
    with ExitStack() as stack:
        key = f'assets/resources_moved/mapsettings/{scene}.asset'
        records = [(asset, ptr) for asset in _assets(stack, bundles[0])
                   for path, ptr in asset.container.items() if path.lower() == key]
        if len(records) != 1:
            return None
        asset, record = records[0]
        if record.m_FileID:
            return None
        settings = record.deref().parse_as_dict()
        if settings['m_Name'].lower() != scene:
            return None
        width, depth = (float(settings['MapSize'][axis]) for axis in ('x', 'y'))
        if not all(isfinite(v) and v > 0 for v in (width, depth)):
            return None
        ref = settings['MinimapImageGrey']
        external = ref['m_FileID']
        if external:
            if scene not in _DLC or not 1 <= external <= len(asset.externals):
                return None
            textures = _bundles(directory, _DLC[scene][1])
            if len(textures) != 1:
                return None
            sources = _assets(stack, textures[0], asset.externals[external - 1].name)
            if len(sources) != 1:
                return None
            asset = sources[0]
        obj = asset.objects.get(ref['m_PathID'])
        if obj is None or obj.type.name != 'Sprite':
            return None
        sprite = obj.read()
        if sprite.m_RD.texture.m_FileID:
            return None
        image = _registered_image(sprite, sprite.m_RD.texture.read(), width, depth)
        if image is None:
            return None
        return ReplayMap(width, depth, image.tobytes(), image.width, image.height)
