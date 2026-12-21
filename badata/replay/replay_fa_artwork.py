"""Read Freedom Arrow artwork from a verified, unopened CLR assembly.

Only PE/CLI metadata and embedded resource bytes are interpreted; this module
never loads the assembly. There is no PNG signature scan or name inference.
"""
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from struct import error as StructError, unpack_from

from PIL import Image

from badata.core.freedom_arrow import release_key
from badata.replay.replay_mod_catalog import ReplayModCatalog


# A versioned catalog and its verified payload define the available artwork.
_MOD = 'UserData/FreedomArrow'
_RUNTIME = 'Mods/FreedomArrow.Runtime.dll'
_MANIFEST_LIMIT = 4 * 1024 * 1024
_DLL_LIMIT = 256 * 1024 * 1024
_METADATA_LIMIT = 32 * 1024 * 1024
_RESOURCE_COUNT_LIMIT = 8192
_IMAGE_LIMIT = 8 * 1024 * 1024
_DIMENSION_LIMIT = 4096
_PIXEL_LIMIT = 8 * 1024 * 1024  # includes the 2615 × 1794 LOSAT portrait
_THUMBNAIL_SIZE = (256, 256)
_OUTPUT_LIMIT = 64 * 1024 * 1024
_ICON_PREFIX = b'FreedomArrow.icons.'
_FORMATS = {'png': 'PNG', 'jpg': 'JPEG'}
_HASH = re.compile(r'[0-9a-fA-F]{64}')


# ECMA-335 II.22/24: row layouts needed to locate ManifestResource (0x28).
# Integers are fixed byte sizes, heap columns are strings, simple indices
# are singleton tuples, and coded indices name tag bits then target tables.
_S, _G, _B = 'string', 'guid', 'blob'
_TDR = (2, 2, 1, 27)  # TypeDefOrRef
_IMPL = (2, 38, 35, 39)  # Implementation
_MDOR = (1, 6, 10)  # MethodDefOrRef
_TABLES = (
    (2, _S, _G, _G, _G),                         # 0x00 Module
    ((2, 0, 26, 35, 1), _S, _S),                 # 0x01 TypeRef
    (4, _S, _S, _TDR, (4,), (6,)),                # 0x02 TypeDef
    ((4,),),                                     # 0x03 FieldPtr
    (2, _S, _B),                                 # 0x04 Field
    ((6,),),                                     # 0x05 MethodPtr
    (4, 2, 2, _S, _B, (8,)),                      # 0x06 MethodDef
    ((8,),),                                     # 0x07 ParamPtr
    (2, 2, _S),                                  # 0x08 Param
    ((2,), _TDR),                                # 0x09 InterfaceImpl
    ((3, 2, 1, 26, 6, 27), _S, _B),              # 0x0a MemberRef
    (2, (2, 4, 8, 23), _B),                      # 0x0b Constant
    ((5, 6, 4, 1, 2, 8, 9, 10, 0, 14, 23, 20, 17, 26, 27, 32, 35,
      38, 39, 40, 42, 44, 43), (3, 6, 10), _B),  # 0x0c CustomAttribute
    ((1, 4, 8), _B),                             # 0x0d FieldMarshal
    (2, (2, 2, 6, 32), _B),                      # 0x0e DeclSecurity
    (2, 4, (2,)),                                # 0x0f ClassLayout
    (4, (4,)),                                   # 0x10 FieldLayout
    (_B,),                                       # 0x11 StandAloneSig
    ((2,), (20,)),                               # 0x12 EventMap
    ((20,),),                                    # 0x13 EventPtr
    (2, _S, _TDR),                               # 0x14 Event
    ((2,), (23,)),                               # 0x15 PropertyMap
    ((23,),),                                    # 0x16 PropertyPtr
    (2, _S, _B),                                 # 0x17 Property
    (2, (6,), (1, 20, 23)),                       # 0x18 MethodSemantics
    ((2,), _MDOR, _MDOR),                         # 0x19 MethodImpl
    (_S,),                                       # 0x1a ModuleRef
    (_B,),                                       # 0x1b TypeSpec
    (2, (1, 4, 6), _S, (26,)),                   # 0x1c ImplMap
    (4, (4,)),                                   # 0x1d FieldRVA
    (4, 4),                                      # 0x1e ENCLog
    (4,),                                        # 0x1f ENCMap
    (4, 2, 2, 2, 2, 4, _B, _S, _S),              # 0x20 Assembly
    (4,),                                        # 0x21 AssemblyProcessor
    (4, 4, 4),                                   # 0x22 AssemblyOS
    (2, 2, 2, 2, 4, _B, _S, _S, _B),             # 0x23 AssemblyRef
    (4, (35,)),                                  # 0x24 AssemblyRefProcessor
    (4, 4, 4, (35,)),                            # 0x25 AssemblyRefOS
    (4, _S, _B),                                 # 0x26 File
    (4, 4, _S, _S, _IMPL),                        # 0x27 ExportedType
)


