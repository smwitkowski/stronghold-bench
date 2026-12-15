"""Real Stronghold Crusader 1.41 backend: reads and drives a running game through /proc/<pid>/mem.

Exe: Crusader 1.41 HD, sha256 3bb0a8c1...ac5a, the same build OpenSHC targets (SHC_3BB0A8C1), so its
struct layouts and addresses apply directly. Time control and commands need the bench-bridge UCP3
module (bridge/ucp3): it pauses the game once the tick counter reaches a target we write, and runs a
per-frame mailbox that hands our commands to the game's own GameSynchronyState::queueCommand.
Addresses below were checked live against the screen on 2026-10-28.

  python3 real_game.py               # current state as JSON (run as root next to the game)
  python3 real_game.py start         # drive the menus into a fresh, paused Castle Builder match
  python3 real_game.py advance N     # run exactly N ticks
"""
import array
import heapq
import json
import os
import re
import struct
import subprocess
import sys
import time
import threading

# Player 1 record (OpenSHC PlayerData, base 0x0115F7EC, stride 0x39F4)
PLAYER = 0x0115F7EC
POPULARITY_X100 = PLAYER + 0x60  # the book shows it rounded down
HOUSING = PLAYER + 0x74
POPULATION = PLAYER + 0x78
TAXES = PLAYER + 0x2188  # 0..11; 3 = no tax, 0..2 bribes
LAST_MONTHS_TAX = PLAYER + 0x2154  # lastMonthsIncomeTax: tax gold paid at the last game-month edge
LAST_MONTHS_BRIBE = PLAYER + 0x2140  # lastMonthsBribeTax: bribe charged at the last game-month edge
RATIONS = PLAYER + 0x218C  # 0 none .. 4 double; 2 = normal
STOCK = 0x0115FCBC  # int32 per good, same indices as UCP3's startResources table
GOODS = {"wood": 2, "hops": 3, "stone": 4, "iron": 6, "pitch": 7, "wheat": 9, "bread": 10, "cheese": 11,
         "meat": 12, "apples": 13, "ale": 14, "gold": 15, "flour": 16, "bows": 17, "crossbows": 18,
         "spears": 19, "pikes": 20, "maces": 21, "swords": 22, "leather_armor": 23, "metal_armor": 24}
FOODS = ("apples", "cheese", "meat", "bread")

# GameCore 0x01FE7D10
TICK = 0x01FE7DA8  # mapTimeInTicks
PAUSED = 0x01FEA054  # gamePausedLogical
SPEED = 0x01FE7DD8  # gameSpeedLevel: ~ticks per second; the UI caps it at 90, the loop accepts more
MENU = 0x01FE7D1C  # currentMenuViewType
MENU_ENTER_NAME, MENU_MAIN, MENU_MAP_CHOICE = 40, 41, 35
# Date (GameState.mapAndTime); a month is exactly 800 ticks (4 weeks of 200)
MONTH, YEAR = 0x0117CAB4, 0x0117CAB8
TICKS_PER_MONTH = 800

# Tile map (TileMapState 0x01A93208): tile = rowStart[y] + x, row y valid for tiles [end(y-1), end(y))
TMS = 0x01A93208
ROWS = 0x02337300  # 12-byte entries: (rowStart, xOffset, endTile)
N_TILES, MAP_SIDE = 80400, 400
LOGIC, LOGIC2, BUILDING_LAYER, HEIGHT, ORGANISM, UNIT_LAYER = 0x165160, 0x1B3FE0, 0x2029B0, 0x29FA30, 0x1DB590, 0x23D7E0
L_LAND, L_BUILDING, L_TREES, L_FARMLAND = 0x8000, 0x400, 0x3000, 0x4
# tile logic bits isBuildingPlacementAllowedAtTile (0x004F9A60) rejects outright
# plus 0x80: ground soldiers cannot walk on and the game refuses buildings on (trail-22's ridges; live 2026-11-03)
L_BLOCKED = 0x1 | 0x30 | 0x80 | 0x100000 | 0x200000 | 0x10000400 | 0xF000000 | L_FARMLAND | L_TREES
FARMABLE = 0x80 | 0x10  # Logic2 bits farms need: game accepted farms on 128 and 16, refused 0 and 2 (2026-10-28)
FARMS = {"wheat_farm", "hops_farm", "apple_orchard", "dairy_farm"}
L_IRON = 0x80000  # iron ore: the only tiles an iron mine was accepted on (live, G6; the AI's iron heat map counts them)
L_WALL, L_STAIRS = 0x100, 0x800  # wall and stair tiles (GCT_PLACE_WALL sets 0x100, stairs 0x900; live, G6)
WALL_OWNER = 0x2C6E50  # TileMapState.WallOwnerLayer (byte): owner - 1 in the low 3 bits on wall tiles

# Buildings (OpenSHC BuildingsState 0x00F98520): record i at BUILDINGS_BASE + i*0x32C
BUILDINGS_BASE, BUILDING_SIZE = 0x00F98534, 0x32C
B_TYPE, B_OWNER, B_UID, B_HP = 0xD2, 0xD6, 0xD8, 0x10C  # B_HP: currentHealth, maxHealth (shorts)
BT_NAMES = {1: "hovel", 3: "woodcutter", 5: "iron_mine", 7: "hunters_post", 8: "mercenary_post", 9: "barracks", 10: "stockpile",
            11: "armory", 12: "fletcher", 13: "blacksmith", 14: "poleturner", 15: "armourer", 16: "tanner", 17: "bakery",
            18: "brewery", 19: "granary", 20: "quarry", 22: "inn", 26: "market", 27: "well", 30: "wheat_farm",
            31: "hops_farm", 32: "apple_orchard", 33: "dairy_farm", 34: "mill", 36: "chapel", 37: "church",
            45: "large_gatehouse", 46: "gatehouse", 74: "lookout_tower", 75: "perimeter_tower", 76: "defense_turret",
            77: "square_tower", 78: "round_tower"}
BARRACKS_ID, MARKET_ID = PLAYER + 0x15C, PLAYER + 0x1AC  # the player's barracks / marketplace building id (0 = none)

# Units (OpenSHC UnitsState 0x01387F38; unit i at UNITS + i*UNIT_SIZE, slots 1..[UNITS_STATE]-1)
UNITS_STATE, UNITS, UNIT_SIZE = 0x01387F38, 0x0138854C, 0x490
U_STATE, U_TYPE, U_OWNER, U_UID, U_X, U_Y, U_HP = 0x8C, 0x8E, 0x96, 0x98, 0xC4, 0xC6, 0x3C8  # U_STATE 2 = alive
U_TILE, PATH_REGION, REACHABLE, REACH_THIS = 0xD4, 0x01DF70D8, 0x004A5320, 0x012BB8C8  # G5b man cursor's reach test
U_JOB = 0x2A0  # zero for a unit free to take orders (the pour cursor's and order executor's test)
U_OIL_POT = 0x388  # G5b: an engineer's carried oil pot (short; a union field other unit types reuse)
SELECTION = 0x01387FAC  # UnitsState.selectedUnitsBitFlags[400]: unit i = byte i>>3, bit i&7
UNIT_NAMES = {5: "tunneler", 22: "archer", 23: "crossbowman", 24: "spearman", 25: "pikeman", 26: "maceman",
              27: "swordsman", 28: "knight", 29: "laddermen", 30: "engineer", 37: "monk", 55: "lord",
              70: "arabian_archer", 71: "slave", 72: "slinger", 73: "assassin", 74: "horse_archer",
              75: "arabian_swordsman", 76: "fire_thrower"}
UNIT_TYPE = {n: t for t, n in UNIT_NAMES.items()}
PEASANT = 1  # an idle peasant at the campfire; recruiting turns one into a soldier
# European troops come from the barracks: gold per unit (int table 0x00AB9114) and the goods it uses up (4 ints per
# type at 0x00B55260; -1 = a horse), both indexed by type - 22 and read from the game (re-findings §4).
RECRUITABLE = ("archer", "crossbowman", "spearman", "pikeman", "maceman", "swordsman", "knight")
RECRUIT_GOLD, RECRUIT_GOODS = 0x00AB9114, 0x00B55260
LORD_ID, LORD_UID = PLAYER + 0x21F8, PLAYER + 0x21FC
GAME_OVER = 0x0117D500  # MapAndTimeState.gameOver: set when a skirmish ends (a lord died; live, G6)
# Mercenaries come from the mercenary post for gold and an idle peasant only (UnitsState::nonEuroRecruit 0x52EC10, whose
# prices are immediates in its code; re-findings §4): Arabian units 70..76.
MERCENARIES = {"arabian_archer": 75, "slave": 5, "slinger": 12, "assassin": 60, "horse_archer": 80,
               "arabian_swordsman": 80, "fire_thrower": 100}
MERC_POST_ID = PLAYER + 0x24C
# G2 recruits (sdk_level >= 2), also UnitsState::nonEuroRecruit: gold from its code (0x52EC10..0x52EC8B computes it per
# type), building from the player record: engineers and laddermen at the engineers' guild (+0x1FC), tunnelers at the
# tunnelers' guild (+0x224), monks at the cathedral the UI has selected (p1; the player record keeps no cathedral id).
G2_RECRUITS = {"engineer": 30, "laddermen": 4, "tunneler": 30, "monk": 10}
G2_HOME = {"engineer": PLAYER + 0x1FC, "laddermen": PLAYER + 0x1FC, "tunneler": PLAYER + 0x224}
HORSES = PLAYER + 0x2252  # availableHorses (short): stables breed them (~1 per 400 ticks, up to 4 per stables, live)
STRIDE = 0x39F4  # player records
HALF_STONE = PLAYER + 0x2150  # wall stone carry in quarter stones, 0..3 (0x41C190; non-zero = the 0x457E80 cap drops 1)
WALL_KINDS = {"wall": 25, "stairs": 27}  # GCT_PLACE_WALL (25) p4: high stone wall / stairs (live, G6)
# G5: the castle menu's low wall (46, +60 height) and crenellated wall (26: dragged over your existing walls; wall bit and
# 0x200, alternate tiles 0x400000) are the same command with another kind (wall executor 0x502F30; UI drags recorded)
G5_WALL_KINDS = {**WALL_KINDS, "low_wall": 46, "crenel": 26}
L_CRENEL = 0x200
# Market (MapAndTimeState 0x0117C78C): price per lot of 5 (buy, sell) at +0x848 + res*8; tradeable flags at +0x9D8
PRICES, TRADEABLE = 0x0117CFD4, 0x0117D164
# Scenario invasions (MapPropertiesState 0x01653858): events at +0x5B0, 0xE4 each, count at +0x5AC; an event of type 1
# spawns units[k] (k: the game's invasion categories) for player invader + 2 at signpost `point` when the date comes.
EVENTS, EVENT_COUNT, EVENT_SIZE = 0x01653858 + 0x5B0, 0x01653858 + 0x5AC, 0xE4
INVASION_SLOT = {"archer": 0, "crossbowman": 1, "spearman": 2, "pikeman": 3, "maceman": 4, "swordsman": 5, "knight": 6}

