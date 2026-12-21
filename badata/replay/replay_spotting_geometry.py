"""Fingerprint-verified stock map proxies for offline replay spotting estimates.

Not a physics replay: terrain cost is the ordinary, non-bypass directed native
sample rule; the baked terrain is not a terrain collider. Building results
refer to indexed layer-11 authored boxes only, not layer-8 scenery, live PhysX,
self/target collider exceptions, task flags, or actual replacement times.
"""
from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256
from math import floor, isfinite
from collections import Counter
from struct import error as StructError, pack, unpack_from

import numpy as np

from badata.replay.replay_building_map import _bank_transforms, _building_id, _read_placements, _remnant_slot_ids, _scene_banks
from badata.replay.replay_building_manifests import ADDITIONAL_BUILDING_MAPS, ADDITIONAL_BUILDING_PREFABS
from badata.replay.replay_buildings import decode_building_change, decode_building_snapshot
from badata.catalog.ba_icons import _addressables
from badata.replay.replay_forest_manifests import FOREST_BAKES
from badata.replay.replay_reader import ReplayError, iter_native_packets, iter_session_messages

_GRID = 128.
_STEPS = np.arange(16001, dtype=np.float32)
_HEIGHT = np.array([20, 10, 15, 10, 10, 20, 10, 20, 20, 20, 20, 20, 20, 20, 20, 20], np.float32)


def _xyz(d):
    return tuple(d[k] for k in 'xyz')


def _transform(position, quaternion, scale):
    x,y,z,w = np.asarray(quaternion, dtype=np.float64)
    norm = x*x+y*y+z*z+w*w
    if norm <= 0 or not isfinite(norm):
        raise ValueError('Invalid collider rotation')
    f = 2 / norm
    matrix = np.eye(4)
    matrix[:3,:3] = np.array(((1-f*(y*y+z*z), f*(x*y-z*w), f*(x*z+y*w)),
                             (f*(x*y+z*w), 1-f*(x*x+z*z), f*(y*z-x*w)),
                             (f*(x*z-y*w), f*(y*z+x*w), 1-f*(x*x+y*y)))) * scale
    matrix[:3,3] = position
    return matrix


@dataclass(frozen=True, slots=True)
class BuildingBox:
    bounds: tuple
    inverse: tuple

    @classmethod
    def from_trs(cls, center, size, position, quaternion, scale):
        return cls._from_matrix(center, size, _transform(position, quaternion, scale))

    @classmethod
    def _from_matrix(cls, center, size, matrix):
        matrix = matrix.copy()
        matrix[:3,3] += matrix[:3,:3] @ center
        matrix[:3,:3] *= np.asarray(size) * .5
        if not np.isfinite(matrix).all() or any(v <= 0 for v in size):
            raise ValueError('Invalid collider transform')
        ex = np.abs(matrix[:3,:3]).sum(axis=1)
        inv = np.linalg.inv(matrix)
        return cls((tuple(matrix[:3,3]-ex),tuple(matrix[:3,3]+ex)), tuple(map(tuple,inv[:3])))

    def intersects(self, a, b):
        lo, hi = 0., 1.
        for x,y,z,w in self.inverse:
            p = x*a[0]+y*a[1]+z*a[2]+w
            q = x*b[0]+y*b[1]+z*b[2]+w
            delta = q-p
            if abs(delta) < 1e-12:
                if abs(p) > 1:
                    return False
                continue
            s,t = (-1-p)/delta,(1-p)/delta
            lo,hi = max(lo,min(s,t)),min(hi,max(s,t))
            if hi < lo:
                return False
        return True


@dataclass(frozen=True, slots=True)
class BuildingShape:
    uid: int
    boxes: tuple
    remnants: tuple = ()  # Native slot order; tuple of boxes or None per slot.
    anchor: tuple | None = None  # Exact stock placement origin, in native map coordinates.


def _point(p):
    try:
        result = tuple(float(v) for v in p)
        return result if len(result) == 3 and all(isfinite(v) and abs(v) <= 100000 for v in result) else None
    except (ValueError, TypeError, OverflowError):
        return None


