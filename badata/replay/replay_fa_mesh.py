"""Read verified Freedom Arrow FAM1 geometry for replay, without mod code.

Layout audited in Freedom Arrow 0.9.12's FAModels.dll (SHA-256
fbb651b26839bfd4d1791f1e76d134967999ba6c576d434d85b4eec65b8700a0),
Mod.ParseFamData/Str/LoadFam. Assembled snapshots use authored holder-space
vertices, not native animations, donor visibility, alignment or materials.
"""
from array import array
from hashlib import sha256 as _digest
from math import cos, isfinite, radians, sin
from os import fstat
from pathlib import Path
from re import fullmatch
from stat import FILE_ATTRIBUTE_REPARSE_POINT, S_ISDIR, S_ISREG
from struct import Struct
from sys import byteorder

from badata.replay.replay_unit_mesh import UnitMesh


_FILE_LIMIT = 32 << 20
_PART_LIMIT = 128
_SUBMESH_LIMIT = 4096  # Total across all parts.
_LABEL_LIMIT = 512
_VERTEX_LIMIT = 300_000  # Total retained vertices; bounds replay GPU upload.
_INDEX_LIMIT = 900_000
_COMPONENT_LIMIT = 100_000  # Unity metres; reject implausible hull coordinates.
_INT = Struct('<i')
_XYZ = Struct('<3f')
_TRI = Struct('<3I')
_DOS_DEVICES = {'con', 'prn', 'aux', 'nul', *(f'{prefix}{i}' for prefix in ('com', 'lpt') for i in range(10))}


def _basename(name):
    return (isinstance(name, str) and fullmatch(r'[a-zA-Z0-9_-]{1,120}\.fam', name)
            and name[:-4].lower() not in _DOS_DEVICES)


def _plain_path(path, kind):
    info = path.lstat()
    return (kind(info.st_mode)
            and not getattr(info, 'st_file_attributes', 0) & FILE_ATTRIBUTE_REPARSE_POINT)


class _Reader:
    __slots__ = ('data', 'offset')

    def __init__(self, payload):
        self.data = memoryview(payload)
        self.offset = 0

    def take(self, count):
        start = self.offset
        end = start + count
        if end > len(self.data):
            raise ValueError('Truncated FAM geometry')
        self.offset = end
        return self.data[start:end]

    def count(self, limit, *, minimum=0):
        value, = _INT.unpack(self.take(4))
        if not minimum <= value <= limit:
            raise ValueError('Invalid FAM count')
        return value

    def label(self):
        return bytes(self.take(self.count(_LABEL_LIMIT))).decode('utf-8')


def _transform(scale, offset, yaw):
    x, y, z = offset
    if (not all(isinstance(v, (float, int)) and not isinstance(v, bool) and isfinite(v)
                for v in (scale, x, y, z, yaw))
            or not 0 < scale <= 100 or max(abs(x), abs(y), abs(z)) > _COMPONENT_LIMIT
            or abs(yaw) > 360):
        raise ValueError('Unsupported FAM transform')
    angle = radians(yaw)
    return scale, x, y, z, cos(angle), sin(angle)


