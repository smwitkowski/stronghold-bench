"""Read-only views of the game world."""
try:
    from .memory import Terrain, buildings, units, idle_peasants, read_state, skirmish_score, lord_alive, lord, i32
except ImportError:
    from memory import Terrain, buildings, units, idle_peasants, read_state, skirmish_score, lord_alive, lord, i32