class SpottingGeometry:
    """Arrays are immutable by convention, [Z,X], 3 m cells. `changes` maps
    UID to sorted `(time_ms, slot)` rows. Slot None means unresolved state;
    -1 allows all initial remnant slots. The first request offers an authored
    replacement candidate at its timestamp, not a witnessed collider swap.
    When old versus candidate shape changes a ray result, return unknown.
    """

    def __init__(self, heights, terrain, buildings=(), changes=None, *, anchors=None):
        self._heights = heights
        self._terrain = terrain
        self._changes = {k: tuple(sorted(rows, key=lambda row: row[0])) for k, rows in (changes or {}).items()}
        self._change_times = {k: tuple(t for t, _ in rows) for k, rows in self._changes.items()}
        self._buildings = tuple(buildings) if buildings is not None else None
        self._building_anchors = dict(anchors) if anchors is not None else {
            shape.uid: shape.anchor for shape in self._buildings or () if shape.anchor is not None
        }
        self._buckets = {}
        for shape in self._buildings or ():
            boxes = shape.boxes + tuple(box for slot in shape.remnants if slot for box in slot)
            if not boxes:
                continue
            # Envelope only indexes candidates; it is never hit as obstruction.
            x1,z1,x2,z2 = (min(b.bounds[0][0] for b in boxes),min(b.bounds[0][2] for b in boxes),
                          max(b.bounds[1][0] for b in boxes),max(b.bounds[1][2] for b in boxes))
            if max(abs(v) for v in (x1,z1,x2,z2)) > 20000:
                raise ValueError('Collider extent outside proxy bounds')
            for ix in range(floor(x1/_GRID),floor(x2/_GRID)+1):
                for iz in range(floor(z1/_GRID),floor(z2/_GRID)+1):
                    self._buckets.setdefault((ix,iz),[]).append(shape)

    @property
    def has_terrain(self):
        return self._heights is not None and self._terrain is not None

    @property
    def has_buildings(self):
        return self._buildings is not None

    def ground_at(self, x, z):
        if self._heights is None or not (isfinite(x) and isfinite(z)):
            return None
        nz,nx = self._heights.shape
        if not (0 <= x < nx*3 and 0 <= z < nz*3):
            return None
        return float(self._heights[int(z/3),int(x/3)])

    def _inside(self, p):
        if not self.has_terrain:
            return False
        nz, nx = self._heights.shape
        return 0 <= p[0] < nx * 3 and 0 <= p[2] < nz * 3

    def terrain_clear(self, a, b):
        """Test the replay segment against piecewise-constant baked heights.

        This is a height-grid proxy, not a collision or visibility replay.
        """
        a, b = _point(a), _point(b)
        if a is None or b is None or a == b or not (self._inside(a) and self._inside(b)):
            return None
        a, b = np.asarray(a), np.asarray(b)
        d = b - a
        crossings = [np.array([0., 1.])]
        for axis in (0, 2):
            if d[axis] == 0:
                continue
            lo, hi = sorted((a[axis], b[axis]))
            edges = 3 * np.arange(floor(lo / 3) + 1, floor(hi / 3) + 1)
            crossings.append((edges - a[axis]) / d[axis])
        cuts = np.unique(np.concatenate(crossings))
        mid = (cuts[1:] + cuts[:-1]) * .5
        x = ((a[0] + mid * d[0]) / 3).astype(np.intp)
        z = ((a[2] + mid * d[2]) / 3).astype(np.intp)
        y = a[1] + cuts * d[1]
        ends = (a, b)
        if any(p[1] < self._heights[int(p[2] / 3), int(p[0] / 3)] for p in ends):
            return False
        return not bool(np.any(np.minimum(y[:-1], y[1:]) < self._heights[z, x]))

    def terrain_cost(self, a, b):
        """Total native-style cost, including the floor(distance)+1 baseline."""
        pa,pb = _point(a),_point(b)
        if pa is None or pb is None or not (self._inside(pa) and self._inside(pb)):
            return None
        a,b = np.array(pa,np.float32),np.array(pb,np.float32)
        d = b-a
        distance = np.sqrt((d[0]*d[0]+d[1]*d[1])+d[2]*d[2])
        if not (1e-5 < distance < len(_STEPS)):
            return None
        n = int(distance)+1
        direction = d/distance
        i = _STEPS[:n]
        nz,nx = self._terrain.shape
        x = np.clip((a[0]+i*direction[0]).astype(np.int32)//3,0,nx-1)
        z = np.clip((a[2]+i*direction[2]).astype(np.int32)//3,0,nz-1)
        raw = self._terrain[z,x]
        c = raw & 15
        # At close range the only stock nontrivial classes (2,15) both
        # satisfy the raw byte &2 bypass; all remaining increments are one.
        if distance <= 45:
            return float(n)
        y = a[1]+i*direction[1]
        eligible = (y-self._heights[z,x]) <= _HEIGHT[c]
        forest = (c == 2) & eligible
        dense = (c == 15) & eligible
        if not (forest.any() or dense.any()):
            return float(n)
        steps = np.ones(n,np.float32)
        steps[forest] = np.maximum(1.,np.arange(1,forest.sum()+1,dtype=np.float32)*.75-15.)
        steps[dense] = 1.+np.arange(1,dense.sum()+1,dtype=np.float32)*3.
        return float(np.add.accumulate(steps,dtype=np.float32)[-1])

    def building_anchor(self, uid):
        """Return the verified stock placement origin in native map coordinates."""
        return self._building_anchors.get(uid)

    def building_clear(self, time_ms, a, b, *, observer_building_id=None, target_building_id=None):
        """True=no modeled hit, False=modeled hit, None=unavailable/ambiguous.

        Callers may exempt the exact, independently verified garrison ID for
        each endpoint; a shape without a stock placement cannot be exempted.
        """
        a,b = _point(a),_point(b)
        if self._buildings is None or a is None or b is None or a == b or not isfinite(time_ms):
            return None
        if not all(0 <= p[axis] < 9000 for p in (a, b) for axis in (0, 2)):
            return None
        candidates = {}
        for ix in range(floor(min(a[0],b[0])/_GRID),floor(max(a[0],b[0])/_GRID)+1):
            for iz in range(floor(min(a[2],b[2])/_GRID),floor(max(a[2],b[2])/_GRID)+1):
                for shape in self._buckets.get((ix,iz),()):
                    candidates[shape.uid] = shape
        uncertain = False
        exempt = tuple(uid for uid in (observer_building_id, target_building_id)
                       if type(uid) is int and uid in self._building_anchors)
        for uid,shape in candidates.items():
            if uid in exempt:
                continue
            old_hit = any(box.intersects(a,b) for box in shape.boxes)
            n = bisect_right(self._change_times.get(uid,()),time_ms)
            if not n:
                if old_hit:
                    return False
                continue
            slots = self._changes[uid][:n]
            outcomes = {old_hit}
            for _, slot in slots:
                options = (shape.remnants if slot == -1 else
                           (shape.remnants[slot],) if slot is not None and 0 <= slot < len(shape.remnants) else (None,))
                for boxes in options or (None,):
                    if boxes is None:
                        # No authored candidate to bound actual shape: preserve
                        # uncertainty for stock-box crossings in this proxy.
                        if old_hit:
                            outcomes.add(False)
                    else:
                        outcomes.add(any(box.intersects(a,b) for box in boxes))
            if outcomes == {True}:
                return False
            uncertain |= len(outcomes) > 1
        return None if uncertain else True


def _stop(cancelled):
    if cancelled is not None and cancelled():
        raise InterruptedError


def _load_raster(root, spec, cancelled):
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    name, filename, fingerprint, cab, settings_id, bake_id, *shape = spec
    width, height = shape[0] if shape else (3000, 3000)
    path = root / 'PC' / filename
    digest = sha256()
    with path.open('rb') as src:
        for block in iter(lambda: src.read(1 << 20), b''):
            _stop(cancelled)
            digest.update(block)
    if digest.hexdigest() != fingerprint:
        raise ValueError('Unverified spotting raster bundle')
    bundle = Bundle(path)
    with bundle.file:
        node = next(n for n in bundle.nodes if n['name'] == cab)
        assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), cab).objects
        raw = assets[settings_id].get_raw_data()
        encoded = name.encode('ascii')
        at = (32 + len(encoded) + 3) & ~3
        if (unpack_from('<I', raw, 28) != (len(encoded),)
                or raw[32:32 + len(encoded)] != encoded
                or unpack_from('<4f', raw, at + 4) != (3 * width, 3 * height, width, height)
                or unpack_from('<iq', raw, at + 20) != (0, bake_id)):
            raise ValueError('Unverified spotting raster registration')
        _stop(cancelled)
        obj = assets[bake_id].parse_as_object()
        data = obj.image_data
        if (obj.m_Name != name + '_bake'
                or (obj.m_Width, obj.m_Height, obj.m_TextureFormat) != (width, height, 20)
                or len(data) != width * height * 16):
            raise ValueError('Unexpected spotting texture format')
        pixels = np.frombuffer(data, dtype='<f4').reshape(height, width, 4)
    h = np.empty((height, width), np.float32)
    classes = np.empty((height, width), np.uint8)
    for start in range(0, height, 64):
        _stop(cancelled)
        rows = pixels[start:start + 64]
        with np.errstate(over='ignore', invalid='ignore'):
            heights = rows[:, :, 0] * np.float32(1000) - np.float32(100)
            scaled = np.trunc(rows[:, :, 1] * np.float32(30))
        if (not np.isfinite(heights).all() or not np.isfinite(scaled).all()
                or (scaled < -(2**31)).any() or (scaled >= 2**31).any()):
            raise ValueError('Invalid spotting raster values')
        h[start:start + 64] = heights
        classes[start:start + 64] = (scaled.astype(np.int32) & 255).astype(np.uint8)
    return h, classes


