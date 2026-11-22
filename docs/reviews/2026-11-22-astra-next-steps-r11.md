# Next steps after R11: gpt-6-astra via Codex (read-only, 2026-11-22)

Consult run by the supervisor after the R11 write-up: `codex exec -m gpt-6-astra -s read-only --skip-git-repo-check -C <repo> -o logs/r11/astra-next-steps.md "<prompt>" < /dev/null` (codex-cli 0.160.0, reasoning medium). The prompt pointed at the R10 and R11 sections of the ratings doc, the roadmap's "Next steps after R10", R11 brief and R11 status, both declarations and the 2026-11-21 review; it asked for at most 5 ranked next steps with a file citation for every claim and for any error in the R11 write-up, and named no secret. The answer below is verbatim except that file citations are made relative links; its line numbers refer to the files before the two corrections below. It caught two errors in the R11 write-up, both fixed after this review: the wall-order seat medians were attributed to the model alone (they show a model-by-seat pattern: Terra sent wall orders only from seat 1), and the separation bar was given as "6 of 6" where 8 non-tied pairs needed 8 of 8. Nothing in it has been started.

**Prioritize a bounded reporting audit, then a held-out map—not more R11 games.** Established: R11’s declared test found Terra 5 pairs, Sol 3, p = 0.727; all 16 games reportedly verified and replayed, with zero lost turns. This leaves superiority unresolved; it does not establish equivalence. All conclusions concern models **as Codex runs them**. ([mvm-ratings.md:2101](../mvm-ratings.md:2101), [mvm-ratings.md:2113](../mvm-ratings.md:2113), [mvm-ratings.md:7](../mvm-ratings.md:7))

The ranking below is my recommendation. Call budgets are **my extrapolations** from R11’s 10,735 calls/16 games: approximately 670 calls per two-model game, or 335 for a one-model game assuming half the workload. Actual duration and model workload can differ. ([mvm-ratings.md:2103](../mvm-ratings.md:2103))

1. **Reconcile reporting and inspect failed wall actions.**  
   **Question:** Are the refusal discrepancies accounting differences, and what observable sequences precede failed construction? R11 leaves some refusal counts unreconciled and explicitly does not explain wall-building intent. ([mvm-ratings.md:2171](../mvm-ratings.md:2171), [mvm-ratings.md:2270](../mvm-ratings.md:2270))  
   **Would show:** which counters disagree and whether failures repeat after feedback. **Would not show:** private intent or that walls would improve winning.  
   **Cost:** 0 new games, 0 gameplay model calls; existing-artifact analysis. **Stop:** one reconciliation table and a bounded review of the named discrepancies and main wall-refusal categories; if evidence is unavailable, report that limitation rather than launch games.

2. **Test transfer to one frozen held-out map.**  
   **Question:** Do the outcome and play-style patterns persist beyond the original map? R11 tested only one map; this was already the next proposed experiment. ([mvm-ratings.md:2272](../mvm-ratings.md:2272), [mvm-roadmap.md:1044](../mvm-roadmap.md:1044))  
   **Would show:** descriptive transfer or reversal on one additional map. **Would not show:** a general ranking or statistically confirmed map interaction.  
   **Cost:** 2 scripted validation games plus 6 model games—3 side-swapped pairs—approximately **4,000 calls**. **Stop:** reject on validation failure; otherwise finish exactly 6 model games, without selecting another map based on model outcomes.

3. **Measure capabilities against frozen diagnostic opponents.**  
   **Question:** Do the models’ strengths persist against different opponent policies? R10 retains rush2, `castle_assault`, and castle2 as diagnostic opponents; the roadmap proposes both models against all three. ([mvm-r10-declaration.md:39](../mvm-r10-declaration.md:39), [mvm-roadmap.md:1046](../mvm-roadmap.md:1046))  
   **Would show:** descriptive opponent-specific successes and failures. **Would not show:** an anchor-calibrated rating or reliable superiority from one pair per matchup.  
   **Cost:** 12 games, approximately **4,000 calls**. **Stop:** one side-swapped seed per model–bot matchup; no bot tuning or extra seeds to improve a result.

4. **Only if scoring incentives are a priority, isolate the cap rule.**  
   **Question:** Does the scoring instruction change play? R10 changed scoring, interface and wording together, without a contemporaneous control. ([mvm-r10-declaration.md:17](../mvm-r10-declaration.md:17), [mvm-ratings.md:2046](../mvm-ratings.md:2046))  
   **Would show:** exploratory behavioral differences between std-v2 and an otherwise identical draw-at-cap variant, including its necessary reference change. **Would not show:** that mechanically rescoring old games caused behavioral adaptation. Predeclare one behavioral endpoint.  
   **Cost:** 12 games—3 side-swapped seeds under both variants—approximately **8,100 calls**, following the existing proposed design. ([2026-11-21-astra-next-steps-r10.md:33](2026-11-21-astra-next-steps-r10.md:33))  
   **Stop:** exactly 12 games, including a null result.

For new experiments, retain verification, strict replay, and pauses for integrity failures or over 5% lost turns per seat. ([mvm-r11-declaration.md:59](../mvm-r11-declaration.md:59), [mvm-r11-declaration.md:64](../mvm-r11-declaration.md:64))

**Write-up corrections:**

- The claim that wall-order seat medians “reflect the model … not the seat” is unsupported: each model played eight games in each seat. Terra’s four wall-order games were all in seat 1. This supports investigating a model-by-position pattern, not dismissing the seat association or asserting causality. ([mvm-ratings.md:2168](../mvm-ratings.md:2168), [mvm-r11-declaration.md:23](../mvm-r11-declaration.md:23), [mvm-ratings.md:2183](../mvm-ratings.md:2183))
- “6-of-6 minimum” is misleading for the actual eight non-tied pairs: separation required **8-of-8**; even 7-of-8 gives p = 0.070. ([mvm-ratings.md:2151](../mvm-ratings.md:2151), [mvm-r11-declaration.md:45](../mvm-r11-declaration.md:45))
- R10 defines “first accepted attack” narrowly, but the shared implementation includes additional attack kinds, as R11 correctly discloses. Harmonize that definition. ([mvm-ratings.md:2035](../mvm-ratings.md:2035), [mvm-ratings.md:2174](../mvm-ratings.md:2174), [tools/mvm_r10_report.py:83](../../tools/mvm_r10_report.py:83))

**Do not next** extend R11 until significant, pool R10 into its primary test, or promote kill counts into a replacement endpoint: those violate the fixed allocation or exploratory/primary distinction. ([mvm-r11-declaration.md:5](../mvm-r11-declaration.md:5), [mvm-r11-declaration.md:50](../mvm-r11-declaration.md:50), [mvm-r11-declaration.md:58](../mvm-r11-declaration.md:58)) I’d also defer more models, ladder expansion, rush3 repair, longer games, and enclosure coaching: they spend effort or change conditions before resolving transfer and measurement questions—the same scope concern identified by the prior review. ([2026-11-21-astra-next-steps-r10.md:39](2026-11-21-astra-next-steps-r10.md:39))
