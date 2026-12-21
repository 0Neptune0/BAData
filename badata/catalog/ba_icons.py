"""Read record artwork from Broken Arrow's local Addressables bundles.

No files are exported: Qt can consume the returned PNG bytes directly.
"""
from __future__ import annotations

import io
import logging
import os
import re
from collections import OrderedDict
from pathlib import Path

_LOG = logging.getLogger(__name__)
_CACHE_ENTRIES = 128
_CACHE_BYTES = 16 * 1024 * 1024
_IMAGE_LIMIT = (512, 512)
_ADDRESSABLES = Path('StreamingAssets', 'aa')
_ASSET_ROOT = 'assets/resources_moved/images/'
_BALTIC = 'dlc_2_baltic_assets'
_DEFENCE = 'dlc_3_defenceforce_assets'
_WAR_ON_AIR = 'dlc_4_waronair_assets'
# Unity asset paths, not filenames: the same names also occur under outline/.
_GROUPS = {
    'label': ('unitlabels', 'labels/icons/', 'labels/dlc3/'),
    'portrait': ('unitportraits', 'unitportraits/', 'unitportraits/'),
    'weapon': ('unitweaponicons', 'weapons/icons/', 'weapons/dlc3/'),
    'ammo': ('ammoicons', 'ammunition/icons/', 'ammunition/dlc3/'),
}
_BUNDLE_FOLDERS = {base: (folder,) for base, folder, _ in _GROUPS.values()}
_BUNDLE_FOLDERS[_BALTIC] = tuple(folder for _, folder, _ in _GROUPS.values())
_BUNDLE_FOLDERS[_DEFENCE] = tuple(folder for _, _, folder in _GROUPS.values())
_BUNDLE_FOLDERS[_WAR_ON_AIR] = ('labels/dlc4/', 'unitportraits/dlc4/')
_BUNDLE_NAME = re.compile(rb'(?:' + b'|'.join(name.encode('ascii') for name in _BUNDLE_FOLDERS)
                          + rb')_assets_all_[0-9a-f]{32}\.bundle')
_RECORD_FIELDS = {
    'unit': (('label', 'ThumbnailFileName'), ('portrait', 'PortraitFileName')),
    'weapon': (('weapon', 'HUDIcon'),),
    'ammo': (('ammo', 'HUDIcon'),),
}


def _references(kind, record):
    for group, field in _RECORD_FIELDS.get(kind, ()):
        value = record.get(field)
        if not isinstance(value, str):
            continue
        value = value.strip().replace('\\', '/').casefold().removesuffix('.png')
        parts = value.split('/')
        if any(part in ('', '.', '..') or ':' in part or '\0' in part for part in parts):
            continue
        if group != 'portrait' and len(parts) != 1:
            continue
        yield group, value + '.png', record[field]


def _vdf_pairs(path, key):
    try:
        text = path.read_text(encoding='utf-8-sig', errors='replace')
    except OSError:
        return
    for value in re.findall(r'"' + key + r'"\s*"((?:\\.|[^"\\])*)"', text, re.IGNORECASE):
        yield re.sub(r'\\([\\"])', r'\1', value)


