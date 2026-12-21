"""Named unit-wide parameters from verified serialized config layouts.

Select GameConfig through the profile referencing the active database, then
follow its config references. Campaign/default copies must not be combined.
"""
import hashlib
import json
import math
from pathlib import Path
import struct

from badata.battle.armor_mechanics import ARMOR_SETTINGS
from badata.data.data_snapshot import read_common_snapshot
from badata.core.storage_paths import write_json_atomic


PLANE_FIELDS = (
    "HighAltitude", "LowAltitude", "FuelRedZoneBaseValue", "FuelOrangeZoneSizeRatio",
    "DEATH_MASS", "DEATH_DRAG", "DEATH_ANGULAR_DRAG", "DEATH_ENGINE_POWER_MULT",
    "DEATH_ROTATE_POWER_MULT", "DEATH_START_EPOWER_MULT", "DEATH_START_RPOWER_MULT",
    "DEATH_BLAST_POWER_MULT", "UnitID", "FuelOutChance", "DeathChance",
    "StrafeMinLength", "StrafeMaxLength", "StrafeSearchRadius", "StrafeStartTimeOffset",
    "StrafeWeaponPointOffset", "BombingStartTimeOffset", "BombingStartTimeOffsetHighDrag",
    "BombDropOffset", "BombDropOffsetHighDrag", "BombDropOffsetAmmoAoeMult",
    "PlaneVsPlaneStopDistance", "PlaneVsPlaneEscapeDistance", "PlaneVsHeliDiveAngle",
    "PlaneVsHeliNoseUpExtraHeight", "PrecisionMinAllowedAngle",
    "PrecisionFlyAwayExtraDistance", "NextPointStepMultiplier", "EnableStratBomberCircling",
    "DecreaseSpeedAngle",
)
INFANTRY_FIELDS = (
    "BaseSquadSize", "InfantryDeathTime", "HorizontalTurretRotationSpeed",
    "StartMovingMaxDelay", "RunSpeed", "SprintSpeed", "KneelRunSpeed", "ProneRunSpeed",
    "ProneSprintSpeed", "RotationSpeed", "ShootAimRotationSpeed", "DistanceForSprint",
    "DistanceForSoldierStop",
)
SUPPLY_FIELDS = (
    "ResupplyRadius", "SupplyValueBought", "SupplyExchangeRate", "AmmoCostMultiplier",
    "RepairRate", "RepairCost", "HealingCost", "HealingRate", "AbilityResupplyRate",
    "AbilityMultiplierHeal", "AbilityMultiplierRepair", "AbilityMultiplierRearm",
    "ViewDistance", "ShowEnemySupplyRadius",
)
GAME_REFERENCES = (
    "MissionEditorConfig", "GameModeConfig", "UiConfig", "RestrictionsConfig", "CameraConfig",
    "CursorConfig", "BattleSystemSettings", "PlanesConfig", "TeamsColor", "FogOfWarConfig",
    "SupplyConfig", "LabelConfig", "InfantryConfig", "BuffConfig", "AiConfig", "ParachuteConfig",
    "InfocardConfig", "BuildingsConfig", "AudioConfig", "SettingsConfig", "MapCardsConfig",
    "UnitVFXConfig", "UserProgressConfig", "UserItemsConfig", "EpauletsConfig", "AddressableConfig",
    "NetworkDownloadingConfig",
)
GAME_FIELDS = (
    "DeckCategoryValueMargin", "PhysicsElasticity", "CoverSnapDistance", "CoverSnapSingleUnitModifier",
    "SprintSpeed", "GlobalForestSpeedMultiplier", "InfantryForestSpeedMultiplier",
    "HelicopterLowMultiplier", "HelicopterCrashLowAltitude",
)

