# Scenario save fixtures

The `.sav` files in this directory are Stronghold Crusader save games. The bench loads them at the start of every match so each scenario begins from an identical, known state.

## Where they come from

- The maintainers made them with a licensed copy of Stronghold Crusader 1.41 (the build whose executable sha256 begins `3bb0a8c1`), by setting up a skirmish or map in the game's own menus and saving with the game's own save command.
- Each file is game state: map terrain, starting buildings, lords, units, stockpiles and AI settings, as written by the game. The maps are the game's built-in skirmish maps (for example *Inches Apart*, *Arnon River*, *Height Advantage* and *Love Thy Neighbour*).
- They contain no game executables, libraries, art, audio or other installation files, and they are useless without your own licensed copy of the game.
- Each `.sav` has a matching `.sav.sha256`. Every match's start record also logs the sha256 of the save it loaded (`save_sha256`), so a result can be traced to the exact file.

## Licensing

The MIT license in this repository covers the code. It does not cover these saves. Stronghold Crusader and its maps belong to FireFly Studios. The saves are included only so that results can be reproduced, and they are not covered by any grant beyond what the game's own license allows. If you are a rights holder and want them removed, open an issue.

## Which scenario uses which save

| Save | Scenarios (`bridge/scenarios/`) |
|---|---|
| `bench-skirmish-v1` | `cpu-rat`, `pvp-inches-apart` |
| `bench-skirmish-caliph-v1` | `cpu-caliph` |
| `bench-skirmish-pig-v1` | `cpu-pig` |
| `bench-skirmish-saladin-v1` | `cpu-saladin` |
| `bench-skirmish-saladin-arnon-v1` | `cpu-saladin-arnon` |
| `bench-skirmish-snake-v1` | `cpu-snake` |
| `bench-skirmish-wolf-v1` | `cpu-wolf` |
| `bench-skirmish-wolf-height-v1` | `cpu-wolf-height` |
| `bench-mvm-ltn-v1` | `pvp-ltn-lord-death`, `pvp-ltn-fast`, `pvp-ltn-std` |