def _bounds(data, offset, size):
    if offset < 0 or size < 0 or offset + size > len(data):
        raise ValueError('invalid PE/CLI range')


def _unpack(fmt, data, offset, size):
    _bounds(data, offset, size)
    return unpack_from('<' + fmt, data, offset)


def _pe_ranges(data):
    """Return bounded metadata and managed resource views backed by DLL bytes."""
    if data[:2] != b'MZ':
        raise ValueError('missing DOS header')
    pe, = _unpack('I', data, 0x3c, 4)
    if pe < 0x40 or data[pe:pe + 4] != b'PE\0\0':
        raise ValueError('missing PE header')
    _, count, _, _, _, opt_size, _ = _unpack('HHIIIHH', data, pe + 4, 20)
    opt = pe + 24
    _bounds(data, opt, opt_size)
    magic, = _unpack('H', data, opt, 2)
    directory = {0x10b: 96, 0x20b: 112}.get(magic)
    if directory is None or opt_size < directory + 15 * 8 or not 1 <= count <= 96:
        raise ValueError('unsupported PE headers')
    directories, = _unpack('I', data, opt + directory - 4, 4)
    if directories < 15:
        raise ValueError('no CLI data directory')
    cli_rva, cli_size = _unpack('II', data, opt + directory + 14 * 8, 8)
    if cli_size < 0x48:
        raise ValueError('no CLI header')
    start = opt + opt_size
    _bounds(data, start, count * 40)
    sections = [_unpack('IIII', data, start + i * 40 + 8, 16) for i in range(count)]

    def mapped(rva, size):
        if not rva or not size or rva + size > 2**32:
            raise ValueError('invalid RVA')
        candidates = [raw + rva - va for vsize, va, raw_size, raw in sections
                      if raw and va <= rva and rva - va + size <= min(vsize or raw_size, raw_size)]
        if len(candidates) != 1:
            raise ValueError('RVA does not map uniquely to file bytes')
        offset = candidates[0]
        _bounds(data, offset, size)
        return offset

    cli = mapped(cli_rva, cli_size)
    header_size, _, _, md_rva, md_size, _, _, res_rva, res_size = _unpack('IHHIIIIII', data, cli, 32)
    if not 0x48 <= header_size <= cli_size or not 0 < md_size <= _METADATA_LIMIT:
        raise ValueError('invalid CLI header')
    md, res = mapped(md_rva, md_size), mapped(res_rva, res_size)
    return data[md:md + md_size], memoryview(data)[res:res + res_size], res


def _metadata_streams(metadata):
    if metadata[:4] != b'BSJB':
        raise ValueError('missing CLI metadata signature')
    version_length, = _unpack('I', metadata, 12, 4)
    if not 0 < version_length <= 256 or version_length % 4:
        raise ValueError('invalid CLI metadata version length')
    pos = 16 + version_length
    _, count = _unpack('HH', metadata, pos, 4)
    if not 1 <= count <= 32:
        raise ValueError('invalid CLI stream count')
    pos += 4
    streams = {}
    for _ in range(count):
        offset, length = _unpack('II', metadata, pos, 8)
        pos += 8
        end = metadata.find(b'\0', pos, pos + 32)
        if end < 0:
            raise ValueError('invalid CLI stream name')
        name = metadata[pos:end]
        pos += (end - pos + 4) & ~3
        _bounds(metadata, offset, length)
        if not name or name in streams:
            raise ValueError('invalid or duplicate CLI stream name')
        streams[name] = (offset, length)
    end = pos
    for offset, length in sorted(streams.values()):
        if offset < end:
            raise ValueError('overlapping CLI metadata streams')
        end = offset + length
    if b'#~' not in streams or b'#Strings' not in streams:
        raise ValueError('missing optimized CLI tables or string heap')
    return tuple(metadata[off:off + size] for off, size in (streams[b'#~'], streams[b'#Strings']))


