"""Static capture zones and spawn points for the planner."""
from collections import Counter
from pathlib import Path
import re
from typing import NamedTuple

from .replay_stock_objective_assets import (
    _fa_mission_path, _load_mission, _number, _shared_missions_root, load_stock_objective_geometry,
)


class Objective(NamedTuple):
    name: str
    short: str
    x: float
    z: float
    ring: tuple


class Spawn(NamedTuple):
    side: int
    kinds: tuple[int, ...]
    number: int
    short: str
    x: float
    z: float


class ObjectiveLayout(NamedTuple):
    scenario: str
    version: str
    zones: tuple[Objective, ...]
    spawns: tuple[Spawn, ...] = ()


def _spawns(records):
    teams = {row['_uid']: row.get('teamSide') for row in records if row['_type'] == 3}
    codes = {1: 'G', 2: 'W', 4: 'H', 5: 'F'}
    counts = Counter()
    result = []
    for row in sorted(records, key=lambda r: r['_uid']):
        if row['_type'] != 10 or row.get('v') != 1 or row.get('visible') is not True:
            continue
        team, types = row.get('team'), row.get('spawnType2')
        if (not isinstance(team, dict) or team.get('type') != 3 or type(team.get('id')) is not int
                or not isinstance(types, list) or not types
                or any(type(k) is not int or k <= 0 for k in types)):
            continue
        side = teams.get(team['id'])
        if type(side) is not int or side not in (0, 1):
            continue
        try:
            x, z = _number(row['pos'], 'X'), _number(row['pos'], 'Z')
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        kinds = tuple(sorted(set(types)))
        counts[side, kinds] += 1
        code = ''.join(codes.get(k, f'[{k}]') for k in kinds)
        short = f'{"AB"[side]}·{code}{counts[side, kinds]}'
        result.append(Spawn(side, kinds, counts[side, kinds], short, x, z))
        if len(result) >= 128:
            break
    return tuple(sorted(result, key=lambda p: (p.side, p.kinds)))


def _zones(points, footprints):
    rings = dict(footprints)
    initials = Counter(label[0] for _, label, *_ in points)
    names = Counter(label for _, label, *_ in points)
    zones = []
    for uid, label, x, z in sorted(points, key=lambda row: (row[1], row[0])):
        # Airport has two separately authored Golf objectives.
        name = label if names[label] == 1 else f'{label} #{uid}'
        short = label[0] if initials[label[0]] == 1 else f'{label[0]}{uid}'
        zones.append(Objective(name, short, x, z, rings[uid]))
    return tuple(zones)


def _fa_layouts(scene, root, cancelled):
    from .replay_fa_visuals import _expected_hash, _manifest_json, _regular_file
    from .replay_mod_catalog import _package_identity

    if root != root.parent.parent / 'UserData/FreedomArrow' or root.resolve(strict=True) != root:
        return
    identity = _package_identity(root)
    if not identity:
        return
    version, hashes = identity
    limit = 2 * 1024 * 1024
    path = _regular_file(root, 'maps.json', limit)
    catalog = _manifest_json(path, limit, _expected_hash(hashes, 'UserData/FreedomArrow/maps.json'))
    rows = catalog.get('maps')
    if (type(catalog.get('version')) is not int or catalog['version'] != 1
            or not isinstance(rows, list) or len(rows) > 256):
        return
    seen = set()
    for row in rows:
        if cancelled():
            return
        if not isinstance(row, dict) or row.get('skirmish') is not False:
            continue
        name, size, guid = row.get('name'), row.get('size'), row.get('guid')
        if (not isinstance(size, str) or not re.fullmatch(r'[1-9]\d?v[1-9]\d?', size)
                or not isinstance(name, str) or not name.startswith(f'[FA] [{size}] ')
                or not isinstance(guid, str) or guid in seen):
            continue
        try:
            path = _fa_mission_path(root, hashes, name, guid)
        except (OSError, RuntimeError, ValueError):
            continue
        # The catalog's "base" is a display alias. Match the actual mission header.
        records = []
        points, rings = _load_mission(path, scene, name, None, guid=guid, spawn_records=records)
        spawns = _spawns(records)
        if points or spawns:
            seen.add(guid)
            yield ObjectiveLayout(name, version, _zones(points, rings), spawns)


def objective_layouts(scene, fa_dir, cancelled):
    layouts = []
    missions = _shared_missions_root(None)
    if missions is not None:
        records = []
        points, rings = load_stock_objective_geometry(
            scene, shared_missions_root=missions, spawn_records=records)
        spawns = _spawns(records)
        if points or spawns:
            layouts.append(ObjectiveLayout(scene + '_network', '', _zones(points, rings), spawns))
    if fa_dir and not cancelled():
        try:
            layouts.extend(_fa_layouts(scene, Path(fa_dir).absolute(), cancelled))
        except (OSError, RuntimeError, ValueError):
            # An absent or damaged optional package leaves the stock layer intact.
            pass
    return tuple(sorted(layouts, key=lambda layout: (bool(layout.version), layout.scenario)))
