# G6 findings: allies and information panels

Crusader 1.41 HD (exe sha256 3bb0a8c1…). Recorded on trail-3 (save bench-trail3-v1: player 1 us, player 2 Lionheart
ally, players 3 Scorpion and 4 Jackal enemies). Screens at 1024x768. Plan: docs/sdk-parity-plan.md P7/P8, R19-R20.

## G6 ally spike

Bottom panel (build menu showing): horn icon (566,748) = "Talk to Allies" (modal), crown (601,748) = Order of Merit
("Greatest Lord" modal). Allies modal, one row per ally: name, "No Goods Requested" / the request, "No Orders" / the
order, and three buttons: Set Orders scroll (525,412), Send Goods green arrow (628,405), Request Goods "?" (740,405).
Every ally command is GCT 113 `GCT_SEND_PLAYER_TO_PLAYER_REQUEST` (p0 short = kind), executed by 0x486140, which jumps on
p0 (table 0x486304). No RNG is used by any of them.

### Set Orders (UI 0x4B1410, executor 0x4AD2F0)
- Modal: cancel orders scroll (185,325), "defend my castle" own shield (275,325), then one portrait per enemy lord
  (373,325), (463,325), ... (target table 0xdf4250 / 0xdf424c[button]).
- UI queues `(113, 0, target, ally, me, button)`: button 1..6 = attack the enemy in that portrait (target = its player),
  10 = cancel (target 0), 11 = defend (target 0). Recorded live: attack the Scorpion = `(113, 0, 3, 2, 1, 1, 0)` at
  0x4B149C.
- Executor (a1 target, a2 ally, a3 commander, a4 button): 10 clears the ally's order. 11 = defend, other = attack a1.
  For an AI ally it asks 0x4D3850 (defend) / 0x4D38C0 (attack) on the personality table 0x23FC8E8:
  - "busy" if 0x115F618[ally] != 0 (speech 0x1A / 0x18), refuse;
  - strength 0x115EEE8[ally] (attack: minus 0x115E9A0[ally]) below personality field (char-1)*0x2A4 + 0x1FC: refuse
    (speech 0x1B / 0x19);
  - else accept (speech 0x20 / 0x21), and for attack re-plan the AI (0x4D45E0).
  On accept the ally's record holds the order: 0x115F644[ally] = 1 attack / 2 defend (0 none), 0x115F648[ally] =
  target player, 0x115F6DC[ally] = commander (all `[player*0x39F4]`). A refusal writes nothing. The AI tick
  (0x4D46DA..0x4D4742) clears the order when the commander or target is gone (0x5377F0).
- Live: Richard at the start of trail-3 refused an attack on the Scorpion: "I have more important plans my lord. I
  leave this honor to you." (speech shown in the bottom panel with his portrait).

### Send Goods (UI 0x4B14C0 buttons, executor 0x4ADDD0)
- Modal: 21 good icons (wood ... armour, gold), amount buttons 5/10/25/100/500 (they ADD to the amount), thumbs up
  (680,452) sends, thumbs down (728,452) cancels. Good buttons map to resource ids (gold button 0x15 -> 15).
- UI check before queuing: gold: our gold 0x115C304[me] >= amount else nothing; goods: our stock
  0x115C2C8[(me*0xE7D + good)*4] >= amount else nothing; the amount is clamped to the ally's free room 0x40C1F0(ally,
  good); room -1 = no store for that good, nothing queued (message by lord type).
- UI queues `(113, 2, ally, good, amount, me)`. Executor: instant transfer (no carriers): 0x41C310 adds to the ally,
  0x41BD70 removes from us (gold directly on 0x115C304). Clears a matching pending request.

### Request Goods (UI 0x4B14C0 with modal 0x7B, executor 0x4AD7C0)
- Same modal layout. UI asks our room 0x40C1F0(me, good) first (no store / no room: nothing queued, message), then the
  ally's willingness 0x4D0520(ally, good, amount) (thiscall 0x23FC8E8): gold always no; otherwise stock[ally][good] >=
  amount + the personality's reserve. On no it plays the ally's refusal (0x4D0B70, speech 0x1C) and queues NOTHING.
- On yes UI queues `(113, 1, ally, good, amount, me)`. Executor for an AI ally: instant transfer ally -> us
  (speech 0x1D); gold does nothing.

### Answer an ally's request (UI 0x4B12D0, executors 0x4AD110 / 0x4AD1E0 / 0x4AE010)
- Buttons 110/111 queue `(113, 4|5, ally, -, -, me)` = accept / deny an ORDER the ally (a human ally) sent us; both
  clear 0x115F644[ally] and 0x115F618[me]. Button 102 in the send-goods modal opened on a pending request queues
  `(113, 3, ally, -, -, me)`: 0x4AE010 only clears the request slot (no goods move).
- A pending goods request: word 0x115F61C[(P*0x1CFA + R)*2] = good + 1 (0 = "No Goods Requested"), word 0x115F630[...]
  = amount; P the player asked, R the requester. The Allies panel draws these (0x4ACA98, 0x4ACCF5, 0x4ACD4E) and the
  order (0x4ACDC4..0x4ACE50).
