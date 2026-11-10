"""Seat-fairness probe: play one referee match and record both seats' state every slice.

  python3 tools/mvm_seat_probe.py P1 P2 [--seed N] [--scenario S] [--out FILE] [--slices N] [--full]

Prints one JSON line per slice with, per seat: gold, popularity, population, idle peasants, soldiers, lord
health/position, building count; the first line also carries stock and units by type. Reads only; the bots play
exactly as in the league. Needs the game (run on the droplet).
"""
import argparse, json, os, secrets, sys
import mvm_league as L  # puts sdk/ on the path
import mvm_bots


class FedBot(mvm_bots.RushBot):
    """Probe-only: build what seat 2 starts with (a granary, then an apple orchard), then idle."""
    def step(self, game):
        try:
            kind = {0: "granary", 1: "apple_orchard"}.get(self.turn)
            sites = game.find_sites(kind, limit=1) if kind else None
            if sites:
                self.order(game, "build", kind, sites[0]["x"], sites[0]["y"])
        finally:
            self.turn += 1


mvm_bots.POLICIES["fed"] = FedBot


def snap(state, me, full=False):
    units = [u for u in state.get("units", []) if u.get("owner") == me]
    lord = next((u for u in units if u.get("type") == "lord"), {})
    out = {k: state.get(k) for k in ("gold", "popularity", "population", "housing", "idle_peasants", "tax", "rations")}
    out.update(soldiers=sum(u.get("type") not in ("lord", "peasant") for u in units),
               lord=[lord.get("x"), lord.get("y"), lord.get("health")], buildings=len(state.get("buildings", [])))
    if full:
        types = {}
        for u in units:
            types[u.get("type")] = types.get(u.get("type"), 0) + 1
        kinds = {}
        for b in state.get("buildings", []):
            kinds[b.get("type")] = kinds.get(b.get("type"), 0) + 1
        out.update(stock={g: n for g, n in state.get("stock", {}).items() if n}, units=types, building_types=kinds)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("p1"); ap.add_argument("p2")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--scenario", default="mvm-rush-v1")
    ap.add_argument("--out")
    ap.add_argument("--slices", type=int, default=14401, help="stop after this many slices")
    ap.add_argument("--full", action="store_true", help="stock, units and buildings by type on every line")
    a = ap.parse_args()
    out = open(a.out, "w") if a.out else sys.stdout
    launcher, key = L.DockerLauncher("mvm-league-seatprobe"), secrets.token_hex(16)
    url, tokens, handle = launcher.start(a.scenario, a.seed, key, dict(os.environ))
    try:
        players = L._players(url, tokens, False)
        bots = {p: L.make_bot(getattr(a, f"p{p}"), p) for p in players}
        for n in range(a.slices):
            states = {p: players[p].state() for p in players}
            row = {"slice": n, "tick": states[1].get("tick")}
            row.update({f"p{p}": snap(states[p], p, full=a.full or n == 0) for p in players})
            print(json.dumps(row), file=out, flush=True)
            for p, bot in bots.items():
                bot.step(players[p])
            result = L._end(players)
            for p, bot in bots.items():
                bot.resolved(result[p])
            over = result[1].get("match_over")
            if over:
                print(json.dumps({"match_over": over, "slices": n + 1}), file=out, flush=True)
                break
    finally:
        launcher.stop(handle)


if __name__ == "__main__":
    main()