# Commands (OpenSHC Commands/GameCommandType.hpp)
PLACE_BUILDING, DESTROY_BUILDING, CHANGE_TAXES, CHANGE_RATIONS, BUY_OR_SELL, SAVE = 28, 29, 34, 35, 38, 39
MOVE, RECRUIT, ATTACK, PLACE_WALL = 17, 31, 36, 25  # GCT_UNITS_MOVE, GCT_RECRUIT_UNIT, GCT_DISBAND_AND_ATTACK_UNITS, GCT_PLACE_WALL
# G2 (scenario "sdk_level" >= 2), every tuple recorded from the real UI (docs/re-findings-units.md):
#   stance buttons (70, tribe, 0 stand ground | 1 defensive | 2 aggressive), queued at 0x522C0F;
#   stop (36, tribe, 31) and disband (36, tribe, 30) from the unit panel;
#   a map click (17, tribe, x, y, p3, 1): p3 = 1 after the patrol button, -1 when Shift is held from the first click
#   (waypoints), else 0; each further Shift+click adds a marker (71, tribe, x, y, n), n = 2..9 (the UI keeps at most 9);
#   attack here (17, tribe, x, y, 0, 0) then (36, tribe, 5, x, y, 15); a click on an enemy wall (36, tribe, 23, tile index).
STANCE, MARKER = 70, 71
STANCES = {"stand_ground": 0, "defensive": 1, "aggressive": 2}
I_ATTACK_GROUND, I_ATTACK_WALL, I_DISBAND, I_STOP = 5, 23, 30, 31
GROUND_RADIUS = 15  # the "attack here" order's last value as the UI sends it (0x01FE7C10, recorded live)
MAX_MARKERS = 9  # the UI's marker count tops out at 9 (asm 0x4372CA: a 10th Shift+click replaces the 9th)
RANGED = {22, 23, 70, 72, 74, 76}  # archer, crossbowman, Arabian archer, slinger, horse archer, fire thrower
DEMOLISH_REFUND = 50  # percent of the cost refunded, as the game's map demolish tool sends (asm 0x438AD3)
# In single player the save writer (0x495800 -> 0x4950B0) takes the file name from slot 2 of the save
# dialog's text box at 0x01652740 (it selects slot 2 at 0x495102, then reads box + 0x150 + 0xFA * slot).
SAVE_NAME = 0x01652740 + 0x150 + 0xFA * 2
SAVES_DIR = "/root/Stronghold Crusader/Saves"  # Wine's Documents is /root in the container
# Command building type (OpenSHC MappersEnum) and footprint side from the exe's size table (0x004FA550).
# (x, y) is the footprint's top-left tile.
BUILDINGS = {
    "woodcutter": (51, 3), "stockpile": (52, 5), "hovel": (54, 4), "quarry": (56, 6), "keep": (60, 7),
    "wheat_farm": (70, 9), "hops_farm": (71, 9), "apple_orchard": (72, 11), "dairy_farm": (73, 10),
    "mill": (74, 3), "bakery": (75, 4), "brewery": (76, 4), "market": (77, 5), "hunters_post": (78, 3),
    "granary": (80, 4), "armory": (81, 4), "barracks": (87, 4), "inn": (92, 5), "chapel": (95, 6), "church": (96, 9),
    "well": (330, 3),
    # G6: military economy and defenses (mappers: OpenSHC MappersEnum; sides: the exe's size table)
    "fletcher": (50, 4), "poleturner": (82, 4), "blacksmith": (83, 4), "armourer": (84, 4), "tanner": (85, 4),
    "mercenary_post": (86, 4), "iron_mine": (90, 4),
    "lookout_tower": (110, 3), "perimeter_tower": (111, 4), "defense_turret": (112, 5), "square_tower": (113, 6),
    "round_tower": (114, 6), "gatehouse": (144, 5), "large_gatehouse": (146, 7),
}
BASE_BUILDINGS = tuple(BUILDINGS)  # what tasks below sdk_level 2 offer (their error texts list exactly these)
# G2 (sdk_level >= 2): mapper and side recorded from UI placements (castle menu > military: engineers' guild, stables,
# tunnelers' guild; town menu: cathedral, apothecary), BuildingType read back from the placed building.
G2_BUILDINGS = {"engineers_guild": (88, 5), "tunnelers_guild": (89, 5), "stables": (65, 6), "cathedral": (97, 13),
                "apothecary": (93, 6)}
G2_BT = {23: "apothecary", 24: "engineers_guild", 25: "tunnelers_guild", 35: "stables", 38: "cathedral"}
BUILDINGS.update(G2_BUILDINGS)
G3_BUILDINGS = tuple(BUILDINGS)  # what levels 2 and 3 offer (their error texts list exactly these)
# G4 (sdk_level >= 4), every mapper recorded from the real build menu (docs/re-findings-economy.md): industry's ox tether
# and pitch rig, and the town menu's good and bad things. The UI's mapper for one item changes with its rotation key
# (cosmetic: same BuildingType, size and cost); these are the ones it sends before any rotation.
G4_BUILDINGS = {"ox_tether": (55, 2), "pitch_rig": (91, 4),
                "maypole": (175, 3), "dancing_bear": (324, 5), "small_garden": (160, 2), "medium_garden": (166, 3),
                "large_garden": (169, 4), "statue": (314, 2), "shrine": (318, 2),
                "gallows": (176, 2), "cess_pit": (301, 5), "stocks": (177, 3), "burning_stake": (305, 3),
                "dungeon": (307, 5), "stretching_rack": (308, 3), "gibbet": (306, 2), "chopping_block": (310, 3),
                "dunking_stool": (311, 5)}
G4_BT = {4: "ox_tether", 6: "pitch_rig", 62: "gallows", 63: "stocks", 65: "maypole", 66: "garden", 91: "cess_pit", 92: "burning_stake",
         93: "gibbet", 94: "dungeon", 95: "stretching_rack", 97: "chopping_block", 98: "dunking_stool", 100: "statue", 101: "shrine",
         103: "dancing_bear"}
BUILDINGS.update(G4_BUILDINGS)
G4_OFFERED = tuple(BUILDINGS)  # what level 4 offers (its error texts list exactly these)
# G5 (sdk_level >= 5), every mapper recorded from the real castle and town menus (docs/re-findings-defences.md). The gates
# page's gatehouse icons open a second page with the two orientations; the UI sends them with PLACE_BUILDING p4 81 (first
# icon) or 80 (second) instead of 15, which placeBuilding (0x5162FA) turns into the footprint check's variant (p4 / 2).
G5_BUILDINGS = {"gatehouse_turned": (145, 5), "large_gatehouse_turned": (147, 7), "drawbridge": (105, 5),
                "killing_pit": (98, 1), "pitch_ditch": (99, 1), "dog_cage": (312, 3), "oil_smelter": (180, 4),
                "water_pot": (342, 4)}
G5_BT = {28: "oil_smelter", 49: "drawbridge", 67: "killing_pit", 68: "pitch_ditch", 70: "water_pot", 99: "dog_cage"}
GATEHOUSE_P4 = {144: 81, 145: 80, 146: 81, 147: 80}
# A drawbridge goes on the gate axis of one of your gatehouses: the UI asks TileMapState 0x4FA2D0(x, y) (the top-left
# tile), which looks for the gatehouse's 5 (7) tiles along each side (offsets 0xB4AE20), allows only the sides its gate
# opens to (the gatehouse's +0x102 = its 81/80), and leaves TMS+0x554934 = 0 and TMS+0x554940 = 2 * the side, which the
# UI sends as PLACE_BUILDING p4 (0x4ED79D; recorded: 0 south, 4 north).
DRAWBRIDGE_SIDE, DB_REFUSED, DB_SIDE = 0x004FA2D0, TMS + 0x554934, TMS + 0x554940
BUILDINGS.update(G5_BUILDINGS)

