"""Native Stronghold Crusader AIC (AI Character) personality table helpers.

Stronghold Crusader stores all 16 built-in AI lords in a contiguous table at
AI_PERSONALITIES (0x023FC8E8), indexed by ai_slot * 676 (0x2A4 bytes = 169 int32s),
where ai_slot = 1..16 (1=rat, 2=snake, 3=pig, ..., 16=abbot; slot 0 is unused).
"""
from __future__ import annotations

try:
    from . import memory
except ImportError:
    import memory

AIC_STRIDE = 169 * 4  # 676 = 0x2A4 bytes per AI lord

AIC_FIELDS: tuple[str, ...] = (
    "WallDecoration", "Unknown001", "Unknown002", "Unknown003", "Unknown004", "Unknown005",
    "CriticalPopularity", "LowestPopularity", "HighestPopularity", "TaxesMin", "TaxesMax", "Unknown011",
    "Farm1", "Farm2", "Farm3", "Farm4", "Farm5", "Farm6", "Farm7", "Farm8",
    "PopulationPerFarm", "PopulationPerWoodcutter", "PopulationPerQuarry",
    "PopulationPerIronmine", "PopulationPerPitchrig",
    "MaxQuarries", "MaxIronmines", "MaxWoodcutters", "MaxPitchrigs", "MaxFarms",
    "BuildInterval", "ResourceRebuildDelay", "MaxFood",
    "MinimumApples", "MinimumCheese", "MinimumBread", "MinimumWheat", "MinimumHop",
    "TradeAmountFood", "TradeAmountEquipment", "AIRequestDelay",
    "MinimumGoodsRequiredAfterTrade", "DoubleRationsFoodThreshold",
    "MaxWood", "MaxStone", "MaxResourceOther", "MaxEquipment", "MaxBeer", "MaxResourceVariance",
    "RecruitGoldThreshold", "BlacksmithSetting", "FletcherSetting", "PoleturnerSetting",
    "SellResource01", "SellResource02", "SellResource03", "SellResource04", "SellResource05",
    "SellResource06", "SellResource07", "SellResource08", "SellResource09", "SellResource10",
    "SellResource11", "SellResource12", "SellResource13", "SellResource14", "SellResource15",
    "DefWallPatrolRallyTime", "DefWallPatrolGroups",
    "DefSiegeEngineGoldThreshold", "DefSiegeEngineBuildDelay", "Unknown072", "Unknown073",
    "RecruitProbDefDefault", "RecruitProbDefWeak", "RecruitProbDefStrong",
    "RecruitProbRaidDefault", "RecruitProbRaidWeak", "RecruitProbRaidStrong",
    "RecruitProbAttackDefault", "RecruitProbAttackWeak", "RecruitProbAttackStrong",
    "SortieUnitRangedMin", "SortieUnitRanged", "SortieUnitMeleeMin", "SortieUnitMelee",
    "DefDiggingUnitMax", "DefDiggingUnit",
    "RecruitInterval", "RecruitIntervalWeak", "RecruitIntervalStrong",
    "DefTotal", "OuterPatrolGroupsCount", "OuterPatrolGroupsMove", "OuterPatrolRallyDelay", "DefWalls",
    "DefUnit1", "DefUnit2", "DefUnit3", "DefUnit4", "DefUnit5", "DefUnit6", "DefUnit7", "DefUnit8",
    "RaidUnitsBase", "RaidUnitsRandom",
    "RaidUnit1", "RaidUnit2", "RaidUnit3", "RaidUnit4", "RaidUnit5", "RaidUnit6", "RaidUnit7", "RaidUnit8",
    "HarassingSiegeEngine1", "HarassingSiegeEngine2", "HarassingSiegeEngine3", "HarassingSiegeEngine4",
    "HarassingSiegeEngine5", "HarassingSiegeEngine6", "HarassingSiegeEngine7", "HarassingSiegeEngine8",
    "HarassingSiegeEnginesMax", "RaidRetargetDelay",
    "AttForceBase", "AttForceRandom", "AttForceSupportAllyThreshold", "AttForceRallyPercentage",
    "Unknown129", "AttAssaultDelay", "AttUnitPatrolRecommandDelay", "Unknown132",
    "SiegeEngine1", "SiegeEngine2", "SiegeEngine3", "SiegeEngine4",
    "SiegeEngine5", "SiegeEngine6", "SiegeEngine7", "SiegeEngine8",
    "CowThrowInterval", "Unknown142", "AttMaxEngineers",
    "AttDiggingUnit", "AttDiggingUnitMax",
    "AttUnitVanguard", "AttUnitVanguardMax",
    "AttMaxAssassins", "AttMaxLaddermen", "AttMaxTunnelers",
    "AttUnitPatrol", "AttUnitPatrolMax", "AttUnitPatrolGroupsCount",
    "AttUnitBackup", "AttUnitBackupMax", "AttUnitBackupGroupsCount",
    "AttUnitEngage", "AttUnitEngageMax",
    "AttUnitSiegeDef", "AttUnitSiegeDefMax", "AttUnitSiegeDefGroupsCount",
    "AttUnitMain1", "AttUnitMain2", "AttUnitMain3", "AttUnitMain4",
    "AttMaxDefault", "AttMainGroupsCount", "TargetChoice",
)