def _icon_offsets(data, wanted):
    """Return the relative offsets, the managed resource view and its file offset."""
    metadata, resources, base = _pe_ranges(data)
    tables, strings = _metadata_streams(metadata)
    heap_flags, valid = _unpack('B1xQ', tables, 6, 10)
    pos, rows = 24, [0] * 64
    for table in range(64):
        if valid & 1 << table:
            rows[table], = _unpack('I', tables, pos, 4)
            pos += 4
    count = rows[40]
    if count > _RESOURCE_COUNT_LIMIT:
        raise ValueError('excessive ManifestResource table')
    if not count:
        return {}, resources, base
    if heap_flags & 0x40:  # optional extra data before table rows
        pos += 4
    widths = {heap: 4 if heap_flags & (1 << i) else 2 for i, heap in enumerate((_S, _G, _B))}

    def width(column):
        if isinstance(column, int):
            return column
        if isinstance(column, str):
            return widths[column]
        if len(column) == 1:
            return 4 if rows[column[0]] >= 2**16 else 2
        tag_bits, *targets = column
        return 4 if max(rows[t] for t in targets) >= 2**(16 - tag_bits) else 2

    pos += sum(rows[t] * sum(map(width, schema)) for t, schema in enumerate(_TABLES) if rows[t])
    decode = 'II' + ''.join('H' if width(c) == 2 else 'I' for c in (_S, _IMPL))
    row_size = 8 + width(_S) + width(_IMPL)
    _bounds(tables, pos, count * row_size)
    offsets, seen = {}, set()
    for i in range(count):
        offset, _, name_index, impl = unpack_from('<' + decode, tables, pos + i * row_size)
        if impl != 0 or not name_index or not strings.startswith(_ICON_PREFIX, name_index):
            continue  # only assembly-embedded icons
        start = name_index + len(_ICON_PREFIX)
        end = strings.find(b'\0', start, start + 512)
        if end < 0:
            continue
        try:
            filename = strings[start:end].decode('utf-8')
        except UnicodeDecodeError:
            continue
        _, dot, extension = filename.casefold().rpartition('.')
        kind = _FORMATS.get(extension) if dot else None
        if kind is None or (key := _asset_key(filename)) not in wanted:
            continue
        if key in seen:
            offsets.pop(key, None)  # do not guess between casefold/extension collisions
        else:
            offsets[key] = (offset, kind)
            seen.add(key)
    return offsets, resources, base


def _asset_key(value):
    if not isinstance(value, str) or len(value) > 508:
        return ''
    name = value.strip().casefold()
    stem, dot, extension = name.rpartition('.')
    if dot and extension in _FORMATS:
        name = stem
    # Do not basename-match stock Unity asset paths against unrelated mod art.
    return name if name and not any(c in name for c in '/\\\0') else ''


def borrowed_icons(catalog, unit_ids, artwork):
    """Only pass image bytes to the replay card when versions differ."""
    icons = {}
    for row in catalog.tables.get('Units', ()):
        uid = row.get('Id')
        if uid in unit_ids:
            images = tuple(artwork.get(_asset_key(row.get(field))) for field in ('ThumbnailFileName', 'PortraitFileName'))
            if any(images):
                icons[uid] = images
    return icons


