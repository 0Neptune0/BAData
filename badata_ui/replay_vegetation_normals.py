"""Opt-in candidate face bases for the replay vegetation shader; not wired in."""
from dataclasses import dataclass
from math import hypot, isfinite
from struct import Struct

from badata.replay.replay_unit_mesh import UnitMesh


_SOURCE_VERTEX = Struct('=6f')
_INDEX = Struct('=I')
_FACE_BASIS = Struct('=6f')
BAKED_VERTEX_STRIDE = _SOURCE_VERTEX.size + _FACE_BASIS.size
BAKED_NORMAL_OFFSET = 12
BAKED_TANGENT_OFFSET = 24
BAKED_BINORMAL_OFFSET = 36


@dataclass(frozen=True, slots=True)
class BakedVegetationMesh:
    """F32 position, authored normal, face tangent, face binormal; U32 indices."""

    vertices: bytes
    indices: bytes
    bounds: tuple[tuple[float, float, float], tuple[float, float, float]]


def bake_vegetation_faces(mesh: UnitMesh) -> BakedVegetationMesh:
    """Expand per triangle without changing positions, winding, normals or bounds.

    Use Qt's TangentSemantic and BinormalSemantic for the two local face
    directions, alongside the original NormalSemantic for sign selection.
    Use this layout only with the matching candidate material. Invalid data
    raises ValueError so a caller can keep the original geometry and shader.
    """
    if (not mesh.vertices or len(mesh.vertices) % _SOURCE_VERTEX.size
            or not mesh.indices or len(mesh.indices) % (3 * _INDEX.size)):
        raise ValueError('Invalid packed vegetation triangle mesh')
    vertex_count = len(mesh.vertices) // _SOURCE_VERTEX.size
    corner_count = len(mesh.indices) // _INDEX.size
    if corner_count > 2**32:
        raise ValueError('Expanded vegetation mesh exceeds uint32 indices')
    vertices = bytearray(corner_count * BAKED_VERTEX_STRIDE)
    indices = bytearray(len(mesh.indices))
    for first in range(0, corner_count, 3):
        corners = tuple(_INDEX.unpack_from(mesh.indices, i * _INDEX.size)[0]
                        for i in range(first, first + 3))
        if any(i >= vertex_count for i in corners):
            raise ValueError('Vegetation triangle index outside vertices')
        offsets = tuple(i * _SOURCE_VERTEX.size for i in corners)
        a, b, c = (_SOURCE_VERTEX.unpack_from(mesh.vertices, offset) for offset in offsets)
        if not all(isfinite(v) for row in (a, b, c) for v in row):
            raise ValueError('Nonfinite vegetation vertex or authored normal')
        u = tuple(b[i] - a[i] for i in range(3))
        v = tuple(c[i] - a[i] for i in range(3))
        ux, uy, uz = u
        vx, vy, vz = v
        face = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        if not any(face):
            basis = (0.0,) * 6  # Preserve the shader's authored-normal fallback.
        else:
            # Normalize each edge independently rather than storing a raw
            # cross product: Qt applies the instance's linear transform to
            # each direction, so their cross remains normal to the face.
            lu, lv = hypot(*u), hypot(*v)
            basis = tuple(value / lu for value in u) + tuple(value / lv for value in v)
        for i, source in enumerate(offsets, first):
            dest = i * BAKED_VERTEX_STRIDE
            _FACE_BASIS.pack_into(vertices, dest + BAKED_TANGENT_OFFSET, *basis)
            vertices[dest:dest + _SOURCE_VERTEX.size] = mesh.vertices[source:source + _SOURCE_VERTEX.size]
            _INDEX.pack_into(indices, i * _INDEX.size, i)
    return BakedVegetationMesh(bytes(vertices), bytes(indices), mesh.bounds)
