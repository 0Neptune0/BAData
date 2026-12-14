"""Audit a bounded, offline Suwalki tree/bush chunk policy (not the game's LOD policy)."""
import argparse
from array import array
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from math import floor, isfinite

from badata.replay.replay_terrain import read_stock_terrain
from badata.replay.replay_vegetation import read_stock_tree_terrain
from tools.verification.verify_replay_vegetation_render import covered_rows


CHUNK_METRES = 128
NEIGHBORHOOD_RADIUS = 2
MAX_TRIANGLES = 500_000
MAX_ROOTS = 256
MAX_BATCHES = 32
INSTANCE_BYTES = 80  # Qt Quick 3D logical data: three float4 TRS rows, color, custom data.
MIB = 1024**2
MAX_CPU_PAYLOAD = 24 * MIB
MAX_GPU_PAYLOAD = 6 * MIB


def chunk_key(x, z):
    """Half-open chunk coordinates on authored Unity world X/Z, including negatives."""
    return floor(x / CHUNK_METRES), floor(z / CHUNK_METRES)


@dataclass(frozen=True)
class ChunkIndex:
    coordinates: array  # Flat signed X/Z pairs, sorted lexicographically.
    chunk_offsets: array  # Each chunk's group range; final entry is the sentinel.
    slots: array
    group_offsets: array  # Each group's range of source row IDs.
    rows: array

    def keys(self):
        return zip(self.coordinates[::2], self.coordinates[1::2], strict=True)

    @property
    def payload_bytes(self):
        return sum(len(a) * a.itemsize for a in
                   (self.coordinates, self.chunk_offsets, self.slots, self.group_offsets, self.rows))


def build_index(terrain, tiles):
    """Index only roots overlapping a default replay ground triangle; never snap roots."""
    groups = defaultdict(lambda: defaultdict(lambda: array('I')))
    for row in covered_rows(terrain, tiles):
        (x, _, z), _ = terrain.authored_pose(row)
        groups[chunk_key(x, z)][terrain.placement(row).prototype_index].append(row)
    coordinates, chunk_offsets = array('i'), array('I', [0])
    slots, group_offsets, rows = array('B'), array('I', [0]), array('I')
    for key, by_slot in sorted(groups.items()):
        coordinates.extend(key)
        for slot, group_rows in sorted(by_slot.items()):
            slots.append(slot)
            rows.extend(group_rows)
            group_offsets.append(len(rows))
        chunk_offsets.append(len(slots))
    return ChunkIndex(coordinates, chunk_offsets, slots, group_offsets, rows)


@dataclass(frozen=True)
class Batch:
    chunk: tuple[int, int]
    slot: int
    lod: int
    rows: tuple[int, ...]


@dataclass(frozen=True)
class Plan:
    anchor: tuple[int, int]
    batches: tuple[Batch, ...]
    roots: int
    triangles: int