def _parse(payload, placement, include_body, *, assembled_snapshot=False):
    reader = _Reader(payload)
    if reader.take(4) != b'FAM1':
        raise ValueError('Not a FAM1 file')
    vertices, indices = array('f'), array('I')
    seen = set()
    min_bound = [float('inf')] * 3
    max_bound = [-float('inf')] * 3
    scale, ox, oy, oz, c, s = placement
    submeshes = 0
    for _ in range(reader.count(_PART_LIMIT, minimum=1)):
        part = reader.label()
        if not assembled_snapshot and part != 'root' and not include_body:
            # Native auto-alignment of a donor bone can shift the whole holder.
            raise ValueError('FAM has parts requiring known unaligned placement')
        keep = assembled_snapshot or part in ('root', 'body')
        if keep and not assembled_snapshot:
            if part in seen:
                raise ValueError('Duplicate FAM hull part')
            seen.add(part)
        # Native loader permits empty placeholder parts/submeshes in some LODs.
        n_submeshes = reader.count(_SUBMESH_LIMIT - submeshes)
        submeshes += n_submeshes
        for _ in range(n_submeshes):
            reader.label()  # Texture reference is inert; never opened.
            reader.take(16)  # RGBA.
            vertex_count = reader.count(_FILE_LIMIT // 32)
            points = reader.take(vertex_count * 12)
            normals = reader.take(vertex_count * 12)
            reader.take(vertex_count * 8)  # UV.
            index_count = reader.count(_FILE_LIMIT // 4)
            triangles = reader.take(index_count * 4)
            if index_count % 3 or (index_count and not vertex_count):
                raise ValueError('Invalid FAM triangle count')
            if not keep or not index_count:
                continue
            base = len(vertices) // 6
            if base + vertex_count > _VERTEX_LIMIT or len(indices) + index_count > _INDEX_LIMIT:
                raise ValueError('FAM hull exceeds replay budget')
            any_normal = False
            for (x, y, z), (nx, ny, nz) in zip(_XYZ.iter_unpack(points), _XYZ.iter_unpack(normals)):
                # Unity Y rotation, uniform scale and offset; reflect the Unity Z axis.
                xyz = (scale * (c*x + s*z) + ox, scale*y + oy, -(scale * (c*z - s*x) + oz))
                nrm = (c*nx + s*nz, ny, -(c*nz - s*nx))
                if (not all(abs(v) <= _COMPONENT_LIMIT for v in xyz)
                        or not all(abs(v) <= 2.0 for v in nrm)):
                    raise ValueError('Invalid FAM position or normal')
                any_normal |= any(nrm)
                vertices.extend((*xyz, *nrm))
                # Bound the exact stored float32 positions, not the float64 intermediate.
                for axis in range(3):
                    value = vertices[-6 + axis]
                    min_bound[axis] = min(min_bound[axis], value)
                    max_bound[axis] = max(max_bound[axis], value)
            if not any_normal:
                raise ValueError('FAM submesh needs native normal recalculation')
            for a, b, d in _TRI.iter_unpack(triangles):
                if max(a, b, d) >= vertex_count:
                    raise ValueError('FAM index outside submesh')
                indices.extend((base + a, base + d, base + b))
    if reader.offset != len(payload) or not indices:
        raise ValueError('No valid FAM hull or unexpected trailing data')
    if byteorder != 'little':
        vertices.byteswap()
        indices.byteswap()
    return UnitMesh(vertices.tobytes(), indices.tobytes(), (tuple(min_bound), tuple(max_bound)))


def load_fa_mesh(mod_root, filename, *, sha256, scale=1.0, offset=(0, 0, 0), yaw=0.0,
                 include_body=False, assembled_snapshot=False):
    """Load a known FAM1 hull, or return None for any unavailable/unsupported asset.

    The caller must first match the replay to the audited package and look up
    the exact filename, digest and transform in authenticated package metadata.
    ``mod_root`` is the Freedom Arrow data directory, next to ``FAModels``.
    The transform and degree yaw are in Unity coordinates.

    Without snapshot mode, the loader accepts root-only assets by default;
    ``include_body=True`` permits unaligned root/body geometry. Use
    ``assembled_snapshot=True`` for a verified battle recipe to draw every
    nonempty part in authored holder space, regardless of native alignment.
    This does not reproduce live animation or resolve donor bones.
    """
    if (not _basename(filename) or not isinstance(sha256, str)
            or not fullmatch(r'[0-9a-fA-F]{64}', sha256)
            or type(include_body) is not bool or type(assembled_snapshot) is not bool):
        return None
    try:
        placement = _transform(scale, offset, yaw)
        root = Path(mod_root)
        if not _plain_path(root, S_ISDIR):
            return None
        directory = root.resolve(strict=True).parent / 'FAModels'
        path = directory / filename
        if not _plain_path(directory, S_ISDIR) or not _plain_path(path, S_ISREG):
            return None
        if path.resolve(strict=True) != path:
            return None
        with path.open('rb') as stream:
            info = fstat(stream.fileno())
            if not S_ISREG(info.st_mode) or not 8 <= info.st_size <= _FILE_LIMIT:
                return None
            payload = stream.read(info.st_size + 1)
        if len(payload) != info.st_size or _digest(payload).hexdigest() != sha256.lower():
            return None
        return _parse(payload, placement, include_body, assembled_snapshot=assembled_snapshot)
    except (OSError, TypeError, ValueError, OverflowError, RuntimeError):
        return None
