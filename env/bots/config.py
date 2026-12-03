"""AIC-inspired configuration dataclasses and presets for modular SDK bots."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class BotConfig:
    """Parameterized strategy config modeled on Stronghold Crusader's AIC table."""

    name: str = "custom"

    # 1. Popularity, tax & rations (mirrors 0x004CAEA0)
    critical_popularity: int = 45
    lowest_popularity: int = 60
    highest_popularity: int = 80
    taxes_min: int = 0
    taxes_max: int = 4
    double_rations_food: int = 80

    # 2. Economy & build ratios
    farm_type: str = "apple_orchard"
    pop_per_farm: int = 6
    pop_per_woodcutter: int = 6
    max_farms: int = 6
    max_woodcutters: int = 6
    max_hovels: int = 4
    build_market: bool = False
    sell_surplus_wood: int = 80
    sell_surplus_stone: int = 80

    # 3. Castle blueprint
    build_ring: bool = False
    ring_radius: int = 9
    tower_type: str = "lookout_tower"
    tower_count: int = 0
    build_engineers_guild: bool = False
    repair_damaged: bool = True

    # 4. Army pools, recruitment & siege
    use_mercenaries: bool = True
    recruit_gold_threshold: int = 120
    garrison_unit: str = "arabian_archer"
    garrison_total: int = 0
    def_unit: str = "arabian_swordsman"
    def_total: int = 8
    raid_unit: str = "slave"
    raid_size: int = 0
    attack_unit: str = "arabian_swordsman"
    attack_size: int = 16
    siege_engine: str | None = None
    siege_engineers: int = 0
    unit_costs: dict[str, int] = field(default_factory=lambda: {
        "arabian_swordsman": 80,
        "arabian_archer": 75,
        "slave": 5,
        "slinger": 12,
        "assassin": 60,
        "horse_archer": 80,
        "fire_thrower": 100,
        "engineer": 30,
        "spearman": 8,
        "archer": 12,
        "maceman": 20,
        "crossbowman": 20,
    })


RAT_SDK = BotConfig(
    name="rat_sdk",
    critical_popularity=40,
    lowest_popularity=55,
    highest_popularity=75,
    taxes_min=0,
    taxes_max=3,
    double_rations_food=0,
    farm_type="apple_orchard",
    max_farms=4,
    max_woodcutters=4,
    max_hovels=3,
    build_ring=False,
    tower_count=0,
    use_mercenaries=True,
    garrison_total=0,
    def_unit="arabian_swordsman",
    def_total=4,
    raid_unit="slave",
    raid_size=8,
    attack_unit="arabian_swordsman",
    attack_size=12,
    siege_engine=None,
)

SNAKE_SDK = BotConfig(
    name="snake_sdk",
    critical_popularity=40,
    lowest_popularity=50,
    highest_popularity=80,
    taxes_min=0,
    taxes_max=4,
    double_rations_food=80,
    farm_type="apple_orchard",
    max_farms=6,
    max_woodcutters=6,
    max_hovels=4,
    build_market=True,
    build_ring=True,
    ring_radius=10,
    tower_type="lookout_tower",
    tower_count=2,
    build_engineers_guild=True,
    use_mercenaries=True,
    garrison_unit="arabian_archer",
    garrison_total=8,
    def_unit="arabian_swordsman",
    def_total=8,
    raid_unit="slinger",
    raid_size=10,
    attack_unit="arabian_swordsman",
    attack_size=18,
    siege_engine="catapult",
    siege_engineers=2,
)

PIG_SDK = BotConfig(
    name="pig_sdk",
    critical_popularity=50,
    lowest_popularity=70,
    highest_popularity=85,
    taxes_min=0,
    taxes_max=5,
    double_rations_food=60,
    farm_type="dairy_farm",
    max_farms=8,
    max_woodcutters=6,
    max_hovels=5,
    build_market=True,
    build_ring=True,
    ring_radius=9,
    tower_type="perimeter_tower",
    tower_count=2,
    build_engineers_guild=True,
    use_mercenaries=True,
    garrison_unit="arabian_archer",
    garrison_total=10,
    def_unit="arabian_swordsman",
    def_total=10,
    raid_size=0,
    attack_unit="arabian_swordsman",
    attack_size=20,
    siege_engine="battering_ram",
    siege_engineers=4,
)

HYBRID = BotConfig(
    name="hybrid",
    critical_popularity=45,
    lowest_popularity=60,
    highest_popularity=80,
    taxes_min=0,
    taxes_max=3,
    double_rations_food=80,
    farm_type="apple_orchard",
    max_farms=4,
    max_woodcutters=4,
    max_hovels=3,
    build_ring=True,
    ring_radius=9,
    tower_type="lookout_tower",
    tower_count=2,
    build_engineers_guild=True,
    use_mercenaries=True,
    garrison_unit="arabian_archer",
    garrison_total=8,
    def_unit="arabian_swordsman",
    def_total=8,
    raid_size=0,
    attack_unit="arabian_swordsman",
    attack_size=18,
    siege_engine="catapult",
    siege_engineers=2,
)

PRESETS: dict[str, BotConfig] = {
    "rat_sdk": RAT_SDK,
    "snake_sdk": SNAKE_SDK,
    "pig_sdk": PIG_SDK,
    "hybrid": HYBRID,
}
