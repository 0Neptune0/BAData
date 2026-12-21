"""Read-only comparisons of loaded tables, retained stock generations and local archives."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from badata.data.data_manager import FILE_NAMES
from badata.data.data_snapshot import read_database_snapshot
from badata.replay.replay_mod_catalog import _package_version


PRIMARY = ('Units', 'Weapons', 'Ammunitions')
TABLES = (*PRIMARY, *(Path(file).stem for file in FILE_NAMES if Path(file).stem not in PRIMARY))
_LIMIT = 128 * 1024 * 1024


@dataclass(frozen=True)
class Snapshot:
    source: str
    label: str
    profile: str | None
    tables: dict


def capture(dm):
    profile = dm.battle_rules.fa_version
    version = profile or (_package_version(dm.mod_dir) if dm.mod_dir else None)
    source = 'Stock' if dm.mod_dir is None else 'FA' if version else str(dm.mod_dir)
    label = 'Stock' if dm.mod_dir is None else f'FA {version}' if version else dm.mod_dir.name
    if dm._table_resource_dir:
        label += ' · ' + dm.table_source.name[:15]
    return Snapshot(source, label, profile, dm.raw_data)


def candidates(dm):
    folder = dm.state_dir / 'version_history'
    if folder.is_dir():
        for path in sorted(folder.glob('*.json'), reverse=True):
            if re.search(r'_[0-9a-f]{64}\.json$', path.name):
                yield path.stem[:-65], path
    roots = [dm.resource_dir, dm.data_dir / 'unity_resource_data']
    if root := dm._table_resource_dir:
        roots.append(root.parent.parent if root.parent.name == 'generations' else root)
    for root in dict.fromkeys(p.resolve() for p in roots):
        for path in (root, *sorted((root / 'generations').glob('*'), reverse=True)):
            if path != root and (not re.fullmatch('[0-9a-f]{32}', path.name) or path.resolve() != path):
                continue
            if (path / 'database_manifest.json').is_file():
                if dm.mod_dir is None and dm._table_resource_dir and path == dm._table_resource_dir.resolve():
                    continue
                stamp = datetime.fromtimestamp((path / 'database_manifest.json').stat().st_mtime)
                yield f'Stock · {stamp:%Y-%m-%d %H:%M} · {path.name[:12]}', path


def save_snapshot(folder, snapshot):
    _index(snapshot.tables)
    payload = json.dumps(vars(snapshot), ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    if len(payload) > _LIMIT:
        raise ValueError('Snapshot exceeds 128 MiB')
    folder.mkdir(parents=True, exist_ok=True)
    title = re.sub(r'[^\w. -]', '_', snapshot.label)[:60]
    path = folder / f"{datetime.now():%Y-%m-%d %H-%M-%S} {title}_{sha256(payload).hexdigest()}.json"
    with NamedTemporaryFile(dir=folder, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_bytes(payload)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def read_snapshot(path):
    if path.is_dir():
        directory, tables, _ = read_database_snapshot(path, FILE_NAMES)
        return Snapshot('Stock', f'Stock · {directory.name[:15]}', None, tables)
    with path.open('rb') as stream:
        data = stream.read(_LIMIT + 1)
    if len(data) > _LIMIT or not path.stem.endswith('_' + sha256(data).hexdigest()):
        raise ValueError('Invalid archive checksum')
    snapshot = Snapshot(**json.loads(data))
    if (not isinstance(snapshot.label, str) or not isinstance(snapshot.source, str)
            or not snapshot.source or not snapshot.label
            or snapshot.profile not in (None, '0.9.12', '0.9.14')
            or snapshot.profile and snapshot.source != 'FA'):
        raise ValueError('Invalid archive identity')
    return snapshot


def _index(tables):
    result = {}
    for name in TABLES:
        rows = tables.get(name)
        # Loose data sources also represent unreadable files as empty lists.
        if not isinstance(rows, list) or not rows:
            raise ValueError(f'Invalid or missing table: {name}')
        indexed = {r['Id']: r for r in rows if isinstance(r, dict) and type(r.get('Id')) is int}
        if len(indexed) != len(rows):
            raise ValueError(f'Invalid or duplicate IDs: {name}')
        result[name] = indexed
    return result


def _owners(tables):
    """Trace both stock and optional mounts. These are possible impacts, not equipped items."""
    links = defaultdict(list)
    parent = {'Options': ('Modifications', 'ModificationId'), 'TurretWeapons': ('Turrets', 'TurretId'),
              'WeaponAmmunitions': ('Weapons', 'WeaponId'),
              'TransportAvailabilities': ('SpecializationAvailabilities', 'SpecializationAvailabilityId')}
    refs = {'ArmorId': 'Armors', 'MobilityId': 'Mobility', 'FlyPresetId': 'FlyPresets',
            'SensorId': 'Sensors', 'MainSensorId': 'Sensors', 'ExtraSensorId': 'Sensors',
            'AbilityId': 'Abilities', 'WeaponId': 'Weapons', 'PrimaryWeaponId': 'Weapons',
            'SpecialWeaponId': 'Weapons', 'AmmunitionId': 'Ammunitions', 'SmokeAmmunitionId': 'Ammunitions',
            'ReplaceUnitId': 'Units', 'TurretId': 'Turrets', 'SpecializationId': 'Specializations',
            'CountryId': 'Countries',
            **{f'Turret{i}Id': 'Turrets' for i in range(21)}, **{f'Ability{i}Id': 'Abilities' for i in (1, 2, 3)}}
    for name, rows in tables.items():
        for ident, row in rows.items():
            key = name, ident
            kind, field = parent.get(name, ('Units', 'UnitId'))
            if type(row.get(field)) is int and row[field] in tables[kind]:
                links[kind, row[field]].append(key)
            if name == 'TransportAvailabilities' and row.get('UnitId') in tables['Units']:
                links['Units', row['UnitId']].append(key)
            for field in refs.keys() & row.keys():
                if name in parent and field == parent[name][1]:
                    continue
                uid = row[field]
                if type(uid) is int and uid > 0 and uid in tables[refs[field]]:
                    links[key].append((refs[field], uid))
    owners = defaultdict(set)
    for uid in tables['Units']:
        stack = [('Units', uid)]
        while stack:
            key = stack.pop()
            if uid not in owners[key]:
                owners[key].add(uid)
                stack.extend(links.get(key, ()))
    return owners


def _pairs(table, old, new):
    # Unique internal names only provide migration candidates. Preserve reused IDs separately.
    moves = {}
    if table in PRIMARY:
        def signatures(rows):
            ids = defaultdict(list)
            for ident, row in rows.items():
                if row.get('Name'):
                    ids[row['Name'], row.get('Type'), row.get('CountryId')].append(ident)
            return ids
        left, right = signatures(old), signatures(new)
        for tag in left.keys() & right.keys():
            if len(left[tag]) == len(right[tag]) == 1 and left[tag] != right[tag]:
                moves[left[tag][0]] = right[tag][0]
    reserved = set(moves.values())
    pairs = [(i, moves.get(i, i if i in new and i not in reserved else None)) for i in sorted(old)]
    used = {j for _, j in pairs}
    return pairs + [(None, i) for i in sorted(new.keys() - used)]


@dataclass(frozen=True)
class Change:
    table: str
    name: str
    field: str
    old: object
    new: object
    kind: str
    units: frozenset


def _classify(table, key, a, b, same_source):
    if key.endswith('Id') or type(a) not in (int, float) or type(b) not in (int, float) or a == b:
        return 'edit'
    if same_source and a > 0 and b > 0:
        if (table, key) in (('Units', 'Cost'), ('Ammunitions', 'SupplyCost')):
            return 'buff' if b < a else 'nerf'
        if (table, key) in (('Armors', 'MaxHealthPoints'), ('Ammunitions', 'Damage')):
            return 'buff' if b > a else 'nerf'
    return 'up' if b > a else 'down'


def differences(before, current):
    old, new = _index(before.tables), _index(current.tables)
    past, now = _owners(old), _owners(new)
    mapped = dict(_pairs('Units', old['Units'], new['Units']))
    for table in TABLES:
        left, right = old[table], new[table]
        for i, j in _pairs(table, left, right):
            a, b = left.get(i), right.get(j)
            if a == b:
                continue
            row = b or a
            label = row.get('HUDName') or row.get('Name') or row.get('UIName') or table
            name = f'{label}  #{j if b else i}'
            owners = {mapped[uid] for uid in past.get((table, i), ()) if mapped[uid] is not None}
            owners = frozenset(owners.union(now.get((table, j), ())))
            if not a or not b:
                yield Change(table, name, 'Id', a, b, 'add' if b else 'remove', owners)
                continue
            uncertain = a.get('Name') != b.get('Name')
            if i != j:
                yield Change(table, name, 'Id', i, j, 'move', owners)
            for field in sorted((a.keys() | b.keys()) - {'Id'}):
                x, y = a.get(field), b.get(field)
                if x == y and type(x) is type(y) and field in a and field in b:
                    continue
                if field not in a or field not in b:
                    x, y = a.get(field, '∅'), b.get(field, '∅')
                stable = before.source == current.source and not uncertain and i == j and bool(a.get('Name'))
                kind = _classify(table, field, x, y, stable)
                if field == 'Name' and uncertain:
                    kind = 'identity'
                yield Change(table, name, field, x, y, kind, owners)
