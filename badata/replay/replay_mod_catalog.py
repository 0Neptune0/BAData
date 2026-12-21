"""Capture the active Freedom Arrow catalog without changing the data source."""
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
import re

from badata.core.freedom_arrow import FA_VERSION, FA_0914_VERSION, release_key
from badata.replay.replay_freedom import FreedomReplayMatch


_MANIFEST_LIMIT = 4 * 1024 * 1024
_RUNTIME_KEY = 'Mods/FreedomArrow.Runtime.dll'
_UNITS_KEY = 'UserData/FreedomArrow/constants/units.json'
_SHA256 = re.compile(r'[0-9a-fA-F]{64}')
_REASSIGNED_UNITS = frozenset((718, 719, 788, 789))


@dataclass(frozen=True, slots=True)
class ReplayModCatalog:
    """Dialog-owned, detached tables; readers must treat rows as read-only."""

    version: str
    tables: dict[str, list[dict]]
    root: Path | None = None
    stock_tables: dict[str, list[dict]] | None = None


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate manifest key')
        result[key] = value
    return result


def _package_identity(mod_dir):
    # Use the package's canonical payload entries, never the folder basename.
    # This identifies the manifest format, not a cryptographic signature.
    try:
        path = Path(mod_dir) / 'payload-manifest.json'
        if path.is_symlink() or not path.is_file():
            return None
        with path.open('rb') as stream:
            payload = stream.read(_MANIFEST_LIMIT + 1)
        if len(payload) > _MANIFEST_LIMIT:
            return None
        manifest = json.loads(payload.decode('utf-8-sig'), object_pairs_hook=_unique_object)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(manifest, dict):
        return None
    version, hashes = manifest.get('version'), manifest.get('sha256')
    if not isinstance(version, str) or not FA_VERSION.fullmatch(version) or not isinstance(hashes, dict):
        return None
    for key in (_RUNTIME_KEY, _UNITS_KEY):
        digest = hashes.get(key)
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            return None
    return version, hashes


def _package_version(mod_dir):
    identity = _package_identity(mod_dir)
    return identity[0] if identity else None


def ordered_mod_sources(paths):
    """Sort only FA slots, keeping the discovery order of other mods and ties."""
    paths = tuple(paths)
    versions = {path: version for path in paths if (version := _package_version(path))}
    ranked = iter(sorted(versions, key=lambda p: release_key(versions[p]) or (), reverse=True))
    for path in paths:
        if path in versions:
            path = next(ranked)
            yield path, f'{versions[path]} · {path.name}'
        else:
            yield path, path.name


def capture_replay_mod_catalog(dm) -> ReplayModCatalog | None:
    """Capture the selected, already-installed DataManager tables on the dialog thread.

    Do not rescan Steam, change the active mod, or merge an overlay again. Copy
    nested rows too: DataManager's mod overlay can share rows with its stock tables.
    """
    mod_dir = getattr(dm, 'mod_dir', None)
    if mod_dir is None or getattr(dm, 'mod_error', ''):
        return None
    version = _package_version(mod_dir)
    if version is None:
        return None
    tables = dm.raw_data
    if not all(tables.get(name) for name in ('Units', 'Weapons', 'Ammunitions')):
        return None
    return ReplayModCatalog(version, deepcopy(tables), Path(mod_dir), deepcopy(getattr(dm, 'base_tables', {})))


def find_replay_mod_catalog(data, catalog, stock_tables, paths):
    """Find a uniquely matching installed package without changing the main catalog."""
    exact, _ = _exact_catalog(data, catalog, stock_tables, paths)
    return exact


def _exact_catalog(data, catalog, stock_tables, paths):
    active = select_replay_mod_catalog(data, catalog)
    if active is not None:
        return active, False
    match = getattr(data, 'freedom_match', None)
    if not isinstance(match, FreedomReplayMatch) or not match.version or not stock_tables:
        return None, False
    # The Qt source selector stores strings; normalize before deduplication
    # and before passing the package directory to the overlay loader.
    candidates = [path for path in dict.fromkeys(Path(value) for value in paths)
                  if _package_version(path) == match.version]
    if len(candidates) != 1:
        return None, len(candidates) > 1
    from badata.data.mod_data import apply_mod_tables
    mod_dir = candidates[0]
    try:
        merged = apply_mod_tables(stock_tables, mod_dir)
    except (OSError, ValueError, RuntimeError):
        return None, False
    return ReplayModCatalog(match.version, merged, mod_dir, stock_tables), False


@dataclass(frozen=True, slots=True)
class FACompatibility:
    replay: str | None
    exact: ReplayModCatalog | None
    display: ReplayModCatalog | None
    reason: str
    excluded_ids: frozenset[int] = frozenset()

    def summary(self, english=False):
        if not self.replay:
            return ''
        if self.exact:
            return ''  # Existing exact-match caption already includes the version.
        if self.display:
            return (f'FA {self.replay} uses models and icons from {self.display.version} for display only. Appearance may differ.'
                    if english else f'FA {self.replay} 借用 {self.display.version} 的模型和图标，仅供显示，外观可能有差异。')
        if self.reason == 'ambiguous':
            return ('Multiple FA packages; no visual override' if english else '多个 FA 包同等匹配，未借用模型')
        return ('No compatible FA models' if english else '无匹配的 FA 显示资源')


