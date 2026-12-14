"""Capture the active Freedom Arrow catalog without changing the data source."""
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
import re

from badata.replay.replay_freedom import FreedomReplayMatch


_MANIFEST_LIMIT = 4 * 1024 * 1024
_RUNTIME_KEY = 'Mods/FreedomArrow.Runtime.dll'
_UNITS_KEY = 'UserData/FreedomArrow/constants/units.json'
_SHA256 = re.compile(r'[0-9a-fA-F]{64}')
_VERSION = re.compile(r'[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:[-+][A-Za-z0-9._-]{1,24})?')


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


def _package_version(mod_dir):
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
    if not isinstance(version, str) or not _VERSION.fullmatch(version) or not isinstance(hashes, dict):
        return None
    for key in (_RUNTIME_KEY, _UNITS_KEY):
        digest = hashes.get(key)
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            return None
    return version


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
    active = select_replay_mod_catalog(data, catalog)
    if active is not None:
        return active
    match = getattr(data, 'freedom_match', None)
    if not isinstance(match, FreedomReplayMatch) or not match.version or not stock_tables:
        return None
    # The Qt source selector stores strings; normalize before deduplication
    # and before passing the package directory to the overlay loader.
    candidates = [path for path in dict.fromkeys(Path(value) for value in paths)
                  if _package_version(path) == match.version]
    if len(candidates) != 1:
        return None
    from badata.data.mod_data import apply_mod_tables
    mod_dir = candidates[0]
    try:
        merged = apply_mod_tables(stock_tables, mod_dir)
    except (OSError, ValueError, RuntimeError):
        return None
    return ReplayModCatalog(match.version, merged, mod_dir, stock_tables)


@dataclass(frozen=True, slots=True)
class FACompatibility:
    replay: str | None
    exact: ReplayModCatalog | None
    display: ReplayModCatalog | None
    reason: str

    def summary(self, english=False):
        if not self.replay:
            return ''
        if self.exact:
            return ''  # Existing exact-match caption already includes the version.
        if self.display:
            return (f'FA {self.replay}: models from {self.display.version} (approximate, visuals only)'
                    if english else f'FA {self.replay}：借用 {self.display.version} 模型，仅供显示，外观可能有差异')
        if self.reason == 'ambiguous':
            return ('Multiple FA packages; no visual override' if english else '多个 FA 包同等匹配，未借用模型')
        return ('No compatible FA models' if english else '无匹配的 FA 显示资源')


def _release(version):
    if isinstance(version, str) and re.fullmatch(r'(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}', version):
        return tuple(map(int, version.split('.')))
    return None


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
    release = _release(version)
    if not release or release[:2] != target[:2] or release < target:
        return None
    if type(package.get('build')) is not int or package['build'] <= 0:
        return None
    payload = path / 'payload-manifest.json'
    if (payload.exists() or payload.is_symlink()) and _package_version(path) != version:
        return None
    if not isinstance(package.get('sha256'), dict):
        return None
    _verified_file(root, package['sha256'], _UNITS, _MODELS_LIMIT)
    return release, version, path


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
    exact = find_replay_mod_catalog(data, catalog, base, roots)
    if exact is not None:
        return FACompatibility(version, exact, exact, 'exact')
    target = _release(version)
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
        nearest = min(row[0] for row in candidates)
        choices = [row for row in candidates if row[0] == nearest]
        if len(choices) != 1:
            return FACompatibility(version, None, None, 'ambiguous')
        _, selected, path = choices[0]
        try:
            tables = apply_mod_tables(base, path)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            candidates.remove(choices[0])
            continue
        return FACompatibility(version, None, ReplayModCatalog(selected, tables, path, base), 'visual_only')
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