def _local(objects, ref):
    if ref['m_FileID']:
        raise ValueError('External building prefab reference')
    return objects[ref['m_PathID']]


def _components(objects, go):
    return [_local(objects,row['component']) for row in go['m_Component']]


def _prefab_boxes(objects, root, placement):
    go = root.parse_as_dict()
    transform, = (obj for obj in _components(objects,go) if obj.type.name == 'Transform')
    pending = [(transform,placement,go,True)]
    visited = set()
    boxes = []
    while pending:
        transform,parent,go,is_root = pending.pop()
        if transform.path_id in visited or len(visited) >= 4096:
            raise ValueError('Invalid building transform hierarchy')
        visited.add(transform.path_id)
        if not go['m_IsActive']:
            continue
        data = transform.parse_as_dict()
        if is_root:
            # Root translation/rotation come from bank; retain authored prefab scale.
            matrix = parent @ _transform((0,0,0),(0,0,0,1),_xyz(data['m_LocalScale']))
        else:
            matrix = parent @ _transform(_xyz(data['m_LocalPosition']),
                                         tuple(data['m_LocalRotation'][k] for k in 'xyzw'),_xyz(data['m_LocalScale']))
        if go['m_Layer'] == 11:
            for obj in _components(objects,go):
                if not obj.type.name.endswith('Collider'):
                    continue
                collider = obj.parse_as_dict()
                if not collider['m_Enabled'] or collider['m_IsTrigger']:
                    continue
                if obj.type.name != 'BoxCollider':
                    raise ValueError('Unsupported layer-11 collider')
                boxes.append(BuildingBox._from_matrix(_xyz(collider['m_Center']),_xyz(collider['m_Size']),matrix))
        for ptr in data['m_Children']:
            child = _local(objects,ptr)
            child_go = _local(objects,child.parse_as_dict()['m_GameObject']).parse_as_dict()
            pending.append((child,matrix,child_go,False))
    return tuple(boxes)


