"""Display data for the fictional duel simulator's evidence reports."""
from collections import Counter

from badata.i18n.i18n import tr


REASONS = {
    'eliminated': '一方被消灭', 'mutual': '双方均被消灭', 'no_fire': '双方均未开火',
    'timeout': '达到时间上限', 'exhausted': '无后续交战事件',
}

AMMO_REASONS = {
    'no_stock': '无弹药库存', 'damage_over_time': '不模拟持续伤害弹药', 'no_range': '无有效射程',
    'below_minimum_range': '低于最小射程', 'above_maximum_range': '超出最大射程',
    'invalid_range': '射程数据无效', 'target_mask': '目标类型不匹配', 'armor_blocked': '装甲阻挡',
    'nonfinite_score': '伤害数据不可用', 'no_effect': '对当前目标无有效作用',
}

EVENTS = {
    'component_damage': '部件损坏',
    'air_stunned': '航空单位眩晕',
    'projectile_defense_fire': '发射弹体拦截弹',
    'projectile_destroyed': '弹体被击毁',
    'projectile_damaged': '弹体受损',
    'launch': '发射', 'hit': '直击', 'miss': '未造成目标伤害或压制', 'intercept': '主动防护拦截',
    'splash': '爆炸波及', 'friendly_splash': '爆炸波及自身', 'casualty': '小队减员',
    'suppression': '仅造成压制', 'calm': '恢复镇定', 'shocked': '进入受压状态', 'panicked': '进入恐慌状态',
    'proximity_burst': '引信近炸', 'building_hit': '建筑受损', 'building_destroyed': '建筑倒塌',
}


def sides():
    return tuple(map(tr, ('甲方', '乙方')))


def outcomes():
    return (*map(tr, ('甲方胜出', '乙方胜出')), tr('未分胜负'))


CQC_EVENTS = {'cqc_hit': 'CQB 命中', 'cqc_miss': 'CQB 未命中', 'cqc_ammo': 'CQB 弹药消耗'}
CQC_STOCK_NOTE = 'CQB 统计的是模型消耗的弹药，不是实际发射的弹体。'