FIELD_LABELS = {
    "HighAltitude": "通用高空基准 (m)", "LowAltitude": "通用低空基准 (m)",
    "EffectiveHighAltitude": "当前配置高空高度 (m)",
    "EffectiveLowAltitude": "当前配置低空高度 (m)",
    "DefaultFlightAltitude": "默认飞行高度 (m)",
    "FuelRedZoneBaseValue": "燃油红区基础飞行时间", "FuelOrangeZoneSizeRatio": "燃油橙区/红区比例",
    "DEATH_MASS": "坠毁质量", "DEATH_DRAG": "坠毁线性阻力", "DEATH_ANGULAR_DRAG": "坠毁角阻力",
    "DEATH_ENGINE_POWER_MULT": "坠毁引擎推力倍率", "DEATH_ROTATE_POWER_MULT": "坠毁旋转力倍率",
    "DEATH_START_EPOWER_MULT": "坠毁初始推力倍率", "DEATH_START_RPOWER_MULT": "坠毁初始旋转力倍率",
    "DEATH_BLAST_POWER_MULT": "坠毁爆炸冲量倍率", "UnitID": "弹射飞行员单位 ID",
    "FuelOutChance": "燃油耗尽弹射概率 (%)", "DeathChance": "被击毁弹射概率 (%)",
    "StrafeMinLength": "扫射最短距离", "StrafeMaxLength": "扫射最长距离",
    "StrafeSearchRadius": "扫射搜索半径", "StrafeStartTimeOffset": "扫射开始时间偏移",
    "StrafeWeaponPointOffset": "扫射开火点偏移", "BombingStartTimeOffset": "低阻炸弹投弹开始偏移",
    "BombingStartTimeOffsetHighDrag": "高阻炸弹投弹开始偏移", "BombDropOffset": "低阻炸弹最小间距",
    "BombDropOffsetHighDrag": "高阻炸弹最小间距", "BombDropOffsetAmmoAoeMult": "投弹间距爆炸范围倍率",
    "PlaneVsPlaneStopDistance": "空战减速距离", "PlaneVsPlaneEscapeDistance": "空战规避距离",
    "PlaneVsHeliDiveAngle": "攻击直升机俯冲角度", "PlaneVsHeliNoseUpExtraHeight": "攻击直升机拉起额外高度",
    "PrecisionMinAllowedAngle": "精确打击最小允许角度", "PrecisionFlyAwayExtraDistance": "精确打击脱离额外距离",
    "NextPointStepMultiplier": "后续航点步长倍率", "EnableStratBomberCircling": "战略轰炸机允许盘旋",
    "DecreaseSpeedAngle": "减速目标夹角", "BaseSquadSize": "小队基础命中框尺寸",
    "InfantryDeathTime": "步兵尸体保留时间", "HorizontalTurretRotationSpeed": "单兵武器水平转速",
    "StartMovingMaxDelay": "开始移动最大延迟", "RunSpeed": "单兵跑步速度",
    "SprintSpeed": "冲刺速度", "KneelRunSpeed": "蹲姿移动速度", "ProneRunSpeed": "匍匐移动速度",
    "ProneSprintSpeed": "匍匐冲刺速度", "RotationSpeed": "移动转向速度",
    "ShootAimRotationSpeed": "射击瞄准转向速度", "DistanceForSprint": "转为冲刺的距离阈值",
    "DistanceForSoldierStop": "单兵停止距离阈值（平方距离）", "AimingAnimationDuration": "瞄准动画时长",
    "SoldierScaleMax": "单兵模型最大缩放", "SoldierScaleMin": "单兵模型最小缩放",
    "DistanceBetweenSoldiers": "队形士兵间距", "DistanceBetweenSoldiersHangar": "军械库士兵间距",
    "ResupplyRadius": "补给半径", "SupplyValueBought": "单次购买补给价格",
    "SupplyExchangeRate": "补给兑换量", "AmmoCostMultiplier": "弹药返还费用倍率",
    "RepairRate": "载具每秒维修生命值", "RepairCost": "载具维修补给消耗",
    "HealingCost": "步兵治疗补给消耗", "HealingRate": "步兵每秒治疗生命值",
    "AbilityResupplyRate": "补给能力每秒恢复充能", "AbilityMultiplierHeal": "补给能力治疗倍率",
    "AbilityMultiplierRepair": "补给能力维修倍率", "AbilityMultiplierRearm": "补给能力装填时间倍率",
    "ViewDistance": "补给发现敌军距离", "ShowEnemySupplyRadius": "显示敌方补给半径",
    "HelicopterLowMultiplier": "直升机低空速度/加速度倍率",
    "HelicopterCrashLowAltitude": "直升机低空坠毁高度阈值 (m)",
    "InfantryForestSpeedMultiplier": "步兵森林速度倍率", "GlobalForestSpeedMultiplier": "森林速度通用倍率",
    "CoverSnapDistance": "掩体吸附距离", "CoverSnapSingleUnitModifier": "单单位掩体吸附距离倍率",
    "PhysicsElasticity": "单位碰撞弹性系数",
}


