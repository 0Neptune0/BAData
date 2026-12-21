import math
from badata.battle.combat_mechanics import firing_cycle
from badata.battle.dps_mechanics import (
    DEFAULT_DPS_TARGET, battle_armor_settings, dps_damage, dps_from_damage, estimate_dps,
)
from badata.i18n import i18n
from badata.i18n.i18n import tr


WEAPON_TYPE_NAMES = {
    0: "僵尸", 1: "突击步枪", 110: "主炮", 111: "火炮", 112: "迫击炮",
    113: "自走多管火箭炮武器系统", 114: "机炮",115: "防空炮", 116: "机炮",
    140: "火箭巢", 141: "机炮吊舱", 160: "低阻炸弹", 161: "高阻炸弹",
    162: "制导炸弹", 2: "精确射手步枪", 25: "无后坐力炮", 26: "中型机枪",
    27: "车载中型机枪", 28: "重机枪", 29: "转管机枪", 3: "狙击枪",
    30: "轻机枪", 4: "反器材步枪", 40: "霰弹枪", 5: "消音突击步枪",
    6: "战斗步枪", 60: "榴弹发射器", 61: "自动榴弹发射器",
    62: "无制导可复装火箭发射器", 63: "无制导一次性火箭发射器",
    64: "闪光弹", 80: "反坦克导弹", 81: "载具高爆反坦克导弹",
    82: "巡航导弹", 83: "弹道导弹", 84: "反辐射导弹", 85: "单兵防空导弹",
    86: "地对空导弹", 87: "雷达制导空对空导弹", 88: "红外制导空对空导弹",
    89: "空射反坦克导弹",
}


def get_weapon_type_name(type_id):
    """武器类型ID → 中文名称"""
    zh_name = WEAPON_TYPE_NAMES.get(type_id, f"{tr('类型 ')}{type_id}")
    return i18n.weapon_type_name(type_id, zh_name)


def get_unit_type_name(unit):
    """根据 Type, CategoryType, Role 综合判断单位类型名称"""
    u_type = unit.get("Type")
    cat_type = unit.get("CategoryType")
    role = unit.get("Role")

    if u_type == 2:
        return tr("步兵 (Infantry)")
    elif u_type == 8:
        return tr("直升机 (Helicopter)")
    elif u_type == 16:
        if role == 100:
            return tr("无人机 (Drone/UAV)")
        return tr("固定翼战机 (Aircraft)")
    elif u_type == 32:
        return tr("舰艇/水面单位 (Naval Ship)")
    elif u_type == 4:
        if role == 11:
            return tr("坦克 (Tank)")
        elif role in (10, 12):
            return tr("装甲步战/输送车 (IFV/APC)")
        elif role in (15, 16):
            return tr("防空系统 (Air Defense)")
        elif role in (130, 131, 132, 133):
            return tr("火炮/火箭炮 (Artillery/MLRS)")
        elif role == 14:
            return tr("后勤/运输车 (Logistics/Transport)")
        elif role == 13 or cat_type == 0:
            return tr("侦察/轻型车 (Recon/Light Vehicle)")
        return tr("其他地面车辆 (Other Ground)")

    return tr("未知类型 (Unknown)")


def parse_armor(text, default=10.0):
    """读取装甲输入；非有限数值不得进入图表计算。"""
    try:
        value = float(str(text).strip().removesuffix("mm"))
    except ValueError:
        return default
    return value if math.isfinite(value) and value >= 0 else default


def calculate_dps(weapon, ammo, dm=None):
    return estimate_dps(weapon, ammo, getattr(dm, "dps_target", DEFAULT_DPS_TARGET), battle_armor_settings(dm))


def _dps_with_source(weapon, ammo, dm):
    damage = dps_damage(ammo, getattr(dm, "dps_target", DEFAULT_DPS_TARGET), battle_armor_settings(dm))
    burst, sustained = dps_from_damage(firing_cycle(weapon), damage)
    return burst, sustained, _damage_source_text(damage)


