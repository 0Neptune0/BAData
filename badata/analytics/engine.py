"""Bounded, render-independent observations from a replay's main stream."""
from bisect import bisect_right
from collections import Counter
from math import dist, isfinite
from datetime import datetime
from zipfile import BadZipFile, ZipFile

from badata.replay import replay_reader as reader

from badata.replay.replay_objectives import build_objective_index, recorded_objective_uids
from badata.replay.replay_reader import ReplayError, read_playback
from badata.replay.replay_scene import ScenePlayback
from badata.replay.replay_transport import _fields
from badata.replay.replay_unit_identity import creation_unit_id


def _owner(payload):
    owner = None
    try:
        for field, wire, value in _fields(payload):
            if field == 4:
                if owner is not None or wire or value <= 0:
                    return None
                owner = value
    except ReplayError:
        return None
    return owner


def _metadata(path, data):
    # ReplayData exposes only Summary and Details, not the report header.
    if data.summary is None and data.details is None:
        return None, None
    try:
        with open(path, 'rb') as file:
            count = reader._preflight(file)
            with ZipFile(file) as archive:
                entries = reader._entries(archive, count)
                model = reader._read_json(archive, entries[reader._MODEL])
        if not isinstance(model, dict):
            return None, None
        date, version = model.get('Date'), model.get('ClientVersion')
        try:
            date = datetime.fromisoformat(date).isoformat()
        except (TypeError, ValueError):
            date = None
        return date, version if isinstance(version, str) and version.strip() else None
    except (OSError, ValueError, KeyError, BadZipFile, EOFError, RuntimeError):
        return None, None


def _nonnegative(value):
    return value if type(value) is int and value >= 0 else None


def _report_metrics(data, result):
    report = data.summary if isinstance(data.summary, dict) else {}
    players = report.get('Participants')
    if isinstance(players, list):
        ids = Counter(p['Id'] for p in players if isinstance(p, dict) and type(p.get('Id')) is int)
        by_id = {str(p['Id']): p for p in players if isinstance(p, dict)
                 and type(p.get('Id')) is int and ids[p['Id']] == 1}
        for player in result['players']:
            stats = by_id.get(player['id'], {})
            player['losses'] = _nonnegative(stats.get('Losses'))
            player['score'] = _nonnegative(stats.get('Points'))
    details = data.details if isinstance(data.details, dict) else {}
    roster, infos = details.get('Units'), details.get('UnitInfos')
    if not isinstance(roster, dict) or not isinstance(infos, list):
        return
    for unit in result['units']:
        row = roster.get(str(unit['id']))
        if not isinstance(row, dict) or row.get('NetId') != unit['id']:
            continue
        index = _nonnegative(row.get('InfoIndex'))
        if index is None or index >= len(infos) or type(row.get('ClientId')) is not int:
            continue
        info = infos[index]
        if (isinstance(info, dict) and type(info.get('UnitId')) is int and info['UnitId'] == unit['type']
                and str(row['ClientId']) == unit['player']):
            unit['cost'] = _nonnegative(info.get('Cost'))


def _losses(streams, result, cancelled):
    # The report's absolute death times are not session milliseconds.
    from badata_ui.replay_unit_history import build_unit_history
    history = build_unit_history(streams, cancelled=cancelled)
    if history.stream_error:
        result['warnings'].append(history.stream_error)
    if history.truncated:
        result['warnings'].append('Unit history truncated')
    recent = {}
    rows = iter(sorted(result['units'], key=lambda row: row['last_ms']))
    pending = next(rows, None)
    for event in history.overall:
        if event.kind not in ('death', 'create', 'remove'):
            continue
        while pending is not None and pending['last_ms'] < event.time_ms:
            recent[pending['id']] = pending
            pending = next(rows, None)
        unit = recent.pop(event.net_id, None)
        if event.kind != 'death':
            continue
        if unit is not None and event.time_ms - unit['last_ms'] <= result['step_ms']:
            unit['lost_ms'] = event.time_ms
        if len(result['events']) < 20000:
            result['events'].append(dict(ms=event.time_ms, kind='death', label=str(event.net_id),
                                         unit=event.net_id, x=None, z=None))