def resolve_flight_altitudes(config, preset):
    """SpawnUtils.InitAltitude + AircraftHelper.GetCurrentAltitude.

    OverrideAltitideRatio extends the HIGH altitude above the common baseline;
    it does not scale both altitudes. The game clamps it to [HighAltitude,
    float.MaxValue]. These are target heights above terrain, not live altitude
    during a turn, dive or bombing run.
    """
    high, low = config.get("HighAltitude"), config.get("LowAltitude")
    if not preset or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (high, low)):
        return None
    if preset.get("OverrideAltitude"):
        ratio = preset.get("OverrideAltitideRatio")
        if not isinstance(ratio, (int, float)) or not math.isfinite(ratio):
            return None
        effective_high = min(max(high + (high - low) * ratio, high), 3.4028234663852886e38)
    else:
        effective_high = high
    return {
        "EffectiveHighAltitude": effective_high,
        "EffectiveLowAltitude": low,
        "DefaultFlightAltitude": low if preset.get("LowAltitudeIsDefault") else effective_high,
    }


class Reader:
    def __init__(self, raw):
        self.raw, self.pos = raw, 28
        self.name = self.string()

    def value(self, fmt):
        size = struct.calcsize("<" + fmt)
        if self.pos + size > len(self.raw):
            raise ValueError("配置数据已截断")
        result = struct.unpack_from("<" + fmt, self.raw, self.pos)
        self.pos += size
        return result[0] if len(result) == 1 else result

    def count(self):
        value = self.value("i")
        if value < 0 or value > len(self.raw) - self.pos:
            raise ValueError("配置数组长度无效")
        return value

    def string(self):
        length = self.count()
        value = self.raw[self.pos:self.pos + length].decode("utf-8")
        self.pos = (self.pos + length + 3) & ~3
        return value

    def pointer(self):
        file_id, path_id = self.value("iq")
        return {"file_id": file_id, "path_id": path_id}

    def scalar(self, fmt="f"):
        value = self.value(fmt)
        self.pos = (self.pos + 3) & ~3
        if fmt == "B":
            if value not in (0, 1):
                raise ValueError("配置布尔值无效")
            return bool(value)
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("配置浮点值无效")
        return value


