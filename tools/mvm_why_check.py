"""End-to-end offline why-page fixture, using only synthetic signed inputs."""
import gzip
import hashlib
import hmac
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "mvm_why.py"
SOL, LUNA = "codex/gpt-6.1-sol", "codex/gpt-6-luna"
KEY = b"offline-fixture-key"


def jsonl(path, rows):
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))


def signed(entries):
    prev = ""
    for seq, entry in enumerate(entries):
        entry.update(seq=seq, prev=prev)
        prev = hmac.new(KEY, json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        entry["mac"] = prev
    return entries


def fixture(root, extra_seeds=0, peace_extra_seeds=None):
    league, telemetry, cdx = root / "league", root / "telemetry", root / "cdx"
    cdx.mkdir()
    for run in ("cdx-h2h", "cdx-peace"):
        directory, tel_dir = league / run, telemetry / run
        (directory / "logs").mkdir(parents=True)
        tel_dir.mkdir(parents=True)
        (directory / "log.key").write_bytes(KEY)
        (cdx / (run + ".log")).write_text("")
        rows, trace = [], []
        for sol in (1, 2):
            match = f"{run}-s1-{'sol' if sol == 1 else 'luna'}-p1"
            names = {sol: SOL, 3-sol: LUNA}
            peace = run == "cdx-peace"
            end = 6000 if peace else 5000 + sol * 100
            winner = None if peace else sol
            row = dict(match_id=match, seed=1, p1=names[1], p2=names[2], winner=winner,
                       reason="tick limit" if peace else "lord dead", ticks=end,
                       scenario="mvm-ltn-peace-v4" if peace else "mvm-ltn-v4",
                       orders={}, model_settings={}, image="fixture")
            rows.append(row)
            entries = [dict(kind="mvm_start", input_history_complete=True)]
            for seat in (1, 2):
                entries.append(dict(kind="input", cmd="end_turn", player=seat, slice=0, args={"max_ticks":end}))
                cost = (400 if seat == sol else 200) if peace else (800 if seat == sol else 600)
                trade = (300 if seat == sol else 400) if peace else (100 if seat == sol else 200)
                commands = [("recruit", {"unit": "archer" if peace else ("assassin" if seat == sol else "slave"), "count": 10}, {"ok": True, "result": {"count": 10, "gold": -cost}}),
                            ("trade", {"resource": "wood", "amount": 20}, {"ok": True, "result": {"gold": -trade}}),
                            ("attack", {"unit_ids": [seat * 100 + 1]}, {"ok": True}),
                            ("move", {"unit_ids": [seat]}, {"ok": True}),
                            ("set_building_active", {"building_id": 1, "active": True}, {"ok": True}),
                            ("set_workshop_product", {"building_id": 1, "product": "bows"}, {"ok": True})]
                if peace:
                    commands += [("build_wall", {"kind": kind, "x1": 1, "y1": 1, "x2": 9, "y2": 1}, {"ok": ok})
                                 for kind, ok in (("wall", True), ("stairs", True), ("wall", False))]
                    for _, _, response in commands[-3:]:
                        if response["ok"]:
                            response["result"] = {"queued": "wall", "tiles": 9, "stone": -4.5}
                for i, (cmd, args, result) in enumerate(commands):
                    entries.append(dict(kind="command", player=seat, slice=0, tick=100 + i * 200 + seat * 20,
                                        cmd=cmd, args=args, result=result))
            entries.append(dict(kind="slice", slice=0, ticks_run=end, fingerprint="fixture", match_over=True))
            jsonl(directory / "logs" / (match + ".jsonl"), signed(entries))
            for seat in (1, 2):
                for turn, tick in enumerate((0, 400, 1200, 3000, end)):
                    call_id = f"call-{seat}-{turn}"
                    # Slice zero corresponds to trace turn zero.
                    tool = "attack" if turn == 0 else "get_state"
                    args = {"unit_ids": [seat * 100 + 1]} if tool == "attack" else {}
                    trace.append(dict(match_id=match, model=names[seat], player=seat, turn=turn,
                                      saw={"you_are_player": seat, "turn": turn,
                                           "state": {"tick": tick, "gold": 500, "population": 20 + seat,
                                                     "popularity": 75, "my_units": {"lord": {"count": 1, "ids": [seat]}, "archer": {"count": 5, "ids": [10, 11]}},
                                                     "enemy_units": [], "enemy_units_total": 0,
                                                     "my_buildings": {"keep": [[seat, 2, 2]]}}},
                                      exchange=[{"role": "assistant", "content": None,
                                                 "tool_calls": [{"id": call_id, "type": "function",
                                                                 "function": {"name": tool, "arguments": json.dumps(args)}},
                                                                {"id": call_id + "-read", "type": "function",
                                                                 "function": {"name": "inspect", "arguments": "{}"}}]},
                                                {"role": "tool", "tool_call_id": call_id,
                                                 "content": json.dumps({"queued": True})},
                                                {"role": "tool", "tool_call_id": call_id + "-read",
                                                 "content": json.dumps({"visible": []})}],
                                      tool_sizes={}, finish_reasons=[],
                                      note=f"Player {seat} turn {turn} considers the field and gives orders."))
            buildings = [[1,"keep",1,6,6,[[6,6,7]]], [2,"keep",2,14,14,[[14,14,15]]],
                         [3,"hovel",1,4,4,[[4,4,5]]], [4,"hovel",2,16,16,[[16,16,17]]]]
            grid = ["." * 24 for _ in range(24)]
            frames = []
            for tick in (0, 1200, 3000, 4800, end):
                units = [[1,"lord",1,6,6,100], [2,"lord",2,14,14,100]]
                if tick >= 3000 and not peace:
                    units[2-sol][5] = 60 if tick < end else 0
                if tick >= 1200:
                    for seat in (1, 2):
                        units += [[seat*100+i, "archer", seat, 12 if seat == 1 else 8, 12 if seat == 1 else 8, 100]
                                  for i in range(1, 7) if tick < end or i != 6]
                frames.append([tick, units])
            economy = [[t, {str(p): {"population": 20 + p, "gold": (100 if p == sol else 1200),
                                      "popularity": 75, "housing": 30, "tax": 0,
                                      "stock": {"wood": 50, "stone": 25}}
                             for p in (1, 2)}] for t in (0, 1200, 3000, 4800, end)]
            tel = dict(meta=dict(match_id=match, p1=SOL if sol == 1 else LUNA, p2=LUNA if sol == 1 else SOL,
                                 winner=winner, reason=row["reason"], ticks=end), grid=grid,
                       frames=frames, buildings=[[0,buildings]], terrain_layers=[[0,grid]], economy=economy,
                       building_hp=[[0,[[1,100,100],[2,100,100]]]])
            with gzip.open(tel_dir / (match + ".telemetry.json.gz"), "wt") as f:
                json.dump(tel, f)
        # Optional extra independent match IDs let browser tests exercise
        # collapsed evidence with more than the visible strongest examples.
        additional = peace_extra_seeds if run == "cdx-peace" and peace_extra_seeds is not None else extra_seeds
        for seed in range(2, additional + 2):
            for original in rows[:2]:
                old_match = original["match_id"]
                new_match = old_match.replace("-s1-", f"-s{seed}-", 1)
                copied_row = dict(original, match_id=new_match, seed=seed)
                rows.append(copied_row)
                source_log = directory / "logs" / (old_match + ".jsonl")
                entries = [json.loads(line) for line in source_log.read_text().splitlines()]
                for entry in entries:
                    for key in ("seq", "prev", "mac"):
                        entry.pop(key, None)
                jsonl(directory / "logs" / (new_match + ".jsonl"), signed(entries))
                copied_trace = [dict(item, match_id=new_match) for item in trace if item["match_id"] == old_match]
                trace.extend(copied_trace)
                with gzip.open(tel_dir / (old_match + ".telemetry.json.gz"), "rt") as f:
                    tel = json.load(f)
                tel["meta"]["match_id"] = new_match
                with gzip.open(tel_dir / (new_match + ".telemetry.json.gz"), "wt") as f:
                    json.dump(tel, f)
        jsonl(directory / "results.jsonl", rows)
        jsonl(directory / "trace.jsonl", trace)
    return league, telemetry, cdx


def check_stockpile_wall_cells():
    import mvm_why

    # Terrain and building centers use screen coordinates, with doubled x.
    rows = [list("." * 32) for _ in range(6)]
    for u, char in ((8, "1"), (16, "A"), (18, "I"), (24, "1"), (26, "2")):
        rows[2][u] = char
    rows = ["".join(row) for row in rows]
    own = [1, "stockpile", 1, 8, 2, []]
    enemy = [2, "stockpile", 2, 24, 2, []]
    later = [3, "stockpile", 1, 18, 2, []]
    tel = {"terrain_layers": [[0, rows]], "buildings": [[0, [own, enemy]], [100, [own, enemy, later]]]}
    # Own center and radius-four boundary are excluded. A radius-five wall and
    # a wall at an enemy stockpile remain; enemy wall-class cells do not count.
    assert mvm_why.wall_tiles_not_stockpile(tel, 1, 99) == 2
    assert mvm_why.wall_tiles_not_stockpile(tel, 1, 100) == 0
    assert mvm_why.wall_tiles_not_stockpile(tel, 2, 99) == 0
    assert mvm_why.wall_tiles_not_stockpile({"terrain_layers": [[0, rows]], "buildings": [[0, []]]}, 1, 0) == 4


def check_ordered_ring():
    import mvm_why

    def wall(x, y, x2, y2, ok=True, kind="wall"):
        return {"kind": "command", "player": 1, "cmd": "build_wall",
                "args": {"kind": kind, "x1": x, "y1": y, "x2": x2, "y2": y2},
                "result": {"ok": ok}}
    ring = [wall(1, 1, 9, 1), wall(9, 1, 9, 9),
            wall(9, 9, 1, 9), wall(1, 9, 1, 1)]
    game = {"row": {"match_id": "fixture-match"}, "players": {"sol": 1, "luna": 2}, "entries": [],
            "states": [{"player": 1, "saw": {"state": {"my_buildings": {"keep": [[1, 2, 2]]}}}}]}
    # Telemetry is intentionally open: a closed ordered ring would reveal a
    # disagreement with an enclosure measure that reports no enclosure.
    assert mvm_why.ordered_ring(game, "sol") is False
    game["entries"] = ring
    assert mvm_why.ordered_ring(game, "sol") is True
    # A ring around the full native keep footprint anchored at (2, 2).
    small = [wall(1, 1, 9, 1), wall(9, 1, 9, 9),
             wall(9, 9, 1, 9), wall(1, 9, 1, 1)]
    game["entries"] = small
    assert mvm_why.ordered_ring(game, "sol") is True
    game["entries"] = ring[:-1] + [wall(1, 9, 1, 1, kind="stairs")]
    assert mvm_why.ordered_ring(game, "sol") is False
    game["entries"] = ring[:-1]
    assert mvm_why.ordered_ring(game, "sol") is False
    game["entries"] = ring[:-1] + [wall(1, 9, 1, 1, ok=False)]
    assert mvm_why.ordered_ring(game, "sol") is False
    gate = {"kind": "command", "player": 1, "cmd": "build",
            "args": {"building": "gatehouse", "x": 1, "y": 4}, "result": {"ok": True}}
    # A closed wall ring remains proven even if a gate was also ordered.
    game["entries"] = ring + [gate]
    assert mvm_why.ordered_ring(game, "sol") is True
    # A gap with an accepted gate is unknown until gate footprints are reconstructed.
    game["entries"] = ring[:-1] + [gate]
    assert mvm_why.ordered_ring(game, "sol") is None
    game["entries"] = ring[:-1] + [{**gate, "result": {"ok": False}}]
    assert mvm_why.ordered_ring(game, "sol") is False
    game["entries"] = ring
    game["states"] = []
    try:
        mvm_why.ordered_ring(game, "sol")
    except ValueError as exc:
        assert all(part in str(exc) for part in ("fixture-match", "seat 1", "saw.state.my_buildings.keep")), str(exc)
    else:
        raise AssertionError("missing keep was accepted")


def check_attack_turn_selection():
    import mvm_why

    args = {"unit_ids": [101]}
    call = {"id": "reused", "function": {"name": "attack", "arguments": json.dumps(args)}}
    assistant = {"role": "assistant", "tool_calls": [call]}
    def result(value):
        return {"role": "tool", "tool_call_id": "reused", "content": json.dumps(value)}
    def trace(player, turn, exchange):
        return {"player": player, "turn": turn, "saw": {"state": {"tick": 0}}, "exchange": exchange}
    entry = {"kind": "command", "player": 1, "slice": 2, "tick": 100,
             "cmd": "attack", "args": args, "result": {"ok": True}}
    wrong_seat = trace(2, 2, [assistant, result({"queued": True})])
    wrong_turn = trace(1, 1, [assistant, result({"queued": True})])
    correct = trace(1, 2, [assistant, result({"error": "no"}), assistant, result({"queued": True})])
    game = {"row": {"match_id": "m"}, "players": {"sol": 1}, "entries": [entry],
            "states": [wrong_seat, wrong_turn, correct]}
    data = {"games": {"v4": [game]}, "picks": {"v4": "m"}}
    assert mvm_why.selected_attack_turn(data) == (game, correct)
    correct["exchange"][-1] = result({"ok": True})
    assert mvm_why.selected_attack_turn(data) == (game, None)


def main():
    check_attack_turn_selection()
    check_ordered_ring()
    check_stockpile_wall_cells()
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        league, telemetry, cdx = fixture(root)
        flags = ["--league-root", str(league), "--telemetry-root", str(telemetry), "--cdx-root", str(cdx)]
        out = root / "out"
        out.mkdir()
        page = out / "mvm-why.html"
        def run(*args):
            result = subprocess.run([sys.executable, str(TOOL), *args, *flags], text=True, capture_output=True)
            print(result.stdout, end="")
            if result.returncode:
                print(result.stderr, file=sys.stderr)
                raise AssertionError(f"command {args} exited {result.returncode}")
            return result.stdout
        run("reports", "--out-dir", str(out / "reports"))
        run("build", "--out", str(page))
        first = page.read_bytes()
        import re
        def payload():
            match = re.search(r'<script id="why-data" type="application/json">(.*?)</script>', page.read_text(), re.S)
            assert match, "missing page data"
            return json.loads(match.group(1))
        values = payload()
        # render() must fail on a missing numeric key, rather than inventing a value.
        import copy
        import argparse
        import mvm_why
        source = mvm_why.collect(argparse.Namespace(league_root=league, telemetry_root=telemetry, cdx_root=cdx))
        rendered = mvm_why.render(source)
        assert rendered.index('Verdicts describe how each reason fares') < rendered.index('Why did Sol beat Luna? Army spending:')
        reasons_start = rendered.index('<section data-section="reasons">')
        assert reasons_start < rendered.index('Holds means the failure test did not fire', reasons_start) < rendered.index('<article data-reason=', reasons_start)
        peace_reason = rendered[rendered.index('Peace-time gold went into goods and buildings, not an army'):]
        peace_reason = peace_reason[:peace_reason.index('</article>')]
        visible_reason = peace_reason.split('<details>', 1)[0]
        assert 'Against: Both models recruited more per game' not in visible_reason
        rising = copy.deepcopy(source)
        for model in ('sol', 'luna'):
            for rule, value in (('v4', 2), ('peace', 3)):
                key = f'{rule}.{model}.recruits.per_game'
                rising['numbers'][key] = rising['all_numbers'][key] = value
        for rule, value in (('v4', 100), ('peace', 200)):
            key = f'{rule}.luna.recruit_gold.median'
            rising['numbers'][key] = rising['all_numbers'][key] = value
        rising_html = mvm_why.render(rising)
        rising_reason = rising_html[rising_html.index('Peace-time gold went into goods and buildings, not an army'):].split('</article>', 1)[0].split('<details>', 1)[0]
        assert 'Against: Both models recruited more per game' in rising_reason
        against = re.search(r'<p>Against:.*?</p>', rising_reason).group()
        assert 'Luna median recruit gold rose from' in against
        assert 'data-n="v4.luna.recruit_gold.median"' in against
        assert 'data-n="peace.luna.recruit_gold.median"' in against
        rising['numbers']['peace.luna.recruit_gold.median'] = rising['all_numbers']['peace.luna.recruit_gold.median'] = 100
        flat_html = mvm_why.render(rising)
        flat_reason = flat_html[flat_html.index('Peace-time gold went into goods and buildings, not an army'):].split('</article>', 1)[0].split('<details>', 1)[0]
        assert 'Against: Both models recruited more per game' in flat_reason
        assert 'Luna median recruit gold rose from' not in flat_reason
        for model in ('sol', 'luna'):
            for rule in ('v4', 'peace'):
                assert f'data-n="{rule}.{model}.recruits.per_game"' in rising_reason
        singular = copy.deepcopy(source)
        for key in ('v4.sol_larger_army', 'v4.luna_matching_army', 'v4.sol.arrivals', 'v4.luna.arrivals', 'v4.attacks_same_tick'):
            singular['numbers'][key] = singular['all_numbers'][key] = 1
        singular_html = mvm_why.render(singular)
        visible = re.sub(r'<[^>]+>', '', singular_html.split('<script id="why-data"')[0])
        assert not re.search(r'\b(?:in|uses) 1 games\b', visible, re.I)
        # Three or more samples suppress the displayed n, but later rendering
        # still needs the count to decide whether to display it.
        larger = copy.deepcopy(source)
        for run_name in ("v4", "peace"):
            larger["games"][run_name].append(copy.deepcopy(larger["games"][run_name][0]))
        larger["numbers"] = mvm_why.aggregate(larger)
        supplemental, larger["status"] = mvm_why.extra_measures(larger)
        larger["numbers"].update(supplemental)
        larger["all_numbers"] = dict(larger["numbers"])
        parser = mvm_why._WhyParser()
        parser.feed(mvm_why.render(larger))
        displayed = {node.attrs["data-n"] for node in mvm_why._why_walk(parser.root) if "data-n" in node.attrs}
        larger["numbers"] = {key: value for key, value in larger["numbers"].items() if key in displayed}
        assert larger["all_numbers"]["v4.sol.recruit_gold.n"] == 3
        assert "v4.sol.recruit_gold.n" not in larger["numbers"]
        mvm_why.render(larger)
        broken = copy.deepcopy(source)
        del broken["numbers"]["v4.sol.recruit_gold.median"]
        try:
            mvm_why.render(broken)
        except KeyError as exc:
            assert exc.args == ("v4.sol.recruit_gold.median",)
        else:
            raise AssertionError("render accepted an unknown numeric key")
        for model in ("sol", "luna"):
            chart = mvm_why.other_chart_specs(source)[f"order-mix-peace-{model}"]
            wall = next(row for row in chart["rows"] if row["command"] == "build_wall")
            assert values[f"peace.{model}.order_mix.build_wall.mean"] == wall["mean"]
        peace_reason = page.read_text().split('data-reason="4"')[-1].split('<details>', 1)[0]
        assert "The reviewed wall-order total" in peace_reason
        assert "order-mix chart instead averages" in peace_reason
        for model in ("sol", "luna"):
            assert f'data-n="peace.{model}.build_orders.wall"' in peace_reason
            assert f'data-n="peace.{model}.order_mix.build_wall.mean"' in peace_reason
        assert values["peace.sol.build_orders.wall"] == 2
        assert values["peace.luna.build_orders.wall"] == 2
        for match in ("cdx-peace-s1-sol-p1", "cdx-peace-s1-luna-p1"):
            for model in ("sol", "luna"):
                prefix = f"peace.seat.{match}.{model}."
                assert values[prefix + "wall_orders"] == 1
                assert values[prefix + "wall_order_tiles"] == 9
                assert source["peace_rings"][match, model] is False
        assert values["v4.wins.no_horse_archer.count"] == 2
        assert values["v4.wins.horse_archer.count"] == 0
        for rule in ("v4", "peace"):
            for model in ("sol", "luna"):
                assert source['all_numbers'][f"{rule}.{model}.recruits.per_game"] == 10
        assert "Why did the peace rule give draws and no enclosed keep?" in page.read_text()
        text = page.read_text()
        assert text.index('A tick is one step') < text.index('The time limit is tick')
        assert text.index('The early snapshot is the latest sample') < text.index('At the early snapshot,')
        assert 'this interval is the peace period' in text
        assert 'These observations describe the sequence, not the cause' not in text
        articles = re.findall(r'<article data-reason="[^"]+">(.*?)</article>', text, re.S)
        assert len(articles) == 8
        for article in articles:
            assert '<details><summary>View reason data</summary><table>' in article
            assert article.index('<summary>View reason data</summary>') < article.index('<th>Further data</th>')
        # Both long commands must fit to the left of the order-mix bars.
        for command in ("set_building_active", "set_workshop_product"):
            label = re.search(rf'<text x="(\d+)" y="\d+" text-anchor="end" fill="currentColor">{command}</text><rect x="(\d+)"', text)
            assert label and int(label.group(1)) >= 12 * len(command)
            assert int(label.group(2)) > int(label.group(1))
        for key in ('v4.luna_matching_recruit_gold', 'v4.luna_matching_army',
                    'peace.sol.melee_recruits', 'peace.luna.melee_recruits',
                    'peace.rings.ordered', 'peace.rings.assessed', 'peace.rings.total'):
            assert f'data-n="{key}"' in text
        for rule in ('v4', 'peace'):
            assert f'data-n="{rule}.timeline.sol.peak"' in text
            assert f'data-n="{rule}.timeline.luna.peak"' in text
        assert values["limit.near_empty_files"] == 0
        assert "including all moves in games with no hit" not in text.lower()
        assert "assassins and horse archers" in text.lower()
        assert "trade gold is net" in text.lower()
        assert "lord health" in text.lower() and "last seen" in text.lower()
        assert "smaller of the two" in text.lower()
        assert "no control" in text.lower()
        assert "for comparison, v4:" in text.lower()
        assert re.search(r'seat <span data-n="measure.first_seat"[^>]*>1</span>', text.lower()) and "lockstep" in text.lower()
        # Every displayed moment link identifies what event it represents.
        from html.parser import HTMLParser
        class MomentReader(HTMLParser):
            def __init__(self):
                super().__init__()
                self.in_article = self.in_link = False
                self.links = []
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "article" and "data-reason" in attrs:
                    self.in_article = True
                elif tag == "a" and self.in_article:
                    self.in_link = True
                    self.links.append("")
            def handle_data(self, value):
                if self.in_link:
                    self.links[-1] += value
            def handle_endtag(self, tag):
                if tag == "a": self.in_link = False
                if tag == "article": self.in_article = False
        moments = MomentReader()
        moments.feed(text)
        assert moments.links and all(any(label in link.lower() for label in ("peak", "hit", "arrival", "attack", "end", "loss", "cutoff")) for link in moments.links), moments.links
        first_gold = values["v4.sol.gold_early.median"]
        # These values come from the fixture orders above, not from the generator.
        for rule, model, recruit, trade in (("v4", "sol", 800, -100), ("v4", "luna", 600, -200),
                                            ("peace", "sol", 400, -300), ("peace", "luna", 200, -400)):
            assert values[f"{rule}.{model}.recruit_gold.median"] == recruit
            assert values[f"{rule}.{model}.trade_gold.median"] == trade
            assert values[f"{rule}.{model}.bought_games"] == 2
        assert "WHY-CHECK PASS" in run("check", "--page", str(page))

        # Spot-check rendered timeline fields against raw telemetry, not aggregate().
        from html.parser import HTMLParser
        class TimelineReader(HTMLParser):
            def __init__(self):
                super().__init__()
                self.rule = self.match = self.field = self.key = None
                self.depth = 0
                self.values = {}
                self.matches = {}
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "section" and "data-timeline" in attrs:
                    self.rule, self.match, self.depth = attrs["data-timeline"], attrs["data-match"], 1
                    self.matches[self.rule] = self.match
                elif self.depth:
                    self.depth += 1
                if self.depth and "data-field" in attrs:
                    self.field = attrs["data-field"]
                if self.depth and tag == "span" and "data-n" in attrs:
                    self.key = attrs["data-n"]
                    if self.field:
                        self.values[self.rule, self.field, self.key] = attrs["title"]
            def handle_endtag(self, tag):
                if tag == "span":
                    self.key = None
                if tag == "div":
                    self.field = None
                if self.depth:
                    self.depth -= 1
                    if not self.depth:
                        self.rule = self.match = None
        reader = TimelineReader()
        reader.feed(page.read_text())
        for rule, run_name in (("v4", "cdx-h2h"), ("peace", "cdx-peace")):
            match = reader.matches[rule]
            with gzip.open(telemetry / run_name / (match + ".telemetry.json.gz"), "rt") as f:
                raw = json.load(f)
            row = next(json.loads(line) for line in (league / run_name / "results.jsonl").read_text().splitlines()
                       if json.loads(line)["match_id"] == match)
            early = max((item for item in raw["economy"] if item[0] <= 4800), key=lambda item: item[0])[1]
            units = raw["frames"][-1][1]
            for model, name in (("sol", SOL), ("luna", LUNA)):
                seat = 1 if row["p1"] == name else 2
                for field in ("population", "gold"):
                    key = f"{rule}.timeline.{model}.{field}"
                    assert int(reader.values[rule, "economy", key]) == early[str(seat)][field]
                key = f"{rule}.timeline.{model}.army"
                expected_army = sum(u[2] == seat and u[1] == "archer" and u[5] > 0 for u in units)
                assert int(reader.values[rule, "army", key]) == expected_army

        # Removing a required measure from its own reason must fail even though
        # the same key remains elsewhere on the page.
        original = page.read_text()
        article = re.search(r'<article data-reason="1">.*?</article>', original, re.S)
        assert article
        missing = re.sub(r'<span data-n="v4.sol.recruit_gold.median"[^>]*>.*?</span>', '', article.group(), count=1)
        assert missing != article.group() and 'data-n="v4.sol.recruit_gold.median"' in original[article.end():]
        page.write_text(original[:article.start()] + missing + original[article.end():])
        rejected = subprocess.run([sys.executable, str(TOOL), "check", "--page", str(page), *flags], text=True, capture_output=True)
        assert rejected.returncode == 1 and "reason-measures-v4-1" in rejected.stdout, rejected.stdout
        verdict = re.sub(r'(<p data-verdict>).*?(</p>)', r'\1Verdict: Not fully assessed.\2', article.group(), count=1)
        assert verdict != article.group()
        page.write_text(original[:article.start()] + verdict + original[article.end():])
        rejected = subprocess.run([sys.executable, str(TOOL), "check", "--page", str(page), *flags], text=True, capture_output=True)
        assert rejected.returncode == 1 and "reason-verdict-v4-1" in rejected.stdout, rejected.stdout
        # Each newly required measure must be present in its own reason,
        # even when its value remains in the embedded JSON or another reason.
        for rule, ident, key in (
            ("v4", "2", "v4.sol.home_loss_percent"),
            ("v4", "2", "v4.luna.field_loss_percent"),
            ("v4", "2", "v4.luna.arrival.n"),
            ("v4", "4", "v4.wins.horse_archer.count"),
            ("v4", "4", "v4.recruit_mix_overlap_percent"),
            ("peace", "1", "v4.sol.recruits.per_game"),
            ("peace", "1", "peace.luna.recruits.per_game"),
            ("peace", "3", "peace.ticks_after_arrival.min"),
            ("peace", "3", "peace.ticks_after_arrival.max"),
            ("peace", "4", "peace.seat.cdx-peace-s1-sol-p1.sol.wall_order_tiles"),
            ("peace", "4", "peace.seat.cdx-peace-s1-sol-p1.sol.wall_tiles_not_stockpile"),
            ("peace", "4", "peace.seat.cdx-peace-s1-sol-p1.sol.wall_tiles_not_stockpile_above_initial"),
        ):
            section = re.search(rf'<section data-question="{rule}">.*?(?=</section>)', original, re.S)
            reason = re.search(rf'<article data-reason="{ident}">.*?</article>', section.group(), re.S)
            altered = re.sub(rf'<span data-n="{re.escape(key)}"[^>]*>.*?</span>', '', reason.group())
            assert altered != reason.group(), key
            start = section.start() + reason.start()
            page.write_text(original[:start] + altered + original[start + len(reason.group()):])
            rejected = subprocess.run([sys.executable, str(TOOL), "check", "--page", str(page), *flags], text=True, capture_output=True)
            assert rejected.returncode == 1 and f"reason-measures-{rule}-{ident}" in rejected.stdout, (key, rejected.stdout)
        # Changing a displayed per-seat filtered count must also be rejected.
        key = "peace.seat.cdx-peace-s1-sol-p1.sol.wall_tiles_not_stockpile"
        altered = re.sub(rf'(<span data-n="{re.escape(key)}"[^>]*>)[^<]+(</span>)', r'\g<1>999\g<2>', original, count=1)
        assert altered != original
        page.write_text(altered)
        rejected = subprocess.run([sys.executable, str(TOOL), "check", "--page", str(page), *flags], text=True, capture_output=True)
        assert rejected.returncode == 1 and key in rejected.stdout, rejected.stdout
        page.write_text(original)
        run("build", "--out", str(page))
        assert page.read_bytes() == first, "rebuild changed page bytes"
        assert '&quot;own_unit_count&quot;: 6' in original
        selected_game, selected_turn = mvm_why.selected_attack_turn(source)
        expected_tick = mvm_why.display_number(selected_turn['saw']['state']['tick'])
        heading = (f"Example turn {selected_turn['turn']} at tick {expected_tick} — "
                   f"{selected_turn['model']}, player {selected_turn['player']}, match {selected_game['row']['match_id']}")
        assert heading in original
        wrong_model = original.replace(heading, heading.replace(str(selected_turn['model']), 'Wrong model', 1), 1)
        page.write_text(wrong_model)
        rejected = subprocess.run([sys.executable, str(TOOL), 'check', '--page', str(page), *flags], text=True, capture_output=True)
        assert rejected.returncode == 1 and 'turn-heading' in rejected.stdout, rejected.stdout
        altered_heading = original.replace('data-turn-heading>Example turn 0', 'data-turn-heading>Example turn 99', 1)
        assert altered_heading != original
        page.write_text(altered_heading)
        rejected = subprocess.run([sys.executable, str(TOOL), "check", "--page", str(page), *flags], text=True, capture_output=True)
        assert rejected.returncode == 1 and 'turn-heading' in rejected.stdout, rejected.stdout
        page.write_text(original)
        tamper = run("check", "--page", str(page), "--tamper-number", "--tamper-digit", "--tamper-chart")
        assert "TAMPER-CAUGHT 3/3" in tamper
        assert len(re.findall(r"^WHY-CHECK FAIL", tamper, re.M)) == 3

        # Each check must reject a separately altered page, not just report a
        # whole-page mismatch. Keep the original data intact in every case.
        def reject(changed, line, failure):
            assert changed != original, line
            page.write_text(changed)
            result = subprocess.run([sys.executable, str(TOOL), "check", "--page", str(page), *flags],
                                    text=True, capture_output=True)
            assert result.returncode == 1, (line, result.stdout)
            assert re.search(line, result.stdout, re.M), result.stdout
            assert re.search(r"^WHY-CHECK FAIL .*" + failure, result.stdout, re.M), result.stdout

        # Sentence length must include verdict prose, independently of the
        # deterministic-page check. Forty-one words are one word over the cap.
        long_verdict = ' '.join(['word'] * 41) + '.'
        changed = re.sub(r'(<p data-verdict>).*?(</p>)',
                         lambda m: m.group(1) + long_verdict + m.group(2), original, count=1)
        reject(changed, r'^PROSE .*max=41\b', 'prose')
        # A nested heading and disclosure summary start separate blocks even
        # when their parent list item has no terminal punctuation.
        boundary = ('<li>' + ' '.join(['word'] * 25) + '<h3>' +
                    ' '.join(['word'] * 25) + '</h3><details><summary>' +
                    ' '.join(['word'] * 25) + '</summary></details></li>')
        changed = original.replace('<li>', boundary + '<li>', 1)
        page.write_text(changed)
        boundary_result = subprocess.run([sys.executable, str(TOOL), "check", "--page", str(page), *flags],
                                         text=True, capture_output=True)
        assert boundary_result.returncode == 1 and 'page-content' in boundary_result.stdout
        assert not re.search(r'^WHY-CHECK FAIL .*\bprose\b', boundary_result.stdout, re.M), boundary_result.stdout

        changed = re.sub(r'(<p data-verdict>)(?:Holds|Partly holds|Does not hold)',
                         r'\1Wrong verdict', original, count=1)
        reject(changed, r'^VERDICTS [0-7]/8$', 'verdicts')
        changed = original.replace('<p>', '<p>Falsified. ', 1)
        reject(changed, r'^PROSE .*banned=[1-9]', 'prose')
        changed = original.replace('<p>', '<p>Tick. ', 1)
        reject(changed, r'^TERMS [0-6]/7$', 'terms')
        changed = re.sub(r'(<details data-chart-label="[^"]+"><summary>View chart data</summary>)<table>.*?</table>', r'\1', original, count=1, flags=re.S)
        reject(changed, r'^CHART-LINT ok=\d+ bad=[1-9]', 'chart')
        # Narrow (phone) variants are checked like the wide ones: a changed
        # number, a dropped narrow chart and a narrow chart outside its viewBox
        # are each rejected.
        assert original.count('data-variant="narrow"') == original.count('data-variant="wide"') > 0
        changed = re.sub(r'(<svg id="[^"]+-narrow" data-variant="narrow".*?<text[^>]*>)(\d[^<]*)<',
                         r'\g<1>9\g<2><', original, count=1, flags=re.S)
        reject(changed, r'^CHARTS checked=\d+ mismatched=[1-9]', 'chart:')
        changed = re.sub(r'<svg id="[^"]+-narrow" data-variant="narrow".*?</svg>', '', original, count=1, flags=re.S)
        reject(changed, r'^CHART-LINT ok=\d+ bad=[1-9]', 'chart-lint')
        changed = re.sub(r'(<svg id="[^"]+-narrow" data-variant="narrow".*?<text[^>]*?) x="[^"]+"',
                         r'\g<1> x="9999"', original, count=1, flags=re.S)
        reject(changed, r'^CHART-LINT ok=\d+ bad=[1-9]', 'chart-lint')
        page.write_text(original)

        # With no recorded hit, lord moves count as before-hit, never after-hit.
        no_hit_root = root / "no-hit"
        no_hit_root.mkdir()
        nh_league, nh_telemetry, nh_cdx = fixture(no_hit_root)
        for path in (nh_league / "cdx-h2h" / "logs").glob("*.jsonl"):
            entries = [json.loads(line) for line in path.read_text().splitlines()]
            for entry in entries:
                if entry.get("cmd") == "move":
                    entry["args"]["unit_ids"] = [entry["player"]]
                for field in ("seq", "prev", "mac"):
                    entry.pop(field, None)
            jsonl(path, signed(entries))
        for path in (nh_telemetry / "cdx-h2h").glob("*.gz"):
            with gzip.open(path, "rt") as f:
                tel = json.load(f)
            for _, units in tel["frames"]:
                for unit in units:
                    if unit[1] == "lord": unit[5] = 100
            with gzip.open(path, "wt") as f:
                json.dump(tel, f)
        no_hit = mvm_why.collect(argparse.Namespace(league_root=nh_league, telemetry_root=nh_telemetry, cdx_root=nh_cdx))
        for game in no_hit["games"]["v4"]:
            for model in ("sol", "luna"):
                assert game["facts"]["seats"][game["players"][model]]["lord_first_hit"] is None
                assert game["measures"][model]["lord_moves_before_hit"] == 1
                assert game["measures"][model]["lord_moves_after_hit"] == 0
        no_hit_page = mvm_why.render(no_hit)
        assert "including all moves in games with no hit" in no_hit_page.lower()

        # Mutate source telemetry and ensure rebuilding changes a recomputed value.
        match = "cdx-h2h-s1-sol-p1"
        path = telemetry / "cdx-h2h" / (match + ".telemetry.json.gz")
        with gzip.open(path, "rt") as f:
            tel = json.load(f)
        for tick, economy in tel["economy"]:
            if tick >= 4800:
                economy["1"]["gold"] += 400
        with gzip.open(path, "wt") as f:
            json.dump(tel, f)
        run("build", "--out", str(page))
        assert page.read_bytes() != first, "telemetry mutation did not change rebuilt page"
        assert payload()["v4.sol.gold_early.median"] == first_gold + 200
        assert "WHY-CHECK PASS" in run("check", "--page", str(page))

        # Per-seat published counts use both the end sample and the actual
        # initial filtered count, not a fixed keep baseline.
        stock_source = copy.deepcopy(source)
        game = stock_source["games"]["peace"][0]
        seat = game["players"]["sol"]
        rows = [list("." * 32) for _ in range(6)]
        rows[2][8] = str(seat)   # stockpile center, excluded
        rows[2][18] = str(seat)  # outside radius
        initial = ["".join(row) for row in rows]
        rows[2][24] = str(seat)  # another outside wall at end
        final_rows = ["".join(row) for row in rows]
        game["tel"]["terrain_layers"] = [[0, initial], [100, final_rows]]
        game["tel"]["buildings"] = [[0, [[1, "stockpile", seat, 8, 2, []]]]]
        stock_numbers, _ = mvm_why.extra_measures(stock_source)
        prefix = f"peace.seat.{game['row']['match_id']}.sol."
        assert stock_numbers[prefix + "wall_tiles_not_stockpile"] == 2
        assert stock_numbers[prefix + "wall_tiles_not_stockpile_above_initial"] == 1

        # Rank and ties are checked against explicitly constructed independent populations.
        ranked_source = copy.deepcopy(source)
        originals = ranked_source["games"]["v4"]
        expanded = []
        for i, (pop, draw) in enumerate(((50, True), (40, False), (40, True), (10, False))):
            game = copy.deepcopy(originals[i % 2])
            game["row"]["match_id"] = f"cutoff-match-{i}"
            game["row"]["winner"] = None if draw else game["players"]["sol"]
            game["snapshots"]["luna"]["early"]["population"] = pop
            expanded.append(game)
        ranked_source["games"]["v4"] = expanded
        ranked_numbers = mvm_why.aggregate(ranked_source)
        assert ranked_numbers["v4.draw_population_cutoff_rank"] == 2
        assert ranked_numbers["v4.draw_population_cutoff"] == 40
        assert ranked_numbers["v4.draws_among_largest_luna_populations"] == 2
        assert ranked_source["draw_population_cutoff_matches"] == ["cutoff-match-1", "cutoff-match-2"]
        # A draw below the top two must make the declared context fail.
        ranked_source["games"]["v4"][2]["snapshots"]["luna"]["early"]["population"] = 20
        ranked_source["numbers"] = mvm_why.aggregate(ranked_source)
        ranked_source["numbers"].update(mvm_why.extra_measures(ranked_source)[0])
        ranked_page = mvm_why.render(ranked_source)
        assert '<p data-context-verdict>Does not hold. ' in ranked_page

        # Exercise both scope statements using independent near-empty frame counts.
        near = copy.deepcopy(source)
        near["games"]["v4"][0]["tel"]["frames"][0][1][:] = [[1, "lord", 1, 6, 6, 100]]
        near["numbers"] = mvm_why.aggregate(near)
        near["numbers"].update(mvm_why.extra_measures(near)[0])
        assert near["numbers"]["limit.near_empty_files"] == 1
        assert near["numbers"]["limit.near_empty_frames"] == 1
        near_page = mvm_why.render(near)
        assert "near-empty frame each" in near_page
        near["games"]["v4"][0]["tel"]["frames"][1][1][:] = [[1, "lord", 1, 6, 6, 100]]
        near["numbers"] = mvm_why.aggregate(near)
        near["numbers"].update(mvm_why.extra_measures(near)[0])
        assert near["numbers"]["limit.near_empty_files"] == 1
        assert near["numbers"]["limit.near_empty_frames"] == 2
        near_page = mvm_why.render(near)
        assert "near-empty frames in total" in near_page
        assert "near-empty frame each" not in near_page

        # Count simultaneous attacks separately from Luna's strictly earlier attacks.
        attack_source = copy.deepcopy(source)
        for game, pair in zip(attack_source["games"]["v4"], ((100, 100), (200, 100))):
            for model, tick in zip(("sol", "luna"), pair):
                game["facts"]["seats"][game["players"][model]]["first_attack_order"] = tick
        attack_numbers = mvm_why.aggregate(attack_source)
        assert attack_numbers["v4.attacks_same_tick"] == 1
        assert attack_numbers["v4.luna_attacks_first"] == 1

        # One missing early sample must not remain in the percentage denominator.
        partial = copy.deepcopy(source)
        partial["games"]["v4"][0]["snapshots"]["luna"]["early"] = None
        partial_numbers = mvm_why.aggregate(partial)
        assert partial_numbers["v4.luna.early_samples"] == 1
        assert partial_numbers["v4.games"] == 2

        # Different arrival times and game end ticks exercise the full range,
        # not merely the first arrival's remaining time.
        arrival_source = copy.deepcopy(source)
        peace_games = arrival_source["games"]["peace"]
        for game, arrivals in zip(peace_games, ((1000, 2500), (4000, None))):
            for model, arrival in zip(("sol", "luna"), arrivals):
                game["facts"]["seats"][game["players"][model]]["arrived_at_enemy_keep"] = arrival
        arrival_numbers, _ = mvm_why.extra_measures(arrival_source)
        assert arrival_numbers["peace.ticks_after_arrival.min"] == 2000
        assert arrival_numbers["peace.ticks_after_arrival.max"] == 5000

        # Every peace game with an arrival supplies its own earliest-arrival
        # moment, including when Luna arrives first or only one seat arrives.
        # The globally earliest arrival is not necessarily the strongest game.
        ranked_arrivals = copy.deepcopy(source)
        originals = ranked_arrivals["games"]["peace"]
        games = []
        cases = ((100, 500, 1000), (None, 300, 6000),
                 (2500, 2000, 6000), (None, None, 6000))
        for i, (sol_arrival, luna_arrival, end) in enumerate(cases):
            game = copy.deepcopy(originals[i % 2])
            game["row"]["match_id"] = f"arrival-match-{i}"
            game["row"]["ticks"] = end
            for model, arrival in (("sol", sol_arrival), ("luna", luna_arrival)):
                game["facts"]["seats"][game["players"][model]]["arrived_at_enemy_keep"] = arrival
            games.append(game)
        ranked_arrivals["games"]["peace"] = games
        expected = {("arrival-match-0", 100), ("arrival-match-1", 300), ("arrival-match-2", 2000)}
        assert mvm_why.required_links(ranked_arrivals, "peace", "3") == expected
        assert ("arrival-match-0", 100) in expected  # globally earliest arrival
        assert mvm_why.moment_labels(ranked_arrivals, "peace", "3", "arrival-match-1", 300).startswith("Luna arrival")
        ranked_arrivals["numbers"] = mvm_why.aggregate(ranked_arrivals)
        extra, ranked_arrivals["status"] = mvm_why.extra_measures(ranked_arrivals)
        ranked_arrivals["numbers"].update(extra)
        ranked_arrivals["all_numbers"] = dict(ranked_arrivals["numbers"])
        ranked_html = mvm_why.render(ranked_arrivals)
        section = re.search(r'<section data-question="peace">.*?</section>', ranked_html, re.S).group()
        reason = re.search(r'<article data-reason="3">.*?</article>', section, re.S).group()
        strongest = reason.split('<p>Strongest examples</p><ul>', 1)[1].split('</ul>', 1)[0]
        assert strongest.index('arrival-match-1') < strongest.index('arrival-match-2') < strongest.index('arrival-match-0')
        for match, tick in expected:
            assert f'reports/{match}.html#t={tick}' in reason

        # Missing gate geometry cannot be reported as an assessed verdict, even
        # if a different seat has an established ring or enclosure discrepancy.
        from unittest.mock import patch
        import contextlib
        import io
        for known_ring in (False, True):
            uncertain = copy.deepcopy(source)
            calls = iter((None, known_ring, False, False))
            with patch.object(mvm_why, "ordered_ring", side_effect=lambda *_: next(calls)):
                extra, uncertain["status"] = mvm_why.extra_measures(uncertain)
            uncertain["numbers"].update(extra)
            uncertain["all_numbers"] = dict(uncertain["numbers"])
            assert uncertain["status"]["peace", "4"].startswith("Not fully assessed")
            verdict, explanation = mvm_why.reason_verdict(uncertain, "peace", "4")
            assert verdict == "Not assessed" and "geometry" in explanation.lower()
            uncertain_html = mvm_why.render(uncertain)
            section = re.search(r'<section data-question="peace">.*?</section>', uncertain_html, re.S).group()
            reason = re.search(r'<article data-reason="4">.*?</article>', section, re.S).group()
            assert re.search(r'<p data-verdict>Not assessed:.*geometry', reason, re.I | re.S)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                accepted = mvm_why.check_page(page, uncertain, uncertain_html)
            assert not accepted and re.search(r'^VERDICTS [0-7]/8$', output.getvalue(), re.M), output.getvalue()

        # Exercise verdict comparisons independently of generated HTML.
        import argparse
        import copy
        import mvm_why
        source = mvm_why.collect(argparse.Namespace(league_root=league, telemetry_root=telemetry, cdx_root=cdx))
        varied = copy.deepcopy(source)
        for game in varied["games"]["v4"]:
            for model in ("sol", "luna"):
                game["measures"][model]["recruit_gold"] = 0
            sol_fact = game["facts"]["seats"][game["players"]["sol"]]
            luna_fact = game["facts"]["seats"][game["players"]["luna"]]
            sol_fact["army_peak"], luna_fact["army_peak"] = 10, 5
            sol_fact["arrived_at_enemy_keep"], luna_fact["arrived_at_enemy_keep"] = 100, None
            sol_fact["soldiers_lost"], luna_fact["soldiers_lost"] = 1, 221
            sol_fact["lost_at"]["home"], luna_fact["lost_at"]["home"] = 1, 2
        measures, verdicts = mvm_why.extra_measures(varied)
        assert measures["v4.sol.home_loss_percent"] == 100.0
        assert measures["v4.luna.home_loss_percent"] == 0.9
        assert verdicts["v4", "1"].startswith("Not falsified"), verdicts
        assert verdicts["v4", "2"].startswith("Falsified"), verdicts
        for game in varied["games"]["v4"]:
            sol_fact = game["facts"]["seats"][game["players"]["sol"]]
            luna_fact = game["facts"]["seats"][game["players"]["luna"]]
            sol_fact["soldiers_lost"], luna_fact["soldiers_lost"] = 221, 2
            sol_fact["lost_at"]["home"], luna_fact["lost_at"]["home"] = 1, 1
        _, verdicts = mvm_why.extra_measures(varied)
        assert verdicts["v4", "2"].startswith("Not falsified"), verdicts

        # No eligible typical game must not crash source collection.
        results = league / "cdx-h2h" / "results.jsonl"
        rows = [json.loads(line) for line in results.read_text().splitlines()]
        for row in rows:
            row["winner"] = None
        jsonl(results, rows)
        for path in (league / "cdx-peace" / "logs").glob("*.jsonl"):
            entries = [json.loads(line) for line in path.read_text().splitlines()]
            entries = [dict(e) for e in entries if not (e.get("kind") == "command" and e.get("cmd") == "attack")]
            for entry in entries:
                for field in ("seq", "prev", "mac"):
                    entry.pop(field, None)
            jsonl(path, signed(entries))
        data = mvm_why.collect(argparse.Namespace(league_root=league, telemetry_root=telemetry, cdx_root=cdx))
        assert data["picks"]["v4"] is None and data["picks"]["peace"] is None
    # Exercise the declared 18-game / 6-game run shape, not just the small
    # two-game fixture above. All source data here remains synthetic.
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        league, telemetry, cdx = fixture(root, extra_seeds=8, peace_extra_seeds=2)
        args = argparse.Namespace(league_root=league, telemetry_root=telemetry, cdx_root=cdx)
        data = mvm_why.collect(args)
        assert len(data['games']['v4']) == 18 and len(data['games']['peace']) == 6
        gap_data = copy.deepcopy(data)
        for game in gap_data['games']['v4']:
            seat = game['players']['luna']
            turns = sorted((t for t in game['states'] if t['player'] == seat), key=lambda t: t['turn'])
            for turn, tick in zip(turns, (0, 25, 50, 150, 175)):
                turn['saw']['state']['tick'] = tick
        gap_numbers = mvm_why.turn_numbers(gap_data)
        assert gap_numbers['turn.v4.luna.gap25.count'] == 54
        assert gap_numbers['turn.v4.luna.gap25.total'] == 72
        assert gap_numbers['turn.v4.luna.gap25.percent'] == 75
        page = mvm_why.render(data)
        assert 'The claim is that the draws had Luna’s largest populations' in page
        assert 'enemy-keep count minus half' in page
        assert 'minimum and maximum margins' in page
        for run in ('v4', 'peace'):
            for model in ('sol', 'luna'):
                games = data['games'][run]
                count = sum(sum(g['measures'][model]['recruits'].values()) for g in games)
                gold = sum(g['measures'][model]['recruit_gold'] for g in games)
                expected = round(gold / count, 2) if count else 'not observed'
                assert data['all_numbers'][f'{run}.{model}.recruit_gold_per_unit'] == expected
        parser = mvm_why._WhyParser(); parser.feed(page)
        reasons = [n for n in mvm_why._why_walk(parser.root) if n.attrs.get('data-question') == 'v4']
        reason = next(n for n in mvm_why._why_walk(reasons[0]) if n.attrs.get('data-reason') == '1')
        verdict = next(n.text() for n in mvm_why._why_walk(reason) if 'data-verdict' in n.attrs)
        assert len(re.findall(r"[\w]+(?:[’'-][\w]+)*", verdict)) <= 40, verdict
    print("MVM-WHY-CHECK PASS")


def check_chart_lint():
    import mvm_why
    def lint(body):
        parser = mvm_why._WhyParser()
        parser.feed('<svg viewBox="0 0 100 100">' + body + '</svg>')
        return mvm_why.chart_lint(next(n for n in mvm_why._why_walk(parser.root) if n.tag == 'svg'))
    assert not lint('<text x="10" y="20">1.234</text>')
    for value in ('1000', '-1000', '12.0', '-1234.0'):
        assert 'numeric label is not formatted' in lint(f'<text x="0" y="20">{value}</text>')
    for value in ('1,000', '-1,000', '12', '-1,234', '1.25'):
        assert not lint(f'<text x="0" y="20">{value}</text>')
    assert mvm_why.chart_number_text('v4 median: -1234.0 ticks') == 'v4 median: -1,234 ticks'
    timing_spec = {'id': 'timing-test', 'kind': 'reason-2.3', 'reason': '3', 'title': 'Timing',
                   'columns': ['Game', 'Model', 'Attack', 'Arrival', 'Left'],
                   'rows': [['g', 'sol', 100, 200, 300], ['h', 'luna', 100, 200, 300]], 'median': 1234.0}
    parser = mvm_why._WhyParser(); parser.feed(mvm_why.render_reason2_chart(timing_spec))
    svgs = [n for n in mvm_why._why_walk(parser.root) if n.tag == 'svg']
    assert [n.attrs.get('data-variant') for n in svgs] == ['wide', 'narrow']
    for svg in svgs:
        texts = [n for n in mvm_why._why_walk(svg) if n.tag == 'text']
        median_label = next(n for n in texts if n.text().startswith('v4 median:'))
        assert median_label.text() == 'v4 median: 1,234 ticks'
        assert float(median_label.attrs['y']) > max(float(n.attrs['y']) for n in texts if n.text() in ('Sol', 'Luna'))
    assert 'label exceeds three decimal places' in lint('<text x="10" y="20">1.2345</text>')
    for body in ('<rect x="90" y="10" width="11" height="3"/>',
                 '<circle cx="99" cy="20" r="2"/>', '<path d="M10 10H101"/>',
                 '<polyline points="0,0 101,10"/>', '<polygon points="0,0 10,101"/>',
                 '<polyline points="1,2 3"/>',
                 '<text x="101" y="20">bar label</text>',
                 '<text x="99" y="20">bar label</text>',
                 '<text x="98" y="20" text-anchor="middle">100</text>'):
        assert lint(body), body
    assert not lint('<path d="M10 10h80v20l-10 0Z"/><text x="100" y="90" text-anchor="end">100</text>')
    loss_spec = {"id": "loss", "kind": "reason-2.2", "reason": "2", "title": "Losses",
                 "columns": ["Model", "Home", "Field", "Enemy keep"],
                 "rows": [["sol", 0, 2, 0], ["luna", 0, 0, 0]], "health": []}
    loss_chart = mvm_why.render_reason2_chart(loss_spec)
    parser = mvm_why._WhyParser(); parser.feed(loss_chart)
    for svg in (n for n in mvm_why._why_walk(parser.root) if n.tag == 'svg'):
        rects = [n for n in mvm_why._why_walk(svg) if n.tag == 'rect']
        assert len(rects) == 1 and float(rects[0].attrs['width']) > 0
    time_spec = {"id": "sample", "kind": "time", "model": "sol", "metric": "gold", "run": "v4",
                 "series": [{"match": "one", "points": [[0, 1], [14400, 1]]}],
                 "summary": [[0, 4, 1, 1, 1], [200, 3, 1, 1, 1], [4800, 2, 1, 1, 1], [14400, 0, None, None, None]]}
    chart = mvm_why.render_chart(time_spec)
    assert 'Late in v4 only the longer games remain.' in chart
    peace_chart = mvm_why.render_chart({**time_spec, 'run': 'peace'})
    assert 'Late in v4 only the longer games remain.' not in peace_chart
    parser = mvm_why._WhyParser(); parser.feed(chart)
    wide, narrow = [n for n in mvm_why._why_walk(parser.root) if n.tag == 'svg']
    def strip(svg):
        return [n for n in mvm_why._why_walk(svg) if n.tag == 'rect' and any(c.tag == 'title' for c in n.children if not isinstance(c, str))]
    assert len(strip(wide)) == len(strip(narrow)) == len(time_spec['summary'])
    assert [round(float(n.attrs['x']) + 1, 2) for n in strip(wide)] == [55, 63.89, 268.33, 695]
    assert [round(float(n.attrs['x']) + 1, 2) for n in strip(narrow)] == [56, 60.08, 154, 350]
    map_spec = {"id": "map-test", "kind": "map", "width": 4, "height": 2, "terrain": [".AA.", ".BB."],
                "keeps": [], "marks": [], "run": "v4", "seat": 1}
    chart = mvm_why.render_chart(map_spec)
    parser = mvm_why._WhyParser(); parser.feed(chart)
    for svg in (n for n in mvm_why._why_walk(parser.root) if n.tag == 'svg'):
        rects = [n for n in mvm_why._why_walk(svg) if n.tag == 'rect']
        assert len(rects) == 3 and rects[1].attrs['fill'] != rects[2].attrs['fill']
        assert all('stroke-dasharray' not in n.attrs for n in rects)



if __name__ == "__main__":
    check_chart_lint()
    main()
