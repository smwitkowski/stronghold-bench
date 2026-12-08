"""Read-only views of the game world."""
try:
    from .memory import (
        Terrain, buildings, units, idle_peasants, read_state, skirmish_score, lord_alive, lord, i32,
        L_WALL, L_BUILDING, L_STAIRS,
    )
except ImportError:
    from memory import (
        Terrain, buildings, units, idle_peasants, read_state, skirmish_score, lord_alive, lord, i32,
        L_WALL, L_BUILDING, L_STAIRS,
    )
