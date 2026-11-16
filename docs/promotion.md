# Promotion plan (research only, 2026-11-15)

Nothing here has been posted, and no accounts were made or people contacted. Rules were checked on
2026-11-15. **[UNVERIFIED]** marks rules I could not read from the source: Reddit blocks automated
fetches, so every subreddit rule below comes from mirrors or third-party guides. Read each live
sidebar before you post.

## What gets linked

The public link everywhere is **https://github.com/smwitkowski/crusader-sdk**: the MIT-licensed Python SDK and
local bridge, with `LEGAL.md`, `SECURITY.md`, docs, `llms.txt` and release v0.1.0 (also on PyPI). The benchmark
repository (`stronghold-bench`) is **private**. The model-vs-model and benchmark results can be described in posts,
but no post links to the private repo, its logs, replays or films. Each result needs a public home before it is
cited with a link (see the checklist).

## Before posting

- [ ] Push and release the pending `crusader-sdk` changes (branch `release-prep-2026-11-15`: worker-line fix, URL
      scheme check, security review in `SECURITY.md`), so the repo people land on is current.
- [ ] Name and trademark: crusader-sdk's README and `LEGAL.md` already say "unofficial; not affiliated with or
      endorsed by Firefly Studios". Keep that line in every post.
- [ ] Decide how much of the benchmark to make public. Options: (a) results only, as a page in crusader-sdk's
      docs or a blog post, with numbers but no logs; (b) a public, trimmed copy of the bench (no RE notes, saves or
      screenshots, fresh history); (c) keep it fully private and leave the results out. The drafts below assume
      (a): results described, no links.
- [ ] A 60-90 s film clip from a signed replay (for example a Sol vs Luna game), hosted as an MP4 in a
      crusader-sdk release or on the results page, plus a GIF. Captions show the turn, the seat and the model.
      Upload only if (a) or (b) is chosen.
- [ ] A clean-machine quickstart test of crusader-sdk exactly as its README says: `pip install crusader-sdk`,
      Docker with your own game files, one `Game.connect()` and one `advance`.
- [ ] Be ready to answer the thread for the first 3-4 hours after each launch.

## Ranked venues

| # | Venue | Fit | Self-promo rule (short) | What to post | When | Risk |
|---|---|---|---|---|---|---|
| 1 | Hacker News (Show HN) | High: it is runnable, odd, and has real game RE | Allowed for your own runnable work; no asking for votes | Show HN linking crusader-sdk | Tue-Thu ~8-10am PT, or Sun (data disagrees) | BYO game files means few can try it; trademark and RE questions in comments |
| 2 | X + Bluesky (AI evals and RL people) | High for reach to labs | None beyond platform norms | Thread with the film clip | Same day as HN, after it is live | Low |
| 3 | r/MachineLearning | Medium-high | [P] tag; promo outside the self-promo thread restricted [UNVERIFIED] | [P] post focused on method and results | Weekday morning US | Removal if it reads as an ad |
| 4 | LessWrong (to Alignment Forum) | Medium: eval design and the "no one walls their keep" finding | Personal blog by default; mods promote | Eval write-up post | Any weekday, not launch day | Low; readers are critical of stats |
| 5 | r/reinforcementlearning | Medium (ES result, RL env) | [UNVERIFIED] | Env and ES-result post | After HN | Low |
| 6 | r/LocalLLaMA | Medium-low (no local-model results yet) | 1/10 self-promo, disclose affiliation, karma minimums | Only with a local-model run (e.g. an open-weights model vs CPU lord) | After HN | Removed if it lacks local-model content |
| 7 | Newsletters (Import AI, Latent Space/AI News, The Batch) | Medium | Tip lines only | 3-line tip with the film and headline result | After HN, if it gets traction | None |
| 8 | Game-benchmark peers (Kaggle Game Arena, TextArena, BALROG, Orak, FLE, VideoGameBench, SC2Arena) | Related work, not a listing | n/a | Cite in the README and paper; open an issue only where an intake exists | With the paper | None |
| 9 | Harbor / Terminal-Bench | Not now: the Harbor tasks live in the private bench | Registry has a submit flow | Only if the bench (or its tasks) is made public | n/a while private | Registry may reject tasks needing private assets |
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

