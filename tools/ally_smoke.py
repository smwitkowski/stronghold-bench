"""G6 allies and information smokes (sdk_level 6; docs/re-findings-allies.md), run through tools/real_smoke.py:

  python3 tools/real_smoke.py uitap --action ally
  python3 tools/real_smoke.py ally-attack | ally-goods | report | building-info | merit | ally6 --replay

Each prints `<NAME> PASS|FAIL`; the live ones compare against a counterfactual run (same save, same seed, without the
thing). Trail-3 (tasks-dev/trail-3-v4): player 2 is the Lionheart (ally), players 3 and 4 the Caliphs.
"""
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

if len(sys.argv) > 3 and sys.argv[1] == "_one":  # a child run: its own container, named before the modules read it
    os.environ["CRUSADER_CONTAINER"] = sys.argv[3]
import real_smoke as rs
import real_game as g

TRAIL = "trail-3-v4"
ALLY, ME = 2, 1
# The Allies modal at 1024x768 (screenshots, docs/re-findings-allies.md)
TALK = (566, 748)
SET_ORDERS, SEND, REQUEST = (525, 412), (628, 405), (740, 405)
CANCEL_ORDERS, DEFEND, PORTRAITS = (185, 325), (275, 325), [(373, 325), (463, 325)]
AMOUNT5, THUMBS_UP, THUMBS_DOWN = (362, 350), (680, 452), (728, 452)
ICON_X = (253, 305, 363, 420, 473, 530, 588, 643, 700, 755)
# goods modal: icons in resource-id order (gold last, on its own row)
ICONS = {n: (ICON_X[i % 10], 220 if i < 10 else 280) for i, n in
         enumerate(sorted((n for n in g.GOODS if n != "gold"), key=g.GOODS.get))}
ICONS["gold"] = (253, 330)


def _ui_game():
    return rs.ui_game(TRAIL, tick_budget=10 ** 7)


def _req(game, good, qty):
    """Setup for the answer taps: the ally's goods request of us, written in-frame into the panel's slot (an AI ally
    asks rarely; the slot is what the panel and the game's answer handlers read)."""
    at = 2 * (ME * g.REQ_STRIDE + ALLY)
    for addr, v in ((g.REQ_GOOD + at, g.GOODS[good] if good else 0), (g.REQ_QTY + at, qty)):
        g.ui_write(addr, v, size=2, pid=game.pid)


def _used(t):
    """(type, kind, params that carry meaning): refusals (kind 3) fill only p1 and p4; the rest of the slot is stale."""
    return (t[0], t[1], t[2], t[5]) if t[1] == g.ALLY_REFUSE else tuple(t[:6])


