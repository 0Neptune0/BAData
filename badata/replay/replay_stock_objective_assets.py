"""Read authored objective geometry from installed stock network missions."""
from __future__ import annotations

from itertools import islice
from math import cos, isclose, isfinite, sin, tau
from pathlib import Path
import json
import re
import stat
import zipfile
import zlib

_MAX_ARCHIVE = 16 * 1024 * 1024
_MAX_MEMBER = 8 * 1024 * 1024
_MAX_OBJECTIVES = 128
_SEGMENTS = 96
_SCENE = re.compile(r'[A-Za-z0-9][A-Za-z0-9 _-]{0,99}')
_MISSIONS = Path('StreamingAssets', 'SharedMissions')
_EMPTY = (), ()


def _decrypt(raw):
    from badata.data.database_decoder import MARKER, DATABASE_KEY, Cipher, algorithms, modes, PKCS7

    offset = len(MARKER)
    if not raw.startswith(MARKER) or len(raw) < offset + 32 or (len(raw) - offset - 16) % 16:
        raise ValueError('invalid mission wrapper')
    decryptor = Cipher(algorithms.AES(DATABASE_KEY), modes.CBC(raw[offset:offset + 16])).decryptor()
    padded = decryptor.update(raw[offset + 16:]) + decryptor.finalize()
    unpadder = PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate mission JSON key')
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f'invalid mission JSON constant: {value}')


def _json_member(archive, info):
    with archive.open(info) as stream:
        encrypted = stream.read(_MAX_MEMBER + 1)
    if len(encrypted) != info.file_size:
        raise ValueError('invalid mission member size')
    return json.loads(_decrypt(encrypted).decode('utf-8-sig'),
                      object_pairs_hook=_unique_object, parse_constant=_invalid_constant)


def _shared_missions_root(path):
    if path is not None:
        path = Path(path).expanduser()
        if path.is_file():
            path = path.parent
        for candidate in (path / 'BrokenArrow_Data' / _MISSIONS, path / _MISSIONS, path):
            if candidate.is_dir():
                return candidate.resolve(strict=True)
        return None

    from badata.catalog.ba_icons import _steam_roots, _vdf_pairs

    checked = set()
    for steam in _steam_roots():
        libraries = _vdf_pairs(steam / 'steamapps' / 'libraryfolders.vdf', 'path')
        for library in (steam, *map(Path, libraries)):
            apps = (library / 'steamapps').resolve()
            if apps in checked:
                continue
            checked.add(apps)
            folders = _vdf_pairs(apps / 'appmanifest_1604270.acf', 'installdir')
            for folder in (*folders, 'broken_arrow'):
                if folder in ('', '.', '..') or any(c in folder for c in '/\\:\0'):
                    continue
                candidate = apps / 'common' / folder / 'BrokenArrow_Data' / _MISSIONS
                if candidate.is_dir():
                    return candidate.resolve(strict=True)
    return None


def _number(obj, name):
    value = obj[name]
    # Limit to plausible single-precision world transforms, excluding extreme
    # magnitudes that lose the entire footprint when added to its center.
    if type(value) not in (float, int) or not isfinite(value) or abs(value) > 1_000_000:
        raise ValueError('invalid mission transform component')
    return float(value)


def _clip(vertices, axis, bound, sign):
    """Clip an open convex ring to one axis-aligned rectangle edge."""
    result = []
    prev = vertices[-1]
    prev_out = sign * prev[axis] > bound
    for vertex in vertices:
        out = sign * vertex[axis] > bound
        if out != prev_out:
            fraction = (sign * bound - prev[axis]) / (vertex[axis] - prev[axis])
            other = prev[1 - axis] + fraction * (vertex[1 - axis] - prev[1 - axis])
            point = (sign * bound, other) if axis == 0 else (other, sign * bound)
            if not result or point != result[-1]:
                result.append(point)
        if not out and (not result or vertex != result[-1]):
            result.append(vertex)
        prev, prev_out = vertex, out
    if len(result) > 1 and result[0] == result[-1]:
        result.pop()
    return result


def _footprint(kind, x, z, hx, hz, qy, qw):
    norm = qy * qy + qw * qw
    c, s = (qw * qw - qy * qy) / norm, 2 * qw * qy / norm
    if kind == 0:
        ring = ((-hx, -hz), (hx, -hz), (hx, hz), (-hx, hz))
    else:
        # The native planar predicate is an open disk intersected with the
        # authored rectangle. For unequal sides clip the inscribed disk ring;
        # this cannot render area outside the native footprint.
        radius = max(hx, hz)
        ring = tuple((radius * cos(tau * i / _SEGMENTS), radius * sin(tau * i / _SEGMENTS))
                     for i in range(_SEGMENTS))
        if hx == hz:
            return tuple((x + dx, z + dz) for dx, dz in ring)
        for axis, bound in ((0, hx), (1, hz)):
            for sign in (-1, 1):
                ring = _clip(ring, axis, bound, sign)
    return tuple((x + c * dx + s * dz, z - s * dx + c * dz) for dx, dz in ring)