AIC_FIELD_INDEX: dict[str, int] = {name: i for i, name in enumerate(AIC_FIELDS)}

FARM_ENUM = {"None": 0x00, "WheatFarm": 0x1E, "HopFarm": 0x1F, "AppleFarm": 0x20, "DairyFarm": 0x21}
RESOURCE_ENUM = {
    "None": 0, "Wood": 0x02, "Hop": 0x03, "Stone": 0x04, "Iron": 0x06, "Pitch": 0x07,
    "Wheat": 0x09, "Bread": 0x0A, "Cheese": 0x0B, "Meat": 0x0C, "Apples": 0x0D, "Beer": 0x0E,
    "Flour": 0x10, "Bows": 0x11, "Crossbows": 0x12, "Spears": 0x13, "Pikes": 0x14,
    "Maces": 0x15, "Swords": 0x16, "LeatherArmors": 0x17, "IronArmors": 0x18,
}
UNIT_ENUM = {
    "None": 0x00, "Tunneler": 0x05, "EuropArcher": 0x16, "Crossbowman": 0x17, "Spearman": 0x18,
    "Pikeman": 0x19, "Maceman": 0x1A, "Swordsman": 0x1B, "Knight": 0x1C, "Ladderman": 0x1D,
    "Engineer": 0x1E, "Monk": 0x25, "ArabArcher": 0x46, "Slave": 0x47, "Slinger": 0x48,
    "Assassin": 0x49, "HorseArcher": 0x4A, "ArabSwordsman": 0x4B, "FireThrower": 0x4C,
}
SIEGE_ENUM = {
    "None": 0x00, "Catapult": 0x27, "Trebuchet": 0x28, "Mangonel": 0x29, "Tent": 0x32,
    "SiegeTower": 0x3A, "BatteringRam": 0x3B, "Shield": 0x3C, "TowerBallista": 0x3D, "FireBallista": 0x4D,
}
HARASSING_SIEGE_ENUM = {"None": 0x00, "Catapult": 0xBE, "FireBallista": 0x166}
TARGET_ENUM = {"Gold": 0, "Balanced": 1, "Closest": 2, "Any": 3, "Player": 4}
WORKSHOP_ENUMS = {
    "BlacksmithSetting": {"Maces": 0x15, "Swords": 0x16, "Both": -999},
    "FletcherSetting": {"Bows": 0x11, "Crossbows": 0x12, "Both": -999},
    "PoleturnerSetting": {"Spears": 0x13, "Pikes": 0x14, "Both": -999},
}
BOOL_ENUM = {"False": 0, "True": 1, "false": 0, "true": 1}

