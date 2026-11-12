"""The referee's discoverable command surface, independent of a running game."""
import inspect
import types
import typing

SIEGE_ECONOMY_COMMANDS = frozenset({
    "build_siege", "man", "unman", "buy_ammo", "throw_cow", "set_ladder", "dig_tunnel",
    "set_workshop_product", "set_building_active", "set_food_allowed", "building_info", "report",
})


def accepted_order(name, scenario, registered, game):
    """Whether a registered command has player-aware referee execution."""
    if name not in registered or name == "advance":
        return False
    if name in SIEGE_ECONOMY_COMMANDS and not scenario.get("mvm", {}).get("siege_economy"):
        return False
    method = getattr(game, "attack" if name == "attack_building" else name, None)
    return method is not None and "player" in inspect.signature(method).parameters


def _schema(annotation):
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        args = typing.get_args(annotation)
        nonnull = [a for a in args if a is not type(None)]
        if len(nonnull) != 1:
            raise ValueError(f"unsupported union: {annotation}")
        result = _schema(nonnull[0])
        result["type"] = [result["type"], "null"]
        return result
    if origin is list:
        item = typing.get_args(annotation)[0]
        items = _schema(item)
        if item == list[int]:
            items.update(minItems=2, maxItems=2)
        return {"type": "array", "items": items}
    if annotation in (int, str, bool):
        return {"type": {int: "integer", str: "string", bool: "boolean"}[annotation]}
    raise ValueError(f"unsupported annotation: {annotation}")


def _entry(name, fn):
    properties, required = {}, []
    for param in inspect.signature(fn).parameters.values():
        if param.name in ("self", "player", "tribe", "tribe_id"):
            continue
        prop = _schema(param.annotation)
        if param.name in ("unit_ids", "engineer_ids") and isinstance(prop["type"], list):
            prop["description"] = "Null means the units picked with select."
        properties[param.name] = prop
        if param.default is inspect.Parameter.empty:
            required.append(param.name)
    return {"name": name, "description": inspect.getdoc(fn) or name,
            "parameters": {"type": "object", "properties": properties, "required": required,
                           "additionalProperties": False}}


def _look(x: int, y: int):
    """Move the camera to tile (x, y) and return the view."""


def _select(unit_ids: list[int]):
    """Select owned units for later orders that pass null unit ids."""


def _end_turn(max_ticks: int = 200):
    """End this turn and resolve queued orders when both seats are ready."""


def _commands():
    """List the referee commands available in this match."""


def catalog(scenario, registered, game):
    """Return the player-facing commands accepted by the referee."""
    entries = {name: _entry(name, fn) for name, fn in registered.items()
               if accepted_order(name, scenario, registered, game)}
    # These reads are handled before the player-aware method check.
    for name in ("look", "events", "ascii_map"):
        if name in registered:
            entries[name] = _entry(name, registered[name])
    if "look" not in entries:
        entries["look"] = _entry("look", _look)
    entries.update({name: _entry(name, fn) for name, fn in
                    (("select", _select), ("end_turn", _end_turn), ("commands", _commands))})
    return [entries[name] for name in sorted(entries)]
