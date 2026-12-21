"""Stable chart keys, menu order and localized titles for both chart surfaces."""
from badata_ui.common.static_copy import caption

TITLES = (
    ('单位性能分布', 'Unit distribution'), ('同类性能百分位', 'Peer percentiles'),
    ('点数与性能前沿', 'Cost frontier'), ('各方向防护', 'Directional armor'),
    ('交战距离与胜率', 'Win rate by range'), ('交战生存率', 'Survival'),
    ('配装收益', 'Loadout waterfall'), ('火力构成', 'Firepower mix'),
    ('武器射程覆盖', 'Weapon coverage'), ('交战损伤过程', 'Damage timeline'),
    ('侦察与隐蔽', 'Detection vs stealth'), ('机动性能', 'Mobility'),
    ('补给需求', 'Supply demand'), ('单位对战热力图', 'Unit matchups'),
    ('累计伤害', 'Cumulative damage'), ('射击周期', 'Firing cycle'),
    ('滑动 DPS', 'Rolling DPS'), ('理论击杀时间', 'Time to kill'),
    ('有效输出热力图', 'Effective output'), ('优势弹种', 'Best ammunition'),
    ('射击时间分配', 'Cycle breakdown'), ('弹药续航', 'Endurance'),
    ('首发响应时间', 'First impact'), ('挂载平台差异', 'Platform comparison'),
    ('输出敏感度', 'Output sensitivity'), ('穿透余量', 'Penetration margin'),
    ('击杀发数热力图', 'Rounds to kill'), ('作用范围', 'Effect radii'),
    ('飞行时间', 'Flight time'), ('弹体速度', 'Projectile speed'),
    ('弹道同步遥测', 'Flight telemetry'), ('散布边界', 'Dispersion bounds'),
    ('补给效率', 'Supply efficiency'), ('目标适应性', 'Target suitability'),
    ('溢出伤害', 'Excess damage'), ('弹药性能分布', 'Ammunition distribution'),
)
TABLES = ('Units', 'Weapons', 'Ammunitions')
GROUPS = (range(1, 15), range(15, 26), range(26, 37))

PERFORMANCE = ('性能图表', 'Performance charts')
ADD = ('＋ 添加图表', '+ Add chart')
RADAR = ('配装雷达图', 'Loadout radar')
ORIGINAL = {
    'unit_radar': RADAR,
    'unit_burst_bar': ('单位爆发 DPS', 'Unit burst DPS'),
    'unit_sustained_bar': ('单位持续 DPS', 'Unit sustained DPS'),
    'weapon_burst_bar': ('武器爆发 DPS', 'Weapon burst DPS'),
    'weapon_sustained_bar': ('武器持续 DPS', 'Weapon sustained DPS'),
    'ammo_damage_bar': ('对步兵伤害', 'Damage against infantry'),
    'ammo_penetration_bar': ('地面穿深', 'Ground penetration'),
    'unit_resistance': ('不同单位的击杀发数', 'Rounds to kill by unit'),
    'dps_distance': ('总 DPS 与距离', 'Total DPS by distance'),
    'ammo_perf': ('弹药伤害与距离', 'Ammunition damage by distance'),
    'armor_damage': ('伤害与装甲', 'Damage by armor'),
    'weapon_range': ('武器射程与发射余量角', 'Weapon range and launch angle'),
    'penetration_distance': ('穿深与距离', 'Penetration by distance'),
    'turn_radius': ('转弯半径与速度', 'Turn radius by speed'),
    'turn_time': ('180° 转弯时间与速度', '180° turn time by speed'),
    'turn_arc': ('转弯轨迹', 'Turning arcs'),
    'mounted_envelope': ('挂载弹药包线', 'Mounted ammunition envelope'),
    'mounted_trajectory': ('挂载弹药轨迹', 'Mounted ammunition trajectories'),
    'trajectory_overlay': ('弹道叠加', 'Trajectory overlay'),
}
AMMO_TITLES = {
    'armor_damage': ('不同防护下的伤害与距离', 'Damage by distance and armor'),
    'mounted_envelope': ('弹药包线', 'Ammunition envelope'),
}
CLASSIC = {
    'Units': ('unit_radar', 'unit_burst_bar', 'unit_sustained_bar', 'unit_resistance',
              'dps_distance', 'ammo_perf', 'armor_damage', 'turn_radius', 'turn_time',
              'turn_arc', 'weapon_range', 'mounted_envelope', 'mounted_trajectory', 'trajectory_overlay'),
    'Weapons': ('weapon_burst_bar', 'weapon_sustained_bar', 'penetration_distance',
                'ammo_perf', 'armor_damage', 'weapon_range'),
    'Ammunitions': ('ammo_damage_bar', 'ammo_penetration_bar', 'penetration_distance',
                    'ammo_perf', 'armor_damage', 'mounted_envelope', 'trajectory_overlay'),
}


def title(table, key):
    if isinstance(key, int):
        return caption(TITLES[key-1])
    if key.startswith('telemetry_'):
        return title(table, int(key.split('_')[1]))
    if table == 'Ammunitions' and key in AMMO_TITLES:
        return caption(AMMO_TITLES[key])
    return caption(ORIGINAL[key]) if key in ORIGINAL else key


def chart_keys(table):
    return (*CLASSIC[table], *GROUPS[TABLES.index(table)])