def _scene_placements(root, scene, cancelled):
    if scene == 'suwalki':
        rows = _read_placements(scene)
        if len(rows) != 2085 or len({name.casefold() for _, name, _ in rows.values()}) != 49:
            raise ValueError('Unverified Suwalki building banks')
        return [(uid, name, tr) for uid, (_, name, tr) in rows.items()], None

    from badata.replay.replay_building_mesh import (_AIRBASE_INTACT, _DAM_INTACT, _FRONTIERS_INTACT,
                                      _IGNALINA_INTACT, _KALININGRAD_INTACT, _NARVA_INTACT,
                                      _OIL_INTACT, _RUDA_INTACT)

    legacy = {
        'airbase': (3253, _AIRBASE_INTACT), 'dam': (4213, _DAM_INTACT),
        'frontiers': (721, _FRONTIERS_INTACT), 'ignalina powerplant': (919, _IGNALINA_INTACT),
        'kaliningrad': (4668, _KALININGRAD_INTACT), 'narva': (2147, _NARVA_INTACT),
        'oil refinery': (2669, _OIL_INTACT), 'ruda': (861, _RUDA_INTACT),
    }
    if scene not in ADDITIONAL_BUILDING_MAPS and scene not in legacy:
        return [], None
    banks = dict(_scene_banks(root.parents[1] / 'data.unity3d', scene))
    if scene in ADDITIONAL_BUILDING_MAPS:
        count, fingerprint = ADDITIONAL_BUILDING_MAPS[scene]
        digest = sha256()
        for name, raw in sorted(banks.items()):
            _stop(cancelled)
            digest.update(name.encode('utf-8') + b'\0' + pack('<I', len(raw)))
            digest.update(raw)
        if digest.hexdigest() != fingerprint:
            raise ValueError('Unverified building bank fingerprint')
        bindings = {name: ADDITIONAL_BUILDING_PREFABS[name][:2] for name in banks}
    else:
        count, specs = legacy[scene]
        bindings = {name: (pid, prefab) for name, pid, prefab, _ in specs}
    if banks.keys() != bindings.keys():
        raise ValueError('Unverified building bank keys')
    rows = []
    for name, raw in banks.items():
        _stop(cancelled)
        poses = tuple(_bank_transforms(raw))
        if len(set(poses)) != len(poses):
            raise ValueError('Duplicate building bank placement')
        for tr in poses:
            try:
                uid, _ = _building_id(tr)
            except ValueError:
                uid = None
            rows.append((uid, name, tr))
    if len(rows) != count:
        raise ValueError('Unverified building bank count')
    counts = Counter(uid for uid, _, _ in rows if uid is not None)
    # Keep unidentifiable placements as occluders, but never exempt them.
    return [(uid if counts[uid] == 1 else (i,), name, tr)
            for i, (uid, name, tr) in enumerate(rows)], bindings