def cmd_uitap(a):
    """UI-tap equivalence for the Allies panel: each button pressed once in the real UI (slowed match), the tuple read
    from bench-bridge's queueCommand ring, then the same action through the SDK's Game."""
    game = _ui_game()
    p = game.pid
    g.advance(300, pid=p)
    willing = ["wood"]
    target = sorted(game.enemy_lords)[0]
    rows = [("ally_attack", [TALK, SET_ORDERS, PORTRAITS[0]], lambda: game.ally_order(ALLY, "attack", target), None),
            ("ally_defend", [TALK, SET_ORDERS, DEFEND], lambda: game.ally_order(ALLY, "defend"), None),
            ("ally_cancel", [TALK, SET_ORDERS, CANCEL_ORDERS], lambda: game.ally_order(ALLY, "cancel"), None),
            ("ally_send_goods", [TALK, SEND, ICONS["wood"], AMOUNT5, THUMBS_UP], lambda: game.ally_send_goods(ALLY, "wood", 5), None),
            ("ally_request_goods", [TALK, REQUEST, ICONS[(willing or ["wood"])[0]], AMOUNT5, THUMBS_UP],
             lambda: game.ally_request_goods(ALLY, (willing or ["wood"])[0], 5), None),
            ("ally_answer", [TALK, SEND, THUMBS_UP], lambda: game.ally_answer(ALLY, True), ("wood", 5)),
            ("ally_answer_refuse", [TALK, SEND, THUMBS_DOWN], lambda: game.ally_answer(ALLY, False), ("wood", 5))]
    ok_all = True
    for name, clicks, call, req in rows:
        if a.only and name not in a.only.split(","):
            continue
        if req:
            _req(game, *req)
            g.advance(1, pid=p)
        if name == "ally_request_goods":  # setup: give him wood right before (our raw send), so he can spare some
            g.queue_command(g.ALLY_REQUEST, g.ALLY_SEND, ALLY, g.GOODS["wood"], 100, ME, pid=p)
            g.advance(5, pid=p)
            willing = [n for n in ("wood",) if game._room(ME, g.GOODS[n]) >= 5
                       and g.game_call(g.ALLY_WILLING, g.AI_PERSONALITIES, ALLY, g.GOODS[n], 5, pid=p)]
        if name == "ally_request_goods":
            print("before tap: room/willing", {n: (game._room(ME, g.GOODS[n]), g.game_call(g.ALLY_WILLING, g.AI_PERSONALITIES, ALLY, g.GOODS[n], 5, pid=p),
                                                   game._stock()[n]) for n in ("stone", "wood", "iron", "pitch", "hops")}, flush=True)
        if os.environ.get("G6_SHOTS"):  # debugging: a screenshot after each click
            n0, _ = g.ui_taps(p)
            rs.ui_clock(game, True)
            for i, xy in enumerate(clicks):
                rs._press(*xy)
                time.sleep(1.5)
                rs._ui_shot(f"g6-{name}-{i}")
            rs.ui_clock(game, False)
            _, taps = g.ui_taps(p, n0)
            ui = [(t, r) for _, t, r in taps if t[0] == g.ALLY_REQUEST and r < 0x00600000]
        else:
            for _ in range(2):  # a click lost under load leaves the ring empty: try the row once more
                ui, taps = rs.ui_tap(game, clicks, g.ALLY_REQUEST, wait=2.0)
                if ui:
                    break
                rs._press(500, 300, 3)
        if name == "ally_request_goods":
            print("after tap: room/willing", {n: (game._room(ME, g.GOODS[n]), g.game_call(g.ALLY_WILLING, g.AI_PERSONALITIES, ALLY, g.GOODS[n], 5, pid=p),
                                                  game._stock()[n]) for n in ("stone", "wood")}, flush=True)
        if req:
            _req(game, *req)
            g.advance(1, pid=p)
        if name == "ally_request_goods":  # G7: the UI's request ran and took the ally's spare wood (his willingness check
            # 0x4D0520 then says no); give him the same wood again so the SDK asks in the state the UI asked in
            if not g.game_call(g.ALLY_WILLING, g.AI_PERSONALITIES, ALLY, g.GOODS["wood"], 5, pid=p):
                g.queue_command(g.ALLY_REQUEST, g.ALLY_SEND, ALLY, g.GOODS["wood"], 20, ME, pid=p)  # 20: keep ours for the answer rows
                g.advance(5, pid=p)
        try:
            st, out = rs.sdk_tap(game, call)
        except g.RealGameError as e:
            st, out = [], f"refused: {e}"
        st = [t for t in st if t[0] == g.ALLY_REQUEST]
        uu, su = [_used(t) for t, _ in ui], [_used(t) for t in st]
        ok = (bool(uu) and uu == su) or (name == "ally_request_goods" and not willing and not uu and not su)
        ok_all &= ok
        print(f"UITAP {'PASS' if ok else 'FAIL'} {name}: UI {[(tuple(t), hex(r)) for t, r in ui]} SDK {[tuple(t) for t in st]} "
              f"(compared {uu} vs {su}); SDK said {out}" + (f"; ally willing to give {willing}" if name == "ally_request_goods" else ""),
              flush=True)
        g.advance(20, pid=p)
    os.system(f"docker rm -f {rs.CONTAINER} >/dev/null 2>&1")
    sys.exit(0 if ok_all else 1)


# ---- live checks (each arm in its own container, same save and seed)
def _parallel(fn, args):
    def one(i_arg):
        i, arg = i_arg
        name = f"{os.environ.get('CRUSADER_CONTAINER', 'g6')}-{i}"
        r = subprocess.run([sys.executable, __file__, "_one", fn.__name__, name, json.dumps(arg)], capture_output=True, text=True)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        lines = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")]
        if not lines:
            raise RuntimeError(f"{fn.__name__}{arg} failed: {r.stdout[-800:]} {r.stderr[-1500:]}")
        return json.loads(lines[-1][7:])
    with ThreadPoolExecutor(len(args)) as ex:
        return list(ex.map(one, enumerate(args)))


