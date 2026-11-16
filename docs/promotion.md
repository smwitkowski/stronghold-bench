# Promotion plan (research only, 2026-11-15)

Nothing here has been posted, and no accounts were made or people contacted. Rules were checked on
2026-11-15. **[UNVERIFIED]** marks rules I could not read from the source: Reddit blocks automated
fetches, so every subreddit rule below comes from mirrors or third-party guides. Read each live
sidebar before you post.

## Before posting

- [ ] Public repo with a LICENSE chosen. The README notes there is no LICENSE yet, and the UCP3 module
      is GPL-3.0, so check what that means for the Lua module.
- [ ] Name and trademark decision. "Stronghold" and "Stronghold Crusader" are FireFly Studios
      trademarks. Pick a neutral repo name (the README suggests e.g. `castle-econ-bench`) and keep the
      line "runs on Stronghold Crusader HD; unofficial, not affiliated with FireFly" in the first
      screen of the README and in every post.
- [ ] Legal judgement on the RE notes (`docs/re-findings-*.md`: memory maps, hooks, addresses). Decide
      whether they ship publicly, ship trimmed, or stay private. The game community and FireFly will
      read these first.
- [ ] A 60-90 s film clip from a signed replay (for example a Sol vs Luna game). Captions should show
      the turn, the seat and the model. Host it as an MP4 in the repo or release, plus a GIF for the
      README.
- [ ] A results page covering Haiku vs Luna (not separated, about $34), Sol vs Luna (16/2/0, p = 0.0039),
      peace (6/6 draws, no keep ever walled), and the ES result (9/20 to 18/20). Link each result to its
      replay and log.
- [ ] A clean-machine quickstart that has been tested: BYO game files, Docker, one Harbor task, and one
      SDK call.
- [ ] Be ready to answer the thread for the first 3-4 hours after each launch.

## Ranked venues

| # | Venue | Fit | Self-promo rule (short) | What to post | When | Risk |
|---|---|---|---|---|---|---|
| 1 | Hacker News (Show HN) | High: it is runnable, odd, and has real game RE | Allowed for your own runnable work; no asking for votes | Show HN linking the repo | Tue-Thu ~8-10am PT, or Sun (data disagrees) | BYO game files means few can try it; trademark and RE questions in comments |
| 2 | X + Bluesky (AI evals and RL people) | High for reach to labs | None beyond platform norms | Thread with the film clip | Same day as HN, after it is live | Low |
| 3 | r/MachineLearning | Medium-high | [P] tag; promo outside the self-promo thread restricted [UNVERIFIED] | [P] post focused on method and results | Weekday morning US | Removal if it reads as an ad |
| 4 | LessWrong (to Alignment Forum) | Medium: eval design and the "no one walls their keep" finding | Personal blog by default; mods promote | Eval write-up post | Any weekday, not launch day | Low; readers are critical of stats |
| 5 | r/reinforcementlearning | Medium (ES result, RL env) | [UNVERIFIED] | Env and ES-result post | After HN | Low |
| 6 | r/LocalLLaMA | Medium-low (no local-model results yet) | 1/10 self-promo, disclose affiliation, karma minimums | Only with a local-model run (e.g. an open-weights model vs CPU lord) | After HN | Removed if it lacks local-model content |
| 7 | Newsletters (Import AI, Latent Space/AI News, The Batch) | Medium | Tip lines only | 3-line tip with the film and headline result | After HN, if it gets traction | None |
| 8 | Game-benchmark peers (Kaggle Game Arena, TextArena, BALROG, Orak, FLE, VideoGameBench, SC2Arena) | Related work, not a listing | n/a | Cite in the README and paper; open an issue only where an intake exists | With the paper | None |
| 9 | Harbor / Terminal-Bench | Medium (tasks are Harbor tasks) | Registry has a submit flow | Register the Harbor dataset if allowed (BYO files may block it) | After the license is chosen | Registry may reject tasks needing private assets |
| 10 | arXiv (cs.AI primary, cs.LG cross-list) | Long-term citation | Endorsement needed; tighter since Jan 2026 | Short benchmark paper | When the writing is ready | Endorsement friction |
| 11 | UCP3 GitHub/Discord, r/StrongholdCrusader, Steam HD hub | High interest, high sensitivity | Steam hubs ban spam and self-ads; subreddit [UNVERIFIED] | Courtesy note to UCP devs first, then a "watch LLMs play" film post | Last, after the legal and name decision | Highest: RE notes, trademark, FireFly attention |
| 12 | r/singularity | Low fit, high noise | "No self-promotion/advertising" (mirror) | Skip, or let others share it | n/a | Removal |
| 13 | EleutherAI Discord | Low-medium | Rules only visible inside the server [UNVERIFIED] | Only in a relevant eval channel, if one allows it | Any | Low |

