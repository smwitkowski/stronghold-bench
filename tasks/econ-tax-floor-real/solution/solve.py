"""Oracle for econ-tax-floor-real, using only the public SDK like an agent.

The town is overtaxed (+5) and its popularity is falling. Popularity is a bank: the score only counts net tax in
months 13-24, so the oracle first fills the bank (no tax, more food and food types, extra rations) and then spends
it, taxing +4 (about -3 popularity a month here) so popularity glides from 100 to about 60 by month 24. Tax is paid
a month in arrears, so it starts taxing in month 12. Below 57 popularity it eases to +3."""
from crusader import Game, CrusaderError

g = Game.connect()
g.set_tax(0)
OPENING = [("apple_orchard", (205, 250)), ("dairy_farm", (205, 250)), ("hunters_post", (255, 215)),
           ("apple_orchard", (205, 250)), ("hunters_post", (255, 215))]  # away from the keep and granary


def try_build(kind, near):
    sites = g.find_sites(kind, 1, near=near)
    if not sites:
        return True  # no room for it: skip
    try:
        g.build(kind, sites[0]["x"], sites[0]["y"])
        return True
    except CrusaderError:
        return False  # can't afford it yet


queue = list(OPENING)
while (s := g.state())["ticks_left"] > 0 and not s["game_over"]:
    while queue and try_build(*queue[0]):
        queue.pop(0)
    food = sum(s["stock"][f] for f in ("apples", "cheese", "meat", "bread"))
    rations = "double" if food >= 60 else "extra" if food >= 20 else "normal" if food >= 5 else "half"
    if rations != s["rations"]:
        g.set_rations(rations)
    tax = 0 if s["tick"] < 11 * 800 else 4 if s["popularity"] >= 57 else 3
    if tax != s["tax"]:
        g.set_tax(tax)
    g.advance(min(200, s["ticks_left"]))