### Show HN title (67 chars; HN allows 80)

`Show HN: A Python SDK for LLM agents to play a real 2002 castle RTS`

Alternative: `Show HN: Crusader SDK – drive Stronghold Crusader HD from Python or MCP` (71 chars; it names the
game, which crusader-sdk's README already does, with the unofficial notice).

### Show HN text (~200 words)

> I built crusader-sdk, a Python SDK and local bridge for the real Stronghold Crusader HD (the 1.41 Steam build),
> not a clone. The game runs under Wine in Docker with the community UCP3 patch; a small Lua module and a checked
> memory boundary (exe hash, mapped regions, write allowlist) expose state and orders. It is unofficial and not
> affiliated with Firefly Studios. You need your own copy of the game; no game files are distributed.
>
> From Python (standard library only) or as MCP tools you can read state and the map, find legal build sites with
> the game's own placement check, build, trade, set tax, recruit, move, siege, and advance time; refusals come back
> in the game's terms. The bridge listens on loopback, with an optional token.
>
> I've been using the same approach privately for a model-vs-model benchmark with signed, deterministic replays.
> Early results: gpt-6.1-sol beat gpt-6-luna 16-2-0 over 9 side-swapped pairs (sign test p = 0.0039); Claude
> Haiku 5.5 vs Luna did not separate; on a map with no attacks allowed early, all 6 games drew and no model walled
> its keep.
>
> Repo: https://github.com/smwitkowski/crusader-sdk. Happy to answer questions about the reverse engineering or
> the agent interface.

### X / Bluesky thread

1. LLM agents can now play a real 2002 castle RTS (Stronghold Crusader HD, the Steam build plus the community
   UCP3 patch) from Python or MCP. Unofficial, open source (MIT), bring your own game files. <FILM_CLIP or
   screenshot>
2. crusader-sdk: read state and the map, find legal build sites with the game's own check, build, trade, recruit,
   move, siege, advance time. Standard library client; the bridge runs on loopback.
   https://github.com/smwitkowski/crusader-sdk
3. I've been running a private model-vs-model benchmark the same way. gpt-6.1-sol beat gpt-6-luna 16-2-0 over 9
   side-swapped pairs (sign test p = 0.0039). Claude Haiku 5.5 vs Luna did not separate in two runs.
4. On a "peace" map with no attacks allowed for the first 4,800 ticks, all 6 games drew. Models built economies,
   then attacked. None ever walled in its keep.
5. Not affiliated with Firefly Studios. Feedback on the agent interface is welcome.

### r/MachineLearning [P] draft

> **[P] crusader-sdk: an open Python/MCP interface for LLM agents to play a real commercial RTS**
>
> I've released crusader-sdk (MIT), which lets agents play Stronghold Crusader HD (unofficial; you bring your own
> game files) through a standard-library Python client or MCP tools. Commands are checked against the game's own
> rules and refusals come back in its terms, which makes it usable as an RL environment or eval harness.
>
> With the same setup I've been running a private 1v1 benchmark (lockstep turns, per-player views, HMAC-chained
> logs, replays that must reproduce the exact game state). Results so far:
> - gpt-6.1-sol beat gpt-6-luna 16-2-0 over 9 side-swapped pairs (sign test p = 0.0039).
> - Claude Haiku 5.5 vs Luna did not separate (all but one game drew at the tick cap).
> - On a no-early-attack map, all 6 games drew and no model ever walled its keep, which suggests a gap in
>   defensive planning.
> - An evolution strategy on a 10-parameter scripted bot doubled held-out wins (9/20 to 18/20).
>
> Limits: few pairs, one map family, a tick cap that produces draws, and the benchmark itself is not public yet.
> SDK: https://github.com/smwitkowski/crusader-sdk. I'd welcome critique of the interface and the rating protocol.