## Per-venue notes

**Hacker News.** Show HN is for things "people can run," a non-trivial project you made and can
discuss, and ideally something people can try without signing up. Reading material and plain landing
pages do not qualify. Don't ask anyone to upvote or comment. Titles start with "Show HN:"; use no caps
or exclamation marks for effect, and don't editorialize.
- Sources: https://news.ycombinator.com/showhn.html and https://news.ycombinator.com/newsguidelines.html
- Fit check: the game-files requirement weakens "people can try it." Lead with the films and signed
  replays, which anyone can watch and verify, and say plainly in the text that you need your own copy.
- Timing studies conflict:
  - One analysis of a BigQuery dump found weekends have higher breakout rates:
    https://www.myriade.ai/blogs/when-is-it-the-best-time-to-post-on-show-hn
  - One model-based study found post type matters more than the hour:
    https://blog.alcazarsec.com/tech/posts/best-time-to-post-on-hacker-news
- Practical choice: Tuesday or Wednesday, 8-10am PT. Avoid Thanksgiving week (2026-11-23 to 11-27).
- One retry is tolerated if the first post gets no traction. Don't repost the same week.

**X / Bluesky.** These have no rules beyond platform norms. Reach comes from the clip and from tagging
nobody you don't know.
- Put the clip in post 1 and the link in post 2 or in a reply. A link in the first post may reduce reach
  on X [UNVERIFIED, folk wisdom].
- Bluesky ML users cluster around starter packs: https://github.com/stevendborrelli/bluesky-tech-starter-packs
  An ML commentator notes that frontier-AI talk there is thinner than on X:
  https://mindfulmodeler.substack.com/p/a-place-for-machine-learning-conversations
- Cross-post the same thread to both. On Bluesky, use alt text on the video.

**r/MachineLearning.** Mirrors and guides report that direct self-promotion is restricted. A recurring
"[D] Self-Promotion Thread" exists, and project posts need the [P] tag.
- Sources:
  - https://aiexpert.network/r-machinelearning/
  - mirror of the self-promotion thread:
    https://lr.in.psf.lt/r/MachineLearning/comments/1jpdo7y/d_selfpromotion_thread
- [UNVERIFIED live] Read the sidebar. If [P] posts outside the thread are currently disallowed, post in
  the thread instead.
- Lead with method (lockstep turns, per-player views, deterministic replays, sign test). Don't lead
  with the game.

**r/LocalLLaMA.**
- Rules, per a wiki mirror and reporting: no more than 10% of your content may be self-promotion, you
  must disclose affiliation, and engagement farming is banned. Posting needs 5 subreddit karma and
  commenting needs 10 comment karma.
  - wiki mirror: https://r.datuan.dev/r/LocalLLaMA/wiki/index
  - reporting:
    https://ai-radar.it/article/qualita-e-controllo-le-nuove-regole-di-r-localllama-migliorano-il-dibattito?lang=en
- Only post with a local or open-weights model result. The current results are all API models.

**r/reinforcementlearning, r/aigamedev.** I could not find their rules [UNVERIFIED].
- r/reinforcementlearning is a good fit for the RL-env angle and the ES result (10 params, 9/20 to
  18/20 held-out). Be honest that this is a small result.
- r/aigamedev (if it is active) fits a "film of two LLMs sieging each other" post.

**r/singularity.** A third-party mirror lists "No Self-Promotion/Advertising":
https://thehiveindex.com/communities/r-singularity/ Skip it.

**LessWrong / Alignment Forum.**
- New posts start as personal blog posts, and moderators may promote them to frontpage:
  https://www.lesswrong.com/posts/tKTcrnKn2YSdxkxKG/frontpage-posting-and-commenting-guidelines
- Alignment Forum: you can submit directly into a review queue (usually decided within about 3 days),
  or members and admins can promote a LessWrong post: https://www.alignmentforum.org/faq
- Best angle is an evals post: what lockstep 1v1 with signed replays measures, why Haiku vs Luna did not
  separate, and the peace finding (economy then attack, never economy plus walls). State limits: 9
  pairs, one map family, a tick cap.

**arXiv.**
- Endorsement: since 2026-01-21, an institutional email alone no longer qualifies a new author. You
  need prior authorship in the domain plus an institutional email, or a personal endorsement from an
  active author in that category. Don't mass-email endorsers.
  - https://info.arxiv.org/help/endorsement.html
  - https://blog.arxiv.org/2026
