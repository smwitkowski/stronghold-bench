# Why R2's games drew (2026-11-14)

Scripts from two read-only analyses of run R2 (Haiku 5.5 vs GPT-6 Luna on `mvm-ltn-v4`, 46 games). They read a local
copy of the run (`logs/r2data/`: `r2-h2h/`, `r2-anchors/` with results, signed logs and traces, plus `telemetry/`;
override with `R2DATA=<dir>`; the directory may contain R2 or R2b run folders). Each prints a table to stdout. Findings are in `docs/mvm-ratings.md` ("Why R2 drew").

- `ranged_vs_melee.py`: after an `attack` order, ranged units close 3+ tiles in 1-3% of orders; after `move`, 12 tiles.
- `attacks.py`, `orders.py`, `dead_orders.py`: what attack orders target and how far the ordered soldiers stand.
- `damage.py`, `ranged_rate.py`, `lordhp.py`, `deaths.py`: lord damage by ranged vs melee, lord health over time.
- `notes.py`: Luna's notes by turn. `haiku_*.py`: Haiku's food buys (accepted with no granary, nothing delivered),
  economy, army, notes, and harness checks (truncated tool results, empty replies).