def single_evidence(result, *, use_cqc=False):
    """Explain a detailed single result and point to the supporting timeline rows."""
    names = sides()
    reason = '双方均无 CQB 结算' if use_cqc and result.reason == 'no_fire' else REASONS[result.reason]
    lines = [tr('结束原因：{reason}').format(reason=tr(reason))]
    if use_cqc:
        lines.append(tr(CQC_STOCK_NOTE))
    labels = EVENTS | CQC_EVENTS
    totals = [0.0, 0.0]
    collapse = [0.0, 0.0]
    defeats = [None, None]
    launches = [None, None]
    counts = [Counter(), Counter()]
    by_weapon = {}
    references = {}
    row = 0
    for step in result.steps:
        loss = step.hp_loss
        for side, value in enumerate(loss):
            totals[side] += value
        if not use_cqc and any(t is not None and t < step.time for t in defeats):
            references.setdefault('after_defeat', (step, row, tr('生命归零后仍有事件结算')))
        collapse_victims = set()
        for contribution in step.hp_loss_sources:
            if contribution.kind == 'collapse':
                collapse_victims.add(contribution.victim)
                collapse[contribution.victim] += contribution.damage
        damage_rows = {}
        for index, event in enumerate(step.events, start=row):
            if event.victim is not None and loss[event.victim] and (
                (event.kind == 'building_destroyed' and event.victim in collapse_victims) or
                (event.kind != 'building_hit' and event.damage)
            ):
                damage_rows.setdefault(event.victim, index)
        if damage_rows:
            references.setdefault('first_loss', (step, min(damage_rows.values()), tr('首次掉血')))
        for side, hp in enumerate(step.health):
            if hp == 0 and defeats[side] is None:
                defeats[side] = step.time
                label = tr('{side}：生命值于 {time:.3f} s 归零').format(side=names[side], time=step.time)
                references['defeat', side] = (step, damage_rows.get(side, row), label)
        for event in step.events:
            if event.kind == 'launch' and launches[event.side] is None:
                launches[event.side] = step.time
            if event.kind in ('launch', 'intercept', 'hit', 'splash', 'miss', 'suppression', 'friendly_splash',
                              'building_destroyed', 'building_hit', 'proximity_burst', 'cqc_ammo', 'cqc_hit', 'cqc_miss'):
                owner = event.source if event.source is not None else event.side
                display_side = event.victim if event.kind == 'intercept' else owner
                counts[display_side][event.kind] += event.count
                if event.weapon:
                    by_weapon.setdefault((owner, event.weapon, event.ammunition), Counter())[event.kind] += event.count
                label = f'{names[display_side]} · {tr(labels[event.kind])} ×{event.count}'
                if event.weapon:
                    label += f' · {event.weapon} / {event.ammunition}'
                if event.damage:
                    label += ' · ' + tr('事件伤害 {damage:.2f} HP').format(damage=event.damage * event.count)
                if event.overpressure:
                    label += ' · ' + tr('超压按顶甲结算')
                references.setdefault((event.kind, owner, event.overpressure), (step, row, label))
            row += 1
    lines.append(tr('全局实际掉血：甲方 {left:g} HP · 乙方 {right:g} HP').format(left=totals[0], right=totals[1]))
    for side, name in enumerate(names):
        if use_cqc:
            if not result.eligible_rounds[side]:
                lines.append(tr('{side}：没有符合 CQB 条件的弹药').format(side=name))
            elif not result.shots[side]:
                lines.append(tr('{side}：有 CQB 可用弹药，但本局未消耗').format(side=name))
            lines.append(tr('{side}：CQB 命中 {hit} · 未命中 {miss}').format(
                side=name, hit=counts[side]['cqc_hit'], miss=counts[side]['cqc_miss']))
        elif launches[side] is not None:
            lines.append(tr('{side}：首次发射 {time:.3f} s').format(side=name, time=launches[side]))
        elif not result.eligible_rounds[side]:
            lines.append(tr('{side}：{reason}').format(side=name, reason=tr('没有符合开火条件的弹药')))
        elif defeats[side] is not None:
            lines.append(tr('{side}：{reason}').format(side=name, reason=tr(
                '有符合开火条件的弹药，但生命值归零（{time:.3f} s）时仍未发射；记录无法确定具体原因').format(
                    time=defeats[side])))
        else:
            lines.append(tr('{side}：{reason}').format(side=name, reason=tr(
                '有符合开火条件的弹药，但本局未发射；记录无法确定具体原因')))
        if defeats[side] is not None and (use_cqc or launches[side] is not None or not result.eligible_rounds[side]):
            lines.append(tr('{side}：生命值于 {time:.3f} s 归零').format(side=name, time=defeats[side]))
        if result.shots[side] and not result.diagnostics.opponent_hp_loss[side]:
            lines.append(tr('{side}：未记录对对方实际掉血的贡献').format(side=name))
        if not use_cqc and counts[side]:
            lines.append(tr('{side}：{reason}').format(side=name, reason=' · '.join(
                f'{tr(labels[kind])} ×{count}' for kind, count in counts[side].items())))
        if collapse[side]:
            lines.append(tr('{side}：建筑倒塌额外造成 {hp:g} HP 实际损失').format(side=name, hp=collapse[side]))
    if use_cqc and any(counts[side]['cqc_miss'] for side in range(2)):
        lines.append(tr('CQB 未命中的判定不消耗弹药。'))
    for (side, weapon, ammo), events in by_weapon.items():
        lines.append(f'{names[side]} · {weapon} / {ammo}：' + ' · '.join(
            f'{tr(labels[kind])} ×{count}' for kind, count in events.items()))
    for item in dict.fromkeys(result.diagnostics.excluded_ammo):
        lines.append(f'{names[item.side]} · {item.weapon} / {item.ammunition}：' + tr(AMMO_REASONS[item.reason]))
    evidence = []
    for step, row, label in sorted(references.values(), key=lambda value: (value[0].time, value[1])):
        detail = tr('本时刻实际掉血：甲方 {left:g} HP · 乙方 {right:g} HP').format(
            left=step.hp_loss[0], right=step.hp_loss[1])
        evidence.append((f'{step.time:.3f} s · {label} · {detail}', row))
    return '\n'.join(lines), evidence


