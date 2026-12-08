"""Modular 4-loop SDK bots modeled on Stronghold Crusader's built-in AI."""
from .config import BotConfig, HYBRID, PIG_SDK, PRESETS, RAT_SDK, SNAKE_SDK
from .stronghold_bot import StrongholdBot


def make_preset_bot(name: str, player: int = 1) -> StrongholdBot:
    if name not in PRESETS:
        raise ValueError(f"unknown bot preset: {name}")
    return StrongholdBot(PRESETS[name], player=player)


class RatSDKBot(StrongholdBot):
    def __init__(self, player: int = 1):
        super().__init__(RAT_SDK, player=player)


class SnakeSDKBot(StrongholdBot):
    def __init__(self, player: int = 1):
        super().__init__(SNAKE_SDK, player=player)


class PigSDKBot(StrongholdBot):
    def __init__(self, player: int = 1):
        super().__init__(PIG_SDK, player=player)


class HybridCastleBot(StrongholdBot):
    def __init__(self, player: int = 1):
        super().__init__(HYBRID, player=player)


__all__ = [
    "BotConfig",
    "StrongholdBot",
    "PRESETS",
    "RAT_SDK",
    "SNAKE_SDK",
    "PIG_SDK",
    "HYBRID",
    "RatSDKBot",
    "SnakeSDKBot",
    "PigSDKBot",
    "HybridCastleBot",
    "make_preset_bot",
]
