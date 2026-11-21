# R11 declaration: Terra vs Sol on std-v2 (run `r11-ts`)

Declared before play, 2026-11-21. This file is committed before the first R11 game and is not edited afterwards; any
deviation is disclosed in `docs/mvm-ratings.md` (section R11), not here. Brief: `docs/mvm-roadmap.md`, "R11 brief:
mvm-terra-sol". R10's 12 pilot games are exploratory and are not pooled into this test.

## Code, image and scenario

- Code: aad4cb9 (branch `mvm-terra-sol`). Against R10's declared code cc6b071 it adds only the audit and report tools
  (`tools/mvm_r11_audit.py`, `tools/mvm_r11_report.py`, `tools/mvm_r11_check.py`), the R11 schedules and this file;
  no file under `bridge/`, and none of `tools/mvm_bots.py`, `tools/mvm_llm_bot.py`, `tools/codex_relay.py`,
  `tools/mvm_league.py` differs from cc6b071 (`tools/mvm_r11_check.py` asserts it). Every result row records
  `git_sha` aad4cb9.
- Image `crusader-base:r9` (5ee7a03fa2ac), as R10.
- Scenario `mvm-ltn-std-v2`, frozen in R10 and unchanged: 3,000 starting gold, 4,800 peace ticks, 24,000-tick cap,
  wall interface v2, model economy view 2, the neutral task line and the camera note. A lord death decides first (both
  dead is a draw). At the cap with both lords alive, a lord-health lead of more than 5 percentage points of full health
  wins; 5 points or less is a draw. Seat reference version 138ccee83610 (the same as R10).

## Games

Run `r11-ts`, schedule `tools/schedules/r11-ts.json`: Sol (`llm:codex/gpt-6.1-sol`) vs Terra
(`llm:codex/gpt-6.1-terra`), seeds 4-11 (new; R10 used 1-3), each seed played twice with seats swapped: 16 games, 8
pairs. Match `r11-ts-s<seed>-sol-terra-a` has Sol in seat 1, `-b` has Terra in seat 1. Played on crusader-bench-pml in
two lanes, `r11-ts-a.json` (seeds 4-7) and `r11-ts-b.json` (seeds 8-11), each `--jobs 2`: at most 4 game containers
at once (the limit is 5, counting replays).

## Wrapper (models as Codex runs them)

All model calls go through `tools/codex_relay.py` on the Mac (ChatGPT subscription; $0 OpenRouter), reached through
a reverse SSH tunnel: codex-cli 0.160.0, no reasoning requested, `model_reasoning_effort = "medium"` from the Codex
config, relay `--jobs 4`, `CODEX_RELAY_TIMEOUT=280`; seat `MVM_LLM_HTTP_TIMEOUT=300`, `MVM_LLM_RETRIES=3`. Each usage row
records `cli_version`, `requested_model`, `requested_reasoning`, `config_reasoning`, `served_model` and
`served_reasoning` (missing values null). Relay limits: message roles are flattened into one prompt, temperature is not
forwarded, Codex adds its own agent prompt, at most `--jobs` calls run at once, each call times out after
`CODEX_RELAY_TIMEOUT` seconds, and a request body is capped at 2 MB. The seat rebuilds its context every turn and keeps
a memory note of at most 600 characters. Results are "the model as Codex runs it", not API behaviour.

## Primary endpoint and test

Terra's pair score for each seed: win 1, draw 0.5, loss 0, summed over the seed's two games (0-2). A pair above 1
favours Terra, below 1 favours Sol; a pair of exactly 1 is a tie and drops out. Exact two-sided sign test on the
non-tied pairs at alpha 0.05 (`tools/mvm_r2_analysis.py` `sign_test`, through `tools/mvm_r11_report.py`). Reported: the
8 pair scores, non-tied n, pairs for each model, p, and "separated: Terra", "separated: Sol" or "not separated". With
8 pairs, separation needs every non-tied pair in one direction and at least 6 non-tied pairs (6 of 6 p 0.031, 7 of 7
p 0.016, 8 of 8 p 0.008); 7 of 8 gives p 0.070 and is not separated.

## Reported separately (no test)

Lord kills, lord-health decisions and draws; wins by winner's seat and by model; and R10's checkpoint measures per side
at ticks 4,800, 14,400 and the end (population, economy and military buildings, military units, gold, wall tiles, keep
enclosed, refusals so far, first accepted attack, first damage taken), from `tools/mvm_r11_report.py` (which reuses
`tools/mvm_r10_report.py`). The R11 audit tool's per-side wall and attack order counts and camera-check refusals are
also reported for the 16 games.

## Stop, pause and re-run rules

- Stop at exactly 8 pairs (16 games), whatever the running result. No early stop, no extension.
- Pause (not stop) for an integrity failure (a log that does not verify, a REPLAY-DIFF, an error row, a mis-scored
  game) or more than 5% lost turns in a seat (`tools/mvm_h2h_analysis.py lost`).
- A game lost to infrastructure (error row, or a seat over 5% lost turns) is re-run on the same seed and seats; the
  re-run is disclosed and the report counts the superseding row (its ERRORS line lists the replaced rows).
- A Codex per-model 429 storm: wait and resume, no re-tuning. A Codex login or subscription failure pauses the run.
- Every counted game: `python3 tools/mvm_league.py verify --run r11-ts` (signed log verified) and a strict replay with
  telemetry printing REPLAY-SAME.

## Pre-play audit of R10's pilot (outcome)

Done before this declaration from R10's existing logs and traces (`tools/mvm_r11_audit.py --run r10-pilot`, on
crusader-bench-pml): `verify --run r10-pilot` LOGS VERIFIED 12; `INTEGRITY OK 12/12` (every result recomputed from
replay telemetry with the result engine matches results.jsonl); no refusal outside the known server reasons (3 were
the seat's own JSON argument-parse errors). No integrity defect, so play proceeds. On the seat skew (winner in seat 2
in 8 of 12): seat 1 always starts in the east (keep at 261,195) and seat 2 in the west (134,204); no seat-tied
difference shows in order timing (median first accepted attack tick 5,543 vs 5,614), camera-check refusals (3 in all,
all Luna's) or wall orders. 8 of 12 is consistent with chance (two-sided binomial p 0.39). The fixed start positions are
the only visible seat-tied factor; this test's side swap balances them by design.