- An AI ally's requests are created by the AI itself (writer not yet read); answers 4/5 are for orders from a human
  ally, which trail-3 does not have.

### Information panels (scribe book (900,710), crown)
- Scribe overview panel 71 with page buttons: Popularity (454,647) panel 72, Army (584,647) 76, Fear Factor (454,680)
  73, Stores (584,680) 77, Population (454,713) 74, Weapons (584,713) 78, Food (454,746) 75, Religion (584,746) 79.
  Opening pages queues no command (only the click-away deselect 15).
- Popularity page: Food, Tax, Crowding, Fear Factor, Religion, Ale coverage, "In the coming month" total. Live: player
  1 +0x2160 = -200 drawn "Food -8", +0x215C = 25 drawn "Tax +1", total -7.
- Fear Factor page: good things, bad things, popularity effect, effect on population, efficiency %. Religion: total
  priests, blessed people %, popularity effect, next level. Army: count per unit type, fear bonus line. Food: meat,
  cheese, bread, apples in the granary. Population: graph only. Stores/Weapons: stock counts.
- Order of Merit modal: per lord name, gold, troops (live at start: Lionheart 9946/12, Jackal 9462/18, Scorpion
  9968/17, us 10000/12).

## Live checks

### REPORT (scribe Popularity page vs `report("popularity")`)
The page's draw function (0x43E6C0, panel 72; table 0x449994 indexed by panel id - 1) recomputes every line from raw
player state and draws it with 0x433C20 as trunc(v*4/100) = v/25 toward zero; the "coming month" line is the raw sum
drawn the same way. `report` mirrors it (food from rations +0x218C and variety +0x20A8, tax table by level +0x2188,
crowding by +0x80, fear 25*level +0x2134, religion by blessed % +0x240 plus +0x28C/+0x290 bonuses, ale via the game's own
0x458E20 coverage %, optional event shorts +0x2310..+0x231A and the +0x2228 flag line). The stored weekly factor fields
(+0x2110..+0x2164) are NOT what the page draws: they can lag a week (crowding moment below: stored food 0, drawn +1).

`real_smoke.py report` on the econ save at sdk_level 6, each moment just after a week edge, the page opened with real
clicks and held (screenshots `/root/g6-report-<moment>.png` on crusader-bench; copies in the goal's shots folder,
cropped `rp-<moment>.png`). Columns: Food, Tax, Crowding, Fear, Religion, Ale, coming month.

| moment | change made | SDK report | screen (read from the PNG) | equal |
|---|---|---|---|---|
| start | none | 0, +1, 0, 0, 0, 0; +1 | 0, +1, 0, 0, 0, 0; +1 | yes |
| crowding | all but one hovel demolished | +1, +1, -10, 0, 0, 0; -8 | +1, +1, -10, 0, 0, 0; -8 | yes |
| tax | set_tax(5) | +1, -12, -10, 0, 0, 0; -21 | +1, -12, -10, 0, 0, 0; -21 | yes |
| food | set_rations("none") | -8, -12, -10, 0, 0, 0; -30 | -8, -12, -10, 0, 0, 0; -30 | yes |

### MERIT (Order of Merit vs `report("merit")`)
The crown's modal (draw 0x4AE0F0) prints per active lord (byte 0x1A27056 + player) his treasury max(0, record +0x50C)
and troops (record +0x53C), raw; rows ranked by the game's score (0x44A830) - the SDK lists them by player.
`real_smoke.py merit` on trail-3 (sdk_level 6): troops equal an independent count of each player's live soldiers in the
unit array, and gold his treasury, at two moments (MERIT PASS). Screens `/root/g6-merit-start.png` and
`/root/g6-merit-month3.png`:

