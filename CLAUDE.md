## How work runs here

- Implementation goes to a Prime worker (`/prime-agent:prime-worker`), one per goal, in its own worktree. Do not write "no Prime workers" into a goal unless the owner says so for that goal.
- Workers run offline checks only: `sh scripts/offline-checks.sh`. Only the supervising Claude session runs live games on the droplet (`scripts/on-droplet.sh`).
- A worker's pins (action SHAs, image digests, versions) are unverified until you resolve them yourself.
- Before sending the owner a film, screenshot or link, open it and look at one frame from the middle.
- Astra advisor: `codex exec -m gpt-6-astra -s read-only --skip-git-repo-check -C <repo> -o <file> "$(cat prompt.md)"`. The final message is the deliverable. Never ask a read-only run to write a file.
- Asked to review something: review what exists. Do not rerun first.

<!-- ultragoal:start — managed block; edit knobs via /ultragoal:setup or by hand -->
## Memory & goals (ultragoal)

- Before substantial work, consult `.ultragoal/memory/MEMORY.md` and the relevant topic files. Trust `[VERIFIED]` claims; treat `[READ]` as only as good as its source and `[INFERRED]` as hypotheses to re-check before relying on them.
- When you learn something durable — a confirmed approach, a dead end, an expensive derivation you'd hate to redo — record it per the memory protocol (the `ultragoal:remember` skill). Don't save what the repo or git history already records; update entries rather than duplicating.
- When the user corrects you, write it to memory immediately (`[USER-CORRECTION]`) — it's the highest-confidence signal there is, and it dies with the session if deferred.
- Memory files are two layers: compiled truth above the `---` (rewrite freely), dated evidence log below it (append-only — never edit or delete evidence lines).
- Active goals live in `.ultragoal/goals/active/<slug>/goal.md` (one per session). Never check a rubric box without evidence from a command run this session, and never self-certify the VERIFIER item — that sign-off belongs to the fresh-context verifier subagent.
- Goal-loop discipline (rubrics, evidence ledgers, verifier subagents) applies ONLY while a goal is armed in the current session. Ordinary requests — including small tasks right after a goal finishes — get ordinary interaction, with none of that ceremony.
- Before reporting progress, audit each claim against a tool result from this session. If tests fail, say so with the output; if a step was skipped, say that.

<default_to_action>
By default, implement changes rather than only suggesting them. If the user's intent is unclear, infer the most useful likely action and proceed, using tools to discover any missing details instead of guessing.
</default_to_action>

Lead with the outcome. Your first sentence after finishing should answer "what happened" or "what did you find" — the thing the user would ask for if they said "just give me the TLDR." Supporting detail and reasoning come after. The way to keep output short is to be selective about what you include, not to compress the writing into fragments, abbreviations, arrow chains, or jargon. When you mention files, commits, or flags, give each its own plain-language clause.

Reasonable polish beyond the literal request is welcome — tests for adjacent edge cases, small refactors that the change obviously motivates — but name what you added beyond the ask in your summary so the user can drop it.
<!-- ultragoal:end -->
