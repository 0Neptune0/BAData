"""Resolve verified Freedom Arrow base battle mesh recipes without decoding meshes."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
from types import MappingProxyType

from badata.replay.replay_mod_catalog import ReplayModCatalog


_PACKAGE = 'UserData/FreedomArrow/pla-package-manifest.json'
_MODELS = 'UserData/FAModels/models.json'
_MODELS_DIR = 'UserData/FAModels'
_UNITS = 'UserData/FreedomArrow/constants/units.json'
_RUNTIME = 'Mods/FreedomArrow.Runtime.dll'
_FAM_DLL = 'Mods/FAModels.dll'
_SHA256 = re.compile(r'[0-9a-fA-F]{64}')
_FAM = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,190}\.fam', re.IGNORECASE)
_DEVICE = re.compile(r'CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]', re.IGNORECASE)
_PACKAGE_LIMIT = 8 * 1024 * 1024
_MODELS_LIMIT = 2 * 1024 * 1024
_ASSET_LIMIT = 64 * 1024 * 1024
_RUNTIME_LIMIT = 256 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class FaVisualRecipe:
    unit_id: int
    name: str
    path: Path
    sha256: str
    scale: float
    yaw: float
    align: bool | None


@dataclass(frozen=True, slots=True)
class FaVisuals:
    declared_ids: frozenset[int]
    recipes: Mapping[int, FaVisualRecipe]


_EMPTY = FaVisuals(frozenset(), MappingProxyType({}))


def _regular_file(root: Path, relative: str, limit: int) -> Path:
    path = root / relative
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError('package path may not cross a link or leave the install root')
    if not 0 < path.stat().st_size <= limit:
        raise ValueError('package file has an invalid size')
    return path


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def _manifest_json(path: Path, limit: int, digest: str | None = None) -> dict:
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit or (digest is not None and sha256(data).hexdigest() != digest):
        raise ValueError('package JSON does not match the manifest')
    value = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError('expected a package JSON object')
    return value


def _expected_hash(hashes: dict, relative: str) -> str:
    digest = hashes.get(relative)
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise ValueError('missing or invalid package hash')
    return digest.lower()


def _verified_file(root: Path, hashes: dict, relative: str, limit: int) -> tuple[Path, str]:
    digest = _expected_hash(hashes, relative)
    path = _regular_file(root, relative, limit)
    with path.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != digest:
            raise ValueError('package file does not match the manifest')
    return path, digest


def _base_fields(declaration):
    if not isinstance(declaration, dict) or declaration.get('hide'):
        return None
    battle = declaration.get('battle')
    if (not isinstance(battle, str) or not _FAM.fullmatch(battle)
            or _DEVICE.fullmatch(battle.split('.')[0])):
        return None
    scale, yaw, align = (declaration.get('scale', 1.), declaration.get('yaw', 0.),
                         declaration.get('align'))
    if (type(scale) not in (int, float) or not 0 < scale <= 100
            or type(yaw) not in (int, float) or not -360 <= yaw <= 360
            or (align is not None and type(align) is not bool)):
        return None
    return battle, float(scale), float(yaw), align


def resolve_fa_visuals(catalog: ReplayModCatalog | None,
                       unit_ids: Iterable[int] | None = None) -> FaVisuals:
    """Use a replay-version-selected catalog and the installed PLA package manifest.

    SHA-256 establishes local package consistency, not a signature or replay asset
    provenance. A verified model declaration reserves the ID even if its base battle
    file is missing, unsupported, or later fails decoding. No arsenal, LOD or option
    variants are resolved. Pass the replay's IDs to avoid hashing unused meshes.
    """
    if catalog is None or catalog.root is None:
        return _EMPTY
    ids = None if unit_ids is None else set(unit_ids)
    if ids == set():
        return _EMPTY
    try:
        mod_root = catalog.root.absolute()
        root = mod_root.parent.parent.resolve(strict=True)
        if mod_root.resolve(strict=True) != root / 'UserData/FreedomArrow':
            return _EMPTY
        package = _manifest_json(_regular_file(root, _PACKAGE, _PACKAGE_LIMIT), _PACKAGE_LIMIT)
        hashes = package.get('sha256')
        if (package.get('label') != f'Freedom Arrow {catalog.version}'
                or type(package.get('build')) is not int or package['build'] <= 0
                or not isinstance(hashes, dict)):
            return _EMPTY
        models = _manifest_json(_regular_file(root, _MODELS, _MODELS_LIMIT), _MODELS_LIMIT,
                                _expected_hash(hashes, _MODELS))
        _verified_file(root, hashes, _UNITS, _MODELS_LIMIT)
        _verified_file(root, hashes, _FAM_DLL, _ASSET_LIMIT)
        _verified_file(root, hashes, _RUNTIME, _RUNTIME_LIMIT)
    except (OSError, ValueError, RuntimeError, RecursionError):
        return _EMPTY

    declared, seen, ambiguous = {}, set(), set()
    for row in catalog.tables.get('Units', ()):
        uid, name = row.get('Id'), row.get('Name')
        if type(uid) is not int or uid <= 0 or (ids is not None and uid not in ids):
            continue
        if uid in seen:
            ambiguous.add(uid)
        seen.add(uid)
        if isinstance(name, str) and name in models:
            declared[uid] = name

    recipes, checked = {}, {}
    for uid, name in declared.items():
        if uid in ambiguous or (fields := _base_fields(models[name])) is None:
            continue
        battle, scale, yaw, align = fields
        if battle not in checked:
            try:
                checked[battle] = _verified_file(root, hashes, f'{_MODELS_DIR}/{battle}', _ASSET_LIMIT)
            except (OSError, ValueError, RuntimeError):
                checked[battle] = None
        if checked[battle] is not None:
            path, digest = checked[battle]
            recipes[uid] = FaVisualRecipe(uid, name, path, digest, scale, yaw, align)
    return FaVisuals(frozenset(declared), MappingProxyType(recipes))


def _replay_lod(levels):
    # Replay keeps a single mesh even when the camera follows a unit up close.
    # Avoid the distant silhouette on four-tier FA prefabs, without loading L0.
    usable = [level for level in levels if level]
    if not usable:
        return ()
    return usable[-2] if len(usable) >= 3 else usable[-1]


def _native_part(handler, transform):
    import numpy as np
    from badata.replay.replay_prefab_rest import _bake_mesh
    from badata.replay.replay_unit_mesh import _convert

    baked = _bake_mesh(handler, transform)
    if np.linalg.det(transform[:3, :3]) < 0:
        # A mirrored child reverses winding independently of Unity -> Qt Z reflection.
        triangles = baked.get_triangles
        baked.get_triangles = lambda: [[(a, c, b) for a, b, c in sub] for sub in triangles()]
    return _convert(baked)


def native_bundle_path(root, address):
    if not re.fullmatch(r'FA/(?:PLA2?|USRU2?)/[a-zA-Z0-9_-]{1,128}', address):
        raise ValueError('Invalid FA native address')
    _, group, name = address.split('/')
    prefix = 'fa_' + group.lower()
    relative = f'Native/{group}/{prefix}_assets_{prefix}_{name.lower()}.bundle'
    return _regular_file(root, relative, 512 * 1024 * 1024)


def _native_mesh(root, address, cancelled):
    import UnityPy
    import numpy as np
    from UnityPy.helpers.MeshHelper import MeshHandler
    from badata.replay.replay_prefab_rest import _local, _component, _trs
    from badata.replay.replay_unit_mesh import merge_unit_meshes

    path = native_bundle_path(root, address)
    _, group, name = address.split('/')
    prefix = 'fa_' + group.lower()
    expected = f'assets/fa/{group}/{prefix}_{name}.prefab'.lower()
    env = UnityPy.load(str(path))
    prefab, = [ref for key, ref in env.container.items() if key.lower() == expected]
    top = _component(_local(prefab).parse_as_object(), 'Transform')
    # Keep one non-empty LOD per group, including independent child groups.
    managed, selected = set(), set()
    for obj in env.objects:
        if obj.type.name != 'LODGroup':
            continue
        group_data = obj.parse_as_object()
        if not group_data.m_Enabled:
            continue
        levels = [{s.renderer.path_id for s in lod.renderers if s.renderer.path_id} for lod in group_data.m_LODs]
        managed.update(*levels)
        selected.update(_replay_lod(levels))
    parts = []
    for obj in env.objects:
        if obj.type.name != 'MeshRenderer' or (obj.path_id in managed and obj.path_id not in selected):
            continue
        if cancelled():
            raise InterruptedError
        renderer = obj.parse_as_object()
        if not renderer.m_Enabled:
            continue
        go = _local(renderer.m_GameObject).parse_as_object()
        node = _component(go, 'Transform')
        transform = np.eye(4)
        seen = set()
        while node.path_id != top.path_id:
            if node.path_id in seen or len(seen) > 128:
                raise ValueError('Invalid native prefab hierarchy')
            seen.add(node.path_id)
            tr = node.parse_as_object()
            if not _local(tr.m_GameObject).parse_as_object().m_IsActive or not tr.m_Father.path_id:
                break
            transform = _trs(tr) @ transform
            node = _local(tr.m_Father)
        else:
            mesh = _local(_component(go, 'MeshFilter').parse_as_object().m_Mesh).parse_as_object()
            handler = MeshHandler(mesh)
            handler.process()
            parts.append(_native_part(handler, transform))
    if not parts:
        raise ValueError('Empty native prefab')
    return merge_unit_meshes(parts)


def native_meshes(catalog, keys, cache, cancelled, on_error):
    if not catalog.root or not (catalog.root / 'Native').is_dir():
        return {}
    addresses = {}
    for row in catalog.tables.get('Units', ()):
        uid = row.get('Id')
        if uid in keys:
            addresses[uid] = row.get('ModelFileName') if uid not in addresses else None
    result = {}
    for uid, address in addresses.items():
        if not isinstance(address, str) or not address.startswith('FA/'):
            continue
        if cancelled():
            raise InterruptedError
        if address not in cache:
            try:
                cache[address] = _native_mesh(catalog.root.resolve(strict=True), address, cancelled)
            except InterruptedError:
                raise
            except Exception as exc:
                cache[address] = None
                on_error(f'{address}: {type(exc).__name__}: {exc}')
        if cache[address] is not None:
            result[uid] = cache[address]
    return result