FIELD_ENUMS: dict[str, dict[str, int]] = {
    **{f"Farm{i}": FARM_ENUM for i in range(1, 9)},
    **{f"SellResource{i:02d}": RESOURCE_ENUM for i in range(1, 16)},
    **WORKSHOP_ENUMS,
    "SortieUnitRanged": UNIT_ENUM,
    "SortieUnitMelee": UNIT_ENUM,
    "DefDiggingUnit": UNIT_ENUM,
    "OuterPatrolGroupsMove": BOOL_ENUM,
    **{f"DefUnit{i}": UNIT_ENUM for i in range(1, 9)},
    **{f"RaidUnit{i}": UNIT_ENUM for i in range(1, 9)},
    **{f"HarassingSiegeEngine{i}": HARASSING_SIEGE_ENUM for i in range(1, 9)},
    **{f"SiegeEngine{i}": SIEGE_ENUM for i in range(1, 9)},
    "AttDiggingUnit": UNIT_ENUM,
    "AttUnitVanguard": UNIT_ENUM,
    "AttUnitPatrol": UNIT_ENUM,
    "AttUnitBackup": UNIT_ENUM,
    "AttUnitEngage": UNIT_ENUM,
    "AttUnitSiegeDef": UNIT_ENUM,
    **{f"AttUnitMain{i}": UNIT_ENUM for i in range(1, 5)},
    "TargetChoice": TARGET_ENUM,
}


def resolve_ai_slot(ai: int | str) -> int:
    if isinstance(ai, int) and not isinstance(ai, bool):
        if 1 <= ai <= 16:
            return ai
        raise ValueError(f"ai_slot must be 1..16, got {ai}")
    if isinstance(ai, str):
        key = ai.strip().lower()
        if key in memory.AI_ORDER:
            return memory.AI_ORDER.index(key) + 1
    raise ValueError(f"unknown AI lord: {ai!r}")


def aic_address(ai: int | str, field: str) -> int:
    if field not in AIC_FIELD_INDEX:
        raise ValueError(f"unknown AIC field: {field!r}")
    slot = resolve_ai_slot(ai)
    return memory.AI_PERSONALITIES + slot * AIC_STRIDE + 4 * AIC_FIELD_INDEX[field]


def resolve_aic_value(field: str, value) -> int:
    if field not in AIC_FIELD_INDEX:
        raise ValueError(f"unknown AIC field: {field!r}")
    if isinstance(value, bool):
        if field == "OuterPatrolGroupsMove":
            return int(value)
        raise ValueError(f"boolean not valid for AIC field {field!r}")
    if isinstance(value, int):
        if -(2 ** 31) <= value <= 2 ** 31 - 1:
            return value
        raise ValueError(f"int32 out of range for AIC field {field!r}: {value}")
    if isinstance(value, str):
        table = FIELD_ENUMS.get(field)
        if table is not None and value in table:
            return table[value]
        raise ValueError(f"invalid enum value {value!r} for AIC field {field!r}")
    raise ValueError(f"unsupported value type for AIC field {field!r}: {type(value).__name__}")


def apply_aic_override(pid, overrides: dict, *, ai_slot: int | str | None = None, seat: int = 2, writer=None) -> dict[str, int]:
    """Patch one AI lord's AIC personality fields in live game memory."""
    if not isinstance(overrides, dict):
        raise ValueError("aic_override must be an object mapping AIC field names to values")
    if ai_slot is None:
        slot = memory.i32(pid, memory.AI_SLOTS + 4 * seat)
        if not 1 <= slot <= 16:
            raise ValueError(f"seat {seat} has no active built-in AI slot ({slot})")
    else:
        slot = resolve_ai_slot(ai_slot)
    write_fn = writer or (lambda addr, val: memory.ui_write(addr, val, pid=pid))
    applied: dict[str, int] = {}
    for field, raw in overrides.items():
        val = resolve_aic_value(field, raw)
        write_fn(aic_address(slot, field), val)
        applied[field] = val
    return applied
