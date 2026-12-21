"""Aggregate native X/Z observations in a single scene, client and ruleset."""
from collections import defaultdict
from dataclasses import dataclass
from math import floor, isfinite
from pathlib import Path

from badata.replay import replay_reader as reader
from badata.replay.replay_scene import SceneReducer, iter_entity_events
from badata.replay.replay_unit_identity import creation_owner_id
from .career import verified_archive


def group_key(record):
    version, fa = record['version'], record['fa_version']
    single = record['digest'] if not version or version == '?' or fa == '?' else None
    return record['map_scene'], version, fa, single


@dataclass(slots=True)
class Cell:
    count: int = 0
    matches: int = 0
    sample: tuple | None = None


def _events(record, layer, start, end, cancelled):
    """Resolve each event against the live unit before its network ID can be reused."""
    with verified_archive(record, cancelled) as (archive, entries):
        session = reader._read(archive, entries[reader._STREAM], reader._MAX_STREAM)
    if not session:
        raise ValueError('Empty replay session')
    scene = SceneReducer()
    events = iter_entity_events(session, buildings=False, firing_events=layer == 'fire',
                                firing_missiles=True, until_ms=end, record_boundaries=True)
    previous = -1
    for index, (ms, code, rows) in enumerate(events):
        if not index % 512 and cancelled():
            raise InterruptedError
        if ms < previous:
            raise ValueError('Unordered replay session')
        previous = ms
        if code is None:
            continue
        targets = ()
        if ms >= start:
            if layer == 'fire' and code == 0x64 and not rows.sync_missile_transform:
                targets = (rows.source_net_id,)
            elif layer == 'loss' and code == 0xd1:
                targets = dict.fromkeys(rows)
        for net in targets:
            state = scene._units.get(net)
            if state is None:
                continue
            owner = creation_owner_id(state.custom_data)
            located = scene._located_unit(net, state)
            x, _, z = located.position if located else (None, None, None)
            yield owner, ms, net, x, z
        scene.apply(code, rows)


def _samples(record, store, layer, start, end, cancelled):
    if layer in ('fire', 'loss'):
        yield from _events(record, layer, start, end, cancelled)
        return
    data = store.load(record['digest'])
    if not data:
        raise ValueError('Analysis unavailable')
    for unit in data['units']:
        if cancelled():
            raise InterruptedError
        owner = int(unit['player']) if unit['player'] else None
        points = unit['points']
        if layer == 'first':
            ms = unit['first_ms']
            points = points[:1] if points and points[0][0] == ms else [(ms, None, None)]
        for ms, x, z in points:
            if start <= ms and (end is None or ms <= end):
                yield owner, ms, unit['id'], x, z


def aggregate(records, store, layer, player, side, start, end, size, cancelled, progress):
    if not records or len({group_key(r) for r in records}) != 1 or not records[0]['map_scene']:
        raise ValueError('A single map scene and version are required')
    cells = defaultdict(Cell)
    errors = []
    covered = missing = 0
    for i, record in enumerate(records):
        if cancelled():
            raise InterruptedError
        # Commit only complete matches. A late decoding error must not leak partial counts.
        local = defaultdict(Cell)
        skipped = 0
        try:
            for owner, ms, net, x, z in _samples(record, store, layer, start, end, cancelled):
                if player is not None and owner != player:
                    continue
                if side and record['players'].get(owner, {}).get('side') != side:
                    continue
                if x is None or z is None or not isfinite(x) or not isfinite(z):
                    skipped += 1
                    continue
                cell = local[floor(x / size), floor(z / size)]
                if len(local) > 65_536:
                    raise ValueError('Too many grid cells')
                cell.count += 1
                if cell.sample is None:
                    cell.sample = (record['digest'], ms, net, x, z)
        except Exception as exc:
            if cancelled():
                raise InterruptedError from exc
            errors.append(f"{Path(record['path']).name}  {exc}")
        else:
            covered += bool(local)
            missing += skipped
            for key, contribution in local.items():
                total = cells[key]
                if len(cells) > 65_536:
                    raise ValueError('Too many grid cells')
                total.matches += 1
                total.count += contribution.count
                total.sample = total.sample or contribution.sample
        progress(i + 1)
    return dict(cells=dict(cells), covered=covered, missing=missing, errors=errors)
