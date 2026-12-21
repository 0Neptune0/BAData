"""Bounded standalone map plans. Coordinates are always game-space X/Z metres."""
import json
from math import isfinite


MAX_MARKS = 256
MAX_VERTICES = 128
MAX_BYTES = 2 * 1024**2
_SIZES = {'text': (1, 1), 'unit': (1, 1), 'arrow': (2, 2), 'path': (2, MAX_VERTICES),
          'area': (3, MAX_VERTICES)}
RANGE_FIELDS = ('GroundRange', 'LowAltRange', 'HighAltRange')


def _number(value):
    return type(value) in (float, int) and isfinite(value)


def _identifier(value):
    return type(value) is int and 0 < value <= 0x7fffffff


def _check_mark(mark, bounds):
    if not isinstance(mark, dict) or mark.get('side') not in ('blue', 'red'):
        raise ValueError('Invalid mark')
    kind, points = mark.get('kind'), mark.get('points')
    if not isinstance(kind, str) or kind not in _SIZES or not isinstance(points, list):
        raise ValueError('Invalid shape')
    low, high = _SIZES[kind]
    if not low <= len(points) <= high:
        raise ValueError('Invalid point count')
    x0, z0, x1, z1 = bounds
    for point in points:
        if (not isinstance(point, list) or len(point) != 2 or not all(map(_number, point))
                or not (x0 <= point[0] <= x1 and z0 <= point[1] <= z1)):
            raise ValueError('Point outside map')
    fields = {'kind', 'side', 'points'}
    if kind == 'text':
        fields.add('label')
        label = mark.get('label')
        if not isinstance(label, str) or not label.strip() or len(label) > 80 or not label.isprintable():
            raise ValueError('Invalid annotation')
    if kind == 'unit':
        fields.update(('unit', 'options', 'ring', 'source'))
        options, ring = mark.get('options'), mark.get('ring')
        if (not isinstance(mark.get('source'), str) or not _identifier(mark.get('unit'))
                or not isinstance(options, list) or len(options) > 128
                or not all(map(_identifier, options)) or len(set(options)) != len(options)):
            raise ValueError('Invalid loadout')
        if ring is not None and (not isinstance(ring, list) or len(ring) != 4
                or not all(map(_identifier, ring[:2])) or ring[2] not in RANGE_FIELDS
                or not _number(ring[3]) or not 0 < ring[3] <= 100000):
            raise ValueError('Invalid range')
    if set(mark) != fields:
        raise ValueError('Invalid fields')


def read_plan(path, registration):
    with path.open('rb') as file:
        data = file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('File too large')
    plan = json.loads(data.decode('utf-8'))
    if not isinstance(plan, dict) or plan.get('format') != 'badata.tactics.1':
        raise ValueError('Invalid format')
    if plan.get('map') != registration:
        raise ValueError('Map mismatch')
    marks = plan.get('marks')
    if not isinstance(marks, list) or len(marks) > MAX_MARKS:
        raise ValueError('Invalid mark count')
    for mark in marks:
        _check_mark(mark, registration['bounds'])
    return marks


def encode_plan(registration, marks):
    for mark in marks:
        _check_mark(mark, registration['bounds'])
    plan = dict(format='badata.tactics.1', map=registration, marks=marks)
    data = json.dumps(plan, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if len(marks) > MAX_MARKS or len(data) > MAX_BYTES:
        raise ValueError('Plan too large')
    return data