def decode_config(class_name, raw):
    reader = Reader(raw)
    if class_name == "BattleSystemSettings":
        # Verified serialized field order, including the two AnimationCurves.
        layout = ("f f f f f f f f f f curve f B B B f f B B B f f f f f f f f f f "
                  "enum B f i i f f f f f f f f f curve i array f f f f f f f f f f f B "
                  "f f f f f f f f f B B f f B B f f f f f q f f f f f f f f f f f f f f f f B").split()
        # The installed 624-byte profile moves four fields before the bomb settings
        # and adds one scalar. The bundled 620-byte profile uses the layout above.
        current_layout = len(raw) == 624
        if current_layout:
            layout = layout[:31] + layout[35:54] + ["f"] + layout[54:58] + ["B", "f", "i", "i"] + layout[58:]
        values = []
        for kind in layout:
            if kind == "curve":
                for _ in range(reader.count()):
                    reader.value("ffffiff")
                reader.value("iii")
                values.append(None)
            elif kind == "array":
                values.append([reader.value("f") for _ in range(reader.count())])
            else:
                values.append(reader.scalar("I" if kind == "enum" else kind))
        fields = dict(zip(ARMOR_SETTINGS, values[-10:-6], strict=True))
        # Serialized field positions (not metadata field indices).
        bomb_index = 58 + current_layout
        fields.update(G=values[0], DISABLE_LASER_GUIDANCE_ON_BOMBING_RUN=values[bomb_index],
                      BOMBS_GRAVITY_MULTIPLYER=values[bomb_index + 1],
                      CQCTick=values[bomb_index + 6], CQCChance=values[bomb_index + 7],
                      BALLISTIC_MISSILES_APOAPSIS=values[31 if current_layout else 35],
                      MISSILE_GRAVITY_ACCELERATION_BEFORE_MOTOR_ACTIVATION=values[25],
                      START_LEAD_MISSILE_SPEED_PROPORTION=values[28],
                      FULL_LEAD_MISSILE_SPEED_PROPORTION=values[29])
        offset = -4 if current_layout else 0
        fields.update(INTERCEPTION_MINIMAL_TRAJECTORY_PROPORTION=values[38 + offset],
                      INTERCEPTION_MAXIMAL_TRAJECTORY_PROPROTION=values[39 + offset],
                      MISSILE_DECELERATION_PROPORTION=values[36 + offset],
                      CRUISE_MISSILE_TARGET_HEIGHT=values[40 + offset],
                      CRUISE_MISSILE_DIVE_ANGLE=values[41 + offset],
                      LOFT_GOING_STRAIGHT_DISTANCE_PROPORTION=values[47 + offset])
        fields.update(zip(("RANGE_MULTIPLIER_AGAINST_SEAD_PROJECTILES",
                           "RANGE_MULTIPLIER_AGAINST_NON_SEAD_PROJECTILES"), values[-3:-1], strict=True))
    elif class_name == "ConfigProfileDefinition":
        fields = {"id": reader.string(), "database": reader.pointer()}
        fields["entries"] = [{"id": reader.string(), "config": reader.pointer()}
                             for _ in range(reader.count())]
    elif class_name == "GameConfig":
        fields = {name: reader.pointer() for name in GAME_REFERENCES}
        # Build 27034064 adds campaign config names and one aligned flag
        # before the default profile's LagSwitch fields.
        if raw[reader.pos:reader.pos + 4] == b"\x02\x00\x00\x00":
            campaigns = tuple(reader.string() for _ in range(reader.count()))
            if campaigns != ("BalticCampaignConfig", "WOACampaignConfig"):
                raise ValueError("GameConfig: 未识别的战役配置列表")
            reader.scalar("B")
        # Serialized LagSwitch fields precede the movement settings. Unity aligns each scalar to four bytes.
        for kind in "BBBfifffiiifff":
            reader.scalar(kind)
        fields.update({name: reader.scalar() for name in GAME_FIELDS})
        # Movement and income fields precede the variable-length IncomeCurveItem list.
        for kind in 'HffiiififififiHHffffffff':
            reader.scalar(kind)
        for _ in range(reader.count()):
            reader.value('ff')
        reader.scalar()  # DespawnDelaySec
        values = [reader.scalar(kind) for kind in 'ffffffffBffffBfff']
        fields.update(zip(("RefundMultiplier", "RefundLostAmmoTimeMultiplier", "RepurchaseDelayFloor",
                           "RepurchaseDelayMultiplier", "PlanesRefundFloor", "PlanesRefundHPMultiplier", "PlanesRefundAmmoCoeff_K",
                           "PlanesRefundAmmoCoeff_P", "PlanesDeathIsMultiplierOfRefund",
                           "PlanesDeathRefundMultiplier", "MinimumRefundPercent", "MaximumRefundPercent",
                           "HealthCostMultiplier", "ResurrectionEnabled", "ResurrectDelayFloor",
                           "ResurrectDelayMultiplier", "PlanesDeathPenalty"), values, strict=True))
        for _ in range(3):
            reader.pointer()
        for _ in range(reader.count()):
            reader.pointer()  # DeathPresets
        reader.scalar()  # HangarUnitTurretDemoAcceleration
        for _ in range(3):
            reader.pointer()
    elif class_name == "PlanesConfig":
        types = {"FuelRedZoneBaseValue": "H", "PrecisionFlyAwayExtraDistance": "H",
                 "UnitID": "i", "FuelOutChance": "I", "DeathChance": "I",
                 "EnableStratBomberCircling": "B"}
        fields = {name: reader.scalar(types.get(name, "f")) for name in PLANE_FIELDS}
    elif class_name == "SupplyConfig":
        types = {"SupplyValueBought": "i", "SupplyExchangeRate": "i", "ShowEnemySupplyRadius": "B"}
        fields = {name: reader.scalar(types.get(name, "f")) for name in SUPPLY_FIELDS}
    elif class_name == "InfantryConfig":
        fields = {name: reader.scalar("I" if name == "BaseSquadSize" else "f") for name in INFANTRY_FIELDS}
        reader.pointer()  # Hangar animator
        reader.pointer()  # Battle animator
        for _ in range(reader.count()):
            reader.string()
        for _ in range(reader.count()):
            reader.scalar("I")  # SoldierState enum serialized in a 4-byte slot
            for _ in range(reader.count()):
                reader.string()
            for _ in range(reader.count()):
                reader.value("i")
        fields.update({name: reader.scalar() for name in (
            "AimingAnimationDuration", "SoldierScaleMax", "SoldierScaleMin",
            "DistanceBetweenSoldiers", "DistanceBetweenSoldiersHangar")})
    else:
        raise ValueError(f"未知通用配置格式: {class_name}")
    if reader.pos != len(raw):
        raise ValueError(f"{class_name}: 配置长度与已验证结构不符")
    return fields


