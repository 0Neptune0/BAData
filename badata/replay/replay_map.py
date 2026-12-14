"""Load a registered stock minimap from the local game installation, if available."""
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


def _map_bundles(directory, scene):
    # Only this verified scene uses a different bundle token. Keep the actual
    # container asset name and all scene variants separate.
    scene_key = scene.lower()
    bundle_key = 'centralvillage' if scene_key == 'central village' else scene_key
    name = re.compile(rf'mapsettings_assets_mapsettings{re.escape(bundle_key)}_[0-9a-f]{{32}}\.bundle')
    return [path for path in directory.glob('*.bundle') if name.fullmatch(path.name.lower())]


def read_stock_map(scene):
    if not scene or (scene.lower() != 'central village' and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', scene)):
        return None
    root = _addressables(None)
    if root is None:
        return None
    bundles = _map_bundles(root / 'PC', scene)
    if len(bundles) != 1 or bundles[0].stat().st_size > 128 * 1024**2:
        return None
    import UnityPy
    env = UnityPy.load(str(bundles[0]))
    key = f'assets/resources_moved/mapsettings/{scene.lower()}.asset'
    record = next((ptr for path, ptr in env.container.items() if path.lower() == key), None)
    if record is None:
        return None
    obj = record.deref()
    settings = obj.parse_as_dict()
    if settings['m_Name'].lower() != scene.lower():
        return None
    width, depth = (float(settings['MapSize'][axis]) for axis in ('x', 'y'))
    if not all(isfinite(v) and v > 0 for v in (width, depth)):
        return None
    sprite_id = settings['MinimapImageGrey']
    if sprite_id['m_FileID'] != 0 or not sprite_id['m_PathID']:
        return None
    sprite = obj.assets_file.objects[sprite_id['m_PathID']].read()
    texture = sprite.m_RD.texture.read()
    if not (0 < texture.m_Width == texture.m_Height <= 4096) or not _is_full_texture_sprite(sprite, texture):
        return None
    image = texture.image.convert('RGBA')
    return ReplayMap(width, depth, image.tobytes(), image.width, image.height)
