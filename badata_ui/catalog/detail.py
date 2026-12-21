import json
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QLabel, QLineEdit, QScrollArea, QSizePolicy, QTextEdit, QVBoxLayout, QWidget,
)
from badata.data.data_manager import DataManager
from badata.i18n import i18n
from badata.i18n.i18n import get_language, tr
from badata_ui.chart_toolbar import ChartToolFlow
from badata_ui.common.widgets import CollapsibleSectionWidget


class BaseDetailView(QWidget):
    """详情视图基类，提供通用的字段创建和布局管理"""

    FIELD_TRANSLATIONS = {
        # 基础通用
        "Id": "ID", "Name": "内部名称", "HUDName": "HUD名称", "Type": "类型",
        "CountryId": "国家", "Stealth": "隐蔽", "MaxStress": "最大压力",
        "InfantrySlots": "步兵槽位", "Length": "长度 (M)", "Width": "宽度 (M)",
        "Height": "高度 (M)", "ThumbnailFileName": "缩略图文件",
        "Cost": "费用", "ModelFileName": "模型文件", "PortraitFileName": "肖像文件",
        "HUDIcon": "HUD图标", "AudioPreset": "音频预设", "HUDMultiplier": "HUD倍率",
        # 武器相关
        "WeaponChannel": "武器通道", "WeaponPriority": "武器优先级",
        "AutoLoaded": "自动装填", "Silent": "静音", "CQC": "近战(CQC)",
        "IsRadarDependent": "依赖雷达", "IsVerticalLauncher": "垂直发射器",
        "IsLowAltDirectWeapon": "低空直射武器", "IsHighAltDirectWeapon": "高空直射武器",
        "IsUnderbarrel": "下挂武器", "CanBeMerged": "可合并",
        "CanShootOnTheMove": "移动射击", "AimTimeMin": "最小瞄准时间",
        "AimTimeMax": "最大瞄准时间", "MultiTargetTracking": "多目标跟踪",
        "SimultaneousTracking": "同时跟踪", "StabilizerQuality": "稳定器质量",
        "MagazineSize": "弹匣容量", "MagazineReloadTimeMin": "最小装填时间",
        "MagazineReloadTimeMax": "最大装填时间", "ReloadTime": "装填时间",
        "CooldownTime": "冷却时间", "TimeBetweenShots": "射击间隔",
        "TimeBetweenShotsInBurst": "连发射击间隔", "ShotsPerBurstMin": "最小连发数",
        "ShotsPerBurstMax": "最大连发数", "TimeBetweenBurstsMin": "最小爆发间隔",
        "TimeBetweenBurstsMax": "最大爆发间隔", "ShortGroundAttackBurst": "短距地面攻击连发数",
        "NormalGroundAttackBurst": "普通地面攻击连发数", "LongGroundAttackBurst": "长距地面攻击连发数",
        "LowerVerticalAngle": "最小俯角", "UpperVerticalAngles": "最大仰角",
        "VerticalRotationSpeed": "垂直旋转速度", "FlashPerShot": "每发闪光",
        # 弹药相关
        "FXPreset": "特效预设", "VfxCountPerShot": "每发特效数量",
        "VfxCountPerShotMax": "每发特效最大数量", "Airburst": "空爆",
        "SupplyCost": "补给费用", "ResupplyTime": "再补给时间",
        "Damage": "毁伤输出", "DamageVsInfantry": "对步兵伤害",
        "DamageVsTanks": "对坦克伤害", "StressDamage": "压力伤害",
        "DamageOverTimeDuration": "持续伤害时间", "IgnoreCover": "无视掩体",
        "TargetType": "目标类型", "ArmorTargeted": "装甲瞄准",
        "PenetrationAtMinRange": "最小距离穿深", "PenetrationAtGroundRange": "地面距离穿深",
        "PenetrationAt100m": "100m穿深", "PenetrationAt1000m": "1000m穿深",
        "NoDamageFalloff": "无伤害衰减", "TopArmorAttack": "攻顶装甲",
        "HealthAOERadius": "生命范围伤害半径", "StressAOERadius": "压力范围伤害半径",
        "OverpressureRadius": "超压半径", "RadioFuseDistance": "无线电引信距离",
        "CriticMultiplier": "暴击倍率", "CanBeIntercepted": "可被拦截",
        "CanBeTargeted": "可被瞄准", "TrajectoryType": "弹道类型",
        "MinimalRange": "最小射程", "GroundRange": "地面射程",
        "LowAltRange": "低空射程", "HighAltRange": "高空射程",
        "NonSeadProjectileRangeOverride": "非防空压制射程覆盖",
        "SeadProjectileRangeOverride": "防空压制射程覆盖",
        "OverflyHeight": "飞越高度", "MuzzleVelocity": "初速",
        "MaxSpeed": "最大速度", "Acceleration": "加速度",
        "DispersionHorizontalRadius": "水平散布半径", "DispersionVerticalRadius": "垂直散布半径",
        "DispersionMinimal": "最小散布", "LaunchMarginAngle": "发射余量角",
        "LoftAngle": "抛射角", "LoftHeight": "抛射高度",
        "AimTimeMinOverride": "瞄准时间覆盖(最小)", "AimTimeMaxOverride": "瞄准时间覆盖(最大)",
        "GenerateSmoke": "产生烟雾", "SmokeRadius": "烟雾半径",
        "SmokeDuration": "烟雾持续时间", "SmokeFadeDuration": "烟雾消散时间",
        "Seeker": "引导器", "LaserGuided": "激光制导", "SeekerAngle": "引导角",
        "MaxSeekerDistance": "最大引导距离", "CanReaquire": "可重新获取",
        "AimStartDelay": "瞄准起始延迟", "MainEngineIgnitionDelay": "主发动机点火延迟",
        "RotationSpeed": "旋转速度", "BurnTime": "燃烧时间",
        "PreEgnitionRotationSpeed": "预点火旋转速度",
        "PreventReloadWhileTracked": "追踪时禁止装填", "StripingIgnore": "剥离忽略",
        "IsTopArmorArmorAttack": "攻顶装甲攻击",
        # 能力（Abilities）
        "ECMAccuracyMultiplier": "ECM精度倍率",
        "IsRadar": "雷达",
        "RadarLowAltOpticsModifier": "低空视野修正",
        "RadarHighAltOpticsModifier": "高空视野修正",
        "RadarLowAltWeaponRangeModifier": "低空武器射程修正",
        "RadarHighAltWeaponRangeModifier": "高空武器射程修正",
        "RadarSwitchCooldown": "雷达切换冷却",
        "IsRadarStatic": "固定雷达",
        "IsLaserDesignator": "激光指示器",
        "LaserMaxRange": "激光最大范围",
        "LaserUsableInMove": "移动中可用激光",
        "IsInfantrySprint": "步兵冲刺",
        "SprintDuration": "冲刺持续时间",
        "SprintCooldown": "冲刺冷却",
        "IsSmoke": "烟雾能力",
        "SmokeAmmunitionId": "烟雾弹药ID",
        "SmokeAmmunitionQuantity": "烟雾弹药数量",
        "SmokeCooldown": "烟雾冷却",
        "IsAPS": "主动防护系统(APS)",
        "APSHitboxProportion": "APS命中判定比例",
        "APSQuantity": "APS数量",
        "APSCooldown": "APS冷却",
        "APSSupplyCost": "APS补给费用",
        "APSResupplyTime": "APS再补给时间",
        "IsDecoy": "诱饵能力",
        "DecoyFXPreset": "诱饵特效预设",
        "DecoyQuantity": "诱饵数量",
        "DecoyAccuracyMultiplier": "诱饵精度倍率",
        "DecoyDuration": "诱饵持续时间",
        "DecoyCooldown": "诱饵冷却",
        "DecoySupplyCost": "诱饵补给费用",
        "DecoyResupplyTime": "诱饵再补给时间",
        "IsResupplyAbility": "补给能力",
        "ResupplyIconType": "补给图标类型",
        "ResupplyRadius": "补给半径",
        "CanHeal": "可治疗",
        "CanRepair": "可维修",
        "CanResupply": "可补给",
        "ResupplyPoints": "补给点数",
        "CanSelfSupply": "可自补给",
        "CanWorkOnMove": "移动中可工作",
        "SupplyPointCost": "补给点消耗",
        "SupplyTargetsMask": "补给目标掩码",
        "IsSneakAbility": "潜行能力",
        "SneakCoverBonus": "潜行掩体加成",
        "SneakVehicleSpeedMultiplier": "潜行载具速度倍率",
        "IsArtilleryAutoFire": "火炮自动开火",
        # 机动参数
        "FlyPreset": "飞行预设", "IsDefault": "默认", "IsAmphibious": "两栖",
        "IsAirDroppable": "可空投", "Weight": "重量", "HeavyLiftWeight": "空运重量",
        "TurnRate": "转向速率", "MaxCrossCountrySpeed": "越野速度",
        "MaxSpeedRoad": "公路速度", "MaxSpeedReverse": "倒车速度",
        "MaxSpeedWater": "水上速度", "Agility": "灵活度", "ClimbRate": "爬升率",
        "IsChangeAltitude": "可变高度", "LoiteringTime": "滞空时间",
        "IsAfterburner": "加力", "AfterBurningLoiteringTime": "加力滞空时间",
        "FlyPresetId": "飞行预设ID",
        # 装甲参数
        "ArmorValue": "装甲值", "MaxHealthPoints": "生命值",
        "HeatArmorFront": "前抗破", "HeatArmorRear": "后抗破",
        "HeatArmorSides": "侧抗破", "HeatArmorTop": "顶抗破",
        "KinArmorFront": "前抗穿", "KinArmorRear": "后抗穿",
        "KinArmorSides": "侧抗穿", "KinArmorTop": "顶抗穿",
        # 传感器参数
        "OpticsGround": "地面视野", "OpticsLowAltitude": "低空视野",
        "OpticsHighAltitude": "高空视野",
        # 其他保留
        "Caliber": "口径", "ExplosiveRadius": "爆炸半径", "IsHE": "高爆弹",
        "IsAP": "穿甲弹", "IsATGM": "反坦克导弹", "IsGuided": "制导",
        "IsCluster": "集束弹药", "Tracer": "曳光弹", "Suppression": "压制",
        "TimeOfFlight": "飞行时间", "AreaEffect": "范围效果",
    }
    request_navigate = Signal(str, int)

    def __init__(self, dm: DataManager, parent=None):
        super().__init__(parent)
        self.dm = dm
        self.in_catalog = False
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(12, 12, 12, 12)
        self.main_layout.setSpacing(16)

    def _clear_layout(self, layout):
        """递归清空布局，删除所有子控件和子布局"""
        if layout is None:
            return
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            else:
                child_layout = item.layout()
                if child_layout is not None:
                    self._clear_layout(child_layout)
                    child_layout.deleteLater()

    def clear(self):
        self._clear_layout(self.main_layout)

    def show_navigation_target(self, field=None):
        target = self.findChild(QWidget, f"DossierField_{field}") if field else None
        if target is not None:
            parent = target.parentWidget()
            while parent is not None and parent is not self:
                if isinstance(parent, CollapsibleSectionWidget):
                    parent.set_expanded(True)
                parent = parent.parentWidget()
            tabs = getattr(self, "dossier_tabs", None)
            if tabs is not None:
                for index in range(tabs.count()):
                    page = tabs.widget(index)
                    if page.isAncestorOf(target):
                        tabs.setCurrentIndex(index)
                        if isinstance(page, QScrollArea):
                            point = target.mapTo(page.viewport(), target.rect().topLeft())
                            if not page.viewport().rect().contains(target.rect().translated(point)):
                                page.ensureWidgetVisible(target)
                        break
        else:
            target = getattr(self, "_dossier_name", None) or self.findChild(QLabel, "OrdnanceName")
        return target

    def create_section_header(self, title_text):
        lbl = QLabel(title_text)
        lbl.setProperty('orbit', 'heading')
        return lbl

    def create_field(self, label, value, is_combo=False, combo_items=None, is_blue=False, is_text_edit=False):
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        lbl = QLabel(label)
        lbl.setWordWrap(True)
        lbl.setProperty('orbit', 'meta')
        layout.addWidget(lbl)

        if is_text_edit:
            te = QTextEdit()
            te.setReadOnly(True)
            if isinstance(value, (list, dict)):
                content = json.dumps(value, ensure_ascii=False, indent=2)
            else:
                content = str(value)
            te.setPlainText(content)
            te.setProperty('orbit', 'mono')
            te.setFixedHeight(min(160, 40 + len(content) * 2))
            layout.addWidget(te)
        elif is_combo:
            cb = QComboBox()
            if combo_items:
                cb.addItems(combo_items)
            cb.setCurrentText(str(value))
            cb.setEnabled(False)
            layout.addWidget(cb)
        else:
            line = QLineEdit(str(tr("未提供") if value in (None, "") else value))
            line.setReadOnly(True)
            line.setMinimumWidth(0)
            line.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            if type(value) in (int, float):
                line.setAlignment(Qt.AlignRight)
            line.setToolTip(line.text())
            if is_blue:
                line.setProperty('orbit', 'key')
            layout.addWidget(line)

        return box

    def add_collapsible_section(self, title, content_widget):
        """将内容包装到一个自定义可折叠分组控件中，并添加到主布局"""
        section = CollapsibleSectionWidget(title, content_widget)
        self.main_layout.addWidget(section)
        return section

    @staticmethod
    def _relation_summary(record):
        from html import escape
        name = record.get('HUDName') or record.get('Name') or record.get('UIName') or ''
        lines = [f"{name} · ID {record.get('Id')}"]
        fields = ('Cost', 'MaxStress', 'Stealth', 'MagazineSize', 'ReloadTime', 'TimeBetweenShots',
                  'AimTimeMin', 'AimTimeMax', 'GroundRange', 'LowAltRange', 'HighAltRange', 'Damage',
                  'PenetrationAtGroundRange')
        lines.extend(f"{BaseDetailView._translate_key(key)}  {record[key]}" for key in fields
                     if record.get(key) is not None)
        return '<br>'.join(escape(line) for line in lines)

    @staticmethod
    def _translate_key(key):
        if get_language() == "en":
            return i18n.prettify_key(key)
        return BaseDetailView.FIELD_TRANSLATIONS.get(key, key)

    def _create_fields_grid(self, data, columns=3):
        """根据字段字典动态创建网格布局"""
        container = QWidget()
        grid = ChartToolFlow(container, gap=8)
        for key, value in data.items():
            wide = isinstance(value, (list, dict))
            field_box = self.create_field(self._translate_key(key), value, is_text_edit=wide)
            field_box.setObjectName(f"DossierField_{key}")
            em = field_box.fontMetrics().horizontalAdvance('M')
            field_box.setMinimumWidth(14 * em)
            if wide:
                field_box.setMaximumWidth(16777215)
                field_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            else:
                field_box.setMaximumWidth(max(190, 22 * em) if columns > 1 else 16777215)
            grid.addWidget(field_box)
        return container

    def create_compact_field(self, label, value):
        lbl = QLabel(f"{label}  {value if value is not None else '—'}")
        lbl.setTextFormat(Qt.PlainText)
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lbl.setProperty('orbit', 'meta')
        return lbl