| moment | SDK (player: gold/troops) | screen | equal |
|---|---|---|---|
| start (tick ~300) | 1: 9840/12, 2: 9840/12, 3: 9840/12, 4: 9840/12 | every row 9840 / 12 | yes (G7: the verifier's run read 9850 on screen and in the SDK; the start moment depends on real-time clicks, so its gold varies by run) |
| month+3 | 1: 10000/12, 2: 9940/26, 3: 6530/44, 4: 8131/47 | Lionheart 9940/26, Jackal 8131/47, Scorpion 6530/44, Lord Crusader 10000/12 | yes |

### BUILDING-INFO (building panels vs `building_info(id)`)
Panel per own building type: picker 0x463310 (table 0x463990 -> 0x463864); draw functions from table 0x449994. Only
gatehouses (36) and towers (46) draw a health bar ("cur/max", 0x43E350, building +0x120/+0x122). Granary (0x43B3B0)
prints the TOWN's food: units +0x209C, months supply +0x2190 (-1: none), food types eaten +0x20A8, rations +0x18
(player record offsets). Hovel (0x43BD60): a fixed text with 8. Keep (0x43A9F0): peasants +0x2180, tax +0x14.
Workshops (fletcher, blacksmith, poleturner; 0x439440): two status lines from building +0x2A2/+0x2A4 (states 17-22 ->
text group 0x21 ids 5-10). Every building panel uses the shared widget list at 0x5FA5A8, including widget 0x5FA968
(callback 0x4476B0). The callback draws no worker line for panel id 70, when building +0x1AE and +0x1B0 are both zero,
when +0x1AC is nonpositive, or for types 0x24..0x26 and 0x28..0x2C. `building_info` does not use the current UI panel id,
because it can inspect a different building; the target building's panel-70 mapping remains unverified. Otherwise the
callback branches on building +0x2D0, +0x2C7, +0x1B0/+0x1AE and the workers' types, else (its default case, byte
table 0x447A0C) "Worker:" (group 0x12 id 0xA) plus the activity: the game's classifier 0x537F60(unit, &good) -> text
group 0x56 id = code (codes 6/9/10 add the good's name, group 2). `building_info` fetches every string through the
game's own text function 0x46A050 (thiscall 0x2157578), so it prints the panel's words. Not mirrored: the widget's
cases 0..3 (other building families) and the workshop product-icon branch; those return no status line.

Barracks and mercenary posts have no workers, so their worker widget draws no line when +0x1AE and +0x1B0 are zero.
The same rule applies to other buildings rather than a list of building kinds. The `mvm-building-info` smoke checks
recruitment and worker-line behavior; it has not yet been run live for this change.

`real_smoke.py building-info` (econ save, sdk_level 6) BUILDING-INFO PASS; screens `/root/g6-binfo-<kind>.png`:

| building | SDK | screen | equal |
|---|---|---|---|
| woodcutter (producer) | worker "Worker: Chopping a tree" | "Worker: / Chopping a tree" | yes |
| apple orchard (producer) | worker "Worker: Waiting" | "Worker: / Waiting" | yes |
| granary (non-producer) | food_units 28, months_supply 5, food_types_eaten 2, rations normal | "28 units of food. 5 months supply. 2 food types eaten." "Full rations" | yes |
| hovel | houses 8 | "Provides space for 8 peasants." | yes |

### ALLY-GOODS (`ally_send_goods`, `ally_request_goods`, `ally_answer`, `state()["allies"]["panel"]`)
`real_smoke.py ally-goods` (trail-3, six arms on one seed) ALLY-GOODS PASS: 25 wood sent = ours -25, his +25 against
the no-command arm; a request of 10 wood (after a 100-wood gift, against the gift alone) = ours +10, his -10; 5 gold
asked is refused at once (0x4D0520 never gives gold); a request of his (written into the panel's slot as setup: an AI
ally made none in 24 months of trail-3) shows as `{"good": "wood", "qty": 5}`; accepting sends it and clears it,
refusing clears it and moves nothing; answering with no request is refused. The panel entry has exactly the Allies
panel's fields (player, request, order).

### ALLY-ATTACK (`ally_order`) - the order works, the AI never marches
UI taps (attack, defend, cancel) equal the SDK's tuples. The game's answer is deterministic (no RNG): Richard refuses
until his army reaches his threshold (strength 0x115EEE8 - 0x115E9A0 >= 10, about month 9 on trail-3), then agrees and
the panel shows the order. What an accepted attack order changes (static read + probe tools/probes/g6_aistate.py):
it bypasses the AI's "ready to attack" gate (0x4CDCF0 returns at 0x4CDD19) and copies the target into the AI's own
target slot 0x115E9D0: ordered on the Jackal, his slot switches 3 -> 4 and his attack machine (0x115E99C) enters state
2 at once (tick 7472, vs 8272 without the order, still aimed at the Scorpion). Then, in BOTH arms, the machine stays in
state 2 ("gather the army": 0x4CEC80 waits for a personality share of his units to stand near the staging site) for
the whole window and never reaches the march states 3/4. Live approaches, none showing a march toward the ordered
target or damage it alone causes:
1. order on the Scorpion at month 9, 6 months: centroid of all 78 soldiers unchanged (151 -> 141 tiles both arms).
2. same, 8 months, soldiers within 40 tiles of the keep and building damage: 0 near in both arms; damage 40 vs 95.
3. orders on the Jackal, the Scorpion and none, 15 months, soldiers away from home: never closer than ~110 tiles
   to any keep; Jackal untouched in every arm.
4. 5000 gold sent to him first, then the order asked monthly until he agreed (month 9), 18 months: same.
Bar (user decision 2026-11-08): the game's answer is recorded and returned, and once he agrees his AI target
switches to the ordered enemy and his attack routine starts earlier than without the order, on the same seed; the
march is game behaviour, not an SDK gap. `real_smoke.py ally-attack` -> ALLY-ATTACK PASS (agreed; target 3 -> 4;
routine from tick 7472 vs 8272 without the order).

## Open (after G6)
- On trail-3 the ally AI never marches (it stalls gathering its army, ordered or not), so an ally attack's damage is
  unmeasured; ALLY-ATTACK checks the order's effect on the AI instead (user decision 2026-11-08).
- `building_info` mirrors the Worker widget's default case and the workshop lines; the widget's cases 0..3 (other
  building families) and the workshop product icon are not mirrored (no line returned).
- An AI ally's own goods requests: none seen in 24 months; the answer path was checked on a written request.