def _load_buildings(root, placements, bindings, cancelled):
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    names = {name.casefold() for _, name, _ in placements}
    pinned = {pid: (key.casefold(), prefab) for key, (pid, prefab) in (bindings or {}).items()}
    # The filename carries a build-specific hash. Require the same unique
    # resource bundle as the 3D viewer, then verify the archive and prefabs.
    paths = tuple((root / 'PC').glob('mapresources_assets_all_*.bundle'))
    if len(paths) != 1:
        raise ValueError('Missing or ambiguous stock building bundle')
    bundle = Bundle(paths[0])
    with bundle.file:
        node = next(n for n in bundle.nodes if n['name'] == 'CAB-122b74272950f7c9bec4626f18b64fdd')
        objects = SerializedFile(EndianBinaryReader(NodeStream(bundle,node)),Environment(),node['name']).objects
        catalog = next(obj for obj in objects.values() if obj.type.name == 'AssetBundle')
        roots = {entry['asset']['m_PathID'] for _,entry in catalog.parse_as_dict()['m_Container']
                 if entry['asset']['m_FileID'] == 0}
        assets = {}
        # Cache each authored transform hierarchy in prefab coordinates. World
        # boxes are instantiated below using the original bank quaternion/TRS.
        unit = np.eye(4)
        for uid in pinned if bindings is not None else roots:
            _stop(cancelled)
            obj = objects[uid]
            if not pinned and (obj.type.name != 'GameObject' or obj.peek_name().casefold() not in names):
                continue
            if pinned:
                name, prefab = pinned[uid]
                if obj.type.name != 'GameObject' or obj.peek_name() != prefab:
                    raise ValueError('Unverified stock prefab binding')
            else:
                name = obj.peek_name().casefold()
            if name in assets:
                raise ValueError('Duplicate stock prefab name')
            boxes = _prefab_boxes(objects,obj,unit)
            if bindings is None and len(boxes) != 1:
                raise ValueError('Unverified intact prefab box set')
            initializers = tuple(c for c in _components(objects,obj.parse_as_dict()) if c.type.name == 'MonoBehaviour'
                                 and unpack_from('<iq',c.get_raw_data(),16) == (1,-2309987005828486782))
            if len(initializers) > 1 or (not initializers and (boxes or bindings is None)):
                raise ValueError('Unverified stock building initializer')
            slots = _remnant_slot_ids(initializers[0],objects) if initializers else None
            rems = tuple(_prefab_boxes(objects,objects[i],unit) if i is not None else None for i in slots or ())
            assets[name] = boxes,rems
        if assets.keys() != names:
            raise ValueError('Missing stock prefab')
    def place(boxes,matrix):
        if boxes is None:
            return None
        result = []
        for box in boxes:
            original = np.linalg.inv(np.vstack((box.inverse,(0,0,0,1))))
            result.append(BuildingBox._from_matrix((0,0,0),(2,2,2),matrix@original))
        return tuple(result)
    built = []
    for uid, name, tr in placements:
        _stop(cancelled)
        matrix = _transform(tr[:3],tr[3:7],tr[7:])
        boxes,rems = assets[name.casefold()]
        built.append(BuildingShape(uid, place(boxes, matrix), tuple(place(r, matrix) for r in rems),
                                   anchor=tr[:3]))
    return built


