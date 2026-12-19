"""Declarative command schemas shared by discovery and submission validation."""
from copy import deepcopy

SPECS = {'state': {'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False},
 'find_sites': {'type': 'object',
                'properties': {'building': {'type': 'string',
                                            'enum': ['woodcutter',
                                                     'stockpile',
                                                     'hovel',
                                                     'quarry',
                                                     'keep',
                                                     'wheat_farm',
                                                     'hops_farm',
                                                     'apple_orchard',
                                                     'dairy_farm',
                                                     'mill',
                                                     'bakery',
                                                     'brewery',
                                                     'market',
                                                     'hunters_post',
                                                     'granary',
                                                     'armory',
                                                     'barracks',
                                                     'inn',
                                                     'chapel',
                                                     'church',
                                                     'well',
                                                     'fletcher',
                                                     'poleturner',
                                                     'blacksmith',
                                                     'armourer',
                                                     'tanner',
                                                     'mercenary_post',
                                                     'iron_mine',
                                                     'lookout_tower',
                                                     'perimeter_tower',
                                                     'defense_turret',
                                                     'square_tower',
                                                     'round_tower',
                                                     'gatehouse',
                                                     'large_gatehouse',
                                                     'engineers_guild',
                                                     'tunnelers_guild',
                                                     'stables',
                                                     'cathedral',
                                                     'apothecary',
                                                     'ox_tether',
                                                     'pitch_rig',
                                                     'maypole',
                                                     'dancing_bear',
                                                     'small_garden',
                                                     'medium_garden',
                                                     'large_garden',
                                                     'statue',
                                                     'shrine',
                                                     'gallows',
                                                     'cess_pit',
                                                     'stocks',
                                                     'burning_stake',
                                                     'dungeon',
                                                     'stretching_rack',
                                                     'gibbet',
                                                     'chopping_block',
                                                     'dunking_stool',
                                                     'gatehouse_turned',
                                                     'large_gatehouse_turned',
                                                     'drawbridge',
                                                     'killing_pit',
                                                     'pitch_ditch',
                                                     'dog_cage',
                                                     'oil_smelter',
                                                     'water_pot']},
                               'limit': {'type': 'integer', 'minimum': 1},
                               'near_x': {'type': ['integer', 'null'], 'minimum': 0, 'maximum': 399},
                               'near_y': {'type': ['integer', 'null'], 'minimum': 0, 'maximum': 399}},
                'required': ['building'],
                'additionalProperties': False},
 'look': {'type': 'object',
          'properties': {'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                         'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
          'required': ['x', 'y'],
          'additionalProperties': False},
 'select': {'type': 'object',
            'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}}},
            'required': ['unit_ids'],
            'additionalProperties': False},
 'events': {'type': 'object',
            'properties': {'since': {'type': 'integer', 'minimum': 0},
                           'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100}},
            'required': [],
            'additionalProperties': False},
 'report': {'type': 'object',
            'properties': {'page': {'type': 'string',
                                    'enum': ['popularity',
                                             'fear',
                                             'religion',
                                             'army',
                                             'food',
                                             'population',
                                             'stores',
                                             'weapons',
                                             'merit']}},
            'required': ['page'],
            'additionalProperties': False},
 'building_info': {'type': 'object',
                   'properties': {'building_id': {'type': 'integer'}},
                   'required': ['building_id'],
                   'additionalProperties': False},
 'build': {'type': 'object',
           'properties': {'building': {'type': 'string',
                                       'enum': ['woodcutter',
                                                'stockpile',
                                                'hovel',
                                                'quarry',
                                                'keep',
                                                'wheat_farm',
                                                'hops_farm',
                                                'apple_orchard',
                                                'dairy_farm',
                                                'mill',
                                                'bakery',
                                                'brewery',
                                                'market',
                                                'hunters_post',
                                                'granary',
                                                'armory',
                                                'barracks',
                                                'inn',
                                                'chapel',
                                                'church',
                                                'well',
                                                'fletcher',
                                                'poleturner',
                                                'blacksmith',
                                                'armourer',
                                                'tanner',
                                                'mercenary_post',
                                                'iron_mine',
                                                'lookout_tower',
                                                'perimeter_tower',
                                                'defense_turret',
                                                'square_tower',
                                                'round_tower',
                                                'gatehouse',
                                                'large_gatehouse',
                                                'engineers_guild',
                                                'tunnelers_guild',
                                                'stables',
                                                'cathedral',
                                                'apothecary',
                                                'ox_tether',
                                                'pitch_rig',
                                                'maypole',
                                                'dancing_bear',
                                                'small_garden',
                                                'medium_garden',
                                                'large_garden',
                                                'statue',
                                                'shrine',
                                                'gallows',
                                                'cess_pit',
                                                'stocks',
                                                'burning_stake',
                                                'dungeon',
                                                'stretching_rack',
                                                'gibbet',
                                                'chopping_block',
                                                'dunking_stool',
                                                'gatehouse_turned',
                                                'large_gatehouse_turned',
                                                'drawbridge',
                                                'killing_pit',
                                                'pitch_ditch',
                                                'dog_cage',
                                                'oil_smelter',
                                                'water_pot']},
                          'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                          'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
           'required': ['building', 'x', 'y'],
           'additionalProperties': False},
 'build_wall': {'type': 'object',
                'properties': {'x1': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                               'y1': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                               'x2': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                               'y2': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                               'kind': {'type': 'string', 'enum': ['wall', 'stairs', 'low_wall', 'crenel']},
                               'partial': {'type': 'boolean'}},
                'required': ['x1', 'y1', 'x2', 'y2'],
                'additionalProperties': False},
 'demolish': {'type': 'object',
              'properties': {'building_id': {'type': 'integer'}},
              'required': ['building_id'],
              'additionalProperties': False},
 'set_tax': {'type': 'object',
             'properties': {'level': {'type': 'integer', 'minimum': -3, 'maximum': 8}},
             'required': ['level'],
             'additionalProperties': False},
 'set_rations': {'type': 'object',
                 'properties': {'level': {'type': 'string',
                                          'enum': ['none', 'half', 'normal', 'extra', 'double']}},
                 'required': ['level'],
                 'additionalProperties': False},
 'trade': {'type': 'object',
           'properties': {'good': {'type': 'string',
                                   'enum': ['wood',
                                            'hops',
                                            'stone',
                                            'iron',
                                            'pitch',
                                            'wheat',
                                            'bread',
                                            'cheese',
                                            'meat',
                                            'apples',
                                            'ale',
                                            'flour',
                                            'bows',
                                            'crossbows',
                                            'spears',
                                            'pikes',
                                            'maces',
                                            'swords',
                                            'leather_armor',
                                            'metal_armor']},
                          'qty': {'type': 'integer'}},
           'required': ['good', 'qty'],
           'additionalProperties': False},
 'repair': {'type': 'object',
            'properties': {'building_id': {'type': 'integer'}},
            'required': ['building_id'],
            'additionalProperties': False},
 'set_building_active': {'type': 'object',
                         'properties': {'building_id': {'type': 'integer'}, 'active': {'type': 'boolean'}},
                         'required': ['building_id', 'active'],
                         'additionalProperties': False},
 'set_workshop_product': {'type': 'object',
                          'properties': {'building_id': {'type': 'integer'},
                                         'weapon': {'type': 'string',
                                                    'enum': ['bows',
                                                             'crossbows',
                                                             'spears',
                                                             'pikes',
                                                             'maces',
                                                             'swords']}},
                          'required': ['building_id', 'weapon'],
                          'additionalProperties': False},
 'set_food_allowed': {'type': 'object',
                      'properties': {'food': {'type': 'string',
                                              'enum': ['bread', 'cheese', 'meat', 'apples']},
                                     'allowed': {'type': 'boolean'}},
                      'required': ['food', 'allowed'],
                      'additionalProperties': False},
 'recruit': {'type': 'object',
             'properties': {'unit': {'type': 'string',
                                     'enum': ['archer',
                                              'crossbowman',
                                              'spearman',
                                              'pikeman',
                                              'maceman',
                                              'swordsman',
                                              'knight',
                                              'arabian_archer',
                                              'slave',
                                              'slinger',
                                              'assassin',
                                              'horse_archer',
                                              'arabian_swordsman',
                                              'fire_thrower',
                                              'engineer',
                                              'laddermen',
                                              'tunneler',
                                              'monk']},
                            'count': {'type': 'integer', 'minimum': 1}},
             'required': ['unit'],
             'additionalProperties': False},
 'move': {'type': 'object',
          'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                         'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                         'y': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                         'waypoints': {'type': ['array', 'null'],
                                       'items': {'type': 'array',
                                                 'items': {'type': 'integer'},
                                                 'minItems': 2,
                                                 'maxItems': 2}}},
          'required': ['unit_ids', 'x', 'y'],
          'additionalProperties': False},
 'attack': {'type': 'object',
            'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                           'target_id': {'type': 'integer'}},
            'required': ['unit_ids', 'target_id'],
            'additionalProperties': False},
 'attack_building': {'type': 'object',
                     'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                                    'building_id': {'type': 'integer'}},
                     'required': ['unit_ids', 'building_id'],
                     'additionalProperties': False},
 'set_stance': {'type': 'object',
                'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                               'stance': {'type': 'string',
                                          'enum': ['stand_ground', 'defensive', 'aggressive']}},
                'required': ['unit_ids', 'stance'],
                'additionalProperties': False},
 'stop': {'type': 'object',
          'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}}},
          'required': ['unit_ids'],
          'additionalProperties': False},
 'disband': {'type': 'object',
             'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}}},
             'required': ['unit_ids'],
             'additionalProperties': False},
 'patrol': {'type': 'object',
            'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                           'points': {'type': 'array',
                                      'items': {'type': 'array',
                                                'items': {'type': 'integer'},
                                                'minItems': 2,
                                                'maxItems': 2}}},
            'required': ['unit_ids', 'points'],
            'additionalProperties': False},
 'attack_ground': {'type': 'object',
                   'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                                  'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                                  'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
                   'required': ['unit_ids', 'x', 'y'],
                   'additionalProperties': False},
 'attack_wall': {'type': 'object',
                 'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                                'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                                'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
                 'required': ['unit_ids', 'x', 'y'],
                 'additionalProperties': False},
 'build_siege': {'type': 'object',
                 'properties': {'engineer_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                                'engine': {'type': 'string',
                                           'enum': ['catapult',
                                                    'trebuchet',
                                                    'battering_ram',
                                                    'siege_tower',
                                                    'portable_shield',
                                                    'fire_ballista']},
                                'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                                'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
                 'required': ['engineer_ids', 'engine', 'x', 'y'],
                 'additionalProperties': False},
 'man': {'type': 'object',
         'properties': {'engineer_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                        'engine_id': {'type': 'integer'}},
         'required': ['engineer_ids', 'engine_id'],
         'additionalProperties': False},
 'unman': {'type': 'object',
           'properties': {'engine_id': {'type': 'integer'}},
           'required': ['engine_id'],
           'additionalProperties': False},
 'buy_ammo': {'type': 'object',
              'properties': {'engine_id': {'type': 'integer'}},
              'required': ['engine_id'],
              'additionalProperties': False},
 'throw_cow': {'type': 'object',
               'properties': {'engine_id': {'type': 'integer'},
                              'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                              'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
               'required': ['engine_id', 'x', 'y'],
               'additionalProperties': False},
 'set_ladder': {'type': 'object',
                'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                               'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                               'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
                'required': ['unit_ids', 'x', 'y'],
                'additionalProperties': False},
 'dig_tunnel': {'type': 'object',
                'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                               'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                               'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
                'required': ['unit_ids', 'x', 'y'],
                'additionalProperties': False},
 'set_gate': {'type': 'object',
              'properties': {'building_id': {'type': 'integer'}, 'open': {'type': 'boolean'}},
              'required': ['building_id', 'open'],
              'additionalProperties': False},
 'plan_moat': {'type': 'object',
               'properties': {'x1': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                              'y1': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                              'x2': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                              'y2': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                              'dig': {'type': 'boolean'}},
               'required': ['x1', 'y1', 'x2', 'y2'],
               'additionalProperties': False},
 'dig_moat': {'type': 'object',
              'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                             'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                             'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
              'required': ['unit_ids', 'x', 'y'],
              'additionalProperties': False},
 'fill_moat': {'type': 'object',
               'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                              'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                              'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
               'required': ['unit_ids', 'x', 'y'],
               'additionalProperties': False},
 'delete_wall': {'type': 'object',
                 'properties': {'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                                'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
                 'required': ['x', 'y'],
                 'additionalProperties': False},
 'light_pitch': {'type': 'object',
                 'properties': {'unit_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                                'x': {'type': 'integer', 'minimum': 0, 'maximum': 399},
                                'y': {'type': 'integer', 'minimum': 0, 'maximum': 399}},
                 'required': ['unit_ids', 'x', 'y'],
                 'additionalProperties': False},
 'oil_duty': {'type': 'object',
              'properties': {'engineer_ids': {'type': ['array', 'null'], 'items': {'type': 'integer'}},
                             'smelter_id': {'type': 'integer'}},
              'required': ['engineer_ids', 'smelter_id'],
              'additionalProperties': False},
 'ally_order': {'type': 'object',
                'properties': {'ally': {'type': 'integer'},
                               'order': {'type': 'string', 'enum': ['attack', 'defend', 'cancel']},
                               'target': {'type': ['integer', 'null']}},
                'required': ['ally', 'order'],
                'additionalProperties': False},
 'ally_send_goods': {'type': 'object',
                     'properties': {'ally': {'type': 'integer'},
                                    'good': {'type': 'string',
                                             'enum': ['wood',
                                                      'hops',
                                                      'stone',
                                                      'iron',
                                                      'pitch',
                                                      'wheat',
                                                      'bread',
                                                      'cheese',
                                                      'meat',
                                                      'apples',
                                                      'ale',
                                                      'flour',
                                                      'bows',
                                                      'crossbows',
                                                      'spears',
                                                      'pikes',
                                                      'maces',
                                                      'swords',
                                                      'leather_armor',
                                                      'metal_armor']},
                                    'qty': {'type': 'integer'}},
                     'required': ['ally', 'good', 'qty'],
                     'additionalProperties': False},
 'ally_request_goods': {'type': 'object',
                        'properties': {'ally': {'type': 'integer'},
                                       'good': {'type': 'string',
                                                'enum': ['wood',
                                                         'hops',
                                                         'stone',
                                                         'iron',
                                                         'pitch',
                                                         'wheat',
                                                         'bread',
                                                         'cheese',
                                                         'meat',
                                                         'apples',
                                                         'ale',
                                                         'flour',
                                                         'bows',
                                                         'crossbows',
                                                         'spears',
                                                         'pikes',
                                                         'maces',
                                                         'swords',
                                                         'leather_armor',
                                                         'metal_armor']},
                                       'qty': {'type': 'integer'}},
                        'required': ['ally', 'good', 'qty'],
                        'additionalProperties': False},
 'ally_answer': {'type': 'object',
                 'properties': {'ally': {'type': 'integer'}, 'accept': {'type': 'boolean'}},
                 'required': ['ally', 'accept'],
                 'additionalProperties': False},
 'end_turn': {'type': 'object',
              'properties': {'max_ticks': {'type': 'integer', 'minimum': 1}},
              'required': [],
              'additionalProperties': False},
 'ascii_map': {'type': 'object',
               'properties': {'x0': {'type': ['integer', 'null'], 'minimum': 0, 'maximum': 399},
                              'y0': {'type': ['integer', 'null'], 'minimum': 0, 'maximum': 399},
                              'x1': {'type': ['integer', 'null'], 'minimum': 0, 'maximum': 399},
                              'y1': {'type': ['integer', 'null'], 'minimum': 0, 'maximum': 399}},
               'required': [],
               'additionalProperties': False},
 'commands': {'type': 'object', 'properties': {'format': {'type': 'string', 'enum': ['compact', 'openai']}}, 'required': [], 'additionalProperties': False},
 'health': {'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False}}


# Keep discovery and validation constraints in one place.
for command in ("build", "find_sites"):
    SPECS[command]["properties"]["building"]["enum"].extend(["brazier", "mangonel", "ballista"])
SPECS["find_sites"]["properties"]["building"]["enum"].extend(SPECS["build_siege"]["properties"]["engine"]["enum"])
for command in ("build", "find_sites"):
    SPECS[command]["properties"]["building"]["enum"].remove("keep")
SPECS["nearest_legal_point"] = deepcopy(SPECS["look"])
SPECS["find_sites"]["properties"]["limit"]["maximum"] = 50
SPECS["recruit"]["properties"]["count"]["maximum"] = 50
SPECS["trade"]["properties"]["qty"].update(minimum=-500, maximum=500)
SPECS["patrol"]["properties"]["points"].update(minItems=1, maxItems=9)
SPECS["move"]["properties"]["waypoints"].update(minItems=1, maxItems=8)
SPECS["move"]["properties"]["x"]["description"] = "Final destination x coordinate, reached after visiting waypoints in order."
SPECS["move"]["properties"]["y"]["description"] = "Final destination y coordinate, reached after visiting waypoints in order."
SPECS["move"]["properties"]["waypoints"]["description"] = "Intermediate coordinates visited in order before the final (x, y) destination."

DESCRIPTIONS = {
    "state": "Read the current player state and visible map information.",
    "find_sites": "Find available sites for a building or mobile siege engine, optionally near a coordinate.",
    "nearest_legal_point": "Closest coordinate on your side of the peace line. Ignores terrain and footprints.",
    "look": "Move the camera to reveal the region around a coordinate.",
    "events": "Read recent events, optionally starting after a sequence number.",
    "report": "Read an economy or military report page.",
    "building_info": "Read information about a building by ID.",
    "ascii_map": "Read an ASCII map: omit bounds for an 81x81 area around the camera, or supply all four inclusive integer bounds x0, y0, x1, y1; each side is capped at 120 tiles.",
    "build": "Place a building at the supplied coordinates.",
    "build_wall": "Place a wall segment between two coordinates.",
    "demolish": "Demolish a building by ID.",
    "set_tax": "Set the tax level.",
    "set_rations": "Set the ration level.",
    "trade": "Trade a positive quantity to buy or a negative quantity to sell.",
    "recruit": "Recruit the specified type and number of units.",
    "move": "Move selected unit IDs to coordinates, optionally via waypoints.",
    "end_turn": "End this player's turn and allow the slice to advance.",
    "attack": "Attack a visible enemy unit by its unit ID.",
    "attack_building": "Attack an enemy building by its building ID.",
    "attack_ground": "Order ranged units or siege engines to attack a ground location.",
    "attack_wall": "Order units to attack a wall at a location. Ranged-only archer, arabian_archer, crossbowman, slinger and horse_archer cannot damage stone walls.",
    "build_siege": "Order engineers to build a mobile siege engine at a location.",
    "set_ladder": "Order laddermen to set a ladder at a wall.",
    "dig_tunnel": "Order tunnelers to dig from an entrance toward the enemy.",
    "repair": "Repair a damaged tower or gatehouse for wood and stone.",
    "set_building_active": "Wake or sleep all your buildings of the selected building's type.",
    "set_workshop_product": "Choose a fletcher, poleturner or blacksmith's weapon product.",
    "set_food_allowed": "Allow or forbid the population to eat a food from the granary.",
    "set_stance": "Set soldiers' stance to stand_ground, defensive or aggressive.",
    "stop": "Stop soldiers where they are.",
    "disband": "Return soldiers to the campfire as peasants without a refund.",
    "patrol": "Order soldiers to walk markers in order and back repeatedly.",
    "man": "Order engineers to crew an engine short of crew, including a mounted mangonel or ballista.",
    "unman": "Remove an engine's crew; it takes no orders without crew.",
    "buy_ammo": "Buy 20 shots for a catapult or trebuchet for 10 stone.",
    "throw_cow": "Order a catapult or trebuchet to throw one of your cows at a tile.",
    "set_gate": "Open or close your gatehouse or drawbridge.",
    "plan_moat": "Mark a moat line for digging or remove the plan.",
    "dig_moat": "Order diggers to dig a planned moat tile.",
    "fill_moat": "Order diggers to fill an enemy's dug moat tile.",
    "delete_wall": "Delete one of your wall tiles.",
    "light_pitch": "Order archers beside a brazier to shoot a burning arrow into your pitch ditch.",
    "oil_duty": "Order engineers to work an oil smelter.",
    "ally_order": "Ask an ally to attack, defend or cancel.",
    "ally_send_goods": "Give goods or gold to an ally in multiples of five.",
    "ally_request_goods": "Ask an ally for goods or gold in multiples of five.",
    "ally_answer": "Accept or refuse an ally's goods request.",
}


def openai_tools(scenario=None, *, llm=False):
    """Return OpenAI tools, optionally adapted for language-model callers."""
    cfg = (scenario or {}).get("mvm", scenario or {})
    allowed = cfg.get("allowed_commands")
    allowed_buildings = cfg.get("allowed_buildings")
    excluded_buildings = set(cfg.get("excluded_buildings") or ())
    reads = {"state", "nearest_legal_point", "find_sites", "look", "events", "report", "building_info", "ascii_map", "commands", "health", "end_turn"}
    tools = []
    for name, original in SPECS.items():
        if allowed is not None and name not in reads and name not in allowed:
            continue
        if llm and (name in {"select", "commands", "health"} or
                    (name.startswith("ally_") and not (scenario or {}).get("allies"))):
            continue
        schema = deepcopy(original)
        if llm and name == "report":
            schema["properties"]["page"]["enum"].remove("merit")
        if llm and name == "set_food_allowed" and ((scenario or {}).get("mvm") is not None or (scenario or {}).get("skirmish") or (scenario or {}).get("save", "").startswith(("bench-skirmish", "bench-mvm"))):
            continue
        if name in ("build", "find_sites"):
            prop = schema["properties"]["building"]
            siege = set(SPECS["build_siege"]["properties"]["engine"]["enum"]) if name == "find_sites" else set()
            prop["enum"] = [v for v in prop["enum"] if v in siege or
                            (v not in excluded_buildings and (allowed_buildings is None or v in allowed_buildings))]
        if llm:
            if name == "end_turn":
                schema["properties"].pop("max_ticks", None)
                schema["required"] = [key for key in schema["required"] if key != "max_ticks"]
            for key, prop in schema["properties"].items():
                if isinstance(prop.get("type"), list) and "null" in prop["type"]:
                    prop["type"] = next(t for t in prop["type"] if t != "null")
                if key in {"unit_ids", "engineer_ids"}:
                    prop["minItems"] = 1
        function = {"name": name, "parameters": schema}
        if llm:
            function["description"] = DESCRIPTIONS.get(name, name.replace("_", " ").capitalize() + ".")
        tools.append({"type": "function", "function": function})
    return tools


def catalog(format="compact", scenario=None):
    """Return compact discovery data, or full OpenAI schemas on request."""
    if format == "openai":
        return openai_tools(scenario)
    if format != "compact":
        raise ValueError("format must be compact or openai")
    # find_sites.building_extra augments the shared building enum for site searches.
    tools = openai_tools(scenario)
    schemas = {tool["function"]["name"]: tool["function"]["parameters"] for tool in tools}
    enums = {}
    for command, schema in schemas.items():
        for name, prop in schema["properties"].items():
            if "enum" in prop:
                if command == "find_sites" and name == "building":
                    enums["find_sites.building_extra"] = SPECS["build_siege"]["properties"]["engine"]["enum"]
                    continue
                if name in enums and enums[name] != prop["enum"]:
                    raise ValueError(f"ambiguous shared enum: {name}")
                enums[name] = prop["enum"]
    return {"commands": {name: list(schema["properties"]) for name, schema in schemas.items()}, "enums": enums}


def _validate_value(value, schema, path):
    types = schema.get("type", [])
    if isinstance(types, str):
        types = [types]
    checks = {"null": lambda v: v is None, "integer": lambda v: type(v) is int,
              "number": lambda v: type(v) in (int, float), "string": lambda v: isinstance(v, str),
              "boolean": lambda v: type(v) is bool, "array": lambda v: isinstance(v, list),
              "object": lambda v: isinstance(v, dict)}
    if types and not any(checks[t](value) for t in types):
        raise ValueError(f"{path}: expected {' or '.join(types)}, got {type(value).__name__}")
    if value is None:
        return
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path}: invalid value {value!r}")
    if "minimum" in schema and value < schema["minimum"]:
        raise ValueError(f"{path}: below minimum {schema['minimum']}")
    if "maximum" in schema and value > schema["maximum"]:
        raise ValueError(f"{path}: above maximum {schema['maximum']}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", float("inf")):
            raise ValueError(f"{path}: invalid length")
        for item in value:
            _validate_value(item, schema["items"], path)


def validate(name, args):
    """Validate arguments before dispatch; raise ValueError on invalid input."""
    if name not in SPECS:
        raise ValueError(f"unknown command: {name}")
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    schema = SPECS[name]
    missing = set(schema["required"]) - args.keys()
    unknown = args.keys() - schema["properties"].keys()
    if missing or unknown:
        raise ValueError(f"missing arguments: {sorted(missing)}; unknown arguments: {sorted(unknown)}")
    for key, value in args.items():
        _validate_value(value, schema["properties"][key], key)


def coerce_tool_call(name, args):
    """Normalize common model-produced argument representations without validating them."""
    import json

    if not isinstance(args, dict):
        return name, args
    args = dict(args)
    if name == "attack" and "building_id" in args and "target_id" not in args:
        name = "attack_building"
    schema = SPECS.get(name, {}).get("properties", {})

    def normalize(value, prop):
        kind = prop.get("type")
        kinds = [kind] if isinstance(kind, str) else kind or []
        if "array" in kinds:
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    pass
            if type(value) is int and prop.get("items", {}).get("type") == "integer":
                value = [value]
            if isinstance(value, list):
                return [normalize(item, prop["items"]) for item in value]
        if "integer" in kinds:
            if isinstance(value, str):
                try:
                    return int(value)
                except ValueError:
                    return value
            if type(value) is float and value.is_integer():
                return int(value)
        if "boolean" in kinds and isinstance(value, str) and value.lower() in ("true", "false"):
            return value.lower() == "true"
        return value

    return name, {key: normalize(value, schema[key]) if key in schema else value for key, value in args.items()}


GAME_REFERENCE = """Time and victory: Each month is 800 ticks; each lockstep slice is 200 ticks. Each slice allows 12 orders; reads use zero orders. In a two-seat match, a queued reply to build, build_siege or build_wall is provisional: if both seats claim a tile in the same slice, the seat with priority that slice (seat 1 on even slices, seat 2 on odd) keeps it, and the other seat's whole order (every segment of a partial wall) comes back in the next turn's results as refused with an error starting "contested", and it still used one of the 12 orders. Check each result's ok before trusting its costs or notes. Select from own_units (self_player, own_lord_id). Target enemy_units or visible enemy_lord_id. These lists work even above 100 when units is empty. Moving next to a lord does not attack it. If converted_to_move, split ranged and melee or attack again closer. Keeps are indestructible and have no enemy health bar. Kill the enemy lord to win; at the time cap, lord_health compares remaining health fractions: a difference greater than 5 percentage points wins; otherwise it is a draw.

Map and observation: Own units and buildings report exact hp (and max_hp where available), while visible enemy units and buildings report health as a percentage bar rounded to multiples of 10 from 10 to 100, with a minimum of 10 while alive. Coordinates range from 0 to 399, though not every coordinate is on the map. Minimap dots exclude your units; look moves the camera and reveals enemy buildings, walls, and units in view. The ASCII map uses # for wall, . for open terrain, , for farmable grass, f for farmland, T for trees, ~ for water, and ^ for blocked terrain. Buildings overlay terrain: h hovel, w woodcutter, m market, c chapel or church, a apple orchard, d dairy farm, p hunters post, W wheat farm, n mill, k bakery, g granary, s stockpile, q quarry, b brewery, i inn, o well, j hops farm, K keep, and B other buildings. Use nearest_legal_point(x,y) for your half during peace; find_sites searches valid sites. Movement can report unreachable_target when a wall blocks the path. Ranged attacks depend on range.

Economy: Woodcutters gather wood; a quarry requires an ox_tether to haul stone to the stockpile; farms produce food or crops; mills and bakeries turn wheat into bread. Granaries store food, stockpiles store materials, and armories store weapons. Hovels increase housing; workers and recruits use idle peasants. Tax and rations affect popularity, and food is consumed by the population. Trade uses a market: positive quantities buy and negative quantities sell, normally in multiples of five; a sale may liquidate an exact remaining stock of 1–4 units. Purchased goods need the appropriate store already built at the start of the turn.

Building costs (w=wood, s=stone, i=iron, p=pitch, g=gold; unlisted resources are zero): stockpile and brazier free; woodcutter 3w; apple_orchard, armory, granary, hunters_post, market, ox_tether 5w; hovel 6w; bakery, brewery, dairy_farm, drawbridge, mercenary_post 10w; hops_farm, wheat_farm 15w; iron_mine, mill, pitch_rig, quarry 20w; killing_pit 6w. Barracks and defense_turret 15s; gatehouse, gatehouse_turned, lookout_tower, perimeter_tower 10s; large_gatehouse and large_gatehouse_turned 20s; square_tower 35s; round_tower 40s. Apothecary 20w 150g; armourer, fletcher, inn 20w 100g; blacksmith 20w 200g; dog_cage, engineers_guild, poleturner, tanner, tunnelers_guild 10w 100g; stables 20w 400g; oil_smelter 10i 100g; pitch_ditch 1p.

Other building costs: cathedral 1000g; church 500g; chapel 250g; gallows, gibbet 50g; burning_stake, chopping_block, stocks, stretching_rack 45g; cess_pit, dungeon, dunking_stool 40g; large_garden, medium_garden, small_garden, shrine, statue, well 30g; maypole 25g; dancing_bear 20g; water_pot 60g. Tower-mounted mangonel and ballista cost 50g each. Wall tiles use approximately half a stone and low walls a quarter stone, with fractional carry.

Barracks recruits use gold and equipment from the armory, as well as an idle peasant: archer (12 gold, bow; ranged), spearman (8, spear; melee), maceman (20, mace and leather armor; melee), crossbowman (20, crossbow and leather armor; ranged), pikeman (20, pike and metal armor; melee), swordsman (40, sword and metal armor; melee), and knight (40, sword, metal armor and horse; mounted melee).

Mercenary_post recruits use gold and an idle peasant, without armory equipment: arabian_archer (75, ranged), slave (5, melee), slinger (12, ranged), assassin (60, melee; scales walls without ladders and captures gatehouses), horse_archer (80, mounted ranged), arabian_swordsman (80, melee), and fire_thrower (100, ranged). Engineers_guild recruits engineer (30, siege crew) and laddermen (4, sets ladders). Tunnelers_guild recruits tunneler (30, collapses walls and towers). Cathedral recruits monk (10, melee).

Engineers build siege engines at 3x3 tents and automatically crew them: catapult needs 2 crew, trebuchet 3, battering_ram 4, siege_tower 4, fire_ballista 2, and portable_shield 1. Trebuchets are immobile; catapults, rams, siege towers, fire ballistas, and portable shields can move. Siege gold costs are catapult 150g, trebuchet 150g, battering_ram 150g, siege_tower 150g, fire_ballista 150g, and portable_shield 5g; these engines cost no wood, stone, iron, or pitch. An engine without crew takes no orders; moving engines require a full crew. Catapults and trebuchets spawn with 20 shots; buy_ammo refills 20 shots for 10 stone. throw_cow uses one dairy farm cow. Use find_sites with the engine name to find a site before build_siege. Mounted mangonel and ballista use square or round towers; a brazier goes on a wall or tower.

Building coordinates specify the footprint's top-left tile. Footprint sides include woodcutter 3, stockpile 5, hovel 4, quarry 6, wheat_farm and hops_farm 9, apple_orchard 11, dairy_farm 10, granary and barracks 4, and market 5. build_wall supports wall, low_wall, stairs, and crenel. Stairs start next to an own wall; partial=true skips blocked tiles only for wall and low_wall.

Sell lots depend on remaining stock: all below 5 (exactly the remaining 1–4 units), then 5 below 50, 10 below 100, 20 below 200, and 50 otherwise. Workshop product switching applies to fletcher (bows or crossbows), poleturner (spears or pikes), and blacksmith (maces or swords)."""


def reference():
    """Return concise command names and the view-v2 map legend."""
    return "Commands: " + ", ".join(SPECS) + "\nMap: # wall; buildings overlay terrain; . open terrain."