def _game(seed=1):
    return rs._host_game(TRAIL, seed=seed, tick_budget=10 ** 7)


def _near(game, owner, keep, r=40):
    """A player's soldiers: how many within r tiles of the keep, and the nearest one's distance."""
    live = [u for u in game.state()["units"] if u["owner"] == owner and u["hp"] > 0 and u["type"] not in ("lord", "peasant")]
    d = sorted(((u["x"] - keep[0]) ** 2 + (u["y"] - keep[1]) ** 2) ** 0.5 for u in live)
    return {"n": len(live), "near": sum(1 for v in d if v <= r), "nearest": round(d[0], 1) if d else None}


def _damage(game, owner):
    """Damage on a player's buildings (max_hp - hp) and his soldier count, from the bridge's enemy scan."""
    bl = [b for b in game.state()["enemy"]["buildings"] if b["owner"] == owner]
    return sum(b["max_hp"] - b["hp"] for b in bl), len(bl)


def _expedition(game, home, keeps, r=40):
    """The ally's soldiers more than r tiles from his own keep: how many, and their mean distance to each enemy keep."""
    away = [u for u in game.state()["units"] if u["owner"] == ALLY and u["hp"] > 0 and u["type"] not in ("lord", "peasant")
            and ((u["x"] - home[0]) ** 2 + (u["y"] - home[1]) ** 2) ** 0.5 > r]
    dist = lambda k: round(sum(((u["x"] - k[0]) ** 2 + (u["y"] - k[1]) ** 2) ** 0.5 for u in away) / len(away), 1) if away else None
    return {"away": len(away), **{f"to{e}": dist(k) for e, k in keeps.items()}}


