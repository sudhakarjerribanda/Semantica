# Test plan: SOP → ontology → claim decision (Semantica, local)

Target: Semantica Explorer UI `http://localhost:5174`, API `http://127.0.0.1:8000`, Semantica 0.8.0 library.
LLM: free keyless OpenAI-compatible endpoint `text.pollinations.ai` (model reported per response; free tier: 1 reply / 45 s / IP, replies truncated at 1,500 completion tokens). FreeLLMAPI (self-hosted router over free providers, `tools/freellmapi`) replaces it once its unified key is in `.env.local`.
Method: Elephant-Goldfish Model (EGM, github.com/google/elephant-goldfish-model). Elephant = context-holding drafter; Goldfish = fresh-context reviewer that sees only the draft and its source; You = approves trade-offs.

## Experiment

| Arm | Extraction | Review | Claim decision |
| --- | --- | --- | --- |
| Baseline | Semantica `LLMOntologyGenerator` prompt + one rule call per SOP, no shared memory | none | all rules sent to the LLM |
| EGM | Elephant drafts per top-level SOP section with the shared ontology as memory | Goldfish reviews each SOP's draft against the SOP text only; Elephant applies missing/wrong-rule fixes, defers the rest to a human | Elephant decides with retrieved rules; Goldfish re-checks against the cited paragraphs only; disagreement → human |

Same SOPs, same claims, same endpoint and model for both arms. Expected outcomes are hand-labelled from the regulation text before any run.
EGM is also applied to this evaluation: fresh-context Goldfish subagents review this plan and the final report.

## Feature inventory (what the platform actually has)

| Area | Feature | Where |
| --- | --- | --- |
| Ingest | Parse documents (PDF/DOCX/HTML/XML/MD…) | `semantica.parse` (library; no UI upload for SOPs) |
| Ontology generation | LLM text → ontology (classes, properties) | `semantica.ontology.LLMOntologyGenerator` (library) |
| Ontology generation | Deterministic entity → ontology | `semantica.ontology.OntologyGenerator`, `OWLGenerator` |
| Ontology Hub | Load (URL / file / create), registry, search, editor, SHACL, versions, alignments | UI: Ontology Hub |
| Graph | Import/export JSON graph, explore canvas | UI: Enrich → Import, Knowledge Explorer |
| Dedup | Duplicate detection / merge | UI: Enrich → Entity Resolution (`/api/enrich/dedup`) |
| Reasoning | IF/THEN forward-chaining rules | `/api/reason` |
| Query | SPARQL workspace | UI: Analyze → SPARQL |
| Decisions | List decisions, causal chain, precedents, compliance | UI: Decisions (read-only over decision nodes) |

Gaps found during survey: no UI to upload an SOP and generate an ontology; no built-in claim-decision engine.
The harness therefore runs generation and claim decisions through Semantica's library + the LLM, and uses the UI for everything the UI offers.

## Order

1. Fetch 2–3 public SOPs; record URL + license.
2. Pipeline per SOP and arm (timed, token-metered): parse → draft ontology + rules → (EGM: Goldfish review → resolve) → normalize (Semantica) → OWL (Semantica OWLGenerator).
3. Merge ontologies; measure node reuse; dedup.
4. Claim decisions: 3 synthetic claims with hand-labelled expected outcomes (pay / deny for late filing / return for missing signature) → LLM decision with citations → (EGM: Goldfish check) → cross-check with `/api/reason`.
5. Playwright UI run (visible Chrome, screenshot + timing per step): load ontology file, browse editor, import SOP/rule/decision graph, entity resolution, SPARQL, decisions view, graph view.
6. Compute coverage, reuse, cost; project to 1M SOPs; build HTML report.

## Measurements

Per step: pass/fail, duration (ms), errors, screenshot.
Per SOP: paragraphs, rules, classes, properties, LLM prompt/completion tokens, latency.
Coverage: % paragraphs referenced by ≥1 extracted rule; % paragraphs mentioning ≥1 ontology term; ontology terms not grounded in source text.
Reuse: classes/properties shared by ≥2 SOPs vs unique; reuse rate; dedup candidates.
Decisions: outcome vs expected, cited paragraphs valid, LLM vs rule-engine agreement, tokens per claim.
EGM: Goldfish findings by type/severity, fixes applied vs deferred, rule coverage before → after review, Goldfish catch rate on decisions, token overhead of review.

## Known limits of this design

- 3 SOPs and 3 claims: enough to exercise every workflow and show direction, not to estimate accuracy with confidence.
- Coverage is measured per paragraph (has ≥1 rule citing it; mentions ≥1 ontology term), lexically; it cannot judge whether a rule is semantically right — the Goldfish review and the claim outcomes are the semantic checks.
- Free endpoints change the served model without notice; the model reported in each response is recorded.

## Goldfish review of this plan (EGM) and how the Elephant resolved it

Reviewer: fresh-context subagent with EGM `agents/design_critic.md`, given only this plan, `pipeline.py`, `ui-tests.mjs` and the SOP files.

