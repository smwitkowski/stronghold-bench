# Next steps after R9: independent review (gpt-6-astra via Codex, read-only, 2026-11-19)

Given the same files and questions as the Fable consult, without its answer. The user chose this plan (R10 brief in docs/mvm-roadmap.md). Four code claims were spot-checked: the relative tiebreak band (tools/mvm_cap_report.py), no health adjudication in bridge/mvm_result_engine.py, no temperature in tools/codex_relay.py, camera-based target checks in bridge/server.py.


**I’d choose std-v2 next, after a narrow integrity preflight. Further scripted work is worthwhile as bounded repair, but shouldn’t remain a prerequisite for model play.** That’s my judgment: the latest roadmap itself says std-v2 doesn’t depend on repairing rush3, yet its proposed schedule still measures Sol against bots. ([docs/mvm-roadmap.md:943–957](../../docs/mvm-roadmap.md:943))

1. **Make the next goal an interpretable model-vs-model pilot.**

   My proposed allocation is **12 games: Sol–Luna and Sol–Terra, each on seeds 1–3, side-swapped**. This reuses the existing sampling pattern. Sol–Luna supplies a known directional comparison; Sol–Terra tests a pairing previously stopped after cap draws. Treat this as pilot evidence, without a significance claim: the standing rule requires at least **8 pairs**. ([docs/mvm-roadmap.md:448–450](../../docs/mvm-roadmap.md:448); [docs/mvm-ratings.md:975–1065](../../docs/mvm-ratings.md:975))

   Before play, declare outcomes separately as lord kills, health decisions, and draws; record economy, army, enclosure, refusals, first attack and damage at **4,800**, **14,400**, and the end. Require verified logs and strict replay. Stop after the declared allocation regardless of winners or walling; pause for integrity failures or more than **5%** lost turns in a seat. These checkpoints and the reliability threshold already have precedent. ([docs/mvm-roadmap.md:347–355](../../docs/mvm-roadmap.md:347))

2. **Freeze these exact std-v2 choices.**

   - Retain **3,000 starting gold, 4,800 peace ticks, and a 24,000-tick cap**. ([bridge/scenarios/mvm-ltn-std-v1.json:4–16](../../bridge/scenarios/mvm-ltn-std-v1.json:4))
   - Lord death takes precedence. Otherwise, higher remaining lord-health fraction wins only when the difference exceeds **5% of full health**; equality within that band draws. **Recompute the historical sensitivity table first:** the existing analysis uses a *relative* band, while the recommendation proposes an absolute one. The current result engine doesn’t implement health adjudication. ([tools/mvm_cap_report.py:16–19](../../tools/mvm_cap_report.py:16); [docs/mvm-ratings.md:1587–1596](../../docs/mvm-ratings.md:1587); [bridge/mvm_result_engine.py:4–24](../../bridge/mvm_result_engine.py:4))
   - Use wall interface **v2** and retain economy-summary view **2**; they are separate controls. Freeze existing wall semantics rather than adding another placement change. ([docs/mvm-ratings.md:1350–1367](../../docs/mvm-ratings.md:1350))
   - Proposed wording: “You may build an economy, fortifications including walls, and armies. Choose how to win under the stated rules.” Give no build order or enclosure objective, consistent with leaving strategy to the model. ([docs/model-vs-model-recommendations.md:387–407](../../docs/model-vs-model-recommendations.md:387))
   - Retain **rush2, castle_assault, and castle2** as frozen diagnostic opponents: breacher, enclosed sortie, and passive wall fixture. Exclude rush, assault, and rush3 from primary calibration: documented pathing, camera, and defence failures contaminate their interpretation. Castle2 also lacks its intended archers. ([docs/mvm-ratings.md:1128–1130](../../docs/mvm-ratings.md:1128), [1283–1328](../../docs/mvm-ratings.md:1283), [1778–1811](../../docs/mvm-ratings.md:1778))

   Don’t claim anchor-calibrated ratings from this model-only allocation. **Inference:** the bundled changes test a new format; they cannot identify whether wording, interface, or scoring caused changed behaviour. A run without frozen settings and per-match explanations would waste that opportunity.

3. **Bound any further bot repair.**

   If pursued, limit rush3b to preserving its march during home defence: the proposed **18 games** against rush, rush2, and hybrid, seeds **1–3** side-swapped. Before play, require unchanged behaviour outside defence, persistent marching orders during defence, continued guard activity, and strict replay. Stop on mechanism failure; otherwise stop after the allocation even if rush3b loses. Don’t require improved wins as proof of correctness, and don’t append the guard sweep. ([docs/mvm-roadmap.md:934–942](../../docs/mvm-roadmap.md:934); [tools/mvm_bots.py:946–1021](../../tools/mvm_bots.py:946))

4. **Build the curriculum around capabilities and transfer.**

   My order: sustainable economy and recovery; defence under pressure; coordinated sortie and breach; unrestricted matches. Keep explicit enclosure, gate, tower-manning, replenishment, and simultaneous defence/attack probes separate from rated play. Sol and Terra succeeded when enclosure was explicitly requested; that doesn’t establish its competitive value. ([docs/mvm-ratings.md:1204–1257](../../docs/mvm-ratings.md:1204))

   Add denser training credit through potential differences with terminal correction, validating the discount assumptions; the existing shaping guarantee explicitly assumes no discount. Avoid raw wall, gold, or building rewards. Then test held-out maps and seeds before adding models. Extend games only when traces show productive investment or ongoing combat, rather than stalled orders. ([tools/shaping.py:1–6](../../tools/shaping.py:1); [docs/model-vs-model-recommendations.md:342–381](../../docs/model-vs-model-recommendations.md:342); [docs/mvm-ratings.md:1576–1582](../../docs/mvm-ratings.md:1576))

5. **Keep the principal validity risks explicit.**

   **Statistics:** repeated bot seeds yield near-identical games; the docs acknowledge overconfident intervals. Cyclic matchups also undermine a single strength ordering. Prefer matchup and seat tables; pinning castle2 doesn’t establish cross-format comparability. ([docs/mvm-ratings.md:1153–1155](../../docs/mvm-ratings.md:1153), [1831–1834](../../docs/mvm-ratings.md:1831))

   **Wrapper:** documentation says Codex is testing-only, but rated rounds use it. Label results as Codex-agent results. The relay flattens roles into text and doesn’t forward the logged temperature setting; the seat rebuilds context each turn with a truncated memory note. **Inference:** planning results partly measure this wrapper. Freeze its version, reasoning configuration, and served-model identity. ([docs/mvm-ratings.md:1869–1886](../../docs/mvm-ratings.md:1869); [tools/codex_relay.py:35–86](../../tools/codex_relay.py:35); [tools/mvm_llm_bot.py:332–363](../../tools/mvm_llm_bot.py:332))

   **Interface and explanations:** attacks are validated against the final camera position. **Inference:** this constrains multi-front play independently of RTS judgment. Disclose and probe it; distinguish observed sequences from causal explanations. Don’t redesign scoring until walls appear—the original recommendations explicitly leave castle strategy to agents. ([bridge/server.py:759–773](../../bridge/server.py:759); [docs/model-vs-model-recommendations.md:400–407](../../docs/model-vs-model-recommendations.md:400))

**Sources:** `docs/mvm-roadmap.md`, R2c–R9 and next steps; `docs/mvm-ratings.md`, corresponding rounds and Codex section; `docs/mvm-llm-reference.md`, turns/visibility and mechanics; `docs/model-vs-model-recommendations.md`, evaluation/training/strategy; implementation files cited inline.