def _steam_roots():
    if os.name == 'nt':
        import winreg

        for hive, key, field in (
            (winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam', 'SteamPath'),
            (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath'),
        ):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    yield Path(winreg.QueryValueEx(handle, field)[0])
            except OSError:
                continue
        for variable in ('ProgramFiles(x86)', 'ProgramFiles'):
            if os.environ.get(variable):
                yield Path(os.environ[variable]) / 'Steam'
    else:
        yield Path.home() / '.steam' / 'steam'
        yield Path.home() / '.local' / 'share' / 'Steam'


def _addressables(game_path):
    if game_path:
        path = Path(game_path).expanduser()
        if path.is_file():
            path = path.parent
        for data in (path, path / 'BrokenArrow_Data'):
            candidate = data / _ADDRESSABLES
            if (candidate / 'PC').is_dir():
                return candidate
    checked_libraries = set()
    for root in _steam_roots():
        additional = map(Path, _vdf_pairs(root / 'steamapps' / 'libraryfolders.vdf', 'path'))
        for library in (root, *additional):
            apps = (library / 'steamapps').resolve()
            if apps in checked_libraries:
                continue
            checked_libraries.add(apps)
            for folder in _vdf_pairs(apps / 'appmanifest_1604270.acf', 'installdir'):
                if folder in ('', '.', '..') or any(c in folder for c in '/\\:'):
                    continue
                candidate = apps / 'common' / folder / 'BrokenArrow_Data' / _ADDRESSABLES
                if (candidate / 'PC').is_dir():
                    return candidate
    return None


class _SpriteBundle:
    def __init__(self, path, prefixes):
        # Map workers also import the package first. Importing its environment
        # submodule first can invert the two module locks during a cold start.
        from UnityPy import Environment
        from UnityPy.files import SerializedFile
        from UnityPy.streams import EndianBinaryReader

        from badata.resources.unity_bundle import Bundle, NodeStream

        self.bundle = Bundle(path)
        try:
            env = Environment(path='')
            assets = []
            for node in self.bundle.nodes:
                name = node['name']
                reader = EndianBinaryReader(NodeStream(self.bundle, node))
                if name.endswith('.resS'):
                    env.register_cab(name, reader)
                elif node['flags'] & 4:
                    asset = SerializedFile(reader, parent=env, name=name)
                    env.register_cab(name, asset)
                    assets.append(asset)
            self.sprites = {}
            ambiguous = set()
            for asset in assets:
                for obj in asset.objects.values():
                    if obj.type.name != 'AssetBundle':
                        continue
                    for name, info in obj.read().m_Container:
                        key = name.casefold()
                        if not key.startswith(prefixes) or not key.endswith('.png'):
                            continue
                        ptr = info.asset
                        # Verified bundles place each sprite and its texture in the same CAB.
                        sprite = asset.objects.get(ptr.m_PathID) if ptr.m_FileID == 0 else None
                        if sprite is not None and sprite.type.name == 'Sprite':
                            if key in self.sprites and self.sprites[key] is not sprite:
                                ambiguous.add(key)
                            self.sprites[key] = sprite
            for key in ambiguous:
                del self.sprites[key]
        except Exception:
            self.close()
            raise

    def close(self):
        self.bundle.file.close()

    def png(self, key):
        from PIL.Image import Resampling

        sprite = self.sprites.get(key)
        if sprite is None:
            return None
        try:
            with sprite.read().image as image, io.BytesIO() as buffer:
                image.thumbnail(_IMAGE_LIMIT, Resampling.LANCZOS)
                image.save(buffer, format='PNG', compress_level=3)
                return buffer.getvalue()
        finally:
            # UnityPy otherwise retains every full decoded sprite texture indefinitely.
            sprite.assets_file._cache.clear()


class IconResolver:
    """Resolve unit, weapon and ammo records to PNG bytes or None.

    ``game_path`` may point to the installation folder, the BrokenArrow_Data
    folder, or its data.unity3d file. If absent, detect the Steam installation.
    Construction does no I/O; use from one worker at a time. A resolver keeps
    only the supported artwork bundle readers and a fixed-size PNG/miss LRU.
    With an active mod_dir, verified Freedom Arrow artwork can override
    a matching row and field. Recreate the resolver when the catalog changes.
    """

    def __init__(self, game_path=None, *, mod_dir=None):
        self._game_path = game_path
        self._mod_dir = mod_dir
        self._mod_icons = None
        self._sources = {}
        self._cache = OrderedDict()
        self._cache_bytes = 0
        self._directory = None
        self._catalog = None
        self._discovered = False

    def close(self):
        """Release file handles; a subsequent lookup starts fresh."""
        for source in self._sources.values():
            if source is not None:
                source.close()
        self._sources.clear()
        self._mod_icons = None
        self._cache.clear()
        self._cache_bytes = 0
        self._catalog = self._directory = None
        self._discovered = False

    def _open_group(self, group):
        if not self._discovered:
            self._discovered = True
            self._directory = _addressables(self._game_path)
            if self._directory is not None:
                catalog = self._directory / 'catalog.bin'
                if catalog.is_file():
                    # The binary catalog stores the current hashed bundle names as ASCII.
                    self._catalog = frozenset(_BUNDLE_NAME.findall(catalog.read_bytes()))
        if self._directory is None:
            return None
        candidates = sorted((self._directory / 'PC').glob(group + '_assets_all_*.bundle'))
        if self._catalog is not None:
            candidates = [candidate for candidate in candidates if candidate.name.encode('utf-8') in self._catalog]
        if len(candidates) != 1:
            return None
        return _SpriteBundle(candidates[0], tuple(_ASSET_ROOT + folder for folder in _BUNDLE_FOLDERS[group]))

    def _source_png(self, bundle, key):
        if bundle not in self._sources:
            try:
                self._sources[bundle] = self._open_group(bundle)
            except Exception:
                _LOG.debug('Cannot read local Broken Arrow artwork bundle %s', bundle, exc_info=True)
                self._sources[bundle] = None
        source = self._sources[bundle]
        if source is not None:
            try:
                return source.png(key)
            except Exception:
                _LOG.debug('Cannot decode local Broken Arrow artwork %s', key, exc_info=True)
        return None

    def _remember(self, key, data):
        self._cache[key] = data
        self._cache_bytes += len(data or b'')
        while len(self._cache) > _CACHE_ENTRIES or self._cache_bytes > _CACHE_BYTES:
            _, discarded = self._cache.popitem(last=False)
            self._cache_bytes -= len(discarded or b'')

    def _mod_png(self, group, uid, value):
        if not self._mod_dir or type(uid) is not int or uid <= 0:
            return None
        try:
            from badata.replay.replay_fa_artwork import _asset_key, catalog_icons
        except ImportError:
            return None
        if not (key := _asset_key(value)):
            return None
        if self._mod_icons is None:
            try:
                self._mod_icons = catalog_icons(self._mod_dir)
            except (OSError, ValueError, TypeError, RuntimeError, MemoryError, ImportError):
                _LOG.debug('Cannot verify local Freedom Arrow artwork', exc_info=True)
                self._mod_icons = {}
        source = self._mod_icons.get((group, uid, key))
        if source is None:
            return None
        if source in self._cache:
            self._cache.move_to_end(source)
            return self._cache[source]
        try:
            data = source.png()
        except (OSError, ValueError, RuntimeError):
            data = None
        self._remember(source, data)
        return data

    def png(self, kind, record):
        for group, name, value in _references(kind, record):
            if data := self._mod_png(group, record.get('Id'), value):
                return data
            cache_key = (group, name)
            if cache_key in self._cache:
                self._cache.move_to_end(cache_key)
                data = self._cache[cache_key]
            else:
                base, folder, defence_folder = _GROUPS[group]
                sources = ((base, folder), (_BALTIC, folder), (_DEFENCE, defence_folder))
                if group == 'label' and name.startswith('dlc4_'):
                    sources += ((_WAR_ON_AIR, 'labels/dlc4/'),)
                elif group == 'portrait' and name.startswith('dlc4/'):
                    sources += ((_WAR_ON_AIR, 'unitportraits/'),)
                data = None
                # Some game HUD entries ship only the outline variant; prefer
                # the ordinary sprite from any supported bundle when it exists.
                for variant in ('', 'outline/') if group != 'portrait' else ('',):
                    for bundle, subfolder in sources:
                        data = self._source_png(bundle, _ASSET_ROOT + subfolder + variant + name)
                        if data is not None:
                            break
                    if data is not None:
                        break
                self._remember(cache_key, data)
            if data is not None:
                return data
        return None
