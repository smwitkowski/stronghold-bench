"""Stronghold reinforcement-learning environments."""
from .container import BridgeContainer
from .parallel_env import CrusaderParallelEnv
from .opponents import make_opponent, NopBot, RushBot, CastleBot, HybridBot
from .rewards import terminal_reward, potential, RewardShaper

from .verifiers_env import CrusaderTaskset

__all__ = ["CrusaderTaskset"]