# Queued buildings reserve only their own footprint, including the full farm shape.
QUEUED_BUILDING_RULES = {name: {"occupied": side} for name, (_, side) in BUILDINGS.items()}
# Flags and heads on spikes are not buildings: their icon, then a click on the top of one of your walls or towers, queues
# GCT 69 (player, x*8, y*8, the spot's height from TileMapState 0x4FFBA0, kind, p5) at 0x4467BC / 0x445751. Flag kinds
# 10..13 (mappers 120..123), p5 = player; heads kind 15, p5 = the UI's variant counter (0x01FE7C24, cosmetic).
DECORATE, DECORATIONS = 69, {"flag_1": 10, "flag_2": 12, "flag_3": 13, "flag_4": 11, "heads": 15}
BRAZIER = 14  # G5: the gates page's brazier goes on a wall or tower top the same way: GCT 69 kind 14 (recorded; the UI
# leaves p5 as it was, 0x4458B4, the SDK sends 0), checked by 0x4FFF10 and with the height from 0x4FFB10 (0x44577C)
BRAZIER_SPOT, BRAZIER_HEIGHT = 0x004FFF10, 0x004FFB10
TOP_HEIGHT, DECO_VARIANT = 0x004FFBA0, 0x01FE7C24
# Upkeep (G4): a building panel's buttons and the granary's food toggles (docs/re-findings-economy.md)
REPAIR, SLEEP, PRODUCT = 68, 43, 33  # GCT_REPAIR (id, wood, stone, uid) 0x466160; sleep (BuildingType) 0x4660B0;
#                                      workshop product (id, weapon good, uid) 0x465200
REPAIR_COST, ENEMY_NEAR, AI_MATCH = 0x00410320, 0x004A15B0, 0x0191DD80  # the UI's repair checks (0x466160)
REPAIR_WOOD, REPAIR_STONE = 0x0112658C, 0x01126590  # where 0x410320 leaves the price it computed
# Only the tower and gatehouse panels have the Repair button (the handler is in 2 panel layouts; a damaged hovel's panel
# shows none, live)
REPAIRABLE = {"lookout_tower", "perimeter_tower", "defense_turret", "square_tower", "round_tower", "gatehouse", "large_gatehouse"}
ASLEEP = PLAYER + 0x2194  # byte per BuildingType (< 91): 1 = every building of that type sleeps (0x4660F0, 0x40F750)
# G7: the panels that carry the sleep button (group record with click 0x4660B0 in the menu table 0x5FA5A8; sections chosen
# by the building-select switch 0x463864/0x463990 on the building type). Every other type has no zz button, although
# 0x4660F0 itself only checks type < 91 (docs/re-findings-g7.md)
SLEEPABLE = {3, 4, 5, 6, 7, 12, 13, 14, 15, 16, 17, 18, 20, 22, 23, 27, 30, 31, 32, 33, 34, 36, 37, 38, 70}
WEAPON_UI = {18: 0x01FE7E70, 20: 0x01FE7E74, 22: 0x01FE7E78, 17: 0x01FE7E7C, 19: 0x01FE7E80, 21: 0x01FE7E84}  # button on
WORKSHOP_PRODUCTS = {12: ("bows", "crossbows"), 14: ("spears", "pikes"), 13: ("maces", "swords")}  # fletcher, poleturner, blacksmith
LAST_WEAPON = PLAYER + 0x10  # the UI writes the chosen weapon here after queueing (0x465292)
FOOD_BANNED = PLAYER + 0x2280  # short per granary food slot; the UI toggles it directly (0x43FBB0), no command
FOOD_SLOT = {"bread": 0, "cheese": 1, "meat": 2, "apples": 3}  # granary slot = good - 10 (its stores at +0x148, live)
# G5 gates (sdk_level >= 5): a gatehouse's or drawbridge's panel button (0x465480) queues GCT 45 (id, state, uid) and then
# notes the state in your player record (+0x4); the executor 0x4654F0 keeps it at building +0x2A3 (10 or 11) and opens or
# shuts it (0x41C570). State values recorded from the panel's buttons (docs/re-findings-defences.md). +0x2A3 is the request
# (10 close, 11 open; the building's update 0x423AB7 consumes it to 12), +0x2A2 the gate's phase: 0 open, 1 closing,
# 2 closed, 3 opening (a close request acts only on an open gate, an open request only on a closed one).
SET_GATE, GATE_STATE, GATE_PHASE, LAST_GATE = 45, 0x2A3, 0x2A2, PLAYER + 0x4
GATE_PHASES = {0: "open", 1: "closing", 2: "closed", 3: "opening"}
GATE_OPEN, GATE_CLOSED = 11, 10
GATES = {"gatehouse", "large_gatehouse", "drawbridge"}
# Tower engines: the military page's mangonel (mapper 210) or ballista (211) icon, then a click on your square or round
# tower (BT 77/78) on a tower-top tile (logic 0x10000000) with no unit on it, the tower carrying no engine yet (+0x295), where
# the UI checks the price (0x457B80) and queues GCT 42
# ((tower x + 2) * 8 + 4, (tower y + 2) * 8 + 4, the height there, unit type) (0x4453A0); engineers then man() it.
MOUNT, MOUNT_TOWERS, L_TOWER_TOP, TOWER_ENGINE = 42, {77, 78}, 0x10000000, 0x295
MOUNTS = {"mangonel": (210, 41), "ballista": (211, 61)}
MOUNTED_ENGINES = {41: "mangonel", 61: "ballista"}
CAN_PAY = 0x00457B80  # GameState (0x0112B0B8) thiscall (mapper, player, 0): non-zero if the player can pay for it
# The oil smelter: engineers selected, a click on it (click action 2) -> instruction 15 (id, uid) (0x4370F5); an engineer
# carrying oil, a click on the ground -> instruction 20 (x, y) (0x437684). G5b (light cursor 12, 0x43550A-0x4355C8):
# archers or Arabian archers selected (0x535560), the mouse over a pitch-ditch tile of your team, the selection's lead
# unit within 3 tiles of a lit brazier (0x401A50 on the entity manager 0x2350300: kind 14, state 2, height within 45),
# and the pitch tile within the squared distance at 0x4355C2 (49 tiles) of the lead -> instruction 34 (pitch index,
# serial) (0x437098). The archers shoot a burning arrow at the ditch; a lit tile burns 20 ticks, lights its pitch
# neighbours, then burns 200 more (0x511540).
I_OIL_DUTY, I_POUR_OIL, I_LIGHT = 15, 20, 34
POUR_KNOWN = False
DELETE_WALL = 41
LIGHTERS = {22, 70}
# The pitch-ditch list (TileMapState +0x53F084, records 1..count of 20 bytes: tile, serial, owner, x, y, ..., state)
FIRE_SPOTS, FIRE_SPOT_SIZE, FIRE_SPOTS_N = 0x01FD2290, 20, 2000  # read from +4: (serial int, owner short, x, y)
PITCH_COUNT, BRAZIER_NEAR, ENTITIES, TEAM = TMS + 0x552904, 0x00401A50, 0x02350300, 0x0117D548
U_HEIGHT_A, U_HEIGHT_B = 0xBA, 0xBC  # a unit's height is the sum of these two shorts (the light cursor's 0x435565)
LIGHT_RANGE2 = 0x004355C2  # the UI's own squared-distance limit, read from the game's code
# The gates page's moat button, then a drag: GCT 21 (x, y, brush 2, 0x40000000, 0) at every other tile of the drag (executor
# 0x4813C0 -> the map brush 0x512940, which marks the moat plan bit 0x40000000 on the tiles it accepts).
BRUSH, MOAT_BIT, MOAT_BRUSH = 21, 0x40000000, 2
UNPLAN_FLAG = 1  # the "don't dig" button's drag: the same stamps with p4 = 1 (recorded)
L_MOAT_PLAN, L_MOAT = 0x4000, 0x40000000  # the logic bits of a planned and of a dug moat tile (live)
# Diggers selected, then a click on a moat plan tile: GCT 36 instruction 6 (tribe, 6, x, y, 1000) (UIT_DIG_MOAT; recorded)
I_DIG_MOAT, DIG_P4 = 6, 1000
# Diggers over a moat tile the UI lets them fill (its hover 0x4E85E0: moat bit set and FILLABLE(tile) != 0, the tile in
# TileMapState's list at +0x500880): instruction 7 (x, y, 1000) (0x437229).
I_FILL_MOAT, FILLABLE = 7, 0x00500250
# G5b: the moat list (TileMapState +0x500870, 16-byte records: tile int, x, y, ..., owner byte +0xC, depth +0xD, kind +0xE
# 1 plan / 2 dug, claims +0xF; count at +0x53F070). Units fill (0x5111D0 mode 2) only another team's dug entries.
MOAT_LIST, MOAT_COUNT, MOAT_REC = TMS + 0x500870, TMS + 0x53F070, 16
DIGGERS = {22, 24, 25, 26, 30, 71}  # archers, spearmen, pikemen, macemen, engineers, slaves (manual; the UI taps check two)
DIGGER_NAMES = "archers, spearmen, pikemen, macemen, engineers and slaves"
# G6 (sdk_level >= 6), the Allies panel, read from its handlers (docs/re-findings-allies.md): GCT 113 with p0 = kind
ALLY_REQUEST, ALLY_ORDER, ALLY_ASK, ALLY_SEND, ALLY_REFUSE = 113, 0, 1, 2, 3
STORE_ROOM, STORE_ROOM_THIS = 0x0040C1F0, 0x00F98520  # free room for a good in a player's stores (-1: no store)
ALLY_WILLING, AI_PERSONALITIES = 0x004D0520, 0x023FC8E8  # will the AI ally give (ally, good, qty)? 0 = no
REQ_GOOD, REQ_QTY, REQ_STRIDE = 0x0115F61C, 0x0115F630, 0x1CFA  # word pairs: slot (asked player*0x1CFA + asker)*2
ALLY_ORDER_KIND, ALLY_ORDER_TARGET = 0x0115F644, 0x0115F648  # + player*STRIDE: 0 none / 1 attack (target) / 2 defend
# G6 information panels (scribe pages 72-79 drawn by 0x43E6C0.. via table 0x449994; merit 0x4AE0F0)
REC0 = 0x0115BDF8  # player 0's record; player p at REC0 + p*STRIDE (player 1 = 0x0115F7EC)
GAME_CORE, ALE_COVERAGE = 0x0112B0B8, 0x00458E20  # ale coverage % of a player (thiscall core, player)
POP_MONTHS, POP_HISTORY, MERIT_ACTIVE = 0x0117EAA8, 0x0117D590, 0x01A27056  # graph length, shorts [player*0x258], byte per player
GAME_TEXT, GAME_TEXT_THIS = 0x0046A050, 0x02157578  # (group, id) -> the string a panel draws
HP_BAR_PANELS = frozenset(("large_gatehouse", "gatehouse", "lookout_tower", "perimeter_tower", "defense_turret",
                           "square_tower", "round_tower"))  # the only panels with a health bar (0x43E350)
WORKER_CASES, WORKER_CLASSIFY = 0x00447A0C, 0x00537F60  # widget case per (type - 5); the worker classifier (thiscall UNITS_STATE)
WORKER_GOOD_SLOT = 0x01997FCC  # the classifier's out-int: the game's own command-parameter scratch (p5), rewritten per command
WORKSHOP_LINE1 = {17: 7, 18: 8, 19: 9, 20: 10, 21: 6, 22: 5}  # building +0x2A2 state -> text id (table 0x4396F8)
WORKSHOP_LINE2 = {17: 5, 18: 6, 19: 7, 20: 8, 21: 9, 22: 10}  # building +0x2A4 state -> text id (table 0x439710)
TAX_POP = (175, 125, 75, 25, -50, -100, -150, -200, -300, -400, -500, -600)  # popularity per tax level (0..11, 3 = none)
REPORT_PAGES = ("popularity", "fear", "religion", "army", "food", "population", "stores", "weapons", "merit")
STORE_GOODS = ("wood", "hops", "stone", "iron", "pitch", "wheat", "ale", "flour")
WEAPON_GOODS = ("bows", "crossbows", "spears", "pikes", "maces", "swords", "leather_armor", "metal_armor")
ARMY_PAGE_TYPES = frozenset((22, 24, 26, 23, 25, 27, 28, 30, 37, 29, 60, 59, 58, 39, 40, 41, 61, 5, *range(70, 78)))


def RELIGION_POP(blessed):
    return 0 if blessed < 25 else 50 if blessed < 50 else 100 if blessed < 75 else 150 if blessed < 95 else 200