def _summary(result):
    peaks = {}
    for side in ('blue', 'red'):
        best = max((r for r in result['timeline'] if r[side] is not None),
                   key=lambda r: r[side], default=None)
        peaks[side] = dict(ms=best['ms'], count=best[side]) if best else None
    minutes = Counter(e['ms'] // 60000 for e in result['events'])
    if minutes:
        minute = min(minutes, key=lambda m: (-minutes[m], m))
        peaks['events'] = dict(ms=minute * 60000, count=minutes[minute])
    else:
        peaks['events'] = None
    result['peaks'] = peaks
    previous = {}
    for objective in result['objectives']:
        prior = previous.get(objective['zone'])
        if prior is not None and prior['owner'] is not None and prior['owner'] != -1:
            prior['held_ms'] = objective['ms'] - prior['ms']
        objective['held_ms'] = None
        previous[objective['zone']] = objective
    for key, peak in peaks.items():
        if peak is not None:
            result['events'].append(dict(ms=peak['ms'], kind='peak_' + key,
                                         label=str(peak['count']), unit=None, x=None, z=None))


def analyze(path, cancelled=None):
    """Times and closed holding intervals in ms; sampled XZ distance in scene units.

    Costs and participant points are report values, not a team score series.
    Event peaks use replay-minute buckets before adding the peak markers.
    """
    def check():
        if cancelled is not None and cancelled():
            raise InterruptedError('Replay analysis cancelled')

    check()
    data, streams = read_playback(path)
    check()
    names, sides = dict(data.player_names), dict(data.player_sides)
    warnings = list(data.warnings)
    events = [dict(ms=m.time_ms, kind='checkpoint' if m.is_checkpoint else 'phase' if m.is_room_phase else 'marker',
                   label=m.label, unit=None) for m in data.timeline[:10000]]
    date, version = _metadata(path, data)
    result = dict(map=data.map_name or data.map_scene, date=date, version=version,
                  duration_ms=data.duration_ms, coverage_ms=data.coverage_end_ms, warnings=warnings,
                  players=[], units=[], timeline=[], objectives=[], events=events)
    units = {}
    times = data.session_message_times_ms
    if streams is not None and times is not None and len(times):
        zones = recorded_objective_uids(streams, cancelled=cancelled)
        check()
        objectives = build_objective_index(streams, sorted(zones), cancelled=cancelled) if zones else None
        check()
        if objectives is not None:
            for zone, stamps, owners in objectives._tracks:
                check()
                for ms, owner in zip(stamps, owners):
                    if len(result['objectives']) >= 10000:
                        break
                    result['objectives'].append(dict(ms=ms, name=str(zone), zone=zone, owner=owner))
                    if len(events) < 20000:
                        events.append(dict(ms=ms, kind='objective', label=f'{zone}: {owner}', unit=None))
        end = times[-1]
        step = max(5000, (end + 719) // 720)
        result['step_ms'] = step
        previous = {}
        point_count = 0
        cursor = ScenePlayback(streams, 0)
        stamps = [*range(0, end, step), end]
        try:
            for ms in stamps:
                check()
                frame = cursor.advance(ms, cancelled=cancelled)
                counts = Counter()
                current = {}
                for i, unit in enumerate(frame):
                    if not i % 256:
                        check()
                    if not all(map(isfinite, unit.position)):
                        continue
                    uid = unit.net_id
                    old = previous.get(uid)
                    if old is None or old[0] != unit.custom_data:
                        if len(units) >= 10000:
                            continue
                        player = _owner(unit.custom_data)
                        model = creation_unit_id(unit.custom_data)
                        row = dict(id=uid, player=player, side=sides.get(player),
                                   type=model, name=str(model) if model is not None else None,
                                   first_ms=ms, last_ms=ms, lost_ms=None, category=None, cost=None,
                                   distance=None, points=[])
                        units[uid, ms] = row
                        if len(events) < 20000:
                            events.append(dict(ms=ms, kind='observed', label=str(uid), unit=uid,
                                               x=unit.position[0], z=unit.position[2]))
                    else:
                        row = old[1]
                        row['distance'] = (row['distance'] or 0) + dist(old[2][::2], unit.position[::2])
                        row['last_ms'] = ms
                    current[uid] = unit.custom_data, row, unit.position
                    counts[row['side']] += 1
                    if point_count < 100000 and len(row['points']) < 512:
                        x, _, z = unit.position
                        row['points'].append([ms, x, z])
                        point_count += 1
                result['timeline'].append(dict(ms=ms, total=len(current), messages=bisect_right(times, ms),
                                               blue_score=None, red_score=None, blue_value=None, red_value=None,
                                               blue=counts['Alpha'] if 'Alpha' in sides.values() else None,
                                               red=counts['Bravo'] if 'Bravo' in sides.values() else None))
                previous = current
        except ValueError as exc:
            warnings.append(str(exc))
    check()
    result['units'] = list(units.values())
    totals = Counter(row['player'] for row in units.values() if row['player'] is not None)
    for pid in sorted(names.keys() | sides.keys() | totals.keys()):
        result['players'].append(dict(id=str(pid), name=names.get(pid), side=sides.get(pid),
                                      units=totals.get(pid), losses=None, score=None))
    for row in result['units']:
        if row['player'] is not None:
            row['player'] = str(row['player'])
    for event in events:
        event.setdefault('x', None)
        event.setdefault('z', None)
    if (len(units) >= 10000 or len(events) >= 20000 or len(result['objectives']) >= 10000
            or sum(len(u['points']) for u in units.values()) >= 100000 or any(len(u['points']) >= 512 for u in units.values())):
        warnings.append('Analysis sample limit reached')
    _report_metrics(data, result)
    check()
    if 'step_ms' in result:
        _losses(streams, result, cancelled)
    check()
    result['objectives'].sort(key=lambda event: event['ms'])
    _summary(result)
    events.sort(key=lambda event: event['ms'])
    check()
    return result
