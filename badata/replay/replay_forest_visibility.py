"""Encode verified native forest-constraint rasters for terrain sampling."""
from hashlib import sha256
from io import BytesIO
from struct import error as StructError, unpack_from

from badata.catalog.ba_icons import _addressables
from badata.replay.replay_forest_manifests import FOREST_BAKES

# The separate spotting diagnostic still models Suwalki only.
_, _BUNDLE, _SHA256, _CAB, _SETTINGS, _BAKE = FOREST_BAKES['suwalki']
_SIDE = 3000


class _Unavailable(Exception):
    pass


def _check(cancelled):
    if cancelled is not None and cancelled():
        raise _Unavailable


def _read_mask(spec, cancelled):
    import numpy as np
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    root = _addressables(None)
    if root is None:
        raise _Unavailable
    name, filename, expected_digest, cab, settings_id, bake_id, *shape = spec
    width, height = shape[0] if shape else (_SIDE, _SIDE)
    path = root / 'PC' / filename
    digest = sha256()
    with path.open('rb') as source:
        while block := source.read(1 << 20):
            _check(cancelled)
            digest.update(block)
    if digest.hexdigest() != expected_digest:
        raise _Unavailable
    bundle = Bundle(path)
    with bundle.file:
        node = next((node for node in bundle.nodes if node['name'] == cab), None)
        if node is None:
            raise _Unavailable
        assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), cab)
        settings = assets.objects[settings_id].get_raw_data()
        encoded_name = name.encode('ascii')
        at = (32 + len(encoded_name) + 3) & ~3
        if (unpack_from('<I', settings, 28) != (len(encoded_name),)
                or settings[32:32 + len(encoded_name)] != encoded_name
                or unpack_from('<4f', settings, at + 4) != (3 * width, 3 * height, width, height)
                or unpack_from('<iq', settings, at + 20) != (0, bake_id)):
            raise _Unavailable
        _check(cancelled)
        obj = assets.objects[bake_id].parse_as_object()
        raw = obj.image_data
        if (obj.m_Name != name + '_bake'
                or (obj.m_Width, obj.m_Height, obj.m_TextureFormat) != (width, height, 20)
                or len(raw) != width * height * 16):
            raise _Unavailable
    green = np.frombuffer(raw, dtype='<f4').reshape(height, width, 4)[:, :, 1]
    mask = np.empty((height, width), dtype=bool)
    for start in range(0, height, 32):
        _check(cancelled)
        stop = min(start + 32, height)
        with np.errstate(over='ignore', invalid='ignore'):
            scaled = np.trunc(green[start:stop] * np.float32(30))
        if (not np.isfinite(scaled).all() or (scaled < -(2**31)).any()
                or (scaled >= 2**31).any()):
            raise _Unavailable
        mask[start:stop] = (scaled.astype(np.int32) & 0xF) == 2
    return mask


def forest_footprint(scene):
    spec = FOREST_BAKES.get((scene or '').casefold())
    width, height = spec[6] if spec is not None and len(spec) > 6 else (_SIDE, _SIDE)
    return 3 * width, 3 * height


def read_forest_visibility(scene, *, cancelled=None):
    """Return a lossless, untagged scalar PNG, or None if not verified/available.

    PNG columns follow Unity world X; PNG rows follow Unity world Z. Each
    texel is one original 3 m cell, with no contouring or resampling.
    """
    spec = FOREST_BAKES.get((scene or '').casefold())
    if spec is None:
        return None
    try:
        from PIL import Image

        _check(cancelled)
        mask = _read_mask(spec, cancelled)
        output = BytesIO()
        Image.fromarray(mask.astype('uint8') * 255).save(output, format='PNG', compress_level=3)
        _check(cancelled)
        return output.getvalue()
    except (_Unavailable, OSError, ValueError, ImportError, LookupError, RuntimeError, TypeError,
            OverflowError, EOFError, MemoryError, StructError):
        return None