def _visual_candidate(path, target):
    from badata.replay.replay_fa_visuals import (_PACKAGE, _PACKAGE_LIMIT, _manifest_json,
                                                _regular_file, _verified_file, _UNITS, _MODELS_LIMIT)
    root = path.parent.parent
    if path != root / 'UserData/FreedomArrow' or path.resolve(strict=True) != path:
        return None
    package = _manifest_json(_regular_file(root, _PACKAGE, _PACKAGE_LIMIT), _PACKAGE_LIMIT)
    label = package.get('label')
    if not isinstance(label, str) or not label.startswith('Freedom Arrow '):
        return None
    version = label.removeprefix('Freedom Arrow ')
    release = release_key(version)
    if not release or release[:2] != target[:2] or release < target:
        return None
    if type(package.get('build')) is not int or package['build'] <= 0:
        return None
    payload = path / 'payload-manifest.json'
    hashes = package.get('sha256')
    if not isinstance(hashes, dict):
        return None
    if payload.exists() or payload.is_symlink():
        identity = _package_identity(path)
        if not identity or identity[0] != version:
            return None
        for key in (_UNITS_KEY, _RUNTIME_KEY):
            if key in hashes and str(hashes[key]).lower() != identity[1][key].lower():
                return None
        hashes.setdefault(_RUNTIME_KEY, identity[1][_RUNTIME_KEY])
    _verified_file(root, hashes, _UNITS, _MODELS_LIMIT)
    return release, version, path, hashes


def _check_visual_files(path, hashes):
    from badata.replay.replay_fa_visuals import (_ASSET_LIMIT, _FAM_DLL, _MODELS, _MODELS_LIMIT,
                                                _RUNTIME, _RUNTIME_LIMIT, _verified_file)
    for key, limit in ((_MODELS, _MODELS_LIMIT), (_FAM_DLL, _ASSET_LIMIT), (_RUNTIME, _RUNTIME_LIMIT)):
        if key in hashes:
            _verified_file(path.parent.parent, hashes, key, limit)


def _has_visual_source(catalog):
    from badata.replay.replay_fa_visuals import native_bundle_path, resolve_fa_visuals
    units = catalog.tables['Units']
    for row in units:
        address = row.get('ModelFileName')
        if isinstance(address, str) and address.startswith('FA/'):
            try:
                native_bundle_path(catalog.root, address)
                return True
            except (OSError, RuntimeError, ValueError):
                continue
    if resolve_fa_visuals(catalog).recipes:
        return True
    # An icons-only package needs an actual matching resource, not just a DLL entry.
    if not (catalog.root / 'payload-manifest.json').is_file():
        return False
    from badata.replay.replay_fa_artwork import read_fa_artwork
    return bool(read_fa_artwork(catalog, (row['Id'] for row in units)))


def resolve_fa_compatibility(data, catalog, stock_tables, paths):
    """Per-open resolution. No persistent registry or archived gameplay tables."""
    match = getattr(data, 'freedom_match', None)
    if not isinstance(match, FreedomReplayMatch) or not match.version:
        return FACompatibility(None, None, None, 'not_versioned')
    version = match.version
    roots = {Path(p).absolute() for p in (paths or ()) if p}
    if catalog and catalog.root:
        roots.add(Path(catalog.root).absolute())
    base = stock_tables or (catalog.stock_tables if catalog else None)
    exact, ambiguous = _exact_catalog(data, catalog, base, roots)
    if exact is not None:
        return FACompatibility(version, exact, exact, 'exact')
    if ambiguous:
        return FACompatibility(version, None, None, 'ambiguous')
    target = release_key(version)
    if not target or not base:
        return FACompatibility(version, None, None, 'unsupported')
    from badata.data.mod_data import apply_mod_tables
    candidates = []
    for path in roots:
        try:
            candidate = _visual_candidate(path, target)
            if candidate:
                candidates.append(candidate)
        except (OSError, ValueError, TypeError, RuntimeError):
            continue
    while candidates:
        preferred = max((row[0] for row in candidates), key=lambda release: (release == target, release))
        choices = [row for row in candidates if row[0] == preferred]
        candidates = [row for row in candidates if row[0] != preferred]
        # The 27034064 port moved two FA vehicles to 788/789. The old IDs
        # designate stock officers now, so neither side of the move is safe to borrow.
        excluded = _REASSIGNED_UNITS if target < release_key(FA_0914_VERSION) <= preferred else frozenset()
        display = None
        for _, selected, path, hashes in choices:
            try:
                _check_visual_files(path, hashes)
                tables = apply_mod_tables(base, path)
                if excluded:
                    tables['Units'] = [row for row in tables['Units'] if row['Id'] not in excluded]
                candidate = ReplayModCatalog(selected, tables, path, base)
                if not _has_visual_source(candidate):
                    continue
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, ImportError):
                continue
            if display is not None:
                return FACompatibility(version, None, None, 'ambiguous')
            display = candidate
        if display is not None:
            return FACompatibility(version, None, display, 'visual_only', excluded)
    return FACompatibility(version, None, None, 'unavailable')


def find_display_catalog(data, catalog, stock_tables, paths):
    return resolve_fa_compatibility(data, catalog, stock_tables, paths).display


def select_replay_mod_catalog(data, catalog: ReplayModCatalog | None) -> ReplayModCatalog | None:
    """Select only an exact match to the version from the parsed archive sidecar.

    None means no automatic override: callers retain their existing stock or
    unverified-replay behavior. Report fields, the archive name and the installed
    mod alone are not evidence for selecting this catalog.
    """
    match = getattr(data, 'freedom_match', None)
    if (catalog is not None and isinstance(match, FreedomReplayMatch)
            and match.version is not None and match.version == catalog.version):
        return catalog
    return None