def _geometry(objects):
    if not isinstance(objects, list) or not 1 <= len(objects) <= 10_000:
        raise ValueError('unsupported mission objects')
    points, footprints, seen = [], [], set()
    for row in objects:
        uid, kind = row['_uid'], row['_type']
        if type(uid) is not int or not 0 < uid <= 2**31 - 1 or uid in seen or type(kind) is not int:
            raise ValueError('invalid or duplicate mission object identity')
        seen.add(uid)
        if kind != 15:
            continue
        label, zone = row['hudText'], row['zoneType']
        if (type(row['v']) is not int or row['v'] != 1
                or type(zone) is not int or zone not in (0, 1)
                or not isinstance(label, str) or not label.strip() or len(label) > 128
                or not label.isprintable()):
            raise ValueError('unsupported objective record')
        pos, scale, rotation = row['pos'], row['scale'], row['rotate']
        x, _, z = (_number(pos, key) for key in 'XYZ')
        sx, sy, sz = (_number(scale, key) for key in 'XYZ')
        qx, qy, qz, qw = (_number(rotation, key) for key in 'XYZW')
        if min(sx, sy, sz) <= 0 or qx != 0 or qz != 0 or not isclose(qy * qy + qw * qw, 1, abs_tol=1e-5):
            raise ValueError('unsupported objective transform')
        ring = _footprint(zone, x, z, sx / 2, sz / 2, qy, qw)
        if len(ring) < 3 or len(set(ring)) != len(ring):
            raise ValueError('degenerate objective footprint')
        points.append((uid, label, x, z))
        footprints.append((uid, ring))
        if len(points) > _MAX_OBJECTIVES:
            raise ValueError('too many objectives')
    return tuple(points), tuple(footprints)


def load_stock_objective_geometry(scene, scenario_name=None, objective_uids=None, *,
                                  shared_missions_root=None, spawn_records=None):
    """Return (center rows, footprint rows), or two empty tuples on mismatch.

    Pass the exact stock scenario name or ``None`` to derive it from the
    Unity scene. If given, ``objective_uids`` must match the entire authored
    set. A caller using ``None`` must corroborate the resulting IDs with the
    replay's own complete baseline before displaying dynamic geometry.
    ``shared_missions_root`` accepts either a game install or SharedMissions
    directory; otherwise discover the install through Steam.
    """
    if not isinstance(scene, str) or not _SCENE.fullmatch(scene) or scene != scene.strip():
        return _EMPTY
    name = scene + '_network'
    if scenario_name is not None and scenario_name != name:
        return _EMPTY
    try:
        requested = None
        if objective_uids is not None:
            requested = tuple(islice(objective_uids, _MAX_OBJECTIVES + 1))
            if (not 1 <= len(requested) <= _MAX_OBJECTIVES
                    or any(type(uid) is not int for uid in requested)
                    or len(set(requested)) != len(requested)):
                return _EMPTY
        root = _shared_missions_root(shared_missions_root)
        if root is None:
            return _EMPTY
        path = root / name / (name + '.bascr')
        if path.resolve(strict=True) != path:
            return _EMPTY
        return _load_mission(path, scene, name, requested, spawn_records=spawn_records)
    except (OSError, TypeError, ValueError, RuntimeError):
        return _EMPTY


def _fa_mission_path(root, hashes, name, guid):
    from badata.replay.replay_fa_visuals import _verified_file
    if (not re.fullmatch(r'\[FA\] [\w .\[\]()-]{1,150}', name) or name.endswith((' ', '.'))
            or not re.fullmatch(r'[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}', guid)
            or root != root.parent.parent / 'UserData/FreedomArrow'):
        raise ValueError('invalid Freedom Arrow scenario')
    relative = f'UserData/FreedomArrow/scenarios/{name}/{name}.bascr'
    path, _ = _verified_file(root.parent.parent, hashes, relative, _MAX_ARCHIVE)
    return path


def load_fa_objective_geometry(data, catalog):
    """Only use a verified, exact-version scenario with the full recorded zone set."""
    from badata.replay.replay_fa_visuals import _manifest_json, _regular_file, _PACKAGE_LIMIT
    seed = getattr(getattr(data, 'freedom_own', None), 'objective_seed', None)
    scenario = getattr(data, 'fa_scenario', None)
    if (not scenario or not seed or not getattr(catalog, 'root', None)
            or catalog.version != getattr(data.freedom_match, 'version', None)):
        return _EMPTY
    name, guid = scenario
    try:
        root = Path(catalog.root).absolute()
        manifest = _manifest_json(_regular_file(root, 'payload-manifest.json', _PACKAGE_LIMIT), _PACKAGE_LIMIT)
        if manifest.get('version') != catalog.version or not isinstance(manifest.get('sha256'), dict):
            return _EMPTY
        path = _fa_mission_path(root, manifest['sha256'], name, guid)
        return _load_mission(path, data.map_scene, name, dict(seed[1]), guid=guid)
    except (OSError, TypeError, ValueError, RuntimeError, KeyError):
        return _EMPTY


def _load_mission(path, scene, name, requested, *, guid=None, spawn_records=None):
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or not 22 <= info.st_size <= _MAX_ARCHIVE:
            return _EMPTY
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) != 3 or {member.orig_filename for member in members} != {
                'head.bam', 'objects.bam', 'nodes.bam',
            }:
                return _EMPTY
            for member in members:
                if (not 1 <= member.file_size <= _MAX_MEMBER or member.flag_bits & 1
                        or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                        or stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG)):
                    return _EMPTY
            head = _json_member(archive, archive.getinfo('head.bam'))
            if (not isinstance(head, dict) or head.get('map') != scene or head.get('name') != name
                    or (guid is None and head.get('author') != 'Steel Balalaika') or type(head.get('v')) is not int
                    or head['v'] != 3 or type(head.get('GameMode')) is not int or head['GameMode'] != 2
                    or 'guid' not in head or head['guid'] != guid):
                return _EMPTY
            objects = _json_member(archive, archive.getinfo('objects.bam'))
            points, footprints = _geometry(objects)
        if requested is not None and set(requested) != {row[0] for row in points}:
            return _EMPTY
        if spawn_records is not None:
            spawn_records.extend(row for row in objects if row['_type'] in (3, 10))
        return points, footprints
    except (ImportError, OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError,
            OverflowError, zipfile.BadZipFile, zlib.error, EOFError):
        return _EMPTY
