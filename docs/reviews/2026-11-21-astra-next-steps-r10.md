# Next steps after R10: gpt-6-astra via Codex (read-only, 2026-11-21)

Consult run by the supervisor after the R10 write-up (c59678b): `codex exec -m gpt-6-astra -s read-only --skip-git-repo-check -C <repo> -o logs/r10/astra-next-steps.md "<prompt>" < /dev/null` (codex-cli 0.160.0, reasoning medium). The prompt pointed at the R5-R10 ratings sections, the R10 brief, status and declaration, and the 2026-11-19 review; it asked for at most 5 ranked next steps with a file citation for every claim, and named no secret. The answer below is verbatim except that absolute file links are made relative. It caught one error in the R10 write-up ("6 pairs per pairing"; R10 had 3 pairs per pairing), fixed after this review. Nothing in it has been started.

**Make R11 a fresh, seat-balanced Terra–Sol confirmation on frozen std-v2, preceded by a bounded audit of R10’s existing traces.** That’s my recommendation, not an established result: Terra’s four wins were lord kills, but two of three seed pairs split; only one pair favoured Terra. R10 therefore establishes a useful hypothesis, not superiority. [Ratings, R10 C](../mvm-ratings.md:1950)

Two clarifications: R10 had **six lord kills and six health decisions**, not twelve kills. It also had **three pairs per pairing**; “6 pairs per pairing” in its interpretation paragraph contradicts the declared schedule. [Ratings, R10 totals](../mvm-ratings.md:1977) [Declaration, schedule](../mvm-r10-declaration.md:31)

The following are ranked proposals; expected findings and cost projections are **inferences**, not measured results.

1. **R11: Does Terra’s advantage reproduce across both seats?**

   First audit all twelve existing games: reconcile winner-seat counts, classify wall attempts and refusals, and inspect camera-related attack failures. Distinguish observable actions from stated intent; absent wall discussion cannot establish that a model never considered walls. This addresses R10’s explicitly unanswered enclosure question without coaching either model. [Ratings, R10 limitations](../mvm-ratings.md:2036)

   Then declare **16 fresh games: Terra–Sol, eight new seeds, side-swapped**, retaining std-v2, reference, wrapper configuration and reasoning. Keep R10 exploratory; make the fresh cohort the primary analysis. Declare one primary endpoint—pair score under the official rule—and an exact two-sided sign test; separately report kills, health decisions, tied pairs and outcomes by seat. Eight pairs meets the project’s minimum, but does not guarantee a decisive test. The analysis already distinguishes complete from nonzero pairs. [Declaration, limits](../mvm-r10-declaration.md:39) [Analysis code](../../tools/mvm_h2h_analysis.py:70)

   **Shows:** whether the pilot direction repeats within this map and Codex configuration, and whether wins remain concentrated in one seat. **Cost:** 16 games, approximately **10,500 model calls**. **Stop:** exactly eight pairs regardless of significance; report inconclusive results without extending the allocation. Pause before play if the audit exposes an integrity defect.

2. **Then test transfer to one held-out map.**

   Freeze one suitable map before observing model outcomes; retain the rules and wrapper. Run Terra–Sol on three seeds, side-swapped: **six games**. This follows the prior review’s recommendation to test held-out maps before adding models; earlier scripted results also showed seat-dependent outcomes on one map. [Previous review, steps 4–5](2026-11-19-astra-next-steps.md:28) [Ratings, R8 A](../mvm-ratings.md:1467)

   **Shows:** descriptive transfer or a map-specific reversal, not a universal ranking. **Cost:** six model games, approximately **3,900 calls**, plus two declared scripted validation games with zero model calls. **Stop:** reject the map on validation failure; otherwise stop after six model games even if the direction reverses.

3. **Then measure capabilities against frozen diagnostic opponents.**

   Run Sol and Terra against **rush2, hybrid and castle2**, one side-swapped seed per matchup: **12 games**. These are the diagnostic opponents retained by R10; the previous review assigns them breaching, enclosed-sortie and passive-wall roles. [Declaration, limits](../mvm-r10-declaration.md:39) [Previous review, step 2](2026-11-19-astra-next-steps.md:20)

   **Shows:** which observable capabilities transfer beyond one model opponent; keep results descriptive and separate from ratings. **Cost:** approximately **3,900 calls**—inference assuming roughly half the model workload of two-model games. **Stop:** twelve games; no opponent tuning, guard sweep or extra seeds to improve a result.

4. **Only if scoring behaviour remains a research priority, isolate the cap rule.**

   Declare a diagnostic variant identical to std-v2 except for draw-at-cap and its necessary reference sentence. Interleave both variants for Terra–Sol over three side-swapped seeds: **12 games**, approximately **7,900 calls**. R10 bundled scoring, interface and wording changes and had no contemporaneous control. [Ratings, R10 B and limitations](../mvm-ratings.md:1931)

   **Shows:** exploratory behavioural differences associated with the scoring instruction, beyond mechanically rescoring outcomes. **Stop:** twelve games; do not enlarge the experiment because behavioural differences are absent.

All call estimates extrapolate from R10’s **7,869 calls/12 games**, not guaranteed budgets. [R10 C](../mvm-ratings.md:1952) Every allocation must be declared before play, use Codex only with $0 OpenRouter and at most five concurrent games, verify logs, replay strictly, and pause on integrity failure or over 5% lost turns per seat. [R10 brief](../mvm-roadmap.md:963) [Declaration](../mvm-r10-declaration.md:31)

**I would not next repair rush3, expand the ladder, lengthen games, or add enclosure instructions.** Inference: these would divert or change the confirmation question. Bot repair was explicitly unnecessary for model play; R8 found weak grounds for longer games; R6 already distinguished prompted enclosure ability from competitive use. [Previous review](2026-11-19-astra-next-steps.md:6) [R8](../mvm-ratings.md:1576) [R6](../mvm-ratings.md:1256)