def attack_arm(target, months_before=9, window=15, step=400, gold=0, retry=False):
    """Trail-3 run out for months_before months, then (target) ally_order(2, 'attack', target), then window months
    sampled every step ticks: the ally's soldiers away from home and their distance to each enemy keep, and each
    enemy's soldiers and building damage."""
    game = _game()
    p = game.pid
    keeps = {b["owner"]: [b["x"], b["y"]] for b in game.state()["enemy"]["buildings"] if b["type"] == "keep"}
    lord = next(l for l in game.state()["allies"]["lords"] if l["owner"] == ALLY)
    home = [lord["x"], lord["y"]]
    res = {"keeps": keeps, "home": home}
    if gold:  # help him first: our gold into his treasury (Send Goods)
        g.advance(5, pid=p)
        res["gold"] = game.ally_send_goods(ALLY, "gold", gold)
    g.advance(800 * months_before, pid=p)
    if target:
        res["reply"] = game.ally_order(ALLY, "attack", target)
    g.advance(5, pid=p)
    res["panel"] = game.state()["allies"]["panel"]
    res["dmg0"] = {e: _damage(game, e)[0] for e in keeps}
    samples = []
    for _ in range(window * 800 // step):
        g.advance(step, pid=p)
        if retry and target and game.state()["allies"]["panel"][0]["order"] is None:
            game.ally_order(ALLY, "attack", target)  # asked again, as a player would, until he agrees
        row = {"tick": g.i32(p, g.TICK), **_expedition(game, home, keeps),
               "order": game.state()["allies"]["panel"][0]["order"]}
        for e, k in keeps.items():
            row[f"dmg{e}"] = _damage(game, e)[0] - res["dmg0"][e]
            row[f"n{e}"] = _near(game, e, k, r=0)["n"]
        samples.append(row)
    res["samples"] = samples
    return res


def cmd_ally_attack(a):
    """ALLY-ATTACK on trail-3 (sdk_level 6; bar per USER-DECISION 2026-11-08): order the Lionheart to attack the Jackal
    (player 4, whom he does not pick himself) at month 9, against the same seed with no order. The game's answer is
    recorded (the Allies panel's order: agreed or not); once agreed, the AI's own target slot (0x115E9D0) must switch to
    4 and its attack routine (state 0x115E99C leaving 0) must start earlier than without the order. A refusal passes when
    the panel shows no order. (His army does not march in either arm: the AI stalls gathering, game behaviour.)"""
    ai_o, ai_n = _parallel(lambda_arm, [["ai_arm", 4], ["ai_arm", None]])
    agreed = ai_o["panel"][0]["order"] == {"attack": 4}
    tgt = lambda r: sorted({row[1] for row in r["rows"]})
    states = lambda r: sorted({row[2] for row in r["rows"]})
    start = lambda r: next((row[0] for row in r["rows"] if row[2] != 0), None)  # first tick the attack routine runs
    so, sn = start(ai_o), start(ai_n)
    print(f"answer: panel {ai_o['panel']} (no order: {ai_n['panel']})")
    print(f"order: AI targets {tgt(ai_o)} (last {ai_o['rows'][-1][1]}), states {states(ai_o)}, routine starts at tick {so}; "
          f"no order: targets {tgt(ai_n)} (last {ai_n['rows'][-1][1]}), states {states(ai_n)}, starts at tick {sn}")
    switched = ai_o["rows"][-1][1] == 4 and ai_n["rows"][-1][1] != 4
    earlier = so is not None and (sn is None or so < sn)
    ok = (switched and earlier) if agreed else ai_o["panel"][0]["order"] is None
    print(f"ALLY-ATTACK {'PASS' if ok else 'FAIL'} answer recorded: agreed {agreed}; AI target switched to 4: {switched} "
          f"(no order {ai_n['rows'][-1][1]}); attack routine earlier: {earlier} ({so} vs {sn})")
    sys.exit(0 if ok else 1)


def lambda_arm(fn, *args):
    return globals()[fn](*args)


# ---- information panels
BOOK, POP_PAGE, CROWN = (900, 710), (454, 647), (601, 748)
STORED = {"food": 0x2160, "tax": 0x215C, "crowding": 0x2164, "fear_factor": 0x2118, "religion": 0x2114, "ale_coverage": 0x2110}


def _draw_every(game, n):
    g.write_i32(game.pid, int(rs.re.findall(r"draw every at 0x([0-9A-F]+)", g._ucp_log(game.pid))[-1], 16), n)


def _panel_shot(game, clicks, name, ticks=0):
    """Open a panel with real clicks (time running), hold the game, run `ticks` more drawn ticks (to just after a week
    edge when asked), then screenshot it; the caller reads the SDK on this same held frame."""
    rs.ui_clock(game, True)
    rs._press(500, 300, 3)
    for xy in clicks:
        rs._press(*xy)
        time.sleep(1.2)
    rs.ui_clock(game, False)
    _draw_every(game, 1)
    p = game.pid
    if ticks:
        g.advance(ticks, pid=p)
    g.advance(2, pid=p)
    return g.i32(p, rs.PANEL), rs._ui_shot(name)


def _week_edge(game):
    t = g.i32(game.pid, g.TICK)
    return 200 - t % 200 + 3  # the weekly update runs on the edge; land 3 ticks after it


def cmd_report(a):
    """REPORT: on the econ save at sdk_level 6, at four moments (start, crowding: hovels demolished, tax raised, rations
    cut) the Popularity page is opened with real clicks and screenshotted just after a week edge; report('popularity')
    on that held frame must equal the factors the game stored in its own weekly update (player +0x2110..+0x2164) for
    food, tax and crowding, each moment must change its factor, and every page answers. The screenshots are compared by
    eye with the SDK's numbers (docs/re-findings-allies.md)."""
    game = rs.ui_game("econ-food-rate-real", sdk_level=6, tick_budget=10 ** 7)
    p = game.pid
    g.advance(50, pid=p)
    rows, ok = [], True

    def moment(tag):
        panel, shot = _panel_shot(game, [BOOK, POP_PAGE], f"g6-report-{tag}", ticks=_week_edge(game))
        rep = game.report("popularity")
        stored = {k: rs.g.i32(p, g.REC0 + g.STRIDE + off) for k, off in STORED.items()}
        drawn_stored = {k: g._pop_drawn(v) for k, v in stored.items()}
        rows.append((tag, panel, shot, rep, drawn_stored))
        print(f"moment {tag}: panel {panel} shot {shot} tick {g.i32(p, g.TICK)}\n  SDK report {rep}\n  game's weekly fields /25 {drawn_stored} raw {stored}", flush=True)
        return rep, drawn_stored

    r0, s0 = moment("start")
    hovels = [b for b in game.state()["buildings"] if b["type"] == "hovel"]
    for b in hovels[:max(1, len(hovels) - 1)]:
        game.demolish(b["id"])
    g.advance(400, pid=p)
    r1, s1 = moment("crowding")
    game.set_tax(5)
    g.advance(5, pid=p)
    r2, s2 = moment("tax")
    game.set_rations("none")
    g.advance(5, pid=p)
    r3, s3 = moment("food")
    checks = {
        "crowding changed": r1["crowding"] != r0["crowding"], "tax changed": r2["tax"] != r1["tax"],
        "food changed": r3["food"] != r2["food"],
        # the factor each moment changed equals the game's own weekly update just after the edge (the stored fields of
        # the others can lag a week, e.g. the food variety bonus; the screenshots compare every cell)
        **{f"{tag} {k} == game's weekly": rep[k] == st[k] for tag, k, rep, st in
           (("start", "tax", r0, s0), ("crowding", "crowding", r1, s1), ("tax", "tax", r2, s2), ("food", "food", r3, s3))},
        "coming month = sum of the drawn lines (no events here)": all(
            r["coming_month"] == g._pop_drawn(25 * sum(v for k, v in r.items() if k != "coming_month")) for r in (r0, r1, r2, r3)),
        "panel 72 open each time": all(r[1] == 72 for r in rows)}
    pages = {pg: game.report(pg) for pg in g.REPORT_PAGES}
    checks["every page answers"] = all(isinstance(v, dict) and v for v in pages.values())
    try:
        game.report("bogus")
        checks["unknown page refused"] = False
    except g.RealGameError:
        checks["unknown page refused"] = True
    ok = all(checks.values())
    print("pages", json.dumps(pages)[:1500])
    print(f"REPORT {'PASS' if ok else 'FAIL'} {checks}")
    os.system(f"docker rm -f {rs.CONTAINER} >/dev/null 2>&1")
    sys.exit(0 if ok else 1)


def _troops_scan(pid, names):
    """Independent count per player: live units of a soldier type (the unit array, not the record's troop field)."""
    out = {}
    for u in g.units(pid):
        if u["hp"] > 0 and u["type"] in names and names[u["type"]] not in ("lord", "peasant"):
            out[u["owner"]] = out.get(u["owner"], 0) + 1
    return out


def cmd_merit(a):
    """MERIT: on trail-3 at sdk_level 6, report('merit') per lord (gold, troops) equals an independent scan (troops:
    live soldiers per player from the unit array; gold: the player's treasury in his stock) at the start and three
    months later; the crown's modal is screenshotted at the start (/root/g6-merit.png) for the eye check."""
    game = rs.ui_game(TRAIL, tick_budget=10 ** 7)
    p = game.pid
    g.advance(300, pid=p)
    rows, shots = [], []
    for tag in ("start", "month+3"):
        if tag != "start":
            _draw_every(game, 1000)
            g.advance(2400, pid=p)
        panel, shot = _panel_shot(game, [CROWN], f"g6-merit-{tag.replace('+', '')}")
        shots.append((shot, panel))
        m = game.report("merit")["lords"]
        scan = _troops_scan(p, game.unit_names)
        gold = {r["player"]: max(0, g.i32(p, g.STOCK + 4 * g.GOODS["gold"] + g.STRIDE * (r["player"] - 1))) for r in m}
        rows.append((tag, m, scan, gold))
        print(f"{tag}: merit {m}\n  unit scan troops {scan}  treasury {gold}", flush=True)
    ok = all(m and all(r["troops"] == scan.get(r["player"], 0) and r["gold"] == gold[r["player"]] for r in m)
             for _, m, scan, gold in rows) and sorted(r["player"] for r in rows[0][1]) == [1, 2, 3, 4]
    print(f"MERIT {'PASS' if ok else 'FAIL'} screenshots (path, panel) {shots}")
    os.system(f"docker rm -f {rs.CONTAINER} >/dev/null 2>&1")
    sys.exit(0 if ok else 1)


def _stock_of(p, player, good):
    return g.i32(p, g.STOCK + g.STRIDE * (player - 1) + 4 * g.GOODS[good])


def goods_arm(act):
    """Trail-3, 300 ticks in. act: send 25 wood; request 10 wood (after a 100-wood gift so he can spare it); answer
    a written request of 5 wood (accept / refuse); none. Returns our and the ally's wood and gold before and 10 ticks
    after, the panel and the SDK's replies."""
    game = _game()
    p = game.pid
    g.advance(300, pid=p)
    res = {"act": act, "replies": []}
    if act in ("request", "gift"):
        res["replies"].append(game.ally_send_goods(ALLY, "wood", 100))
        g.advance(10, pid=p)
        try:
            game.ally_request_goods(ALLY, "gold", 5)
            res["gold_request"] = "accepted"
        except g.RealGameError as e:
            res["gold_request"] = str(e)
    if act in ("accept", "refuse"):
        _req(game, "wood", 5)
        g.advance(1, pid=p)
    res["panel_before"] = game.state()["allies"]["panel"]
    before = {k: _stock_of(p, pl, gd) for k, pl, gd in (("our_wood", ME, "wood"), ("his_wood", ALLY, "wood"))}
    call = {"send": lambda: game.ally_send_goods(ALLY, "wood", 25), "request": lambda: game.ally_request_goods(ALLY, "wood", 10),
            "accept": lambda: game.ally_answer(ALLY, True), "refuse": lambda: game.ally_answer(ALLY, False), "none": lambda: None, "gift": lambda: None}[act]
    try:
        res["replies"].append(call())
    except g.RealGameError as e:
        res["replies"].append(f"refused: {e}")
    g.advance(10, pid=p)
    after = {k: _stock_of(p, pl, gd) for k, pl, gd in (("our_wood", ME, "wood"), ("his_wood", ALLY, "wood"))}
    res.update(before=before, after=after, panel_after=game.state()["allies"]["panel"],
               delta={k: after[k] - before[k] for k in before})
    try:
        game.ally_answer(ALLY, True)
        res["answer_without_request"] = "accepted"
    except g.RealGameError as e:
        res["answer_without_request"] = str(e)
    return res


def cmd_ally_goods(a):
    """ALLY-GOODS on trail-3 (sdk_level 6), five arms on the same seed: sent wood leaves our stock and enters the
    ally's (vs the no-command arm); a request he can spare moves wood to us, gold is refused at once; a request of his
    (written into the panel's slot as setup) shows in state()['allies']['panel'], accepting sends it and clears it,
    refusing clears it and moves nothing; answering with no request is refused."""
    arms = {r["act"]: r for r in _parallel(goods_arm, [["send"], ["request"], ["gift"], ["accept"], ["refuse"], ["none"]])}
    n, d = arms["none"]["delta"], {k: r["delta"] for k, r in arms.items()}
    rel = lambda act: {k: d[act][k] - n[k] for k in n}  # change beyond what the same seed does on its own
    req_shown = lambda r: r["panel_before"][0]["request"] == {"good": "wood", "qty": 5}
    checks = {
        "send: ours -25, his +25 (vs no command)": rel("send") == {"our_wood": -25, "his_wood": 25},
        "request: ours +10, his -10 (vs the same gift, no request)":
            {k: d["request"][k] - d["gift"][k] for k in n} == {"our_wood": 10, "his_wood": -10},
        "request gold refused by the ally": "refuses" in arms["request"].get("gold_request", ""),
        "his request shown in the panel": req_shown(arms["accept"]) and req_shown(arms["refuse"]),
        "accept: ours -5, his +5, request cleared": rel("accept") == {"our_wood": -5, "his_wood": 5}
                                                    and arms["accept"]["panel_after"][0]["request"] is None,
        "refuse: nothing moves, request cleared": rel("refuse") == {"our_wood": 0, "his_wood": 0}
                                                   and arms["refuse"]["panel_after"][0]["request"] is None,
        "answer with no request refused": "has not asked" in arms["none"]["answer_without_request"],
        "panel keys are the Allies panel's": all(set(r["panel_after"][0]) == {"player", "request", "order"} for r in arms.values()),
    }
    ok = all(checks.values())
    for k, r in arms.items():
        print(k, "delta", r["delta"], "replies", r["replies"], "panel", r["panel_before"], "->", r["panel_after"],
              {x: r[x] for x in ("gold_request",) if x in r})
    print(f"ALLY-GOODS {'PASS' if ok else 'FAIL'} {checks}")
    sys.exit(0 if ok else 1)


AI_TARGET, AI_STATE, AI_SITE, AI_ATTACKS = 0x0115E9D0, 0x0115E99C, 0x0115E990, 0x0115F71C  # + player*STRIDE


def ai_arm(target, months_before=9, samples=80, step=20):
    """The ally AI's attack machine after ally_order(attack target) (or none): its own target slot, state, staging site
    and attack counter, every step ticks."""
    game = _game()
    p = game.pid
    g.advance(800 * months_before, pid=p)
    if target:
        game.ally_order(ALLY, "attack", target)
    rows = []
    for _ in range(samples):
        g.advance(step, pid=p)
        r = lambda ad: g.i32(p, ad + g.STRIDE * ALLY)
        rows.append([g.i32(p, g.TICK), r(AI_TARGET), r(AI_STATE), r(AI_SITE), r(AI_ATTACKS), r(0x0115F768)])
    return {"panel": game.state()["allies"]["panel"], "rows": rows}


ECON = "econ-food-rate-real"


def info_arm():
    """Open the panels of a woodcutter, an apple orchard, the granary and a hovel with real clicks, hold, screenshot,
    and call building_info on that same held frame."""
    import econ_smoke as es
    game = rs.ui_game(ECON, sdk_level=6, tick_budget=10 ** 7)
    p = game.pid
    g.advance(50, pid=p)
    view = rs._View(p)
    rows = []
    for kind in ("woodcutter", "apple_orchard", "granary", "hovel"):
        b = [b for b in g.buildings(p, g.Terrain(p), game.bt_names) if b["owner"] == 1 and b["type"] == kind][-1]
        rs.ui_clock(game, True)
        opened = es._open(game, view, b)
        rs.ui_clock(game, False)
        _draw_every(game, 1)
        g.advance(2, pid=p)
        shot = rs._ui_shot(f"g6-binfo-{kind}")
        rows.append({"kind": kind, "opened": opened, "panel": g.i32(p, rs.PANEL), "shot": shot, "info": game.building_info(b["id"])})
        rs._press(500, 300, 3)
    try:
        game.building_info(10 ** 6)
        rows.append({"kind": "bogus id", "refused": False})
    except g.RealGameError as e:
        rows.append({"kind": "bogus id", "refused": str(e)})
    return rows


def parity_info_arm():
    """ParityGame (econ save, sdk_level 6): building_info on the granary is refused with the camera elsewhere and
    answers with the camera on it."""
    import parity
    rs.cold_container()
    pg = parity.ParityGame({**json.loads((rs.ROOT / f"bridge/scenarios/{ECON}.json").read_text()), "sdk_level": 6,
                            "tick_budget": 10 ** 7}, seed=1)
    gr = next(b for b in g.buildings(pg.pid, g.Terrain(pg.pid), pg.bt_names) if b["owner"] == 1 and b["type"] == "granary")
    out = {}
    pg.look(min(gr["x"] + 90, 380), gr["y"])
    try:
        pg.building_info(gr["id"])
        out["off screen"] = "accepted"
    except g.RealGameError as e:
        out["off screen"] = str(e)
    pg.look(gr["x"], gr["y"])
    try:
        out["on screen"] = pg.building_info(gr["id"])
    except g.RealGameError as e:
        out["on screen"] = f"refused: {e}"
    return out


def cmd_building_info(a):
    """BUILDING-INFO (sdk_level 6): building_info returns what the panel prints (screenshots /root/g6-binfo-<kind>.png,
    compared by eye in docs/re-findings-allies.md): a woodcutter's and an orchard's "Worker:" line, the granary's food
    units / months / food types / rations, a hovel's fixed 8; an unknown id is refused; in a parity task a building off
    screen is refused and the same one on screen answers."""
    rows, par = _parallel(lambda_arm, [["info_arm"], ["parity_info_arm"]])
    for r in rows:
        print(r)
    print("parity", par)
    by = {r["kind"]: r for r in rows}
    checks = {
        "every panel opened": all(by[k]["opened"] for k in ("woodcutter", "apple_orchard", "granary", "hovel")),
        "producers have a worker line": all(by[k]["info"].get("worker") for k in ("woodcutter", "apple_orchard")),
        "granary fields": set(by["granary"]["info"]) == {"id", "type", "food_units", "months_supply", "food_types_eaten", "rations",
                                                         "rations_popularity", "variety_popularity"},  # G7: the two faces
        "hovel: houses 8 only": by["hovel"]["info"] == {"id": by["hovel"]["info"]["id"], "type": "hovel", "houses": 8},
        "unknown id refused": bool(by["bogus id"]["refused"]),
        "parity: off screen refused": "on screen" in str(par["off screen"]),
        "parity: on screen answers": isinstance(par["on screen"], dict),
    }
    ok = all(checks.values())
    print(f"BUILDING-INFO {'PASS' if ok else 'FAIL'} {checks}")
    sys.exit(0 if ok else 1)


def _ally6_session(sdk):
    """A level-6 trail-3 session through the SDK: gifts, a request, the reports, then (once he can agree) an attack order
    on the Jackal; refused calls stay in the log and are skipped by the replay."""
    from crusader import CrusaderError
    def tryit(f):
        try:
            return f()
        except CrusaderError as e:
            return str(e)
    sdk.advance(300)
    tryit(lambda: sdk.ally_send_goods(ALLY, "wood", 100))
    sdk.advance(10)
    tryit(lambda: sdk.ally_request_goods(ALLY, "wood", 10))
    tryit(lambda: sdk.ally_request_goods(ALLY, "gold", 5))
    for page in ("popularity", "merit", "army"):
        tryit(lambda: sdk.report(page))
    keep = next((b for b in sdk.state()["buildings"] if b["type"] == "stockpile"), None)
    if keep:
        tryit(lambda: sdk.building_info(keep["id"]))
    for _ in range(9):
        sdk.advance(800)
    tryit(lambda: sdk.ally_order(ALLY, "attack", 4))
    sdk.advance(800)
    tryit(lambda: sdk.ally_order(ALLY, "defend"))
    sdk.advance(800)


def cmd_ally6(a):
    """REPLAY-SAME for a level-6 run: a trail-3-v4 session using the ally commands and reports, its signed log re-issued
    (accepted commands only) and compared month by month with tools/film.py compare."""
    if not a.replay:
        rs.fail("ally6: use --replay")
    from pathlib import Path
    sdk = rs.fresh_bridge(TRAIL, seed=1)
    _ally6_session(sdk)
    rs.finish_run()
    out = rs.side_log()
    Path("/root/g6").mkdir(exist_ok=True)
    Path("/root/g6/ally6-log.jsonl").write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in out))
    ok_cmds = [e for e in out if e["kind"] == "command" and e["ok"]]
    bad = [(e["cmd"], str(e.get("error", ""))[:60]) for e in out if e["kind"] == "command" and not e["ok"]]
    used = sorted({e["cmd"] for e in ok_cmds})
    print(f"logged run: accepted commands {used}; refused {bad[:12]}", flush=True)
    sdk = rs.fresh_bridge(TRAIL, seed=1)
    for e in ok_cmds:
        sdk._call(e["cmd"], **e["args"])
    rs.finish_run()
    log = rs.side_log()
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    months = [{k: v for k, v in e.items() if k not in ("prev", "mac")} for e in log if e["kind"] == "event" and e["type"] == "month_end"]
    ends = [{k: v for k, v in e.items() if k not in ("prev", "mac", "seq")} for e in log if e["kind"] == "event" and e["type"] == "match_end"]
    Path("/root/g6/ally6-replay.json").write_text(json.dumps(months) + "\n")
    Path("/root/g6/ally6-replay.json.events").write_text(json.dumps(ends) + "\n")
    r = subprocess.run([sys.executable, str(rs.ROOT / "tools/film.py"), "compare", "/root/g6/ally6-log.jsonl", "/root/g6/ally6-replay.json"],
                       capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr[-500:])
    ally = sorted({"ally_order", "ally_send_goods", "ally_request_goods", "ally_answer"} & set(used))
    print(f"ally commands accepted in the logged run: {ally}")
    sys.exit(r.returncode or (0 if ally else 1))


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "_one":
    fn_name, args = sys.argv[2], json.loads(sys.argv[4])
    res = globals()[fn_name](*args)
    print("RESULT " + json.dumps(res), flush=True)