def _pop_drawn(v):
    """0x433C20 draws a popularity amount as trunc(v*4/100), i.e. v/25 rounded toward zero."""
    return -((-v * 4) // 100) if v < 0 else (v * 4) // 100


# G3a siege engines (sdk_level >= 3), recorded from the real UI (docs/re-findings-siege.md): with engineers selected, the
# unit panel's mallet opens six engine icons; an icon then a map click queues PLACE_BUILDING (28, x, y, mapper, 3, 15, the
# engineers' tribe). The selected engineers walk to the tent, build the engine (a unit) there and crew it. Price: the
# game's cost table (COSTS) at the BuildingType the mapper maps to (0x409370). name: (mapper, BuildingType, unit type).
SIEGE_ENGINES = {"catapult": (190, 80, 39), "trebuchet": (191, 81, 40), "battering_ram": (193, 83, 59),
                 "siege_tower": (192, 82, 58), "portable_shield": (194, 84, 60), "fire_ballista": (358, 54, 77)}  # G3b: last three
ENGINE_NAMES = {t: n for n, (_, _, t) in SIEGE_ENGINES.items()}
TENT_SIDE = 3
# Crew an engine needs: UnitsState 0x5334A0 returns this size minus its crew (+0x3B4; their ids at +0x314). Immediates in
# that code: catapult 2, trebuchet 3, ram 4 (also siege tower 4, shield 1, fire ballista 2). With no crew an engine takes
# no order (0x5287F6) and a moving engine moves only with its full crew (0x526856).
CREW_SIZE = {39: 2, 40: 3, 59: 4, 58: 4, 60: 1, 77: 2, 41: 2, 61: 2}  # G5: tower mangonel 41, ballista 61 (0x533525)
U_CREW, U_AMMO = 0x3B4, 0x362  # shorts: engineers crewing it now; shots left (a catapult starts with 20)
I_MAN, I_UNMAN = 16, 17  # GCT 36 instructions: man (engine id, uid) for engineers; unman (engine id, uid, 0) for the engine
BUY_AMMO = 86  # GCT 86 (engine id): the engine panel's ammo button -> 0x465F20: 10 stone (stock index 4) for 20 shots
AMMO_STONE, AMMO_SHOTS, AMMO_ENGINES = 10, 20, (39, 40)  # immediates at 0x465F2C / 0x465F53; the button is on these panels
# G3b: "Launch Cow" on a catapult's or trebuchet's panel (0x446ABB: only with cows and crew), then a map click: instruction
# 22 (x, y, 15). The handler (0x528756) keeps 22 only for types 39/40 with cows, else it makes it a plain shot (5). A cow
# is a dairy farm's cattle (unit 51); the throw takes one (0x569066) and the count (int, player +0x2278) drops by 1.
COWS, I_THROW_COW = PLAYER + 0x2278, 22
# Laddermen (29): with them selected, an enemy wall shows the ladder cursor (click action 5); a click queues instruction 24
# with the wall tile's index (0x537159), handled at 0x52951B for laddermen only.
I_SET_LADDER = 24
# Tunnelers (5): the unit panel's "Dig Tunnel Here", then a map click, places a tunnel entrance like a siege tent:
# PLACE_BUILDING (x, y, mapper 66, 3, 15, the tunnelers' tribe) at 0x44608B; the tunneler then digs towards the enemy.
TUNNEL = (66, 3)


def footprint(name):
    """(mapper, side) of a building, or of an engine's siege tent."""
    if name == "tunnel":
        return TUNNEL
    return BUILDINGS[name] if name in BUILDINGS else (SIEGE_ENGINES[name][0], TENT_SIDE)


MAP_CHARS = {"hovel": "h", "woodcutter": "w", "market": "m", "chapel": "c", "apple_orchard": "a", "dairy_farm": "d",
             "hunters_post": "p", "wheat_farm": "W", "mill": "n", "bakery": "k", "granary": "g", "stockpile": "s",
             "quarry": "q", "brewery": "b", "inn": "i", "well": "o", "hops_farm": "j", "church": "c", "keep": "K"}

try:
    from . import rpc_timing as _rpc_timing
    from .errors import GameError
except ImportError:
    import rpc_timing as _rpc_timing
    from errors import GameError


class RealGameError(GameError):
    pass


def _proc(pid, name):
    """/proc/<pid>/<name>, or "" when the process exited after pgrep listed it (another container stopping)."""
    try:
        return open(f"/proc/{pid}/{name}").read()
    except (FileNotFoundError, ProcessLookupError):
        return ""


def game_pid():
    pids = subprocess.run(["pgrep", "-f", "Stronghold Crusader.exe"], capture_output=True, text=True).stdout.split()
    if os.environ.get("BENCH_CONTAINER_ID"):  # on a host running several games: only this container's
        pids = [p for p in pids if os.environ["BENCH_CONTAINER_ID"] in _proc(p, "cgroup")]
    pids = [p for p in pids if _proc(p, "statm")]
    if not pids:
        raise RealGameError("game is not running")
    # the game is the largest process with that name; the others are Wine launcher stubs
    return max(pids, key=lambda p: int((_proc(p, "statm").split() or [0, 0])[1]))


class GameMemory:
    """Persistent process-memory access and per-process UCP hook discovery."""

    def __init__(self, pid=None):
        self.pid = None
        self._fd = None
        self._log = None
        self._addresses = None
        if pid is not None:
            self.attach(pid)

    def attach(self, pid):
        pid = str(pid)
        if self.pid != pid:
            self.close()
            self.pid = pid
        return self

    def close(self):
        if self._fd is not None:
            os.close(self._fd)
        self._fd = None
        self._log = None
        self._addresses = None
        self.pid = None

    def _open(self):
        if self._fd is None:
            self._fd = os.open(f"/proc/{self.pid}/mem", os.O_RDWR)
        return self._fd

    def read_bytes(self, addr, n):
        data = os.pread(self._open(), n, addr)
        if len(data) != n:
            raise RealGameError(f"short process memory read at {addr:#x}: expected {n} bytes, got {len(data)}")
        return data

    def i32(self, addr):
        return int.from_bytes(self.read_bytes(addr, 4), "little", signed=True)

    def write_i32(self, addr, value):
        # Fail closed, never retry: a short tag or command write would publish a stale or partial mailbox.
        written = os.pwrite(self._open(), int(value).to_bytes(4, "little", signed=True), addr)
        if written != 4:
            raise RealGameError(f"short process memory write at {addr:#x}: expected 4 bytes, got {written}")

    def log(self):
        if self._log is None:
            with open(f"/proc/{self.pid}/root/opt/crusader/ucp3.log", errors="replace") as f:
                text = f.read()
            if "market sales at 0x" in text:
                self._log = text
            return text
        return self._log

    @property
    def addresses(self):
        if self._addresses is None:
            text = self.log()
            addresses = dict((name.strip(), int(address, 16)) for name, address in
                             re.findall(r"([a-z][a-z ]+) at 0x([0-9A-Fa-f]+)", text))
            if self._log is not None:
                self._addresses = addresses
            return addresses
        return self._addresses

    def address(self, name):
        try:
            return self.addresses[name]
        except KeyError as exc:
            raise RealGameError(f"missing {name} hook address") from exc

    def queue_command(self, command_type, *params, **kwargs):
        return queue_command(command_type, *params, pid=self.pid, **kwargs)

    def ui_write(self, addr, value, size=4):
        return ui_write(addr, value, size=size, pid=self.pid)

    def game_call(self, fn, this=0, *args):
        return game_call(fn, this, *args, pid=self.pid)

    def game_refuses(self, name, x, y, **kwargs):
        return game_refuses(name, x, y, pid=self.pid, **kwargs)

    def select(self, unit_ids, **kwargs):
        return select(unit_ids, pid=self.pid, **kwargs)

    def advance(self, ticks, **kwargs):
        return advance(ticks, pid=self.pid, **kwargs)

    def trade_counters(self):
        return trade_counters(self.pid)

    def pins(self, save):
        return pins(self.pid, save)


_process_memories = {}


def _memory(pid):
    key = str(pid)
    if key not in _process_memories:
        _process_memories[key] = GameMemory(key)
    return _process_memories[key]


def i32(pid, addr):
    return _memory(pid).i32(addr)


def read_bytes(pid, addr, n):
    return _memory(pid).read_bytes(addr, n)


def write_i32(pid, addr, value):
    _memory(pid).write_i32(addr, value)


def _ucp_log(pid):
    return _memory(pid).log()


def target_address(pid):
    return _memory(pid).address('advance target')


def mailbox_address(pid):
    return _memory(pid).address('command mailbox')


def wait_for(pred, timeout, what, every=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if pred():
                return
        except (RealGameError, OSError, IndexError, ValueError):
            pass  # game still starting
        time.sleep(every)
    raise RealGameError(f"timed out waiting for {what}")


# ---- menus

def _xdo(*args):
    subprocess.run(["xdotool", *map(str, args)], check=True)


def click(x, y):
    """The game ignores instant clicks, so press and release separately."""
    _xdo("mousemove", x, y)
    _xdo("mousedown", 1)
    time.sleep(0.15)
    _xdo("mouseup", 1)


def start_match(speed=1000, timeout=180):
    """From a freshly started game, reach a running Castle Builder match on the first map
    ("A Mighty Oasis"), paused by the hook. Every step waits on the game's own menu state."""
    wait_for(lambda: mailbox_address(game_pid()) and i32(game_pid(), MENU) == MENU_ENTER_NAME, timeout, "title screen")
    pid = game_pid()
    for screen, (x, y), nxt in ((MENU_ENTER_NAME, (509, 357), MENU_MAIN),      # Start Game
                                (MENU_MAIN, (430, 367), MENU_MAP_CHOICE),      # Castle Builder
                                (MENU_MAP_CHOICE, (825, 660), None)):          # next arrow: start the map
        for _ in range(10):
            if i32(pid, MENU) != screen:
                break
            click(x, y)
            try:
                wait_for(lambda: i32(pid, MENU) != screen, 5, f"menu {screen} to change")
            except RealGameError:
                continue
        if nxt is not None and i32(pid, MENU) != nxt:
            raise RealGameError(f"expected menu {nxt} after {screen}, got {i32(pid, MENU)}")
    wait_for(lambda: i32(pid, MENU) == MENU_IN_GAME and i32(pid, PAUSED) == 1, timeout, "match to start, paused")
    write_i32(pid, SPEED, speed)
    return pid


# Skirmish setup (main menu "Crusader" -> skirmish -> setup screen, menu view 20). The lobby lives in
# GameSynchronyState (0x0191D768): currentAIArray int[9] at +0x714 (0 = no AI; 1 = the Rat ... in the AI picker's
# portrait order). The map list shows ResourceManager names in LOAD_ORDER order, like the Load dialog; its scroll
# offset and selected row are at 0x01A24A64 / 0x01A24A6C (SkirmishLobbySetupStructure::commitSkirmishSettings
# 0x486C40 copies them), the selected map's name at 0x01A22F9C.
MENU_CRUSADER, MENU_SKIRMISH = 55, 20
AI_SLOTS = 0x0191D768 + 0x714
SK_SCROLL, SK_SELECTED, SK_MAP_NAME = 0x01A24A64, 0x01A24A6C, 0x01A22F9C
SK_ROWS, SK_ROW0_Y, SK_ROW_H = 8, 465, 20
# The picker shows 16 portraits in two rows of 8 (screenshot 2026-11-05); portrait i (0-based, row-major) puts AI number
# i + 1 in the slot, which start_skirmish checks from game state. Names in the game's own order.
AI_ORDER = ["rat", "snake", "pig", "wolf", "saladin", "caliph", "sultan", "richard", "frederick", "philip", "wazir",
            "emir", "nizar", "sheriff", "marshal", "abbot"]
AI_PORTRAITS = {n: (172 + round(76.2 * (i % 8)), 345 + 77 * (i // 8)) for i, n in enumerate(AI_ORDER)}
AI_PICKER_OPEN = 0x01FE7D08  # 1 while the lord picker is up (seen live: 0 -> 1 -> 0 around open/close)


def _cstr(pid, addr, n=80):
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(addr)
        return mem.read(n).split(b"\0")[0].decode("latin-1")


def start_skirmish(map_name="Inches Apart", ai="rat", speed=1000, timeout=180):
    """From a freshly started game, start a skirmish on `map_name` against one CPU lord (`ai`) through the game's
    own setup screen, checking every step against game state; the match pauses on its first tick."""
    wait_for(lambda: mailbox_address(game_pid()) and i32(game_pid(), MENU) == MENU_ENTER_NAME, timeout, "title screen")
    pid = game_pid()
    _click_until(pid, (509, 357), lambda: i32(pid, MENU) == MENU_MAIN, "main menu")
    _click_until(pid, (430, 227), lambda: i32(pid, MENU) == MENU_CRUSADER, "Crusader game types")
    _click_until(pid, (650, 380), lambda: i32(pid, MENU) == MENU_SKIRMISH, "skirmish setup")
    _click_until(pid, (612, 140), lambda: i32(pid, AI_PICKER_OPEN) == 1, "AI picker")
    n = AI_ORDER.index(ai) + 1
    _click_until(pid, AI_PORTRAITS[ai], lambda: i32(pid, AI_SLOTS + 8) == n, f"{ai} (AI {n}) in slot 2")
    _click_until(pid, (731, 620), lambda: i32(pid, AI_PICKER_OPEN) == 0, "AI picker to close")
    if [i32(pid, AI_SLOTS + 4 * i) for i in range(9)] != [0, 0, n, 0, 0, 0, 0, 0, 0]:
        raise RealGameError("expected exactly one AI lord, in slot 2")
    names = save_names(pid)
    if names.count(map_name) != 1:
        raise RealGameError(f"map {map_name!r} is not in the skirmish list exactly once")
    row = names.index(map_name)
    write_i32(pid, SK_SCROLL, row)  # scroll the list so the map is the top visible row (UI state only)
    _click_until(pid, (760, SK_ROW0_Y), lambda: _cstr(pid, SK_MAP_NAME) == map_name, f"map {map_name!r} selected")
    if i32(pid, SK_SCROLL) + i32(pid, SK_SELECTED) != row:
        raise RealGameError("the selected map row is not the one asked for")
    _click_until(pid, (820, 655), lambda: i32(pid, MENU) == MENU_IN_GAME, "skirmish to start", tries=3)
    wait_for(lambda: i32(pid, PAUSED) == 1, timeout, "match to start, paused")
    write_i32(pid, SPEED, speed)
    return pid


# Built-in missions (live, builtin-missions goal). Crusader Trail: main menu "Crusader" (menu 55) -> the upper map tile
# (menu 57, the trail map; TRAIL_SELECT 0 = the Crusader Trail, 1 = the Warchest trail whose first mission is "51. First
# Step") -> right hand (menu 56, the mission card) -> right hand: the match starts in game mode 3. Historical campaigns:
# main menu (menu 42) -> "The Call to Arms" (menu 38, mission list) -> row 1 -> right hand -> two briefing book pages
# (menus 52, 50, 51) -> objectives (menu 28) -> right hand: the match starts in game mode 0. A mission's scenario events
# live in MapPropertiesState (EVENTS); event 0 of campaign mission 1 is its "Acquire Gold: 450" goal (short at +0x2C).
GAME_MODE = 0x01FE7D78  # 2 Castle Builder, 3 Crusader Trail / skirmish-style mission, 0 historical campaign
TRAIL_SELECT = 0x01FE9CAC
MENU_TRAIL, MENU_TRAIL_CARD, MENU_CAMPAIGNS, MENU_CAMPAIGN_LIST = 57, 56, 42, 38
MENU_BOOK, MENU_OBJECTIVES = (52, 50, 51), 28
MENU_NEXT_MISSION = 50  # a won campaign mission goes straight to the next mission's book page (live: mission 2 card)
WINNERS = 0x0117EF40  # short per player (index = player): 1 for the winners when the game ends a match (0x486600)
MISSIONS = {
    # name: the game state start_mission checks once the match has started
    "trail-1": {"mode": 3, "date": (0, 1100), "ai_slots": [0, 0, 7, 0, 0, 0, 0, 0, 0]},
    "campaign-1": {"mode": 0, "date": (3, 1094), "goal_gold": 450},
}


def start_mission(name, speed=1000, timeout=180):
    """From a freshly started game, start built-in mission `name` (trail-1 or campaign-1) through the game's own menus,
    checking every step against game state; the match pauses on its first tick. Returns pid."""
    m = MISSIONS[name]
    wait_for(lambda: mailbox_address(game_pid()) and i32(game_pid(), MENU) == MENU_ENTER_NAME, timeout, "title screen")
    pid = game_pid()
    menu = lambda v: (lambda: i32(pid, MENU) == v)
    _click_until(pid, (509, 357), menu(MENU_MAIN), "main menu")
    if name == "trail-1":
        _click_until(pid, (430, 227), menu(MENU_CRUSADER), "Crusader game types")
        _click_until(pid, (315, 350), menu(MENU_TRAIL), "Crusader Trail map")
        if i32(pid, TRAIL_SELECT) != 0:
            raise RealGameError("the trail map is not the Crusader Trail")
        _click_until(pid, (828, 640), menu(MENU_TRAIL_CARD), "mission card")
        _click_until(pid, (828, 640), menu(MENU_IN_GAME), "mission to start", tries=3)
    else:
        _click_until(pid, (430, 297), menu(MENU_CAMPAIGNS), "historical campaigns")
        _click_until(pid, (430, 227), menu(MENU_CAMPAIGN_LIST), "The Call to Arms missions")
        click(500, 283)  # row 1 "Nicaea, Arrival in The Holy Land" (the only row before the campaign is played)
        _click_until(pid, (828, 645), lambda: i32(pid, MENU) in MENU_BOOK, "mission book")
        _click_until(pid, (600, 650), menu(MENU_OBJECTIVES), "objectives", tries=20)
        _click_until(pid, (828, 600), menu(MENU_IN_GAME), "mission to start", tries=3)
    wait_for(lambda: i32(pid, PAUSED) == 1, timeout, "match to start, paused")
    got = {"mode": i32(pid, GAME_MODE), "date": (i32(pid, MONTH), i32(pid, YEAR))}
    if "ai_slots" in m:
        got["ai_slots"] = [i32(pid, AI_SLOTS + 4 * i) for i in range(9)]
    if "goal_gold" in m:
        with open(f"/proc/{pid}/mem", "rb") as mem:
            mem.seek(EVENTS + 0x2C)
            got["goal_gold"] = int.from_bytes(mem.read(2), "little")
    if got != m:
        raise RealGameError(f"{name}: expected {m}, the game has {got}")
    write_i32(pid, SPEED, speed)
    return pid


# Load dialog (main menu key icon -> Game Options -> Load). The modal id says which dialog is up; the list
# shows ResourceManager file names in the order of LOAD_ORDER (row -> file index), and a click on a row
# sets LOAD_SEL_INDEX (+ the scroll offset LOAD_SEL_OFFSET).
MODAL = 0x01126604
MODAL_NONE, MODAL_OPTIONS, MODAL_LOAD = 0, 44, 9
RESOURCES = 0x011BF130  # ResourceManager: +0 file count, +0xBC8 names char[500][1001]
LOAD_ORDER, LOAD_SEL_INDEX, LOAD_SEL_OFFSET = 0x01126E28, 0x01126624, 0x01126628
LOAD_ROWS, LOAD_ROW0_Y, LOAD_ROW_H = 16, 244, 20  # visible rows (16: the 20th save, at the end, sits on row 16 fully scrolled) and their screen layout at 1024x768
MENU_IN_GAME = 14
LAST_LOAD_LIST = []  # the load dialog's rows at the last load_save, for checks


def save_names(pid):
    """File names in the load dialog, top row first."""
    with open(f"/proc/{pid}/mem", "rb") as mem:
        def name(i):
            mem.seek(RESOURCES + 0xBC8 + 1001 * i)
            return mem.read(1001).split(b"\0")[0].decode("latin-1")
        return [name(i32(pid, LOAD_ORDER + 4 * row)) for row in range(i32(pid, RESOURCES))]


def _click_until(pid, xy, done, what, tries=10):
    for _ in range(tries):
        if done():
            return
        click(*xy)
        try:
            wait_for(done, 3, what)
        except RealGameError:
            continue
    if not done():
        raise RealGameError(f"gave up waiting for {what}")


def seed_slot_address(pid):
    return _memory(pid).address('rng seed slot')


def load_save(name, speed=1000, timeout=180, seed=None):
    """From a freshly started game, load the save called `name` through the game's own menus, checking
    every step against game state, and stop paused before the first tick after loading (at the saved
    tick). With a seed (> 0), bench-bridge re-seeds the game's RNG at the start of that first tick, so
    identical commands give identical games."""
    wait_for(lambda: mailbox_address(game_pid()) and i32(game_pid(), MENU) == MENU_ENTER_NAME, timeout, "title screen")
    pid = game_pid()
    _click_until(pid, (509, 357), lambda: i32(pid, MENU) == MENU_MAIN, "main menu")
    _click_until(pid, (640, 632), lambda: i32(pid, MODAL) == MODAL_OPTIONS, "Game Options dialog")
    _click_until(pid, (509, 305), lambda: i32(pid, MODAL) == MODAL_LOAD and i32(pid, RESOURCES) > 0, "Load dialog")
    global LAST_LOAD_LIST
    names = LAST_LOAD_LIST = save_names(pid)
    if names.count(name) != 1:
        raise RealGameError(f"save {name!r} is not in the load list exactly once: {names}")
    row = names.index(name)
    while row - i32(pid, LOAD_SEL_OFFSET) >= LOAD_ROWS:  # scroll down one row at a time
        off = i32(pid, LOAD_SEL_OFFSET)
        _click_until(pid, (812, 545), lambda: i32(pid, LOAD_SEL_OFFSET) > off, "load list to scroll")
    y = LOAD_ROW0_Y + LOAD_ROW_H * (row - i32(pid, LOAD_SEL_OFFSET))
    _click_until(pid, (560, y), lambda: i32(pid, LOAD_SEL_INDEX) + i32(pid, LOAD_SEL_OFFSET) == row, f"row {row} selected")
    if save_names(pid)[i32(pid, LOAD_SEL_INDEX) + i32(pid, LOAD_SEL_OFFSET)] != name:
        raise RealGameError(f"selected row is not {name!r}")
    if seed:
        write_i32(pid, seed_slot_address(pid), seed)
    if os.environ.get("BENCH_DRAW_EVERY"):  # draw every Nth running frame (bench-bridge; 1 = every frame)
        write_i32(pid, _memory(pid).address('draw every'),
                  max(1, int(os.environ["BENCH_DRAW_EVERY"])))
    _click_until(pid, (306, 503), lambda: i32(pid, MODAL) != MODAL_LOAD, "Load to start")
    wait_for(lambda: i32(pid, MENU) == MENU_IN_GAME and i32(pid, TICK) > 0 and i32(pid, PAUSED) == 1, timeout,
             "loaded match to pause before its first tick")
    write_i32(pid, SPEED, speed)
    return pid


# ---- terrain

class Terrain:
    """One snapshot of the tile layers."""

    def __init__(self, pid):
        with open(f"/proc/{pid}/mem", "rb") as mem:
            mem.seek(ROWS)
            rows = [struct.unpack("<iii", mem.read(12)) for _ in range(MAP_SIDE)]

            def layer(off, code, size):
                mem.seek(TMS + off)
                return array.array(code, mem.read(N_TILES * size))
            self.logic = layer(LOGIC, "i", 4)
            self.logic2 = layer(LOGIC2, "B", 1)
            self.building = layer(BUILDING_LAYER, "h", 2)
            self.height = layer(HEIGHT, "B", 1)
            self.unit = layer(UNIT_LAYER, "h", 2)
        self.row_start = [r[0] for r in rows]
        self.row_lo = [rows[y - 1][2] if y else 0 for y in range(MAP_SIDE)]
        self.row_hi = [r[2] for r in rows]

    def tile(self, x, y):
        if 0 <= y < MAP_SIDE and 0 <= x < MAP_SIDE:
            i = self.row_start[y] + x
            if self.row_lo[y] <= i < self.row_hi[y]:
                return i
        return None

    def free(self, i):
        lg = self.logic[i]
        return bool(lg & L_LAND) and not lg & (L_BLOCKED | L_WALL) and self.building[i] == 0 and self.unit[i] == 0

    def blocker(self, i):
        """What stops a building on tile i (None: nothing the map shows)."""
        lg = self.logic[i]
        return ("a building" if self.building[i] else "a unit" if self.unit[i] else "water or off-limits ground"
                if not lg & L_LAND else "a wall" if lg & L_WALL else "farmland" if lg & L_FARMLAND else
                "trees" if lg & L_TREES else "rock or another obstacle" if lg & L_BLOCKED else None)

    def char(self, x, y, names, view_version=2):
        i = self.tile(x, y)
        if i is None:
            return " "
        lg = self.logic[i]
        if view_version == 2 and lg & L_WALL:
            return "#"
        if view_version == 2 and lg & L_MOAT:
            return "~"
        if self.building[i]:
            return MAP_CHARS.get(names.get(self.building[i]), "B")
        if not lg & L_LAND:
            return "~"
        if lg & L_FARMLAND:
            return "f"
        if view_version == 2 and lg & L_TREES:
            return "T"
        if lg & (L_BLOCKED | L_WALL):
            return "^"
        return "," if self.logic2[i] & FARMABLE else "."

    def site_error(self, building, x, y, taken=None):
        """None if the map allows `building` at (x, y), else why not. taken: {(x, y): what} for tiles of builds queued
        but not yet on the map."""
        kind, size = footprint(building)
        h = None
        for dy in range(size):
            for dx in range(size):
                i = self.tile(x + dx, y + dy)
                if i is None:
                    return "off the map"
                if taken and (x + dx, y + dy) in taken:
                    return f"tile ({x + dx},{y + dy}) is taken by {taken[(x + dx, y + dy)]}"
                if not self.free(i):
                    return f"tile ({x + dx},{y + dy}) is not free: {self.blocker(i)}"
                if building == "iron_mine" and not self.logic[i] & L_IRON:
                    return f"tile ({x + dx},{y + dy}) is not iron ore"
                if building in FARMS and not self.logic2[i] & FARMABLE:
                    return f"tile ({x + dx},{y + dy}) is not farmable grass"
                h = self.height[i] if h is None else h
                if self.height[i] != h:
                    return f"ground is not flat at ({x + dx},{y + dy})"
        return None

    def find_sites(self, building, limit=5, near=(235, 230), taken=None, accept=None, region=None, diagnostics=None,
                   probe_limit="legacy", *, _on_candidates=None):
        """Up to `limit` top-left corners where the map allows `building`, nearest to `near` first, no two overlapping.
        taken: tiles of queued builds (as site_error). accept(x, y): a further check (the game's own).
        probe_limit defaults to 10 * limit; None searches all candidates. region {y: (x0, x1)}:
        the whole footprint inside these tiles."""
        size = side = footprint(building)[1]
        need_grass = building in FARMS
        need_iron = building == "iron_mine"
        logic, logic2, bld, unit = self.logic, self.logic2, self.building, self.unit
        # Each row as one big int, one byte per tile (1 = usable), so "size tiles in a row are usable" is size
        # shifted ANDs and "size rows" is size ANDs: whole rows at a time instead of tile by tile.
        rows = []
        for y in range(MAP_SIDE):
            start = self.row_start[y]
            lo, hi = max(self.row_lo[y], start), min(self.row_hi[y], start + MAP_SIDE)
            ok = bytearray(MAP_SIDE)
            ok[lo - start:hi - start] = bytes(
                1 if lg & L_LAND and not lg & (L_BLOCKED | L_WALL) and b == 0 and u == 0 and (g & FARMABLE or not need_grass)
                and (lg & L_IRON or not need_iron) else 0
                for lg, b, u, g in zip(logic[lo:hi], bld[lo:hi], unit[lo:hi], logic2[lo:hi]))
            for tx, ty in (taken or ()):
                if ty == y and 0 <= tx < MAP_SIDE:
                    ok[tx] = 0
            if region is not None:  # only tiles x0..x1 of each row y in region (the parity camera view)
                a, b = region.get(y, (MAP_SIDE, MAP_SIDE - 1))
                ok[:a] = bytes(min(a, MAP_SIDE))
                ok[b + 1:] = bytes(max(MAP_SIDE - b - 1, 0))
            r = h = int.from_bytes(ok, "little")
            for k in range(1, size):
                h &= r >> (8 * k)
            rows.append(h)
        cx, cy = near
        spots = []
        for y in range(MAP_SIDE - size + 1):
            v = rows[y]
            for k in range(1, size):
                v &= rows[y + k]
            if v:
                dy2 = (y - cy) ** 2
                spots += [((m.start() - cx) ** 2 + dy2, m.start(), y)
                          for m in re.finditer(b"\x01", v.to_bytes(MAP_SIDE, "little"))]
        heapq.heapify(spots)  # same order as sorting them, popped only as far as needed
        if _on_candidates is not None:  # private timing hook (rpc_timing), never set for scoring
            _on_candidates(len(spots))
        if diagnostics is not None:
            diagnostics.update(candidates=len(spots), overlap=0, site_errors={}, probes=0, accepted=0,
                               restricted_to_region=region is not None)
        out = []
        tries = 10 * limit if probe_limit == "legacy" else probe_limit
        production = {"woodcutter", "quarry", "iron_mine", "pitch_rig", "ox_tether", "hunters_post",
                      "wheat_farm", "hops_farm", "apple_orchard", "dairy_farm", "mill", "bakery",
                      "brewery", "fletcher", "blacksmith", "poleturner", "armourer", "tanner"}
        deferred = []
        clearance = building in production
        while (spots or deferred) and len(out) < limit and (tries is None or tries > 0):
            if not spots:
                spots, deferred, clearance = deferred, [], False
                heapq.heapify(spots)
            candidate = heapq.heappop(spots)
            _, x, y = candidate
            if clearance and any(
                (xx, yy) in (taken or ()) or ((i := self.tile(xx, yy)) is not None and self.building[i])
                for yy in range(y - 1, y + side + 1)
                for xx in range(x - 1, x + side + 1)
            ):
                deferred.append(candidate)
                continue
            spacing = side + 1 if clearance else side
            if any(abs(x - o["x"]) < spacing and abs(y - o["y"]) < spacing for o in out):
                if diagnostics is not None:
                    diagnostics["overlap"] += 1
                continue
            error = self.site_error(building, x, y)
            if error is not None:
                if diagnostics is not None:
                    reason = re.sub(r"\(\d+,\d+\)", "(x,y)", error)
                    errors = diagnostics["site_errors"]
                    errors[reason] = errors.get(reason, 0) + 1
                continue
            if accept:
                if tries is not None:
                    tries -= 1
                if diagnostics is not None:
                    diagnostics["probes"] += 1
                if not accept(x, y):
                    continue
            out.append({"x": x, "y": y})
        if diagnostics is not None:
            diagnostics["accepted"] = len(out)
            diagnostics["probe_limit_reached"] = bool((spots or deferred) and tries == 0)
        return out


def buildings(pid, terrain, names=None):
    """Buildings with a name in `names` (BuildingType -> name; default BT_NAMES): id, type name, top-left tile."""
    names = BT_NAMES if names is None else names
    first = {}
    for y in range(MAP_SIDE):
        for i in range(terrain.row_lo[y], terrain.row_hi[y]):
            b = terrain.building[i]
            if b > 0:
                x = i - terrain.row_start[y]
                fx, fy = first.get(b, (x, y))
                first[b] = (min(fx, x), min(fy, y))
    out = []
    with open(f"/proc/{pid}/mem", "rb") as mem:
        for b, (x, y) in sorted(first.items()):
            mem.seek(BUILDINGS_BASE + b * BUILDING_SIZE + B_TYPE)
            kind, _, owner, uid = struct.unpack("<hhhi", mem.read(10))
            name = "keep" if 40 <= kind <= 44 else names.get(kind)
            if name:  # skip keep doors, signposts, the campfire and other map furniture
                mem.seek(BUILDINGS_BASE + b * BUILDING_SIZE + B_HP)
                hp, max_hp = struct.unpack("<hh", mem.read(4))
                out.append({"id": b, "type": name, "x": x, "y": y, "owner": owner, "uid": uid, "hp": hp, "max_hp": max_hp})
    return out


def ascii_map(pid, terrain=None):
    terrain = terrain or Terrain(pid)
    names = {b["id"]: b["type"] for b in buildings(pid, terrain)}
    return "\n".join("".join(terrain.char(x, y, names) for x in range(MAP_SIDE)) for y in range(MAP_SIDE))


# ---- commands and time

def _counter_row(pid, what, player, n):
    addr = _memory(pid).address(what)
    return struct.unpack(f"<{n}i", read_bytes(pid, addr + 4 * n * player, 4 * n))


def trade_counters(pid):
    """Read receipt and sold quantity tables as unsigned player-major integers."""
    tables = []
    for name in ("bought counters", "sold counters", "sold quantities"):
        data = read_bytes(pid, _memory(pid).address(name), 9 * 32 * 4)
        if len(data) != 9 * 32 * 4:
            raise RealGameError(f"short read of {name}")
        tables.append(struct.unpack("<288I", data))
    return tuple(tables)


def delivered(pid, player=1):
    """Food workers delivered to the player's granaries since the game started (bench-bridge deposit hook;
    purchases, refunds and gifts are not counted)."""
    row = _counter_row(pid, "delivery counters", player, 32)
    return {f: row[GOODS[f]] for f in FOODS}


def eaten(pid, player=1):
    """Food the player's peasants ate since the game started, by type (bench-bridge eat hook)."""
    row = _counter_row(pid, "food eaten", player, 32)
    return {f: row[GOODS[f]] for f in FOODS}


def tax_receipts(pid, player=1):
    """Tax gold the game paid into the player's treasury since the game started (bench-bridge tax hook)."""
    return _counter_row(pid, "tax receipts", 0, 9)[player]


def bribes_paid(pid, player=1):
    """Bribe gold the game took out of the player's treasury since the game started (bench-bridge bribe hook)."""
    return _counter_row(pid, "bribes paid", 0, 9)[player]


def queue_command(command_type, *params, pid=None, timeout=5, player=None):
    """Hand a command to the game's own command queue (bench-bridge picks it up on the next frame).
    It runs when game time next moves, like a click in the UI."""
    if player is not None and (type(player) is not int or not 1 <= player <= 8):
        raise ValueError("player must be an integer from 1 to 8")
    pid = pid or game_pid()
    # Private timing hook only: None unless a detailed ServerTimings is probing placements.
    # ponytail: hook ported alone; mailbox packing stays in its own PR.
    dispatch = _rpc_timing.probe_dispatch() if command_type == 0x7F000002 else None
    box = mailbox_address(pid)
    # /proc/pid/mem copies an aligned 4-byte word inside one page of process RAM whole or not at all (an error),
    # so an aligned command word is never half-published: the low bytes of 0x7F000002 alone would read as command 2.
    if box % 4:
        raise RealGameError(f"command mailbox at {box:#x} is not 4-byte aligned")
    for i, v in enumerate((list(params) + [0] * 6)[:6]):
        write_i32(pid, box + 4 + 4 * i, v)
    tag = 0 if player is None or (player == 1 and i32(pid, 0x01A275DC) == 1) else player
    write_i32(pid, box + 28, tag)
    write_i32(pid, box, command_type)

    def ready():
        return i32(pid, box) == 0

    check = ready if dispatch is None else _rpc_timing.measure_acknowledgement(dispatch, ready)
    # A paused game answers a probe on its next frame, ~1.5 ms apart (the draw stub sleeps 1 ms a frame). Polling a
    # probe every 2 ms caught it after ~2.2 ms; 0.5 ms catches nearly every frame (live sweep 2026-12-15: 2.27 ->
    # 1.55 ms per probe, same decisions). Only the wait changes: one request outstanding, same order and replies.
    wait_for(check, timeout, "the game to pick up the command", every=0.0005 if command_type == 0x7F000002 else 0.002)


def ui_taps(pid, since=0):
    """Commands queued since tap number `since` (bench-bridge's ring of every queueCommand call, UI, AI or mailbox):
    (n, [type, p0..p5], return address). The ring keeps the last 64."""
    ring = _memory(pid).address('ui tap')
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(ring)
        n = struct.unpack("<i", mem.read(4))[0]
        out = []
        for k in range(max(since, n - 64), n):
            mem.seek(ring + 32 + 32 * (k % 64))
            *tup, ret = struct.unpack("<7iI", mem.read(32))
            out.append((k, tup, ret))
    return n, out


def ui_write(addr, value, size=4, pid=None):
    """Write `value` (size 1, 2 or 4 bytes) at `addr` inside the next frame, at the mailbox point, the way a UI handler
    that writes state directly does (bench-bridge op 0x7F000003); never a host write in the middle of a frame."""
    if size not in (1, 2, 4):
        raise RealGameError("size must be 1, 2 or 4")
    queue_command(0x7F000003, addr, value, size, pid=pid)


def game_call(fn, this=0, *args, pid=None):
    """Call the game's own function `fn` (ecx = this, up to 4 stack args) inside the next frame at the mailbox point,
    where UI handlers run (bench-bridge op 0x7F000004), and return its eax as a signed int."""
    if len(args) > 4:
        raise RealGameError("at most 4 arguments")
    pid = pid or game_pid()
    queue_command(0x7F000004, fn, this, *args, pid=pid)
    return i32(pid, _memory(pid).address('game call'))


def build(name, x, y, pid=None, p4=15, player=1):
    kind, size = BUILDINGS[name]
    queue_command(PLACE_BUILDING, x, y, kind, size, p4, 0, pid=pid, player=player)


_PLACE_SLOT = {}
# checkPlacement's reason codes: the index of the message the game's UI shows for it (cr.tex, text group 77)
PLACE_REASONS = {
    0: "the game refuses the spot without giving a reason", 2: "workshops must be placed against the castle wall",
    3: "needs to be placed adjacent to the stockpile", 4: "needs to be placed adjacent to the armory",
    5: "iron mine must be built on iron ore", 7: "needs to be placed adjacent to the granary",
    8: "needs to be placed adjacent to the barracks", 9: "this area is too close to the enemy to build on",
    13: "farms must be placed on the valley floor", 14: "this land is inaccessible", 15: "too far from your castle to build",
    16: "you must build adjacent to your castle walls", 17: "too close to enemy units or buildings to build",
    18: "too far from your castle to build", 19: "must be placed next to an existing wall",
    21: "too close to a signpost to build", 22: "farms must be placed on an oasis", 23: "this land is not fertile enough"}


HIDDEN = -1  # game_refuses(..., menu=True): the map's build menu does not offer the building (isMapperAvailable == 0)
PLACE_REASONS[HIDDEN] = "this mission's build menu does not offer it"
# Per-map troop availability (MapPropertiesState 0x01653858, OpenSHC): barracks troops archer..knight (shorts, index
# type - 22) at +0x582, mercenaries (index type - 70, OpenSHC order; INFERRED, no map hides one yet) at +0x590. The recruit
# executors never read them (G1 S2); the barracks and mercenary post panels do.
TROOP_FLAGS, MERC_FLAGS = 0x01653858 + 0x582, 0x01653858 + 0x590


def troop_offered(unit, pid):
    t = UNIT_TYPE[unit]
    addr = TROOP_FLAGS + 2 * (t - 22) if 22 <= t <= 28 else MERC_FLAGS + 2 * (t - 70) if 70 <= t <= 76 else None
    return addr is None or i32(pid, addr) & 0xFFFF != 0


def place_reason(code):
    return PLACE_REASONS.get(code, f"game reason code {code}")


_PROBE_LOCK = threading.RLock()


def game_refuses(name, x, y, pid=None, menu=False, player=1):
    """The game's own placement check, the one placeBuilding runs before it places anything (bench-bridge probe
    0x7F000002, on the next frame; nothing is queued): None if the game would place `name` at (x, y) now, else the
    game's reason code (PLACE_REASONS). With menu=True, HIDDEN first when the map's build menu does not offer `name`
    (the game's isMapperAvailable, which only the UI checks)."""
    pid = pid or game_pid()
    with _PROBE_LOCK:
        if pid not in _PLACE_SLOT:
            _PLACE_SLOT[pid] = _memory(pid).address('placement check')
        kind, size = footprint(name)
        queue_command(0x7F000002, x, y, kind, size, pid=pid, player=player)
        slot = _PLACE_SLOT[pid]
        if menu and i32(pid, slot + 8) == 0:
            return HIDDEN
        return i32(pid, slot + 4) if i32(pid, slot) else None


def save_game(name, pid=None):
    """Save the match as <SAVES_DIR>/<name>.sav with the game's own SAVE command, as its save dialog does
    (bench-bridge fills in the tick and unit hash). Like every command it runs when time next moves."""
    pid = pid or game_pid()
    raw = name.encode("ascii") + b"\0"
    assert len(raw) <= 0xFA and "/" not in name
    with open(f"/proc/{pid}/mem", "r+b") as mem:
        mem.seek(SAVE_NAME)
        mem.write(raw)
    queue_command(SAVE, 0, 0, 0, pid=pid)


TROOP_GOLD = {29: 4, 71: 5, 37: 10, 72: 12, 24: 18, 22: 27, 30: 30, 5: 30, 26: 55,
              23: 60, 73: 60, 25: 65, 70: 75, 74: 80, 75: 80, 27: 90, 76: 100, 28: 120}
SIEGE_GOLD = {60: 5, 41: 50, 61: 50, 39: 150, 77: 150, 40: 150, 58: 150, 59: 150}
FORT_GOLD = {"drawbridge": 20, "lookout_tower": 140, "perimeter_tower": 140, "gatehouse": 140,
             "gatehouse_turned": 140, "defense_turret": 210, "large_gatehouse": 280,
             "large_gatehouse_turned": 280, "square_tower": 490, "round_tower": 560}


def army_values(live, player):
    army = siege = 0
    for unit in live:
        if unit["owner"] != player or unit["hp"] <= 0:
            continue
        kind = unit["type"]
        value = TROOP_GOLD.get(kind, 0)
        if kind in SIEGE_GOLD and unit.get("crew", 0) > 0:
            value = SIEGE_GOLD[kind] + 30 * unit["crew"]
        army += value
        if kind in SIEGE_GOLD or kind in (5, 29):
            siege += value
    return army, siege


def fort_building_value(building):
    maximum = building["max_hp"]
    if maximum <= 0:
        return 0
    return FORT_GOLD.get(building["type"], 0) * max(0, min(building["hp"], maximum)) / maximum


def fort_snapshot(pid, terrain, buildings, keeps):
    """Value owned walls and forts; flood from the keep to test access to the map edge."""
    from collections import deque

    owners = read_bytes(pid, TMS + WALL_OWNER, N_TILES)
    forts = {p: {} for p in (1, 2)}
    barriers = {p: set() for p in (1, 2)}
    by_id = {b["id"]: b for b in buildings}
    for b in buildings:
        if b["owner"] in forts and b["type"] in FORT_GOLD:
            forts[b["owner"]][("building", b["id"], b["uid"])] = fort_building_value(b)
    for y in range(MAP_SIDE):
        for i in range(terrain.row_lo[y], terrain.row_hi[y]):
            x = i - terrain.row_start[y]
            b = by_id.get(terrain.building[i])
            if terrain.logic[i] & L_WALL and not (b and b["type"] == "keep"):
                owner = (owners[i] & 7) + 1
                if owner in forts:
                    forts[owner][("wall", x, y)] = 7
                    barriers[owner].add((x, y))
            if b and b["owner"] in barriers and b["type"] in FORT_GOLD:
                barriers[b["owner"]].add((x, y))
    enclosed = {}
    for player in (1, 2):
        start = keeps[player]
        seen, queue = {start}, deque([start])
        enclosed[player] = True
        while queue:
            x, y = queue.popleft()
            for point in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                if terrain.tile(*point) is None:
                    enclosed[player] = False
                    queue.clear()
                    break
                if point not in seen and point not in barriers[player]:
                    seen.add(point)
                    queue.append(point)
    return forts, enclosed


def units(pid):
    """Every live unit (logical state 2): {id, type (game type id), owner, uid, x, y, hp}."""
    n = i32(pid, UNITS_STATE)
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(UNITS)
        blob = mem.read(n * UNIT_SIZE)
    out = []
    for i in range(1, n):
        b = i * UNIT_SIZE
        state, kind = struct.unpack_from("<hh", blob, b + U_STATE)
        if state == 2:
            owner, = struct.unpack_from("<h", blob, b + U_OWNER)
            uid, = struct.unpack_from("<i", blob, b + U_UID)
            x, y = struct.unpack_from("<hh", blob, b + U_X)
            hp, = struct.unpack_from("<i", blob, b + U_HP)
            out.append({"id": i, "type": kind, "owner": owner, "uid": uid, "x": x, "y": y, "hp": hp,
                        **({"crew": struct.unpack_from("<h", blob, b + U_CREW)[0]} if kind in CREW_SIZE else {})})
    return out


def idle_peasants(pid, player=1):
    """Peasants the game would turn into a recruit (UnitsState::euroRecruit's search, asm 0x52EAA7..0x52EAF3): type 1 of the
    player, alive (+0x8C == 2), +0x2A0 == 0, state +0x2C0 not 4, 5, 0x6A or 0x6D, and when the state is 0, +0x372 == 0.
    Peasants still walking in from the map edge do not qualify."""
    n = i32(pid, UNITS_STATE)
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(UNITS)
        blob = mem.read(n * UNIT_SIZE)
    count = 0
    for i in range(1, n):
        b = i * UNIT_SIZE
        state, kind = struct.unpack_from("<hh", blob, b + U_STATE)
        if kind != PEASANT or state != 2 or struct.unpack_from("<h", blob, b + U_OWNER)[0] != player:
            continue
        busy, = struct.unpack_from("<h", blob, b + 0x2A0)
        task, = struct.unpack_from("<H", blob, b + 0x2C0)
        if busy == 0 and task not in (4, 5, 0x6A, 0x6D) and (task != 0 or struct.unpack_from("<h", blob, b + 0x372)[0] == 0):
            count += 1
    return count


# The game's own skirmish score (ComputeSkMasterScore 0x004D5780, shown on its end screen): per player, gold earned (tax
# and market sales, 0x01A27060), points for enemy buildings destroyed (0x01A27360, x100; 1..20 per building type, table
# 0x5BBAC8), the troop value of enemy units killed (0x01A2733C), a byte counting lord kills (0x01A272E9: +1/4 each), and
# the months from the start date (0x01A27438 year, 0x01A2743C month) to the current one (0x01A27440, 0x01A27444).
SK_GOLD_EARNED, SK_BUILDING_POINTS, SK_KILL_POINTS, SK_LORD_KILLS = 0x01A27060, 0x01A27360, 0x01A2733C, 0x01A272E9
SK_DATES = 0x01A27438


def _cdiv(a, b):
    """C integer division (truncates toward zero), as the exe's idiv/sar sequences do."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


def sk_formula(earned, bpts, kills, lords, months):
    """ComputeSkMasterScore's arithmetic, step for step: (earned/10 + 100*buildings + kills) * (1 + lord kills/4) * 200 /
    (200 + months), months clamped to >= 1 (verifier/score.py has the same function)."""
    base = _cdiv(earned, 10) + 100 * bpts + kills
    base += _cdiv(lords * base, 4)
    return _cdiv(base * 200, max(1, months) + 200)


def market_sales(pid, player=1):
    """Gold the player got for market sales since the game started (bench-bridge hook on ProcessBuyOrSell)."""
    return _counter_row(pid, "market sales", 0, 9)[player]


def game_computed_score(pid, player=1):
    """The game's own ComputeSkMasterScore for the player, called by bench-bridge on the next frame (probe command
    0x7F000001; it queues nothing). For checks of skirmish_score's re-done formula."""
    with _PROBE_LOCK:
        queue_command(0x7F000001, pid=pid, player=player)
        return i32(pid, _memory(pid).address('game score'))


def skirmish_score(pid, player=1):
    """The game's skirmish score from the same memory ComputeSkMasterScore reads ("game_score"), its inputs, and the
    bench's score: the same formula with market sales taken out of the gold earned ("score"), because buying and
    reselling goods would otherwise raise it without playing."""
    earned, bpts, kills = (i32(pid, a + 4 * player) for a in (SK_GOLD_EARNED, SK_BUILDING_POINTS, SK_KILL_POINTS))
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(SK_LORD_KILLS + player)
        lords = struct.unpack("<b", mem.read(1))[0]
        mem.seek(SK_DATES)
        y0, m0, y1, m1 = struct.unpack("<4i", mem.read(16))
    months, sold = max(1, (y1 - y0) * 12 - m0 + m1), market_sales(pid, player)
    return {"score": sk_formula(earned - sold, bpts, kills, lords, months), "game_score": sk_formula(earned, bpts, kills, lords, months),
            "gold_earned": earned, "market_sales": sold, "building_points": bpts, "kill_points": kills, "lord_kills": lords,
            "months": months}


def lord_alive(pid, uid, live=None, player=1):
    """The lord whose uid is `uid` is still a live unit with hp left (the game's own check compares
    units[lordID].uid with lordUID; Castle Builder respawns a dead lord as a new unit with a new uid)."""
    lid = i32(pid, LORD_ID + STRIDE * (player - 1))
    if lid <= 0 or i32(pid, LORD_UID + STRIDE * (player - 1)) != uid:
        return False
    u = next((u for u in (live if live is not None else units(pid)) if u["id"] == lid), None)
    return u is not None and u["uid"] == uid and u["hp"] > 0


def select(unit_ids, pid=None, player=1):
    """GCT_ESCAPE (15) deselects the player's units, then GCT_UNITS_SELECT (16) makes a tribe of exactly
    unit_ids; bench-bridge takes the tribe id the way the UI does and leaves it in its tribe slot."""
    pid = pid or game_pid()
    queue_command(15, pid=pid, player=player)  # without it, units selected earlier would join the new tribe
    bits = bytearray(400)
    for i in unit_ids:
        bits[i >> 3] |= 1 << (i & 7)
    with open(f"/proc/{pid}/mem", "r+b") as mem:
        mem.seek(SELECTION)
        mem.write(bytes(bits))
    queue_command(16, 0, pid=pid, player=player)
    return i32(pid, _memory(pid).address('selected tribe'))


def demolish(building_id, uid, pid=None, player=1):
    """GCT_DESTROY_BUILDING: the game checks only that uid matches the building; ownership is ours to check."""
    queue_command(DESTROY_BUILDING, building_id, DEMOLISH_REFUND, uid, pid=pid, player=player)


def set_tax(level, pid=None, player=1):
    queue_command(CHANGE_TAXES, level, pid=pid, player=player)


def set_rations(level, pid=None, player=1):
    queue_command(CHANGE_RATIONS, level, pid=pid, player=player)


def advance(ticks, pid=None, timeout=600):
    """Run exactly `ticks` game ticks. The game must be in a match and paused by the hook. Only the target is written:
    bench-bridge's tick decision unpauses and pauses the game itself, once per frame (a pause flag cleared from here at
    an arbitrary moment could split a frame). Done when the target is reached (or the game ended a skirmish) and the
    game is paused again; the tick is read before the flag, which is still clear right after the last tick runs."""
    pid = pid or game_pid()
    start = i32(pid, TICK)
    write_i32(pid, target_address(pid), start + ticks)
    wait_for(lambda: (i32(pid, TICK) >= start + ticks or i32(pid, GAME_OVER)) and i32(pid, PAUSED) == 1
             or i32(pid, MENU) != MENU_IN_GAME, timeout,  # a campaign mission the game ended leaves the match
             f"tick {start + ticks}", every=0.001)  # ~1 ms of ticks
    return i32(pid, TICK)


def read_state(pid=None, player=1):
    """Read shared time and one player's economy. The player-1 default preserves the old behaviour."""
    pid = pid or game_pid()
    offset = (player - 1) * STRIDE
    with open(f"/proc/{pid}/mem", "rb") as mem:
        def rd(addr):
            mem.seek(addr)
            return int.from_bytes(mem.read(4), "little", signed=True)
        return {"tick": rd(TICK), "paused": bool(rd(PAUSED)), "month": rd(MONTH), "year": rd(YEAR),
                "tax": rd(TAXES + offset), "rations": rd(RATIONS + offset), "popularity": rd(POPULARITY_X100 + offset) / 100,
                "population": rd(POPULATION + offset), "housing": rd(HOUSING + offset),
                "stock": {g: rd(STOCK + offset + 4 * i) for g, i in GOODS.items()}}


def gold(pid, player=1):
    """Read a player's gold. The player-1 default preserves the old player-1 behaviour."""
    return i32(pid, STOCK + (player - 1) * STRIDE + 4 * 15)


def lord(pid, player=1):
    """Read a player's lord, if present. The player-1 default preserves the old player-1 behaviour."""
    offset = (player - 1) * STRIDE
    lid = i32(pid, LORD_ID + offset)
    uid = i32(pid, LORD_UID + offset)
    unit = next((u for u in units(pid) if u["id"] == lid and u["uid"] == uid), None)
    if lid <= 0 or unit is None:
        return None
    return {"id": lid, "uid": uid, "alive": unit["hp"] > 0, "hp": unit["hp"], "x": unit["x"], "y": unit["y"]}


def army(pid, player=1):
    """Read a player's non-lord army. The player-1 default preserves the old player-1 behaviour."""
    return [u for u in units(pid) if u["owner"] == player and u["type"] in UNIT_NAMES and u["type"] != UNIT_TYPE["lord"]]


def own_buildings(pid, player=1, terrain=None):
    """Read a player's buildings. The player-1 default preserves the old player-1 behaviour."""
    terrain = terrain if terrain is not None else Terrain(pid)
    return [b for b in buildings(pid, terrain) if b["owner"] == player]



# ---- bridge backend: same interface as sim.Game, so server.py, the SDK and MCP work unchanged

COSTS = 0x00F98520 + 0x18C7D4  # BuildingsState.buildingCosts: (wood, stone, iron, pitch, gold) per BuildingType
BT_OF = {name: bt for bt, name in {**BT_NAMES, **G2_BT, **G4_BT, **G5_BT}.items()}
BT_OF.update({"gatehouse_turned": 46, "large_gatehouse_turned": 45})
BT_OF.update({n: 66 for n in ("small_garden", "medium_garden", "large_garden")})
RATION_NAMES = ["none", "half", "normal", "extra", "double"]
def _sha256(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def pins(pid, save):
    """What this run is made of, hashed from the files the game actually uses (start record)."""
    root = f"/proc/{pid}/root"
    module = f"{root}/opt/crusader/ucp/modules/bench-bridge-0.1.0"
    v = dict(re.findall(r"^(\w+): *\"?([^\"\n]*)", open(f"{root}/opt/crusader/ucp/ucp-version.yml").read(), re.M))
    return {"exe_sha256": _sha256(f"{root}/opt/crusader/Stronghold Crusader.exe"),
            "ucp3_version": f"{v['major']}.{v['minor']}.{v['patch']}-{v['sha']}",
            "module_sha256": _sha256(f"{module}/init.lua") + ":" + _sha256(f"{module}/definition.yml"),
            "save_sha256": _sha256(f"{root}{SAVES_DIR}/{save}.sav")}


class _DeferredSelection:
    def __init__(self, ids, pid, player):
        self.ids, self.pid, self.player = ids, pid, player
        self.value = None

    def resolve(self):
        if self.value is None:
            self.value = select(self.ids, self.pid, player=self.player)
        return self.value



__all__ = [name for name in globals() if not name.startswith("__")]