def _raw(root, record):
    path = (root / record["raw_file"]).resolve()
    if root not in path.parents:
        raise ValueError("配置原始文件路径越界")
    raw = path.read_bytes()
    if record.get("raw_sha256") and hashlib.sha256(raw).hexdigest() != record["raw_sha256"]:
        raise ValueError("配置原始文件摘要不符")
    return raw


def _resolve(records, origin, pointer):
    asset = origin["asset"]
    if pointer["file_id"]:
        asset = origin["externals"][pointer["file_id"] - 1]
    matches = [record for record in records if record.get("bundle") == origin["bundle"]
               and record["asset"] == asset and record["path_id"] == pointer["path_id"]]
    return matches[0] if len(matches) == 1 else None


def load_common_configs(resource_dir):
    root = Path(resource_dir).resolve()
    database_path = root / "database_manifest.json"
    if not database_path.exists():
        return {}
    database = json.loads(database_path.read_text(encoding="utf-8"))
    config_bytes = (root / "resource_configs.json").read_bytes()
    fingerprint = hashlib.sha256(config_bytes + database_path.read_bytes() + b"common-v12").hexdigest()
    cache_path = root / "unit_common_configs.json"
    if cache_path.exists():
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if cached.get("fingerprint") == fingerprint:
            return read_common_snapshot(root, database)
    records = json.loads(config_bytes)["configs"]
    profiles = [(record, decode_config("ConfigProfileDefinition", _raw(root, record)))
                for record in records if record["class"] == "ConfigProfileDefinition"]
    source = database["source"]
    selected = [(origin, profile) for origin, profile in profiles
                if origin["bundle"] == source["bundle"] and origin["asset"] == source["asset"]
                and profile["database"] == {"file_id": 0, "path_id": source["path_id"]}]
    if len(selected) != 1:
        raise ValueError("无法唯一确定当前数据库对应的通用配置档案")
    origin, profile = selected[0]
    game_records = [_resolve(records, origin, entry["config"]) for entry in profile["entries"]]
    game_records = [r for r in game_records if r and r["class"] == "GameConfig"]
    if len(game_records) != 1:
        raise ValueError("当前配置档案没有唯一 GameConfig")
    game = game_records[0]
    game_fields = decode_config("GameConfig", _raw(root, game))
    battle = _resolve(records, game, game_fields["BattleSystemSettings"])
    configs = {}
    for name in ("GameConfig", "PlanesConfig", "InfantryConfig", "SupplyConfig", "BattleSystemSettings"):
        record = game if name == "GameConfig" else _resolve(records, game, game_fields[name])
        if name == "BattleSystemSettings":
            record = battle
        if record is None or record["class"] != name:
            raise ValueError(f"缺少当前档案引用的 {name}")
        fields = game_fields if name == "GameConfig" else decode_config(name, record.get("_raw") or _raw(root, record))
        configs[name] = {"fields": {k: v for k, v in fields.items() if not isinstance(v, dict)},
                         "profile": profile["id"], "asset": record["asset"],
                         "path_id": record["path_id"], "raw_sha256": record.get("raw_sha256")}
    content = {"schema_version": 1, "database_sha256": database['raw_sha256'],
               "fingerprint": fingerprint, "configs": configs}
    write_json_atomic(cache_path, content)
    return configs


def unit_config_groups(unit, configs):
    """Return applicable scalar fields, preserving their configuration source."""
    unit_type = unit.get("Type")
    groups = []

    def add(name, keys=None):
        config = configs.get(name)
        if not config:
            return
        fields = config["fields"]
        values = {key: fields[key] for key in (keys or fields) if key in fields}
        if values:
            groups.append((name, values, config))

    if unit_type == 16:
        add("PlanesConfig")
    elif unit_type == 8:
        add("GameConfig", ("HelicopterLowMultiplier", "HelicopterCrashLowAltitude"))
    elif unit_type == 2:
        add("InfantryConfig")
        add("GameConfig", ("SprintSpeed", "InfantryForestSpeedMultiplier", "CoverSnapDistance",
                           "CoverSnapSingleUnitModifier"))
    elif unit_type == 4:
        add("GameConfig", ("GlobalForestSpeedMultiplier", "PhysicsElasticity"))
    if unit.get("Role") == 14:
        add("SupplyConfig")
    return groups