- CS review and position papers now need prior peer review. A benchmark or research paper is not
  affected: https://blog.arxiv.org/?p=1740
- Category: cs.AI primary with cs.LG cross-list (cs.GT is optional for the 1v1 rating).
- Reports in 2026 also describe a per-author submission cap and one-year bans for unchecked AI-written
  papers. These come from secondary sources [UNVERIFIED on arXiv's own pages]:
  https://socket.dev/blog/arxiv-rate-limiting-slop
  Have a human write and check the paper.

**Papers with Code successor.** Meta retired Papers with Code in July 2025, and the domain now
redirects to Hugging Face Trending Papers.
- Source: https://www.codesota.com/papers-with-code/shutdown
- Once on arXiv, link the paper to the repo on HF Papers (hf.co/papers/<id>) so it can trend.
- Whether HF Papers now has leaderboards is disputed: https://aiweekly.co/alerts/hugging-face-revives-paperswithcode-benchmark-tracker
  [UNVERIFIED]

**Game benchmarks to cite and compare against.** None of these is a listing venue with an open
intake that I found. Cite them in the README "related work" so reviewers and HN commenters see you
know the field.
- Kaggle Game Arena (chess, poker and werewolf; plans for video games):
  https://www.chess.com/news/view/which-ai-model-is-the-best-at-chess-kaggle-game-arena
- TextArena (TrueSkill leaderboard; https://textarena.ai/leaderboard): https://pypi.org/project/textarena
- BALROG: https://arxiv.org/abs/2411.13543
- Orak (12 games, MCP interface, LLM battle arenas; closest in spirit):
  https://fugumt.com/fugumt/paper_check/2506.03610v2_enmode
- Factorio Learning Environment (NeurIPS 2025 D&B): https://arxiv.org/abs/2503.09617
- VideoGameBench: https://arxiv.org/pdf/2505.18134v2
- TextStarCraft II: https://arxiv.org/html/2312.11865v3
- SC2Arena: https://alphaxiv.org/abs/2508.10428
- Possible later step: ask Game Arena and TextArena maintainers whether they take external
  environments. Do this only after launch.

**Harbor / Terminal-Bench.**
- Harbor (Laude Institute, MIT) has a registry and a leaderboard submit flow (`harbor upload`, then
  `harbor leaderboard submit`): https://www.harborframework.com/docs/leaderboard/submit and
  https://harborframework.com/registry
- Their Discord is linked from the site; I did not read its rules [UNVERIFIED].
- A "Show and tell" there is a natural fit because the tasks are Harbor tasks. Ask the maintainers
  whether a dataset that needs user-supplied game files is acceptable in the registry.

**Newsletters.**
- Latent Space / AI News takes tips at tips@latent.space (listed at https://www.latent.space/about).
- Import AI is written from arXiv and reader feedback (https://importai.substack.com). There is no
  public tip form; replying to an issue is the usual route [UNVERIFIED].
- The Batch and TLDR AI: no public submission route found [UNVERIFIED].
- Send one short tip only after HN or a paper gives a link with social proof: headline result, film,
  repo.

**EleutherAI Discord.** EleutherAI asks newcomers to read the rules and lurk first:
https://www.eleuther.ai/faq The rules are inside the server [UNVERIFIED]. Low priority.

**Game community (UCP3, r/StrongholdCrusader, Steam, FireFly).** Most sensitive; do this last.
- UCP: official site https://unofficialcrusaderpatch.github.io and GitHub org UnofficialCrusaderPatch.
  The Discord invite in the UCP2 README is N4UVjZBRXU [UNVERIFIED whether it covers UCP3].
  - Before any public post, open a GitHub discussion or DM in their Discord: say thanks, say the
    module is GPL-3.0-compatible, and ask whether they are fine being named.
- FireFly's Content Creator Policy says mods "may only be used for educational purposes or released
  for free": https://fireflyworlds.com/?p=435 A free research benchmark fits that, but the policy is
  aimed at video creators. It is not a licence for reverse engineering.
- FireFly has promoted UCP before (https://www.historyhit.com/gaming/players-are-keeping-the-classic-rts-stronghold-crusader-alive/).
  A Definitive Edition (2025) with Steam Workshop exists now
  (https://store.steampowered.com/app/3024040/Stronghold_Crusader_Definitive_Edition/), so many
  players have moved off 1.41 HD.
- Steam: the Crusader 2 hub's pinned FireFly rules ban "spam or self advertising" and links to illegal
  content (https://steamcommunity.com/app/232890/discussions/0/3609015230785659294/). I found no
  rules post on the HD hub [UNVERIFIED]. Post there only as a reply to a relevant thread, or not at
  all.
- r/StrongholdCrusader / r/Stronghold rules: not readable [UNVERIFIED]. A "watch two AIs siege each
  other" film is the right register for these communities. Benchmark talk is not.
- Never link or describe getting game files other than buying them.

## Drafts

### Show HN title (77 chars)

`Show HN: LLM agents play a 2002 castle RTS, with signed deterministic replays`

Alternative: `Show HN: A benchmark where LLMs play Stronghold Crusader against each other` (75 chars; it names
the trademark, so use it only after the name decision).

### Show HN text (~210 words)

> I built a benchmark and RL environment where LLM agents play the real Stronghold Crusader HD (the
> 1.41 Steam build), not a clone. The game runs under Wine and Xvfb in Docker. A Lua module on top of
> the community UCP3 patch exposes the game state and orders. It is unofficial and not affiliated with
> FireFly Studios. You need your own copy of the game, and no game files are distributed.
>
> Agents use a small stdlib-only Python SDK (build, recruit, move, attack, siege engines, trade,
> end_turn), which is also exposed as MCP tools. There are single-player tasks (economy, crisis
> recovery, tax, siege defence, skirmish vs the game's CPU lords), scored in game units with hard
> gates and calibrated against oracle, naive and do-nothing bots. There are also 1v1 model-vs-model
> matches in lockstep turns with per-player views.
>
> Every match log is HMAC-chained. Replays are exact and deterministic: a replay must reproduce the
> same game state, and it can be rendered to video.
>
> Results so far:
> - gpt-6.1-sol beat gpt-6-luna 16-2-0 over 9 side-swapped pairs (sign test p = 0.0039).
> - Claude Haiku 5.5 vs Luna did not separate in two runs; all but one head-to-head game drew at the tick cap.
> - On a "no attacks for the first 4,800 ticks" map, all 6 games drew, and no model ever walled its
>   keep.
>
> Repo: <REPO_URL> Films: <FILMS_URL> Happy to answer questions about the reverse engineering or the
> eval design.

### X / Bluesky thread

1. LLMs playing a real 2002 castle RTS (Stronghold Crusader HD, the real Steam build plus the community UCP3 patch) in lockstep
   1v1 matches. Every game is signed and replays exactly. Here's gpt-6.1-sol vs gpt-6-luna:
   <FILM_CLIP>
2. Setup: the game runs under Wine in Docker, and a UCP3 Lua module exposes state and orders. Models
   get a small Python SDK or MCP tools: build, recruit, move, siege, trade, end_turn. You bring your
   own game files. Code: <REPO_URL>
3. Result 1: Sol beat Luna 16-2-0 over 9 side-swapped pairs (sign test p = 0.0039). Result 2: Claude
   Haiku 5.5 vs Luna did not separate in two runs; all but one head-to-head game drew at the tick cap (about $34 of API calls).
4. Result 3: on a "peace" map with no attacks allowed for the first 4,800 ticks, all 6 games drew.
   Models built economies and then attacked. None ever walled in its keep.
5. Also included: single-player tasks scored in game units and calibrated against oracle and naive
   bots, a skirmish ladder, and a tiny RL result (an evolution strategy on a 10-param bot took
   held-out wins from 9/20 to 18/20). Unofficial; not affiliated with FireFly Studios.
6. Results page with every replay and film: <RESULTS_URL>. Feedback on the eval design is welcome.

### r/MachineLearning [P] draft

> **[P] An RL environment and 1v1 LLM benchmark on a real commercial RTS, with signed, deterministic
> replays**
>
> I've been building an environment where LLM agents play Stronghold Crusader HD (an unofficial
> project; you bring your own game files) through a stdlib-only Python SDK and MCP tools. It has
> calibrated single-player tasks (oracle, naive and do-nothing baselines, hard gates) and 1v1 matches
> in lockstep turns with per-player views. Each match log is HMAC-chained, and replays must reproduce
> the exact game state.
>
> Results so far:
> - gpt-6.1-sol beat gpt-6-luna 16-2-0 over 9 side-swapped pairs (sign test p = 0.0039).
> - Claude Haiku 5.5 vs Luna did not separate (all draws at the tick cap).
> - On a no-early-attack map, all 6 games drew and no model ever walled its keep, which suggests a
>   gap in defensive planning.
> - An evolution strategy on a 10-parameter scripted bot doubled held-out wins (9/20 to 18/20).
>
> Limits: few pairs, one map family, and a tick cap that produces draws. Code and replays:
> <REPO_URL>. I'd welcome critique of the rating protocol.
