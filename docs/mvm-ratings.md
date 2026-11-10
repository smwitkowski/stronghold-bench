# MVM ratings and league

The league compares SDK policies in side-swapped pairs and also plays policies against built-in lords. Each game starts in a fresh container. Use isolated container names and the supervisor's live-game environment; do not run live commands on a shared or production container.

## Rating method

Ratings use Bradley–Terry win probabilities. A draw contributes half a win to each player. A weak prior keeps estimates finite even for undefeated players. The default anchor is `lord:rat`, fixed at 1000 Elo; a log-odds difference of ln(10) corresponds to 400 Elo. Bootstrap confidence intervals resample **units**, not individual games: a side-swapped pair is one unit, while a lord game is one unit. The reported 95% interval uses the 2.5th and 97.5th percentiles. Two players are reported as separated when their intervals do not overlap. Error rows are excluded and counted.

A lord only plays in seat 2 of its own save. Lord games are not side-swapped, so the seat advantage is part of the lord comparison and of the Rat anchor. These comparisons should not be interpreted as seat-neutral.

## Commands

Run from the repository root. The live `play` and `replay` commands require the game and isolated Docker resources. The default M2 schedule pairs each policy against every other policy in both seats for seeds 1 and 2, and plays each policy against Rat and Wolf for both seeds.

```sh
python3 tools/mvm_league.py play --schedule m2 --run example --jobs 2
python3 tools/mvm_league.py verify --run example
python3 tools/mvm_league.py replay --run example --pair UNIT_ID
python3 tools/mvm_league.py rate --results logs/mvm-league/example/results.jsonl --anchor lord:rat --resamples 2000 --seed 1
python3 tools/mvm_league.py league --dry-run --n 20 --weights 35,25,25,15 --seed 1
```

`play` resumes by skipping match IDs already in the results file. Keep the run's signing key private and retain it with the run for verification and replay. The sampler's default categories are self, snapshots, lords, and exploiters; empty categories are renormalized. Snapshot sampling favors opponents with lower current-policy win rates.

## How to add a model

Implement a policy class using the SDK seat interface and register it with the policy pool. It must submit legal commands and end each turn through the runner. Alternatively, connect an LLM runner as an SDK seat using its own player token; it must follow the same turn barrier and command limits. Do not share a seat token or signing key with the opponent.

## Results

Pending supervisor live runs. No ratings or live results are claimed here.
