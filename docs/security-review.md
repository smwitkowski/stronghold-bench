# Security review, 2026-11-15

This review covers the repository before it is published. It used dependency audit, a secret scan of the full git
history, two static analysers, and a manual review of every network-facing component. No Critical or High findings.
Fixed items are marked **fixed**. Everything else is either accepted or a decision for the owner.

## Method

| Check | Tool | Result |
|---|---|---|
| Dependency audit | `pip-audit` on `mcp==2.3.0` and its transitive deps (the only third-party runtime dependency; the SDK is stdlib only) | No known vulnerabilities |
| Secrets, full history (all refs) | `gitleaks` v8.24.3 | 10 hits, all fixed test keys (see L4) |
| Secrets, manual | grep for token shapes (`sk-`, `ghp_`, `AKIA`, `dop_v1`, PEM), IPs, emails | None in tracked files |
| Static analysis | `bandit` (sdk, bridge, tools, verifier, scripts) | 8 High / 60 Medium by rule, all in operator-run dev tools, none reachable from untrusted input |
| Static analysis | `semgrep` (`p/python`, `p/secrets`) | 6 findings: subprocess with argv lists from operator input, one `shell=True` in `tools/compare.py` (dev only) |
| Manual review | `bridge/server.py` auth and seat isolation, HMAC log chain and verifier, `tools/codex_relay.py`, OpenRouter key handling, shell sinks | See findings |

## Findings, most severe first

### M1. Codex relay had no authentication (Medium, **fixed**)
`tools/codex_relay.py` served Chat Completions on the Mac's 127.0.0.1 with no auth. While the `ssh -R` tunnel is up, it
was also reachable from any process on the droplet. Codex runs with `-s read-only`, which blocks writes but not reads,
so a request could ask it to read `~/.ssh` or `~/.codex/auth.json` and return the contents in the tool-call arguments.
It also spends the subscription.
Fix: every request now needs `Authorization: Bearer <CODEX_RELAY_TOKEN>`, compared in constant time. When the variable
is unset, a random token is printed at start. The LLM seat already sends `OPENROUTER_API_KEY` as its bearer, so the
seat needs no code change. Bodies over 2 MB get 413. Checked on loopback: no token 401, wrong token 401, right token
passes, oversize 413. `--self-test` covers the check. Operator change: set `OPENROUTER_API_KEY` to the relay token
(docs/mvm-ratings.md updated).

### L1. Diagnostics command breaks fog of war in castle2 matches (Low, open)
`tools/mvm_league.py` sets `BENCH_MVM_DIAGNOSTICS=1` for the whole container when `castle2` plays, and
`mvm_diagnostics {"action": "units"}` then answers either seat's token with every unit on the map. An LLM seat cannot
call it, because it is not in the tool catalog and the seat only calls allowlisted names. A custom client seat could.
Fix when custom clients are admitted: enable diagnostics for one named seat, or filter `units` to the caller.

### L2. No request size limit on the bridge; call log stores args uncapped (Low, open)
`bridge/server.py` reads any body size, and `calls.jsonl` stores `args` in full. In single-agent tasks the agent could
fill `/var/lib/bench` and break its own run, which mostly hurts the agent. Fix: reject bodies over about 64 KB, and
truncate logged args. Left open because it changes bridge behaviour on frozen tasks.

### L3. One log key per image build, not per run (Low, open)
Every run from one `crusader-base` build shares the HMAC key, and nothing in `expected.json` binds `run_id`. Anyone
holding the image or `tests/log.key` (the operator, Prime workers, the droplet) could pass off another run's valid
log. An agent cannot. Fix if third parties submit results: the harness injects a per-run `BENCH_LOG_KEY` and hands
the same key to the verifier.

### L4. Fixed HMAC keys in git history (Low, accepted)
gitleaks reports 10 "generic API key" hits. Nine are the fixed keys for the four `tasks-dev` simulator tasks, which
are documented as fixed in the README. One is an old key for `econ-food-rate-real` in a draft commit. Real task keys
are now generated per build and gitignored (`git ls-files` lists no `log.key`), so the old key signs nothing current.

