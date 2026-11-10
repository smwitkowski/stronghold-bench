"""Seeded league opponent sampling with PFSP for snapshots."""
import random

CATEGORIES = ("self", "snapshots", "lords", "exploiters")
DEFAULT_WEIGHTS = (35, 25, 25, 15)

class LeagueSampler:
    def __init__(self, current, snapshots, lords, exploiters, weights=DEFAULT_WEIGHTS, seed=1, floor=0.01):
        self.pools = {"self": [current] if current else [], "snapshots": list(snapshots),
                      "lords": list(lords), "exploiters": list(exploiters)}
        if len(weights) != 4 or any(w < 0 for w in weights) or floor <= 0:
            raise ValueError("weights must contain four non-negative values and floor must be positive")
        if any(not 0 <= p <= 1 for _, p in self.pools["snapshots"]):
            raise ValueError("snapshot win rates must be between 0 and 1")
        self.weights = [w if self.pools[c] else 0 for c, w in zip(CATEGORIES, weights)]
        if not sum(self.weights):
            raise ValueError("no nonempty category has positive weight")
        self.floor = floor
        self.rng = random.Random(seed)

    def sample(self):
        category = self.rng.choices(CATEGORIES, weights=self.weights, k=1)[0]
        pool = self.pools[category]
        if category == "snapshots":
            opponent = self.rng.choices([name for name, _ in pool],
                                        weights=[max(self.floor, (1-p)**2) for _, p in pool], k=1)[0]
        else:
            opponent = self.rng.choice(pool)
        return {"category": category, "opponent": opponent}