def _building_changes(streams,cancelled):
    """Forward requests and nonretroactive checkpoint candidate observations."""
    changes = {}
    def packets(session):
        for time,_,packet in iter_session_messages(session,validate_envelope=False):
            _stop(cancelled)
            for code,kind,raw in iter_native_packets(packet):
                if not code and kind in (0x54,0x55):
                    yield time,kind,raw
    def snapshot(time,raw):
        for uid,state in decode_building_snapshot(raw).items():
            slot = state.native_remain_index
            if slot >= 0 or state.health <= 0:
                changes.setdefault(uid,[]).append((time,0 if slot == -1 else slot))
    for t,k,raw in packets(streams.session):
        if k == 0x54:
            row = decode_building_change(raw)
            changes.setdefault(row.building_id,[]).append((t,row.native_remain_index))
        else:
            snapshot(t,raw)
    for point,data in streams.snapshots:
        for _,k,raw in packets(data):
            if k == 0x55:
                snapshot(point.time_ms,raw)
    return changes


_ERRORS = (ReplayError, OSError, ValueError, LookupError, RuntimeError, TypeError, EOFError,
           ImportError, AttributeError, OverflowError, StopIteration, StructError, np.linalg.LinAlgError)


def build_spotting_geometry(scene, *, streams=None, cancelled=None):
    """Load verified terrain and registered stock building proxies independently.

    `streams` supplies replay requests and checkpoint observations. Without
    streams only stock poses are modeled. Changed geometry is an authored
    box alternative at the recorded placement, not a simulated physics pose;
    unknown/missing slots can affect the stock contact, but cannot bound
    moving geometry outside modeled boxes. No smoke or recorded visibility.
    """
    empty = SpottingGeometry(None,None,None)
    scene_key = (scene or '').casefold()
    spec = FOREST_BAKES.get(scene_key)
    try:
        _stop(cancelled)
        root = _addressables(None)
        if root is None:
            return empty
    except (InterruptedError, *_ERRORS):
        return empty
    heights = classes = None
    if spec is not None:
        try:
            heights, classes = _load_raster(root, spec, cancelled)
        except InterruptedError:
            return empty
        except _ERRORS:
            pass
    anchors = {}
    try:
        placements, bindings = _scene_placements(root, scene_key, cancelled)
        if not placements:
            return SpottingGeometry(heights, classes, None)
        anchors = {uid: tr[:3] for uid, _, tr in placements if type(uid) is int}
        shapes = _load_buildings(root, placements, bindings, cancelled)
        changes = _building_changes(streams, cancelled) if streams is not None else None
        if changes and changes.keys() - anchors.keys():
            raise ValueError('Replay building state includes unmapped IDs')
        _stop(cancelled)
        return SpottingGeometry(heights, classes, shapes, changes, anchors=anchors)
    except InterruptedError:
        return empty
    except _ERRORS:
        return SpottingGeometry(heights, classes, None, anchors=anchors)