def _thumbnail(resources, offset, kind):
    try:
        size, = _unpack('I', resources, offset, 4)
        start = offset + 4
        if not 0 < size <= _IMAGE_LIMIT or start + size > len(resources):
            return None
        with BytesIO(resources[start:start + size]) as source:
            with Image.open(source, formats=(kind,)) as image:
                width, height = image.size
                if (not 0 < width <= _DIMENSION_LIMIT or not 0 < height <= _DIMENSION_LIMIT
                        or width * height > _PIXEL_LIMIT or getattr(image, 'is_animated', False)):
                    return None
                image.verify()
            source.seek(0)
            with Image.open(source, formats=(kind,)) as image, image.convert('RGBA') as rgba:
                rgba.thumbnail(_THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
                rgba.info.clear()
                with BytesIO() as output:
                    rgba.save(output, format='PNG')
                    return output.getvalue()
    except (OSError, ValueError, SyntaxError, OverflowError, StructError, Image.DecompressionBombError):
        return None


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate payload manifest key')
        result[key] = value
    return result


def _read_payload(root, relative, limit):
    path = root / relative
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError('payload path may not cross a link')
    if not 0 < path.stat().st_size <= limit:
        raise ValueError('invalid payload size')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError('invalid payload size')
    return data


def _verified_runtime(root, hashes):
    digest = hashes.get(_RUNTIME) if isinstance(hashes, dict) else None
    if not isinstance(digest, str) or not _HASH.fullmatch(digest):
        raise ValueError('missing FA artwork runtime hash')
    dll = _read_payload(root, _RUNTIME, _DLL_LIMIT)
    if sha256(dll).hexdigest() != digest.lower():
        raise ValueError('FA artwork runtime mismatch')
    return dll


@dataclass(frozen=True, slots=True)
class CatalogIcon:
    """Pin one resource, without retaining the full runtime or decoding all portraits."""
    path: Path
    offset: int
    length: int
    kind: str
    digest: bytes

    def png(self):
        if self.path.resolve(strict=True) != self.path or not self.path.is_file():
            return None
        with self.path.open('rb') as stream:
            stream.seek(self.offset)
            raw = stream.read(self.length)
        if len(raw) != self.length or sha256(raw).digest() != self.digest:
            return None
        return _thumbnail(raw, 0, self.kind)


def catalog_icons(mod_dir):
    """Index explicit, verified overlay fields for one active catalog, keyed by group and row."""
    from .replay_fa_visuals import _expected_hash, _manifest_json, _regular_file
    from .replay_mod_catalog import _package_identity

    mod = Path(mod_dir).absolute()
    root = mod.parent.parent
    if mod != root / _MOD or mod.resolve(strict=True) != mod:
        return {}
    package = _package_identity(mod)
    if not package or release_key(package[0]) is None:
        return {}
    version, hashes = package
    bindings = {}
    for table, fields in (
        ('units', (('label', 'ThumbnailFileName'), ('portrait', 'PortraitFileName'))),
        ('weapons', (('weapon', 'HUDIcon'),)),
        ('ammunitions', (('ammo', 'HUDIcon'),)),
    ):
        relative = f'{_MOD}/constants/{table}.json'
        try:
            path = _regular_file(root, relative, _MANIFEST_LIMIT)
            digest = _expected_hash(hashes, relative)
            rows = _manifest_json(path, _MANIFEST_LIMIT, digest)
        except (OSError, ValueError, RuntimeError):
            continue
        for uid, row in rows.items():
            if not isinstance(row, dict) or not re.fullmatch('[1-9][0-9]{0,9}', uid):
                continue
            for group, field in fields:
                if key := _asset_key(row.get(field)):
                    bindings[group, int(uid), key] = key
        # In this release the verified #985 overlay names the white/user variants,
        # while the same package ships its Black Eagle artwork without those tags.
        if (table == 'units' and version == '0.9.14b'
                and digest == 'b9ecb4c3ee155087f8d8687e358bfa49b566b1a33e2d7915cb25b59969d579e3'
                and _expected_hash(hashes, _RUNTIME) == '35fe2f11de338333a9c66785cd0dc0f21172773dd61cfc81eb58bcb9e38ec612'):
            bindings['label', 985, 'fa_black_eagle_white-label'] = 'fa_black_eagle-label'
            bindings['portrait', 985, 'fa_black_eagle_user-portrait'] = 'fa_black_eagle-portrait'
    if not bindings:
        return {}
    dll = _verified_runtime(root, hashes)
    offsets, resources, base = _icon_offsets(dll, set(bindings.values()))
    icons = {}
    for key, (offset, kind) in offsets.items():
        if offset + 4 > len(resources):
            continue
        size, = unpack_from('<I', resources, offset)
        end = offset + 4 + size
        if 0 < size <= _IMAGE_LIMIT and end <= len(resources):
            icons[key] = CatalogIcon(root / _RUNTIME, base + offset, size + 4, kind,
                                     sha256(resources[offset:end]).digest())
    return {binding: icons[key] for binding, key in bindings.items() if key in icons}


def read_fa_artwork(catalog: ReplayModCatalog | None, unit_ids: Iterable[int]) -> dict[str, bytes]:
    """Return available exact thumbnail/portrait keys for the requested catalog IDs.

    Keys are stripped, casefolded and extensionless; values are RGBA PNGs fitted
    within 256 × 256 px, never upscaled. Missing art/package yields no entry, so
    callers can keep their regular artwork fallback. SHA-256 checks consistency
    with the local payload manifest, not a signature or replay-asset provenance.
    Intended for a background worker: hashing the runtime reads over 100 MB.
    """
    if catalog is None or catalog.root is None or release_key(catalog.version) is None:
        return {}
    ids = {uid for uid in unit_ids if type(uid) is int and uid > 0}
    if not ids:
        return {}
    wanted = {_asset_key(row.get(field)) for row in catalog.tables.get('Units', ())
              if type(row.get('Id')) is int and row['Id'] in ids
              for field in ('ThumbnailFileName', 'PortraitFileName')}
    wanted.discard('')
    if not wanted:
        return {}
    try:
        mod = Path(catalog.root)
        root = mod.parent.parent.resolve(strict=True)
        if mod.resolve(strict=True) != root / _MOD:
            return {}
        manifest = json.loads(_read_payload(root, f'{_MOD}/payload-manifest.json', _MANIFEST_LIMIT)
                              .decode('utf-8-sig'), object_pairs_hook=_unique_object)
        if not isinstance(manifest, dict) or manifest.get('version') != catalog.version:
            return {}
        # Parse the immutable bytes that were checked, never a separately opened path.
        dll = _verified_runtime(root, manifest.get('sha256'))
        offsets, resources, _ = _icon_offsets(dll, wanted)
    except (OSError, ValueError, RuntimeError, RecursionError):
        return {}

    result, decoded, total = {}, {}, 0
    for key, resource in offsets.items():
        if resource not in decoded:
            decoded[resource] = _thumbnail(resources, *resource)
        if (image := decoded[resource]) is not None:
            total += len(image)
            if total > _OUTPUT_LIMIT:
                break
            result[key] = image
    return result
