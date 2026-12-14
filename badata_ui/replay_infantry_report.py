"""Describe verified stock infantry configurations without submitting geometry."""
from collections import Counter

from badata.i18n.i18n import tr
from badata.replay.replay_infantry import read_infantry_configuration
from badata.replay.replay_unit_identity import creation_option_ids, creation_unit_id


_NAMES = {135: 'Pogranichniki', 177: 'Green Berets'}
_TABLES = {'Modifications', 'Options', 'SquadMembers'}


def infantry_coverage_lines(units, manager):
    # DataManager sets these markers only after read_database_snapshot. Loose
    # tables have neither; raw_data and id_maps can include applied mod rows.
    if not (getattr(manager, '_table_resource_dir', None) or getattr(manager, 'unity_resource_path', None)):
        return ()
    tables = manager.base_tables
    if not _TABLES <= tables.keys():
        return ()

    net_ids = Counter(unit.net_id for unit in units)
    configurations, counts = {}, Counter()
    for unit in units:
        if net_ids[unit.net_id] != 1:
            continue
        try:
            unit_id = creation_unit_id(unit.custom_data)
            if unit_id not in _NAMES:
                continue
            key = unit_id, creation_option_ids(unit.custom_data)
        except ValueError:
            continue
        if key not in configurations:
            try:
                configurations[key] = read_infantry_configuration(tables, *key)
            except (KeyError, ValueError):
                configurations[key] = None
        if configurations[key] is not None:
            counts[key] += 1

    if not counts:
        return ()
    lines = [tr('已匹配原版步兵配装（当前帧唯一班组 NetId；成员为原版配置记录，不是幸存者，也不代表个体身份或站位）：')]
    for key, count in sorted(counts.items()):
        configuration = configurations[key]
        models = Counter(member.model_name for member in configuration.members)
        lines.append(tr('{name}：单位 {unit}，选项 {options} → 配置 {configured}，{count} 个班组；成员配置：{members}。').format(
            name=_NAMES[configuration.unit_id], unit=configuration.unit_id,
            options=', '.join(map(str, configuration.option_ids)), configured=configuration.configured_unit_id,
            count=count, members='，'.join(f'{name} × {amount}' for name, amount in models.items())))
    return tuple(lines)
