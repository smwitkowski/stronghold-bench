Opus review of the parity environment (2026-11-01, read-only, after round p1). Summary of its findings.

Must-fix:
1. Events from charged ticks never reached advance(): it returned only events logged during the advance itself.
2. "Not in view" errors gave off-screen tiles: attack([], id) revealed any unit's tile (the enemy lord's included), and
   move([own_id]) the tiles of your own off-screen soldiers.
3. Recruit refusals stated the idle-peasant count with the keep off screen.
4. "Oracle" is a weak reference: agents beat it 2.4x. Rename it; add a strong reference (replay the best agent log).
5. Ablations (camera only, cost only) are needed to say what the drop measures.
6. 5 or more trials per model; count invalid trials as failures, or rerun them.

Should-fix: map() names enemy building types; visibility by top-left tile only; find_sites region vs build's view set;
health bar from the highest hp seen; no control groups; charge per queued game command and make reads cheaper; replay
double-charges; 20 ticks unjustified (measure ticks/s at normal speed).

Other notes: the food task barely tests the camera, since the town mostly fits one view. Check the skirmish score parts:
tax gold counts as well as kills and razed buildings. The 5/5 identical bot runs show determinism, not variance.

Done after the review:
- 1 (event cursor), 2 and 3 (refusals name nothing off screen), map() names own buildings only.
- Visibility by any tile of a building; one view shape for find_sites and build; camera tile math limited to map tiles
  (the Astra review found the edge bug); health bar from the highest hp seen per unit type, at least 10 while alive.
- select() for orders across a pan.
- Costs per action: 10 ticks to look, 20 per command, +2 per extra item.
- Replay: look and select are logged, and BENCH_NO_CHARGE replays the logged charges (checked: same result).
- Food bots' camera scans fixed.

Not done: a strong reference, ablations, measuring normal game speed.