| # | Sev. | Finding | Resolution |
| --- | --- | --- | --- |
| 1 | Blocker | Arms differ in prompt, granularity, memory and decision input, so a gap can't be credited to the review | Fixed in reporting: baseline vs EGM is reported as a whole-pipeline comparison; the review effect is isolated inside EGM (draft → reviewed coverage; Elephant decision → Goldfish flag). Models served per arm are recorded and compared (`same_model_all_arms`). |
| 2 | Blocker | claim-C cited 424.32(a)(2); the signature rule is 424.32(a)(3); labels not pinned | Fixed: label cites 424.32(a)(3) with the quoted text. Also found by re-reading: 424.32(a)(2) requires diagnosis coding, which the fixtures lacked, so `diagnosis_coding` was added to every claim and all decisions re-run. Outcome names (pay/deny/return/pend) are this evaluation's vocabulary, stated as such. |
| 3 | Major | EGM reuse is designed in ("reuse these exact names"); name-only matching | Accepted: reuse is reported as a design effect of the Elephant's memory, not a quality score; shared nodes are listed for inspection. |
| 4 | Major | Coverage gain is scored by the metric the Goldfish optimises; lead-in paragraphs inflate the denominator | Partly fixed: lead-in paragraphs ("…the following:") are excluded. Goldfish-added rules are counted separately (`rules_from_goldfish`). Independent validation of those rules: deferred to a human. |
| 5 | Major | Goldfish decision tokens missing from per-claim cost; prices unsourced; projection not labelled | Fixed: per-claim cost includes the Goldfish check; truncation checked on every call; report labels every projection as an estimate with its formula and price assumptions. The 1,500-token cap was observed (completion_tokens = 1500, finish_reason = "length") on the first run. |
| 6 | Major | Rule engine runs on LLM-written facts, so agreement is self-consistency | Accepted: metric renamed "LLM ↔ rule-engine self-consistency" and counted when the engine infers the LLM's outcome. Deriving facts in code needs a fixed predicate vocabulary: deferred. |
| 7 | Major | UI tests check HTTP 200, not content; untested workflows; port default | Fixed: import asserts node count equals the file, decisions view asserts 3 claim decisions, upload asserts nodes added; default port 5174. Untested workflows (versions, alignments, URL/create load, reasoning UI) are listed as not tested in the report. |
| 8 | Major | Single sample, cache replays, same model for both roles | Accepted as limitation: N≥3 uncached repeats cost ~45 s per call on the free tier; deferred until FreeLLMAPI is available. Same model for Elephant and Goldfish is stated. |
| 9 | Nit | "Uses LLMOntologyGenerator" overstated | Fixed in wording: the pipeline uses Semantica's prompt builder and normaliser (`_build_prompt`, `_normalize_output`) and does its own HTTP call. |

## Goldfish review of the report (EGM) and how the Elephant resolved it

Reviewer: fresh-context subagent with EGM `agents/comprehension.md` + `agents/design_critic.md`, given only the report data, `out/results.json`, `out/ui-results.json`, this plan, `build_report.py` and the SOPs.

| # | Sev. | Finding | Resolution |
| --- | --- | --- | --- |
| 1 | Blocker | "Upper bound" of 13 unique nodes/SOP was below the measured 15/SOP | Fixed: Heaps fit β = 1.13 is noise from 3 points; projection now uses the measured rate (15/SOP) with raw (22/SOP) shown as the no-reuse bound. |
| 2 | Major | "Goldfish right in 3 of 3" conflated its flag with its suggested outcome | Fixed: flag right 3/3, suggested outcome matched label 2/3 (claim-A: suggested return, expected pay). |
| 3 | Major | Baseline claim-A engine inferred `deny(c1, deny)`; parser only read `outcome(...)` | Fixed: shared `engine_outcomes_of` in pipeline.py (with self-check) also reads outcome-named predicates; report shows deny (fail). New risk: LLM facts contradicted the claim (certification, ICD-9 wording). |
| 4 | Major | Engine column coloured by agreement with the LLM, green on a wrong outcome | Fixed: coloured against the expected outcome; column renamed. |
| 5 | Major | No usefulness verdict | Fixed: summary states wrong decisions released unflagged (baseline 1/3, EGM 0/3) and that it is not usable unattended. |
| 6 | Major | Arms differ beyond review; caveat hidden | Fixed: summary states it is a whole-pipeline comparison (rules sent 37 vs 12). |
| 7 | Major | Missed paragraphs not listed per arm | Fixed: paragraphs with no rule listed per arm and SOP; all items labelled by arm. |
| 8 | Major | Bar hid the 424.44 drop; "added" mislabelled | Fixed: bar drawn at the final value with "draft → final" label; column "added/rewritten by Goldfish". |
| 9 | Major | SPARQL 2 rows for 3 decisions unexplained | Fixed: note that claim-A cites no paragraph, so it has no trace. |
| 10 | Major | Wall time excludes throttling | Fixed: relabelled "LLM time", assumption states it excludes throttling/retries. Measured wall time not reported as throughput (free-tier throttling + cache replays). |
| 11 | Nit | "Every UI workflow" overstated; Create load missing | Fixed: "11 workflows in scope"; Create load and reasoning screen listed as not tested. |
| 12 | Nit | Dedup compared pairs with nodes | Fixed: 1,629 of 16,290 possible pairs (~181 nodes). |
| 13 | Nit | Coverage lead merged two metrics; "—" lead-ins counted | Partly fixed: two metrics defined separately. Excluding "—" lead-ins (e.g. 424.5(a)(1)) changes the pipeline metric: deferred to the next pipeline run. |
| 14 | Nit | False precision; 9 findings vs 8 bullets; "excluded" vs "partly fixed" | Fixed: estimates at 2 significant figures; 9th bullet added; wording matches this plan. |