def _damage_source_text(damage):
    parts = [f"{damage.source} = {damage.base:.4g}"]
    if damage.unsupported_target:
        parts.append(tr("弹药不能直接攻击该目标类型"))
    elif damage.out_of_range:
        parts.append(tr("超出有效射程"))
    if damage.falloff is not None:
        parts.append(f"{tr('距离衰减')} × {damage.falloff:.4g}")
    if damage.armor is not None:
        parts.append(f"{tr('装甲修正')} × {damage.armor:.4g}")
    if damage.cover is not None:
        parts.append(f"{tr('掩体修正（估算）')} × {damage.cover:.6g}")
    parts.append(f"{tr('有效单发伤害')}: {damage.effective:.4g}")
    return " · ".join(parts)


def _dps_steps(timing, damage, quantity, burst, sustained):
    if damage.unsupported_target:
        return tr("不支持直接攻击当前目标，爆发和持续 DPS 均为 0。")
    if damage.out_of_range:
        return tr("超出有效射程，爆发和持续 DPS 均为 0。")
    values = dict(hit=damage.effective, rounds=timing.magazine, total=damage.effective * timing.magazine,
                  shots=timing.shot_gaps, shot=timing.shot_interval, bursts=timing.burst_gaps,
                  gap=timing.burst_interval, firing=timing.firing, reload=timing.reload,
                  gate=timing.last_gate, cycle=timing.sustained, qty=quantity,
                  burst=burst * quantity, sustained=sustained * quantity)
    lines = ["每匣伤害：{hit:.6g} × {rounds} 发 = {total:.6g}",
             "射击用时：{shots} × {shot:.6g} 秒（连发内） + {bursts} × {gap:.6g} 秒（连发间） = {firing:.6g} 秒",
             "持续周期：{firing:.6g} + max({reload:.6g} 秒装填, {gate:.6g} 秒末发等待) = {cycle:.6g} 秒",
             "爆发 DPS：{total:.6g} ÷ {firing:.6g} × {qty} = {burst:.1f}" if timing.firing > 0 else
             "爆发 DPS：射击用时为 0，按每匣伤害计：{total:.6g} × {qty} = {burst:.1f}",
             "持续 DPS：{total:.6g} ÷ {cycle:.6g} × {qty} = {sustained:.1f}" if timing.sustained > 0 else
             "持续 DPS：周期为 0，记为 0.0"]
    return "\n".join(tr(line).format(**values) for line in lines)


def _calculate_unit_dps_for_compare(unit, dm):
    """计算单位总DPS（考虑当前配置），用于对比表格"""
    u_id = unit.get("Id")
    option_list = dm.get_unit_option_state(u_id)
    total_burst, total_sustained = loadout_dps(u_id, option_list, dm)
    return f"{total_burst:.1f}/{total_sustained:.1f}"


def loadout_dps(u_id, option_list, dm):
    effective_unit_id = u_id

    if option_list:
        for opt in option_list:
            replace_id, _ = dm.get_option_unit_replacement(opt)
            if replace_id > 0:
                effective_unit_id = replace_id
                break

    weapon_pairs = dm.get_unit_weapons_and_ammo(effective_unit_id, option_list)
    total_burst = 0.0
    total_sustained = 0.0
    for pair in weapon_pairs:
        b_dps, s_dps = calculate_dps(pair["weapon"], pair["ammo"], dm)
        qty = pair.get("quantity", 1)
        total_burst += b_dps * qty
        total_sustained += s_dps * qty
    return total_burst, total_sustained


def dps_target_text(target):
    kind = tr("步兵 (Infantry)") if target.kind == "infantry" else tr("载具")
    text = f"{kind} · {target_armor_text(target.kinetic, target.chemical, target.armor)}"
    if target.cover_reduction:
        text += f" · {tr('掩体减伤')} {target.cover_reduction:g}%"
    return text


def target_armor_text(kinetic, chemical, generic):
    if generic is not None:
        return tr("装甲值：{value:g}").format(value=generic)
    return f"{tr('抗穿: ')}{kinetic:.0f}{tr('mm | 抗破: ')}{chemical:.0f}mm"
