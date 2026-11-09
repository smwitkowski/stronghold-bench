"""Offline checks for MVM starting treasury setup."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from mvm_setup import set_starting_gold


class Game:
    pid = 42


class Real:
    STOCK, STRIDE, GOODS = 100, 40, {"gold": 15}
    values = {1: 400, 2: 900}

    @classmethod
    def gold(cls, pid, player):
        assert pid == 42
        return cls.values[player]

    @classmethod
    def ui_write(cls, addr, value, pid):
        assert pid == 42
        player = (addr - cls.STOCK - 4 * cls.GOODS["gold"]) // cls.STRIDE + 1
        cls.values[player] = value


assert set_starting_gold(Game(), Real) == ({1: 400, 2: 900}, {1: 2000, 2: 2000})
Real.ui_write = lambda *args, **kwargs: None
try:
    set_starting_gold(Game(), Real, amount=123)
except RuntimeError:
    pass
else:
    raise AssertionError("failed gold write must fail closed")
print("MVM setup smoke passed")
