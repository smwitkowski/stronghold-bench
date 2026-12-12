"""Terminal and potential-based rewards."""


def terminal_reward(outcome, seat, zero_one=False):
    if not outcome:
        return 0.0
    winner = outcome.get("winner")
    reward = 0.0 if winner is None else (1.0 if winner == seat else -1.0)
    return (reward + 1.0) / 2 if zero_one else reward


def _unit_counts(units: list[dict], summary: list[dict] | None, owner: int) -> tuple[int, bool]:
    """Count non-lords and detect the lord, preferring even an empty summary."""
    rows = units if summary is None else summary
    army = 0
    lord_present = False
    for unit in rows:
        if unit.get("owner") != owner:
            continue
        count = 1 if summary is None else unit.get("count", 0)
        if unit.get("type") == "lord":
            lord_present = lord_present or bool(count)
        else:
            army += count
    return army, lord_present


def potential(state, player=None):
    units = state.get("units", [])
    owner = player if player is not None else state.get("player", state.get("seat", 1))
    army, lord_present = _unit_counts(units, state.get("unit_summary"), owner)

    # Summary counts replace raw counts, but not observed HP. Only fall back
    # to the binary alive signal when the health ratio is unavailable.
    alive = state.get("lord_alive", lord_present)
    lord = next((u for u in units if u.get("owner") == owner and u.get("type") == "lord"), {})
    hp = lord.get("hp", lord.get("health", state.get("lord_hp")))
    maximum = lord.get("max_hp", lord.get("max_health", state.get("lord_max_hp")))
    health = min(1.0, max(0.0, hp / maximum)) if hp is not None and maximum else float(bool(alive))
    return 0.1 * health + 0.05 * min(1, army / 30) + 0.05 * min(1, max(0, state.get("gold", 0)) / 1000)

class RewardShaper:
    def __init__(self, initial=0.0): self.previous = initial
    def step(self, state, terminal=False, *, player=None, opponent_state=None, opponent_player=None):
        current = 0.0 if terminal else potential(state, player)
        if not terminal and opponent_state is not None:
            current -= potential(opponent_state, opponent_player)
        delta = current - self.previous
        self.previous = current
        return delta
