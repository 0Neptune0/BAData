"""Detached, content-verified match reports for local cross-replay analysis."""
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from badata.replay import replay_reader as reader
from badata.replay.replay_freedom import MATCH_MEMBER, MAX_MATCH_BYTES, OWN_MEMBER, parse_freedom_match
from badata.replay.source_identity import stamp


def _count(value):
    return value if type(value) is int and 0 <= value <= 0x7fffffff else None


def _players(model):
    summary = model.get('Summary')
    participants = summary.get('Participants') if isinstance(summary, dict) else None
    if not isinstance(participants, list):
        return {}
    ids = Counter(p.get('Id') for p in participants if isinstance(p, dict) and _count(p.get('Id')))
    winner = _count(model.get('WinnerTeam'))
    result = {}
    for player in participants:
        if not isinstance(player, dict) or player.get('IsBot') is True:
            continue
        uid = _count(player.get('Id'))
        if not uid or ids[uid] != 1:
            continue
        side, name = _count(player.get('TeamSide')), player.get('Name')
        if side in (0, 1):
            teams = ('ClientAlphaIds', 'ClientBravoIds')
            ours, theirs = teams[side], teams[1 - side]
            if ((ours in model and (not isinstance(model[ours], list) or model[ours].count(uid) != 1))
                    or (theirs in model and (not isinstance(model[theirs], list) or uid in model[theirs]))):
                side = None
        result[uid] = dict(name=name[:100] if isinstance(name, str) and name.isprintable() else '',
                           country=_count(player.get('Country')) or None,
                           side=('Alpha', 'Bravo')[side] if side in (0, 1) else None,
                           won=(winner == side) if winner in (0, 1) and side in (0, 1) else None,
                           destroyed=_count(player.get('Destructions')), losses=_count(player.get('Losses')))
    return result


def _date(value):
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value)
        if date.tzinfo is not None:
            date = date.astimezone(timezone.utc)
        return date.replace(tzinfo=None).isoformat()
    except (ValueError, OverflowError):
        return None


@contextmanager
def verified_archive(row, cancelled):
    path = Path(row['path'])
    before = stamp(path)
    with path.open('rb') as file:
        count = reader._preflight(file)
        file.seek(0)
        digest = sha256()
        while chunk := file.read(1024 * 1024):
            if cancelled():
                raise InterruptedError
            digest.update(chunk)
        if digest.hexdigest() != row['digest']:
            raise ValueError('Replay content changed')
        with ZipFile(file) as archive:
            yield archive, reader._entries(archive, count)
    if stamp(path) != before or cancelled():
        raise InterruptedError('Replay read interrupted')


def read_record(row, store, cancelled):
    from badata.analytics.unit_stats import summarize

    with verified_archive(row, cancelled) as (archive, entries):
        model = reader._read_json(archive, entries[reader._MODEL]) if reader._MODEL in entries else {}
        if not isinstance(model, dict):
            raise ValueError('Invalid match report')
        meta = reader._read_json(archive, entries['metadata.json']) if 'metadata.json' in entries else {}
        if not isinstance(meta, dict):
            meta = {}
        if type(meta.get('fightId')) is int and type(model.get('Id')) is int and meta['fightId'] != model['Id']:
            raise ValueError('Mismatched fight ID')
        fa = '?' if OWN_MEMBER in entries or MATCH_MEMBER in entries else None
        if MATCH_MEMBER in entries:
            try:
                match = parse_freedom_match(reader._read_json(archive, entries[MATCH_MEMBER], MAX_MATCH_BYTES),
                                            expected_fight=model.get('Id'))
                if type(meta.get('fightId')) is not int or match.fight_id == meta['fightId']:
                    fa = match.version or '?'
            except ValueError:
                pass
    scene = meta.get('mapSceneName')
    if not isinstance(scene, str) or not scene.strip() or len(scene) > 128 or not scene.isprintable():
        scene = None
    data = store.load(row['digest'])
    duration = _count(model.get('Duration'))
    return dict(digest=row['digest'], path=row['path'], date=_date(model.get('Date')), version=row.get('version'),
                map=row.get('map'), map_scene=scene, fa_version=fa, fight_id=_count(model.get('Id')),
                duration_ms=duration * 1000 if duration else None, players=_players(model),
                units=summarize(model, data, is_fa=fa is not None))


def metrics(records, player):
    stats = [row['players'][player] for row in records]
    wins = [p['won'] for p in stats if p['won'] is not None]
    pairs = [p for p in stats if p['destroyed'] is not None and p['losses'] is not None]
    seconds = [row['duration_ms'] for row in records if row['duration_ms'] is not None]
    lost = sum(p['losses'] for p in pairs)
    return dict(n=len(stats), decisions=len(wins), wins=sum(wins), rate=sum(wins) / len(wins) if wins else None,
                pairs=len(pairs), destroyed=sum(p['destroyed'] for p in pairs), lost=lost,
                ratio=sum(p['destroyed'] for p in pairs) / lost if lost else None, durations=len(seconds),
                duration=round(sum(seconds) / len(seconds)) if seconds else None)
