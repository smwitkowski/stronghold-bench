# Private scenario saves

We no longer distribute Stronghold Crusader saves. Earlier commits contained the first nine saves in the table and remain in Git history. The repository's MIT license covers the code and grants no rights to the game, maps or saves. Offline tests need none of these files.

**Before updating an older checkout**, back up your private saves outside the repository. Git can remove previously tracked files when you pull the change. Restore your copies to `bridge/saves/` afterward. Git now ignores `*.sav`. The sync script still transfers local saves to the private host.

## Recreate and verify a start

1. Use a licensed copy of Stronghold Crusader HD 1.41. The SHA-256 of `Stronghold Crusader.exe` must be `3bb0a8c1e72331b3a30a5aa93ed94beca0081b476b04c1960e26d5b45387ac5a`. On Linux, run `sh scripts/check-game-files.sh "/path/to/game"` from the repository root.
2. In the skirmish menu, choose the built-in map below. For CPU scenarios, play seat 1 and put the named AI in seat 2. The Inches Apart PvP scenario reuses the Rat save. For Love Thy Neighbour, set up a two-player start. The PvP scenarios apply their own equal-start and peace rules after loading.
3. At the start of play, use the game's Save command with the name below. Copy the resulting `.sav` from the game's Saves folder into `bridge/saves/`. Keep the extension.
4. From the repository root, run `python3 scripts/check-saves.py` to check every required file against its tracked `.sav.sha256`. To check one on Linux, run `sha256sum -c bridge/saves/bench-skirmish-v1.sav.sha256` with the appropriate filename.

The original menu choices and exact save timing weren't fully recorded. Recreating the setup may produce different bytes. The private image build requires an exact match. If verification fails, check your private backup. Changing a checksum would change the benchmark start. Each match's start record logs `save_sha256` so you can trace it to the exact file.

## Which scenario uses which save

| Save | Map | Scenarios (`bridge/scenarios/`) |
|---|---|---|
| `bench-skirmish-v1` | Inches Apart | `cpu-rat`, `pvp-inches-apart` |
| `bench-skirmish-caliph-v1` | Inches Apart | `cpu-caliph` |
| `bench-skirmish-pig-v1` | Inches Apart | `cpu-pig` |
| `bench-skirmish-saladin-v1` | Inches Apart | `cpu-saladin` |
| `bench-skirmish-saladin-arnon-v1` | Arnon River | `cpu-saladin-arnon` |
| `bench-skirmish-snake-v1` | Inches Apart | `cpu-snake` |
| `bench-skirmish-wolf-v1` | Inches Apart | `cpu-wolf` |
| `bench-skirmish-wolf-height-v1` | Height Advantage | `cpu-wolf-height` |
| `bench-mvm-ltn-v1` | Love Thy Neighbour | `pvp-ltn-lord-death`, `pvp-ltn-fast`, `pvp-ltn-std` |
| `bench-mvm-centre-v1` | Centre of the Oasis | `pvp-oasis-balanced-v1` |

## Centre of the Oasis

Use the private `bench-mvm-centre-v1.sav` from the screening run if you have access to the maintainers’ licensed backup. It has never been distributed in this repository. The image build checks this save along with all other required starts.

To author a candidate with your licensed game, choose Centre of the Oasis in skirmish mode. Leave the default two occupied slots on the four-player map, with P1 west near (59, 202) and the Rat east near (339, 200). At the first pause, disable the Rat using the bridge’s PvP AI-off setup. Advance 450 ticks, save as `bench-mvm-centre-v1` using the game’s Save command and advance one tick to finish the write. Follow steps 3 and 4 above to copy and check the file. A different hash needs its own screen.

This start was screened with `pvp-oasis-balanced-v1` and fails the 18-seed screen (the western keep wins rush 15–3 and economy 14–4), so use it, like `pvp-ltn-fast`, only with paired seat swaps.
