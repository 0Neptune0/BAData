"""Named comparison definitions, stored separately from application preferences."""
import json
from dataclasses import asdict
from math import isfinite
from pathlib import Path

from badata.battle.dps_mechanics import DpsTarget
from badata.core.storage_paths import write_json_atomic


KINDS = {'Units', 'Weapons', 'Ammunitions'}
CONDITIONS = {'radar_on', 'low_altitude', 'forest'}


def _id(value):
    return type(value) in (str, int) and value != ''


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 1_000_000 and isfinite(value)


def _validate(saved):
    kind = saved['kind']
    source = saved['source']
    entries = saved['entries']
    baseline = saved['baseline']
    conditions = saved['conditions']
    target = saved['dps_target']
    if (kind not in KINDS or source is not None and not isinstance(source, str)
            or not isinstance(entries, list) or not entries
            or baseline is not None and (type(baseline) is not int or not 0 <= baseline < len(entries))
            or not isinstance(conditions, dict) or any(k not in CONDITIONS or type(v) is not bool
                                                     for k, v in conditions.items())
            or not isinstance(target, dict)):
        raise ValueError('Invalid comparison definition')
    for row in entries:
        options = row['options']
        if (not _id(row['id']) or not isinstance(row['label'], str)
                or not isinstance(options, list) or not all(map(_id, options))
                or kind != 'Units' and options):
            raise ValueError('Invalid comparison entry')
    if (set(target) != set(asdict(DpsTarget())) or target['kind'] not in ('infantry', 'vehicle', 'helicopter')
            or (target['armor'] is not None and not _number(target['armor']))
            or any(not _number(target[k]) for k in ('kinetic', 'chemical', 'distance', 'cover_reduction'))
            or target['cover_reduction'] > 100):
        raise ValueError('Invalid DPS target')


def load_comparisons(directory):
    path = Path(directory) / 'saved_comparisons.json'
    try:
        with path.open(encoding='utf-8') as file:
            data = json.load(file)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError('Invalid comparison file')
    try:
        for name, saved in data.items():
            if not name.strip():
                raise ValueError('Empty comparison name')
            _validate(saved)
    except (TypeError, KeyError, OverflowError) as exc:
        raise ValueError('Invalid comparison file') from exc
    return data


def save_comparisons(directory, comparisons):
    write_json_atomic(Path(directory) / 'saved_comparisons.json', comparisons)


def source_key(dm):
    return str(Path(dm.mod_dir).resolve()) if dm.mod_dir is not None else None


def make_comparison(dm, kind, items, baseline_index, conditions):
    return {
        'kind': kind,
        'source': source_key(dm),
        'entries': [{'id': item['Id'], 'label': item.get('__display') or item.get('Name') or str(item['Id']),
                     'options': [option['Id'] for option in (item.get('__options') or [])]} for item in items],
        'baseline': baseline_index,
        'conditions': dict(conditions),
        'dps_target': asdict(dm.dps_target),
    }


def resolve_comparison(dm, saved):
    """Resolve IDs against the current source without replacing missing records/options."""
    if saved['source'] != source_key(dm):
        raise ValueError('Wrong data source')
    kind = saved['kind']
    records = dm.id_maps.get(kind, {})
    items, missing = [], []
    baseline = None
    for index, row in enumerate(saved['entries']):
        record = records.get(row['id'])
        if record is None:
            missing.append((row['label'], None))
            continue
        if kind == 'Units':
            options = {option['Id']: option for mod in dm.get_unit_modifications(row['id'])
                       for option in dm.get_modification_options(mod['Id'])}
            unavailable = [str(key) for key in row['options'] if key not in options]
            if unavailable:
                missing.append((row['label'], ', '.join(unavailable)))
                continue
            record = dict(record, __options=[options[key] for key in row['options']])
        if index == saved['baseline']:
            baseline = len(items)
        items.append(record)
    return items, baseline, missing