def select_plan(index, anchor, triangle_costs):
    """Prioritize distance², chunk, slot, then ascending source row ID."""
    ax, az = anchor
    nearby = []
    # Packed keys are ordered; binary search each X strip's first possible key.
    for dx in range(-NEIGHBORHOOD_RADIUS, NEIGHBORHOOD_RADIUS + 1):
        x, first_z = ax + dx, az - NEIGHBORHOOD_RADIUS
        chunk_count = len(index.chunk_offsets) - 1
        lo = bisect_left(range(chunk_count), (x, first_z),
                         key=lambda i: (index.coordinates[2 * i], index.coordinates[2 * i + 1]))
        while lo < chunk_count:
            kx, kz = index.coordinates[2 * lo], index.coordinates[2 * lo + 1]
            if kx != x or kz > az + NEIGHBORHOOD_RADIUS:
                break
            nearby.append((dx**2 + (kz - az)**2, (kx, kz), lo))
            lo += 1

    batches, roots, triangles = [], 0, 0
    for distance2, key, chunk in sorted(nearby):
        lod = int(distance2 != 0)
        for group in range(index.chunk_offsets[chunk], index.chunk_offsets[chunk + 1]):
            slot = index.slots[group]
            first, last = index.group_offsets[group], index.group_offsets[group + 1]
            cost = triangle_costs[lod][slot]
            take = min(last - first, MAX_ROOTS - roots, (MAX_TRIANGLES - triangles) // cost)
            if take == 0:
                continue
            batches.append(Batch(key, slot, lod, tuple(index.rows[first:first + take])))
            roots += take
            triangles += take * cost
            if len(batches) == MAX_BATCHES or roots == MAX_ROOTS:
                return Plan(anchor, tuple(batches), roots, triangles)
    return Plan(anchor, tuple(batches), roots, triangles)


def prototype_costs(terrains):
    return tuple(tuple(len(p.mesh.indices) // 12 for p in t.prototypes) for t in terrains)


def audit(x, z):
    """Scan all nonempty anchors and report pre-cull and logical memory budgets."""
    scene = 'Suwalki'
    lod0, lod1 = (read_stock_tree_terrain(scene, lod_index=i) for i in (0, 1))
    if lod0 is None or lod1 is None:
        raise RuntimeError('The stock Suwalki scene bundle is required')
    tiles = read_stock_terrain(scene)
    if len(tiles) != 9:
        raise RuntimeError(f'Expected nine stock ground heightfields, found {len(tiles)}')
    # Both stock readers verify the same terrain record bytes and transform; the
    # index stores one row ID per covered root, independent of which LOD uses it.
    costs = prototype_costs((lod0, lod1))
    index = build_index(lod0, tiles)
    plan = select_plan(index, chunk_key(x, z), costs)
    peak_triangles = peak_roots = peak_batches = 0
    for key in index.keys():
        p = select_plan(index, key, costs)
        peak_triangles = max(peak_triangles, p.triangles)
        peak_roots = max(peak_roots, p.roots)
        peak_batches = max(peak_batches, len(p.batches))

    mesh_bytes = sum(len(p.mesh.vertices) + len(p.mesh.indices)
                     for terrain in (lod0, lod1) for p in terrain.prototypes)
    # Logical future payload, not this diagnostic's process memory: stock LOD
    # readers load the same root table separately, which a renderer need keep once.
    root_bytes = len(lod0._records)
    double_buffer_bytes = 2 * MAX_ROOTS * INSTANCE_BYTES
    cpu_bytes = root_bytes + index.payload_bytes + mesh_bytes + double_buffer_bytes
    gpu_bytes = mesh_bytes + double_buffer_bytes
    if cpu_bytes > MAX_CPU_PAYLOAD or gpu_bytes > MAX_GPU_PAYLOAD:
        raise RuntimeError(f'Logical payload exceeds the budget: CPU {cpu_bytes:,} B, GPU {gpu_bytes:,} B')
    chunks = len(index.chunk_offsets) - 1
    print(f'{scene}: {len(index.rows):,} covered / {len(lod0) - len(index.rows):,} outside roots; '
          f'{chunks:,} nonempty {CHUNK_METRES} m chunks, {len(index.slots):,} chunk/prototype groups')
    print(f'Unity target ({x:g}, {z:g}), chunk {plan.anchor}: {plan.triangles:,} triangles, '
          f'{plan.roots:,} roots, {len(plan.batches):,} batches')
    print(f'Independent maxima across {chunks:,} nonempty anchors: {peak_triangles:,} triangles, '
          f'{peak_roots:,} roots, {peak_batches:,} batches '
          f'(limits: {MAX_TRIANGLES:,}, {MAX_ROOTS:,}, {MAX_BATCHES:,})')
    print(f'Logical payload: roots once {root_bytes:,} B, packed index {index.payload_bytes:,} B, '
          f'two shared LOD mesh sets {mesh_bytes:,} B, double-buffered instances {double_buffer_bytes:,} B')
    print(f'CPU {cpu_bytes:,} B / {MAX_CPU_PAYLOAD // MIB} MiB; '
          f'GPU {gpu_bytes:,} B / {MAX_GPU_PAYLOAD // MIB} MiB; not measured RSS or VRAM')
    print('This diagnostic uses a 5x5 chunk window, LOD0 in the center and LOD1 in neighbors. '
          'Pre-cull geometry counts, not FPS, original-game LOD/visibility, or grass placements.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', nargs=2, type=float, default=(3600, 1680), metavar=('X', 'Z'),
                        help='Unity-world focus in metres (default: the authored sample center)')
    args = parser.parse_args()
    if not all(map(isfinite, args.target)):
        parser.error('--target requires finite Unity X/Z coordinates')
    audit(*args.target)


if __name__ == '__main__':
    main()
