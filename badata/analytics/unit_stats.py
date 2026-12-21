"""Small per-match unit summaries for the replay library."""
from collections import Counter, defaultdict

from badata.replay.replay_reader import _report_loadouts


def _victim_costs(model, samples):
    """Credit only unique enemy deaths linked to an unambiguous sampled killer."""
    report, details = model.get('Summary'), model.get('Details')
    if not isinstance(report, dict) or not isinstance(details, dict):
        return {}
    players, deaths = report.get('Participants'), details.get('UnitDeaths')
    if not isinstance(players, list) or not isinstance(deaths, list) or not deaths:
        return {}
    players = [p for p in players if isinstance(p, dict) and type(p.get('Id')) is int]
    counts = Counter(p['Id'] for p in players)
    sides = {}
    for player in players:
        uid, side = player['Id'], player.get('TeamSide')
        if counts[uid] != 1 or type(side) is not int or side not in (0, 1):
            continue
        ours, theirs = ('ClientAlphaIds', 'ClientBravoIds') if side == 0 else ('ClientBravoIds', 'ClientAlphaIds')
        if ours in model and (not isinstance(model[ours], list) or model[ours].count(uid) != 1):
            continue
        if theirs in model and (not isinstance(model[theirs], list) or uid in model[theirs]):
            continue
        sides[str(uid)] = side
    roster = {}
    for net, player, uid, _ in _report_loadouts(details):
        if str(player) in sides:
            index = details['Units'][str(net)]['InfoIndex']
            roster[net] = (str(player), uid, details['UnitInfos'][index].get('Cost'))

    observed = {}
    for row in samples:
        net = row['id']
        observed[net] = (row['player'], row['type']) if net not in observed else None
    victims = Counter(d['VictimNetId'] for d in deaths if isinstance(d, dict)
                      and type(d.get('VictimNetId')) is int)
    costs = defaultdict(list)
    for death in deaths:
        if not isinstance(death, dict):
            continue
        killer, victim = death.get('KillerNetId'), death.get('VictimNetId')
        if (type(killer) is not int or type(victim) is not int or victims[victim] != 1
                or killer not in roster or victim not in roster):
            continue
        if observed.get(killer) != roster[killer][:2]:
            continue
        if victim in observed and observed[victim] != roster[victim][:2]:
            continue
        owner, _, cost = roster[victim]
        if sides[owner] != sides[roster[killer][0]] and type(cost) is int and 0 <= cost <= 0x7fffffff:
            costs[killer].append(cost)
    return costs


def summarize(model, analysis, is_fa=False):
    """One row per player and type. Times are relative to the session stream."""
    samples = analysis.get('units', ())
    credits = {} if is_fa or not samples else _victim_costs(model, samples)
    groups = {}
    for sample in samples:
        pid, uid = sample['player'], sample['type']
        if pid is None or uid is None or uid <= 0:
            continue
        pid = int(pid)
        start, lost = sample['first_ms'], sample['lost_ms']
        row = groups.setdefault((pid, uid), dict(
            player=pid, type=uid, first_ms=start, net=sample['id'],
            samples=0, losses=0, lifetime_ms=0, kills=None, gain=None))
        if start < row['first_ms']:
            row.update(first_ms=start, net=sample['id'])
        row['samples'] += 1
        row['losses'] += int(lost is not None)
        row['lifetime_ms'] += (lost if lost is not None else sample['last_ms']) - start
        costs = credits.get(sample['id'])
        if costs:
            row['kills'] = (row['kills'] or 0) + len(costs)
            row['gain'] = (row['gain'] or 0) + sum(costs)
    return {'rows': list(groups.values())}