### L5. League passes the log key on the docker command line (Low, open)
`tools/mvm_league.py` runs `docker run -e BENCH_LOG_KEY=<key>`, which other users on the droplet can see in `ps` and
`docker inspect`. The droplet has one user. Fix: `--env-file` from a 0600 file.

### I1. Non-ASCII auth headers gave a 500 (Info, **fixed**)
`hmac.compare_digest` raises on a non-ASCII `str`. The bridge's seat-token and `/finish` checks now compare bytes, so
a bad header gets 401/403. Nothing leaked before.

### I2. `mvm_verify.verify_file` accepts a truncated log (Info, accepted)
This is documented. The league path also requires a final `match_over` slice, so a truncated match is still rejected.

### I3. Dev-tool shell sinks (Info, accepted)
Each of these runs only on input the operator gives at the command line:
- `shell=True` in `tools/compare.py`.
- `os.system("docker rm -f ...")` with fixed container names in `tools/ally_smoke.py` and `tools/probes/`.
- `eval` of `server.py`'s own AST in two check scripts.
- `pickle.load` of a local file in `tools/fullsnap.py`.

None of them is reachable from agent, model or HTTP input. `bridge/` itself only runs `pgrep` and `xdotool` with argv
lists.

## Checked and sound
- **Seat tokens.** Each token is `HMAC(key, "mvm-player-<p>")`, so knowing one reveals neither the other token nor
  the key. `/finish` uses a separate HMAC label. Comparisons are constant time. MCP and `/finish` are refused in
  referee mode.
- **Seat isolation.**
  - Events are redacted per seat.
  - `select`, `building_info` and `attack` check ownership or visibility.
  - `player` and `tribe` arguments are rejected.
  - `state`, `look` and `ascii_map` go through the per-player view.
- **Input validation in referee mode.** Arguments are type-checked, coordinates are bounded, and `advance` and
  `find_sites` limits are capped. No file path is built from request data.
- **Log chain.** Each MAC covers seq, prev, kind and data. The verifier detects reordering, drops, edits and
  truncation (every real task requires a signed `end`). The start record pins the exe, module, save, UCP3 and bridge
  hashes.
- **Key storage.** The key exists only in the game image (mode 600) and `tests/log.key`. The verifier runs in a
  separate environment. The agent image copies only `sdk/` and `docs/README.md`.
- **OpenRouter key.** It is sent only in the request header, and never written to ledgers, traces or result rows.
- **Model output.** It is never executed. Tool names are allowlisted, and arguments go to the bridge as a JSON body.

## Publish-readiness: decisions for the owner
These are not vulnerabilities. They need a person's judgement before the repository goes public.

1. **Licence.** There is no `LICENSE` file, so the code is all-rights-reserved by default. Pick one before publishing.
2. **Trademark.** "Stronghold Crusader" is FireFly Studios' mark. The README says the project is unofficial; a
   neutral project name is safer for a public repo.
3. **Reverse-engineering notes.** `docs/re-findings-*.md` and the exe addresses in `bridge/` describe the game's
   memory layout. Interoperability research is usually defensible, but publishing it is a judgement call.
4. **Game-derived files in history.** These are all tracked, so they stay in history even if deleted now:
   - 22 `bridge/saves/*.sav` game saves, some of them from campaign or trail missions.
   - `images/crusader-base/m0-first-boot.png`, a 1.5 MB game screenshot.

   Removing them from history needs a rewrite (`git filter-repo`). The simpler option is to publish a fresh-history
   copy. Game binaries, UCP3 binaries, logs and `.ultragoal/` were never committed.
5. **Personal data in commit metadata.** Commit author fields carry personal email addresses. Publishing the history
   publishes them. Use a fresh history, or rewrite authors to a noreply address.
6. **Internal paths in docs.** `docs/program.md`, `docs/mvm-program.md`, `docs/mvm-full-game-program.md` and
   `scripts/with-or-key.sh` mention local home-directory paths and password-manager item references. These are names,
   not secrets. Trim them or leave them out of a public copy.
