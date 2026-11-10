# Prime sandbox spike (2026-11-09/10)

Question: can the game run in Prime Intellect sandboxes, so rating and league runs can fan out beyond the droplet's
5-game limit? Answer: **yes, with a 76-line patch to one Wine library.** Everything below was run with the public
`crusader-sdk` image content (bridge, UCP3 module) and the user's own game files.

## Result
| Check | Droplet, Debian Wine 8 (32-bit) | Droplet, Arch Wine 11.21 WoW64 | Prime sandbox, patched Wine 11.21 |
|---|---|---|---|
| `tools/smoke.py` (12 steps, fresh skirmish) | 12/12 | 12/12 | 12/12 |
| Boot to healthy bridge | ~70 s | ~70 s | 36-40 s |
| Scripted match end state (`det.py`, seed 1) | `59ef…` x4, `cbc0…` x1 | `59ef…` x2, `c624…` x3 | `cbc0…` x3, `59ef…` x2 |
| Ticks per second (3200-tick stretch) | 183-194 | 169-183 | 975-1027 |

- The sandbox reproduces **both** end states seen with the original Wine on the droplet, so the patched Wine does
  not change game results. Sandbox CPUs (AMD EPYC 9255) run the game about 5x faster than the droplet.
- Works on a 2 vCPU / 4 GiB / 20 GiB sandbox (about $0.09/h at launch rates; a sandbox is up in ~5 s). Game archive
  upload: 670 MB in 34 s.
- Spend for the whole spike: a few image builds and under 2 sandbox-hours (cents to low dollars; see the Prime
  dashboard for the exact figure).

## What blocked it, and the fix
1. **Prime's microVM kernel (6.16.9+) has no IA32 emulation.** 32-bit Linux binaries fail with `Exec format error`,
   so Debian's 32-bit Wine cannot start.
2. **Wine's "new WoW64" mode (Arch's Wine 11.21) needs no 32-bit Linux libraries**, and runs the game on the droplet
   unchanged (12/12). On Prime it still died: Wine's Linux code issues two 32-bit syscalls through `int $0x80`
   (`set_thread_area` to get a GDT TLS selector for the 32-bit `%fs`, and `modify_ldt`). Without IA32 emulation the
   kernel raises a general protection fault (dmesg: `traps: … general protection fault … error:402 in ntdll.so`).
3. **Fix: `tools/prime/wine-no-ia32.patch`** (against `dlls/ntdll/unix/signal_x86_64.c`, Wine 11.21):
   - `modify_ldt` uses the 64-bit syscall;
   - `fs32_sel = 0`, so each thread gets its own LDT entry for the 32-bit `%fs` (the path Wine already uses on macOS);
   - the three Linux spots gated on `fs32_sel` use the thread's own selector instead.
   Only `ntdll.so` is rebuilt (`./configure --enable-archs=x86_64,i386 && make dlls/ntdll/ntdll.so`, seconds on 16
   cores) and copied over the packaged one. The Wine version must match the packaged Wine exactly.
4. Also needed: `WINEDLLOVERRIDES="mscoree,mshtml="`, or `wineboot` hangs waiting on the Mono/Gecko installers.

`tools/prime/Dockerfile.sandbox` is the image recipe used (Arch base pinned by digest, patched `ntdll.so` copied in).
The image in the user's Prime registry is `crusader-sdk:wow64-noia32` (private). The prebuilt `ntdll.so` is not in
git; rebuild it with the patch.

## Prime builder and CLI quirks
- `prime images push` cannot use base images from `ghcr.io` in a Dockerfile (copy them in with `--source-image`, or
  avoid them). It also fails, with no log, on a `.dockerignore` of the form `*` plus `!` re-includes. The CLI shows
  no build logs: bisect with tiny Dockerfiles.
- `prime sandbox run <id> -- sh -c '…'` (the `--` is required); commands run as root; an image `ENTRYPOINT` is not
  started, so start the bridge yourself (`runuser -u crusader -- … sh /opt/sdk/run.sh`).
- No Yama ptrace restriction in the sandbox; `--cap-drop ALL` is enough on Docker too (the bridge reads the game
  as the same user).

## Findings about the public bridge
- **A fresh skirmish is not reproducible run to run** (two or three end states per environment, differing in the
  AI's unit count). This is independent of the Wine build. The private bench gets determinism from pinned saves and
  seeding at load; the public bridge's menu-driven skirmish start does not have it yet. Any rated or replayed match
  must start from a save, or this needs fixing first.

## Not done
- No orchestrator for fanning out matches, and no persistent volume for the game files (each sandbox got an upload).
- The model-vs-model referee was not run in a sandbox, only the public SDK bridge.
- The game files in Prime existed only inside the test sandboxes, which are deleted.