def batch_evidence(analysis, *, outcome=None, transition=None, cqc_lineups=()):
    """Return localized summary and bounded (label, seed) replay choices."""
    lines, examples = [], []
    labels = outcomes()
    for index, lineup in enumerate(analysis.lineups):
        label = tr(('基准配置', '对照配置')[index])
        for position, (category, bucket) in enumerate(zip((tr('全部已完成局'), *labels), (lineup.overall, *lineup.by_outcome))):
            if transition is not None or (outcome is not None and position != outcome + 1) or not bucket.count:
                continue
            lines.append(f'{label} · {category} ({bucket.count})')
            if bucket.representative_seed is not None:
                examples.append((f'{label} · {category}', bucket.representative_seed))
            close_quarters = index in cqc_lineups
            if bucket.ending_reasons:
                reasons = REASONS | {'no_fire': '双方均未消耗 CQB 弹药'} if close_quarters else REASONS
                lines.append(' · '.join(f'{tr(reasons.get(reason, reason))} ×{n}' for reason, n in bucket.ending_reasons))
            for name, metrics in zip(sides(), bucket.sides):
                if close_quarters:
                    lines.append(tr('{side}：未耗弹 {idle}/{total} 局 · 耗弹但未造成对方掉血 {dry}/{total} 局 · 场均消耗弹药 {shots:.2f}').format(
                        side=name, idle=metrics.no_fire, total=bucket.count,
                        dry=metrics.no_damage - metrics.no_fire, shots=metrics.shots / bucket.count))
                    continue
                lines.append(tr('{side}：未开火 {idle}/{total} 局 · 开火未造成对方掉血 {dry}/{total} 局 · 发生拦截 {intercepted}/{total} 局 · 场均发射 {shots:.2f} · 场均拦截 {aps:.2f}').format(
                    side=name, idle=metrics.no_fire, total=bucket.count, dry=metrics.no_damage - metrics.no_fire,
                    intercepted=metrics.intercepted_any, shots=metrics.shots / bucket.count,
                    aps=metrics.aps_intercepts / bucket.count))
            lines.append('')
    if analysis.transitions is not None:
        lines.append(tr('同种子结果转移（基准 → 对照）'))
        if transition is None:
            lines.append(' | '.join(('', *labels)))
            for before, row in enumerate(analysis.transitions):
                lines.append(' | '.join((labels[before], *(str(cell.count) for cell in row))))
        for before, row in enumerate(analysis.transitions):
            for after, cell in enumerate(row):
                if transition is not None and transition != (before, after):
                    continue
                if transition is None and (before == after or not cell.count):
                    continue
                if not cell.count:
                    lines.append(f'{labels[before]} → {labels[after]}: 0')
                    continue
                label = f'{labels[before]} → {labels[after]}'
                if cell.representative_seed is not None:
                    examples.append((label, cell.representative_seed))
                lines.append(tr('{label}：{n} 对，甲/乙场均拦截变化 {a:+.2f}/{b:+.2f}').format(
                    label=label, n=cell.count, a=cell.change[0].aps_intercepts / cell.count,
                    b=cell.change[1].aps_intercepts / cell.count))
                lines.append(tr('甲/乙拦截次数减少：{a}/{n} 对 · {b}/{n} 对').format(
                    a=cell.intercepts_decreased[0], b=cell.intercepts_decreased[1], n=cell.count))
        lines.append(tr('诊断统计描述伴随现象，不单独证明因果；代表局仅供核对。'))
    return '\n'.join(lines).strip(), examples
