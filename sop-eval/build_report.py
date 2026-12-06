"""Build the self-contained HTML report from a pipeline run.

Reads out/results.json (pipeline.py), out/ui-results.json + out/shots/*.png (ui-tests.mjs) and
report-template.html; writes report.html with all data and screenshots inlined.
Measured values come straight from the run files; everything projected or priced is marked "estimate".
Usage: python sop-eval/build_report.py
"""
import base64
import json
import math
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "out"

# Assumed list prices, USD per 1M tokens (input, output). Verify before budgeting; prices change often.
PRICES = [
    ("Free tier (this run)", 0.0, 0.0),
    ("Hosted open-weights ~20B (assumed)", 0.05, 0.20),
    ("Small proprietary model (assumed)", 0.15, 0.60),
    ("Frontier model (assumed)", 3.00, 15.00),
]
PRICE_NOTE = ("Prices are assumptions for planning (USD per 1M tokens, Dec 2026), not quotes: open-weights hosting "
              "varies by provider, and proprietary list prices change. Token counts are measured; only the price is assumed.")
CONCURRENCY = 50          # assumed parallel LLM requests on a paid tier
BYTES_PER_NODE = 2_048    # assumed graph storage per node incl. text, properties and indexes
SCALES = [1_000, 10_000, 100_000, 1_000_000]


from pipeline import engine_outcomes_of  # same parser as the pipeline (fixed after the Goldfish review)


def sig(x, n=2):
    return float(f"{x:.{n}g}")  # estimates: 2 significant figures, no false precision


def pct(a, b):
    return 100 * a / b if b else 0.0


def usd(x):
    return "$0" if x == 0 else f"${x:,.4f}" if x < 0.01 else f"${x:,.2f}" if x < 1000 else f"${x:,.0f}"


def tok(u, k):
    return (u or {}).get(k) or 0


def img(rel):
    p = OUT / (rel or "missing")
    return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode() if rel and p.exists() else ""


def cost(pin, pout, p_tok, c_tok):
    return (p_tok * pin + c_tok * pout) / 1e6


def main():
    R = json.loads((OUT / "results.json").read_text(encoding="utf-8"))
    ui_file = OUT / "ui-results.json"
    UI = json.loads(ui_file.read_text(encoding="utf-8"))["results"] if ui_file.exists() else []
    B, E = R["modes"].get("baseline"), R["modes"].get("egm")
    arms = [m for m in (B, E) if m]
    main_arm = E or B
    nsops = len(main_arm["sops"])
    for m in arms:
        for c in m["claims"]:
            c["engine_outcomes"] = engine_outcomes_of(c["engine_inferred"])
            c["engine_agrees"] = c["llm_outcome"] in c["engine_outcomes"]

    # ---------- per-arm aggregates (measured) ----------
    def agg(m):
        sops, claims, calls = m["sops"], m["claims"], m["llm_calls"]
        ing = [c for c in calls if c["sop"] != "claim"]
        dec = [c for c in calls if c["sop"] == "claim"]
        paras = sum(s["normative_paragraphs"] for s in sops)
        covered = sum(round(s["coverage_rules_pct"] * s["normative_paragraphs"] / 100) for s in sops)
        return {
            "classes": sum(s["classes"] for s in sops), "properties": sum(s["properties"] for s in sops),
            "rules": sum(s["rules"] for s in sops), "paragraphs": paras,
            "rule_cov": pct(covered, paras),
            "term_cov": pct(sum(round(s["coverage_terms_pct"] * s["normative_paragraphs"] / 100) for s in sops), paras),
            "draft_rule_cov": pct(sum(round(s["draft_coverage_rules_pct"] * s["normative_paragraphs"] / 100) for s in sops), paras),
            "correct": sum(c["correct"] for c in claims), "claims": len(claims),
            "cit_valid": sum(c["citations_valid"] for c in claims),
            "consistent": sum(c["engine_agrees"] for c in claims),
            "flagged": sum(bool(c.get("flagged_for_human")) for c in claims),
            "gf_correct": sum(1 for c in claims if c.get("goldfish_correct")),
            "gf_outcome_ok": sum(1 for c in claims if (c.get("goldfish") or {}).get("correct_outcome") == c["expected"]),
            "wrong_unflagged": sum(1 for c in claims if not c["correct"] and not c.get("flagged_for_human")),
            "ing_p": sum(tok(c["usage"], "prompt_tokens") for c in ing), "ing_c": sum(tok(c["usage"], "completion_tokens") for c in ing),
            "dec_p": sum(tok(c["usage"], "prompt_tokens") for c in dec), "dec_c": sum(tok(c["usage"], "completion_tokens") for c in dec),
            "ing_calls": len(ing), "dec_calls": len(dec),
            "ing_lat": sum(c["latency_ms"] or 0 for c in ing), "gf_tok": sum(s.get("goldfish_tokens", 0) for s in sops),
            "reuse": m["reuse"],
        }
    A = {m["mode"]: agg(m) for m in arms}
    a = A[main_arm["mode"]]
    label = {"baseline": "Baseline", "egm": "Elephant-Goldfish"}

    per_sop_tokens = (a["ing_p"] + a["ing_c"]) / nsops
    per_sop_p, per_sop_c = a["ing_p"] / nsops, a["ing_c"] / nsops

    # ---------- scale projection (estimate) ----------
    cum = main_arm["reuse"]["cumulative"]
    u1, un = cum[0]["unique"], cum[-1]["unique"]
    beta_fit = math.log(un / u1) / math.log(len(cum)) if len(cum) > 1 and u1 else 1.0  # Heaps' law fit on measured points
    beta = min(beta_fit, 1.0)
    uniq_rate = un / len(cum)  # measured unique nodes per SOP after 3 SOPs
    raw_per_sop = cum[-1]["raw"] / len(cum)
    inst_per_sop = (sum(s["paragraphs"] for s in main_arm["sops"]) + a["rules"]) / nsops + 1
    lat_per_sop_s = a["ing_lat"] / 1000 / nsops
    rows, cost_series = [], {name: [] for name, *_ in PRICES[1:]}
    uniq_series, raw_series = [], []
    for n in SCALES:
        raw = raw_per_sop * n  # upper bound: no reuse at all
        # β ≥ 1 from 3 points is noise: fall back to reuse staying at the measured rate
        uniq = min(u1 * n ** beta, raw) if beta_fit < 1 else uniq_rate * n
        nodes = uniq + inst_per_sop * n
        hours = n * lat_per_sop_s / CONCURRENCY / 3600
        costs = [cost(pi, po, per_sop_p * n, per_sop_c * n) for _, pi, po in PRICES[1:]]
        for (name, *_), c in zip(PRICES[1:], costs):
            cost_series[name].append(max(c, 0.01))
        uniq_series.append(uniq)
        raw_series.append(raw)
        rows.append([f"{n:,}", f"{sig(per_sop_tokens * n / 1e6):,g} M", *[f"${sig(c):,g}" for c in costs],
                     f"{sig(hours):,g} h" if hours < 48 else f"{sig(hours / 24):,g} days",
                     f"{sig(uniq):,.0f}", f"{sig(raw):,.0f}", f"{sig(nodes / 1e6):,g} M", f"{sig(nodes * BYTES_PER_NODE / 1e9):,g} GB"])
    small_1m = "$" + format(sig(cost(PRICES[2][1], PRICES[2][2], per_sop_p * 1e6, per_sop_c * 1e6)), ",g")
    frontier_1m = "$" + format(sig(cost(PRICES[3][1], PRICES[3][2], per_sop_p * 1e6, per_sop_c * 1e6)), ",g")

    # ---------- sections ----------
    S = []
    ui_pass = sum(r["status"] == "pass" for r in UI)
    ui_detail = {r["id"]: r["detail"] or {} for r in UI}
    up_nodes = ui_detail.get("upload", {}).get("nodes_added", 0)
    dedup_nodes = up_nodes + R["graph_import"]["nodes"]
    dedup_flagged = ui_detail.get("dedup", {}).get("total_flagged", 0)
    findings = [
        f"Platform: Semantica Explorer has no SOP-upload → ontology screen and no claim-decision engine; generation and decisions ran through Semantica's library and an LLM, everything else through the UI ({ui_pass}/{len(UI)} UI tests passed).",
        *[f"{label[m]}: rule coverage {A[m]['rule_cov']:.0f}% of normative paragraphs, {A[m]['correct']}/{A[m]['claims']} claim decisions correct, "
          f"node reuse across SOPs {A[m]['reuse']['reuse_rate_pct']}%, {A[m]['ing_p'] + A[m]['ing_c']:,} ingestion tokens for {nsops} SOPs." for m in A],
    ]
    if E:
        findings.append(
            "Goldfish review changed rule coverage per SOP: "
            + ", ".join(f"{s['section']} {s['draft_coverage_rules_pct']:.0f}% → {s['coverage_rules_pct']:.0f}%" for s in E["sops"])
            + f" (overall {A['egm']['draft_rule_cov']:.0f}% → {A['egm']['rule_cov']:.0f}%; a drop means corrected rules now cite a different paragraph), "
            f"for {A['egm']['gf_tok']:,} tokens ({pct(A['egm']['gf_tok'], A['egm']['ing_p'] + A['egm']['ing_c']):.0f}% of ingestion). "
            f"The Goldfish flagged {A['egm']['flagged']} of {A['egm']['claims']} decisions for a human: its agree/disagree call was right in "
            f"{A['egm']['gf_correct']} of {A['egm']['claims']}, and its suggested outcome matched the label in {A['egm']['gf_outcome_ok']} of {A['egm']['claims']}.")
        findings.append(
            f"Usefulness: not usable unattended. Wrong decisions released without a human flag: Baseline {A['baseline']['wrong_unflagged']} of {A['baseline']['claims']}, "
            f"Elephant-Goldfish {A['egm']['wrong_unflagged']} of {A['egm']['claims']}, at the price of {A['egm']['flagged']} of {A['egm']['claims']} decisions going to a person. "
            "Useful as a drafting and triage aid with a human approver; the gate, not the accuracy, is what the review buys.")
        findings.append(
            "Baseline vs Elephant-Goldfish is a whole-pipeline comparison: the arms differ in extraction granularity, shared memory and rules sent to the decision "
            f"({B['claims'][0].get('rules_sent')} vs {E['claims'][0].get('rules_sent')}), so the accuracy gap cannot be credited to the review step.")
    findings += [
        f"Projected 1M SOPs (estimate): {per_sop_tokens * 1e6 / 1e9:,.2f} B tokens; {small_1m} on a small proprietary model, {frontier_1m} on a frontier model at assumed prices.",
        "Small sample: 3 SOPs, 3 claims, one sample per call. Treat every rate here as directional, not as an accuracy estimate.",
    ]
    S.append({"id": "summary", "title": "Executive Summary",
              "lead": "SOP → ontology → claim decision on Semantica 0.8.0, three public Medicare claims regulations, baseline vs Elephant-Goldfish Model (EGM).",
              "blocks": [
                  {"type": "cards", "items": [
                      {"label": "UI tests passed", "value": f"{ui_pass}/{len(UI)}", "kind": "measured"},
                      {"label": "SOPs ingested", "value": str(nsops), "kind": "measured", "detail": f"{sum(s['chars'] for s in main_arm['sops']):,} chars"},
                      *[{"label": f"Decisions correct · {label[m]}", "value": f"{A[m]['correct']}/{A[m]['claims']}", "kind": "measured"} for m in A],
                      *[{"label": f"Rule coverage · {label[m]}", "value": f"{A[m]['rule_cov']:.0f}%", "kind": "measured"} for m in A],
                      {"label": f"Tokens per SOP · {label[main_arm['mode']]}", "value": f"{per_sop_tokens:,.0f}", "kind": "measured"},
                      {"label": "Ingest 1M SOPs (small model)", "value": small_1m, "kind": "estimate"},
                  ]},
                  {"type": "list", "title": "Findings", "items": findings},
              ]})

    plan_inventory = [
        ["Ingest", "Parse documents (PDF/DOCX/HTML/XML/MD)", "semantica.parse (library)", "eCFR XML parsed by the harness"],
        ["Ontology generation", "LLM text → ontology", "LLMOntologyGenerator prompt + normaliser (library)", "pipeline.py"],
        ["Ontology Hub", "Load by file", "UI", "ui-tests: upload"],
        ["Ontology Hub", "Registry search", "UI", "ui-tests: registry"],
        ["Ontology Hub", "Editor browse + add class + propose", "UI", "ui-tests: editor, edit"],
        ["Ontology Hub", "SHACL generate", "UI", "ui-tests: shacl"],
        ["Ontology Hub", "Load by URL", "UI", "Not tested here (covered by healthcare-claims-walkthrough.mjs)"],
        ["Ontology Hub", "Load by Create (blank ontology)", "UI", "Not tested"],
        ["Ontology Hub", "Versions, alignments, health", "UI", "Not tested"],
        ["Reasoning", "Reasoning screen", "UI", "Not tested (API used instead)"],
        ["Graph", "Import JSON graph", "UI: Enrich → Import", "ui-tests: import"],
        ["Dedup", "Entity resolution scan", "UI: Enrich → Entity Resolution", "ui-tests: dedup"],
        ["Reasoning", "IF/THEN forward chaining", "/api/reason", "pipeline.py (API, no UI step)"],
        ["Query", "SPARQL", "UI: Analyze → SPARQL", "ui-tests: sparql"],
        ["Decisions", "List / chain / precedents", "UI: Decisions", "ui-tests: decisions"],
        ["Graph", "Explore canvas", "UI: Knowledge Explorer", "ui-tests: graph"],
    ]
    S.append({"id": "plan", "title": "Test Plan",
              "lead": "Written before testing (sop-eval/TEST_PLAN.md), then reviewed by a fresh-context Goldfish subagent and revised.",
              "blocks": [
                  {"type": "table", "title": "Feature inventory and test mapping", "columns": ["Area", "Feature", "Where", "Test"], "rows": plan_inventory},
                  {"type": "table", "title": "Experiment arms", "columns": ["Arm", "Extraction", "Review", "Claim decision"], "rows": [
                      ["Baseline", "Semantica prompt + one rule call per SOP, no shared memory", "none", "all rules sent"],
                      ["Elephant-Goldfish", "Elephant drafts per SOP section with the shared ontology as memory",
                       "Goldfish (fresh context) reviews each SOP draft; Elephant applies rule fixes, defers the rest",
                       "retrieved rules; Goldfish re-checks against cited text; disagreement → human"]]},
                  {"type": "list", "title": "Order", "ordered": True, "items": [
                      "Fetch 3 public SOPs, record URL and license", "Run both arms (timed, token-metered)", "Merge ontologies, measure reuse",
                      "Decide 3 hand-labelled claims, cross-check with /api/reason", "Playwright UI run with screenshots", "Coverage, cost, 1M projection, report"]},
                  {"type": "details", "title": "Goldfish review of the plan", "items": [{
                      "title": "9 findings (2 Blocker, 6 Major, 1 Nit); resolutions recorded in TEST_PLAN.md", "badges": ["blocker", "major"],
                      "list": ["Arms differ beyond the review step → review effect isolated inside EGM (draft vs reviewed)",
                               "Claim C cited the wrong paragraph; fixtures lacked diagnosis coding required by 424.32(a)(2) → fixed, all decisions re-run",
                               "Reuse is designed into EGM → reported as a design effect",
                               "Coverage denominator included lead-in paragraphs → partly fixed (':' lead-ins excluded); Goldfish-added rules not independently validated",
                               "Per-claim cost omitted the Goldfish check → included",
                               "Rule-engine agreement is self-consistency → renamed",
                               "UI tests checked HTTP 200 only → content assertions added",
                               "Single sample, same model in both roles → stated as limitations",
                               "'Uses LLMOntologyGenerator' overstated → reworded (prompt builder + normaliser only)"]}]},
              ]})

    stage_rows = []
    for m in arms:
        for s in m["sops"]:
            stage_rows.append([label[m["mode"]], s["section"], {"text": "pass", "badge": "pass"}, s["llm_calls"],
                               f"{s['latency_ms']['llm'] / 1000:,.1f}", f"{s['latency_ms']['normalize_owl'] / 1000:,.2f}",
                               f"{s['classes']} classes, {s['properties']} properties, {s['rules']} rules"])
    claim_rows, claim_details = [], []
    for m in arms:
        for c in m["claims"]:
            gf = c.get("goldfish") or {}
            claim_rows.append([label[m["mode"]], c["id"], c["expected"],
                               {"text": c["llm_outcome"], "badge": "pass" if c["correct"] else "fail"},
                               {"code": ", ".join(c["cited_paragraphs"]) or "none", "badge": "pass" if c["citations_valid"] else "fail"},
                               {"text": ", ".join(c["engine_outcomes"]) or "no outcome", "badge": "pass" if c["engine_outcomes"] == [c["expected"]] else "fail" if c["engine_outcomes"] else "warn"},
                               {"text": f"{gf.get('verdict')} → {gf.get('correct_outcome')}", "badge": "warn" if c.get("flagged_for_human") else "pass"} if gf else "–"])
            claim_details.append({"title": f"{label[m['mode']]} · {c['id']}: {c['llm_outcome']} (expected {c['expected']})",
                                  "badges": ["pass" if c["correct"] else "fail"], "text": c["reasoning"],
                                  "list": [f"Facts: {json.dumps(c['facts'])}", f"Expected because: {c['expected_why']}",
                                           *([f"Goldfish: {gf.get('verdict')} ({gf.get('severity')}): {gf.get('detail')}"] if gf else []),
                                           f"LLM facts for the rule engine: {'; '.join(map(str, c['llm_facts']))}",
                                           f"Rule-engine inferences: {'; '.join(c['engine_inferred']) or 'none'}"]})
    S.append({"id": "functional", "title": "Functional Results",
              "lead": f"The {len(UI)} UI workflows in scope, driven by Playwright in a visible Chrome window (untested workflows are listed in the Test Plan); pipeline stages and claim decisions measured per run.",
              "blocks": [
                  {"type": "cards", "items": [
                      {"label": "UI tests passed", "value": f"{ui_pass}/{len(UI)}", "kind": "measured"},
                      {"label": "UI suite time", "value": f"{sum(r['ms'] for r in UI) / 1000:,.0f} s", "kind": "measured"},
                      {"label": "Graph imported", "value": f"{R['graph_import']['nodes']} nodes", "kind": "measured", "detail": f"{R['graph_import']['edges']} edges"},
                      {"label": "Same model in all arms", "value": "yes" if R.get("same_model_all_arms") else "no", "kind": "measured",
                       "detail": ", ".join(sorted({x for v in R.get("models_seen", {}).values() for x in v}))},
                  ]},
                  {"type": "table", "title": "UI tests (Playwright)", "columns": ["#", "Feature", "Steps", "Result", {"h": "Time (s)", "num": True}, "Detail / error"],
                   "rows": [[str(i + 1).zfill(2), r["feature"], " → ".join(r["steps"]), {"text": r["status"], "badge": r["status"]},
                             f"{r['ms'] / 1000:,.1f}", {"code": r["error"] or (json.dumps(r["detail"]) if r["detail"] else "")}]
                            for i, r in enumerate(UI)]},
                  {"type": "list", "title": "Notes on passing tests", "items": [
                      f"SPARQL traceability returned {next((r['detail'] or {}).get('rows') for r in UI if r['id'] == 'sparql')} rows for {len(main_arm['claims'])} decisions: "
                      + ", ".join(c['id'] for c in main_arm['claims'] if not c['cited_paragraphs']) + " cites no SOP paragraph, so it has no trace.",
                      "Each test asserts content (node counts, decision count, rows > 0), not only HTTP 200; it does not judge whether the content is right."]},
                  {"type": "table", "title": "Platform defects observed (server log + source)", "columns": ["Defect", "Severity", "Evidence", "Effect"], "rows": [
                      ["Windows: ontology upload written in text mode", {"text": "major", "badge": "major"},
                       {"code": "explorer/routes/ontology.py:1541 NamedTemporaryFile(mode=\"w\")"},
                       "CRLF uploads become \\r\\r\\n; OntologyIngestor fails and the route silently falls back to basic parsing (still HTTP 200). Seen on the first run; the harness now writes LF files."],
                      ["Editor 'Propose' sends author \"user\"", {"text": "major", "badge": "major"},
                       {"code": "OntologyEditor.tsx saveDraft → PATCH /api/ontology/draft; change_log.py:81"},
                       "Draft is saved but the change-log entry is rejected (\"Invalid email format: user\"), so edits made in the UI have no audit entry."],
                      ["Dedup over-flags", {"text": "major", "badge": "major"},
                       {"code": json.dumps(next((r["detail"] for r in UI if r["id"] == "dedup"), None))},
                       f"About {dedup_nodes} nodes in the graph at scan time ({up_nodes} ontology + {R['graph_import']['nodes']} imported) give {dedup_nodes * (dedup_nodes - 1) // 2:,} possible pairs; "
                       f"{dedup_flagged:,} flagged ({pct(dedup_flagged, dedup_nodes * (dedup_nodes - 1) // 2):.0f}% of all pairs) at the default threshold: too many to review without tuning or blocking."],
                      ["Live graph updates rejected", {"text": "minor", "badge": "nit"},
                       {"code": "WebSocket /ws/graph-updates 403"}, "Knowledge Explorer loads by REST but gets no live updates in anonymous local mode."],
                  ]},
                  {"type": "table", "title": "Pipeline stages", "columns": ["Arm", "SOP", "Result", {"h": "LLM calls", "num": True},
                                                                           {"h": "LLM time (s)", "num": True}, {"h": "Normalise+OWL (s)", "num": True}, "Output"],
                   "rows": stage_rows},
                  {"type": "table", "title": "Claim decisions", "columns": ["Arm", "Claim", "Expected", "LLM decision", "Cited", "Rule engine on LLM facts (vs expected)", "Goldfish check"],
                   "rows": claim_rows},
                  {"type": "details", "title": "Decision reasoning", "items": claim_details},
                  {"type": "shots", "title": "Screenshots", "items": [{"src": img(r["screenshot"]), "caption": f"{str(i + 1).zfill(2)} · {r['feature']}",
                                                                       "badge": r["status"]} for i, r in enumerate(UI)]},
              ]})

    cov_rows = []
    for m in arms:
        for s in m["sops"]:
            cov_rows.append([label[m["mode"]], s["section"], s["normative_paragraphs"], s["classes"], s["properties"], s["subclass_links"],
                             s["rules"], f"{s['rules_with_valid_paragraph']}/{s['rules']}", s.get("rules_from_goldfish", 0),
                             f"{s['draft_coverage_rules_pct']}%", f"{s['coverage_rules_pct']}%", f"{s['coverage_terms_pct']}%"])
    issues = []
    for m in arms:
      for s in m["sops"]:
        al = label[m["mode"]]
        if s.get("paragraphs_without_rule"):
            issues.append({"title": f"{al} · {s['section']}: paragraphs with no extracted rule ({len(s['paragraphs_without_rule'])})",
                           "badges": ["measured"], "list": s["paragraphs_without_rule"]})
        if s["uncovered_paragraphs"]:
            issues.append({"title": f"{al} · {s['section']}: paragraphs with no rule and no ontology term ({len(s['uncovered_paragraphs'])})",
                           "badges": ["measured"], "list": [f"{p['id']}: {p['text'][:220]}" for p in s["uncovered_paragraphs"]]})
        if s["lexically_ungrounded_terms"]:
            issues.append({"title": f"{al} · {s['section']}: ontology terms not found literally in the SOP ({len(s['lexically_ungrounded_terms'])})",
                           "badges": ["measured"], "note": "Lexical check: a synonym in the text still counts as 'not found'. Review these by hand.",
                           "list": s["lexically_ungrounded_terms"]})
        rev = s.get("review") or {}
        if rev.get("findings"):
            issues.append({"title": f"{al} · {s['section']}: Goldfish review: {len(rev['findings'])} findings, {rev['applied']} applied, {len(rev['deferred'])} deferred to a human",
                           "badges": sorted({str(f.get('severity', 'nit')).lower() for f in rev["findings"]}),
                           "text": f"Goldfish paraphrase: {rev.get('paraphrase', '')}",
                           "list": [f"[{f.get('severity')}] {f.get('type')} @ {f.get('paragraph')}: {f.get('detail')}" for f in rev["findings"]]})
    cov_cards = []
    for m in A:
        cov_cards += [{"label": f"Rule coverage · {label[m]}", "value": f"{A[m]['rule_cov']:.0f}%", "kind": "measured",
                       "detail": f"Elephant draft {A[m]['draft_rule_cov']:.0f}%" if m == "egm" else None},
                      {"label": f"Term coverage · {label[m]}", "value": f"{A[m]['term_cov']:.0f}%", "kind": "measured"},
                      {"label": f"Classes / props / rules · {label[m]}", "value": f"{A[m]['classes']} / {A[m]['properties']} / {A[m]['rules']}", "kind": "measured"}]
    S.append({"id": "coverage", "title": "Ontology Coverage",
              "lead": "Two metrics per normative paragraph (lead-ins ending in ':' excluded): rule coverage = cited by ≥1 extracted rule; term coverage = mentions ≥1 ontology term.",
              "blocks": [
                  {"type": "cards", "items": cov_cards},
                  [{"type": "bars", "title": "Rule coverage by SOP and arm", "max": 100, "unit": "%",
                    "items": [{"label": f"{label[m['mode']]} · {s['section']}", "value": s["coverage_rules_pct"]} for m in arms for s in m["sops"]]},
                   {"type": "bars", "title": f"Elephant draft → after Goldfish review", "max": 100, "unit": "%",
                    "series": [{"name": "after review, from draft", "color": "#9aa3b2"}, {"name": "net gain from review", "color": "#1f8a4c"}],
                    "items": [{"label": s["section"], "values": [min(s["draft_coverage_rules_pct"], s["coverage_rules_pct"]), max(s["coverage_rules_pct"] - s["draft_coverage_rules_pct"], 0)],
                               "display": f"{s['draft_coverage_rules_pct']:.0f}% → {s['coverage_rules_pct']:.0f}%"} for s in main_arm["sops"]]}],
                  {"type": "table", "title": "Per SOP", "columns": ["Arm", "SOP", {"h": "Normative ¶", "num": True}, {"h": "Classes", "num": True},
                                                                   {"h": "Props", "num": True}, {"h": "Subclass", "num": True}, {"h": "Rules", "num": True},
                                                                   {"h": "Rules → valid ¶", "num": True}, {"h": "Rules added/rewritten by Goldfish", "num": True},
                                                                   {"h": "Draft rule cov.", "num": True}, {"h": "Rule cov.", "num": True}, {"h": "Term cov.", "num": True}],
                   "rows": cov_rows},
                  {"type": "details", "title": "Missed or questionable content", "items": issues},
                  {"type": "flow", "title": "How the ontology is generated", "stages": [
                      {"title": "1 · Parse", "tags": ["deterministic"], "detail": "eCFR XML → paragraphs with legal IDs, e.g. 424.44(a)(1); Markdown copy saved."},
                      {"title": "2 · Elephant draft", "tags": ["llm"], "detail": "Per top-level section: classes, properties and IF/THEN rules, reusing names from the shared ontology memory."},
                      {"title": "3 · Goldfish review", "tags": ["llm"], "detail": "Fresh context: SOP text + draft only. Paraphrase, then missing/wrong rules, ungrounded nodes, ambiguity."},
                      {"title": "4 · Resolve", "tags": ["deterministic"], "detail": "Apply missing/wrong-rule fixes; defer node removals and ambiguity to a human."},
                      {"title": "5 · Normalise + OWL", "tags": ["deterministic"], "detail": "Semantica _normalize_output and OWLGenerator → Turtle; merged by normalised name."},
                      {"title": "6 · Load + link", "tags": ["deterministic"], "detail": "Explorer: ontology via Ontology Hub; paragraphs, rules, claims, decisions via Import; SPARQL for traceability."},
                  ]},
              ]})

    re_ = main_arm["reuse"]
    reuse_cards = []
    for m in A:
        r_ = A[m]["reuse"]
        reuse_cards += [{"label": f"Reuse rate · {label[m]}", "value": f"{r_['reuse_rate_pct']}%", "kind": "measured",
                         "detail": f"{r_['shared_nodes']} shared of {r_['unique_nodes']} unique"},
                        {"label": f"Dedup saving · {label[m]}", "value": f"{r_['dedup_saving_pct']}%", "kind": "measured",
                         "detail": f"{r_['raw_nodes']} raw → {r_['unique_nodes']}"}]
    S.append({"id": "reuse", "title": "Node Reuse",
              "lead": "Schema nodes (classes + properties) matched across SOPs by normalised name. In EGM the Elephant is told to reuse known names, so higher reuse is a design effect, not a quality score.",
              "blocks": [
                  {"type": "cards", "items": reuse_cards},
                  [{"type": "bars", "title": f"Cumulative unique vs raw nodes · {label[main_arm['mode']]}",
                    "series": [{"name": "unique", "color": "#2a5bd7"}, {"name": "duplicates removed", "color": "#c9d4f2"}],
                    "items": [{"label": c["label"], "values": [c["unique"], c["raw"] - c["unique"]], "display": c["unique"]} for c in re_["cumulative"]],
                    "note": f"Heaps' law fit on these points: unique ≈ {u1} × n^{beta_fit:.2f} (estimate; {len(cum)} points). "
                            + (f"β ≥ 1 is noise from 3 SOPs on different topics; the projection instead keeps reuse at the measured rate ({un} unique / {len(cum)} SOPs = {uniq_rate:.0f} per SOP), with raw ({raw_per_sop:.0f} per SOP) as the no-reuse bound." if beta_fit >= 1 else "")},
                   {"type": "list", "title": "How duplicates are resolved", "items": [
                       "Names are split on case, lower-cased and stemmed; class and property keys are kept apart.",
                       "Same key in two SOPs = one node; the first definition is kept (merged-ontology-*.ttl).",
                       f"{re_['exact_name_matches']} shared nodes matched by exact name; {re_['merged_by_normalisation']} merged spelling variants.",
                       "Explorer Entity Resolution (Semantica DuplicateDetector) runs on the imported graph as a second pass (UI test 'dedup').",
                       "Not handled: synonyms with different names, and the same name with a different meaning; needs embeddings or a human."]}],
                  {"type": "table", "title": "Shared nodes", "columns": ["Node", "Kind", "In SOPs"],
                   "rows": [[" / ".join(x["names"]), x["key"].split(":")[0], ", ".join(x["sops"])] for x in re_["shared"]]},
                  {"type": "table", "title": "Unique to one SOP", "columns": ["SOP", {"h": "Count", "num": True}, "Nodes"],
                   "rows": [[k, len(v), ", ".join(v)] for k, v in re_["per_sop_unique"].items()]},
              ]})

    calls_rows = [[label[m["mode"]], c["tag"], c.get("role") or "draft", c.get("model") or "?", f"{tok(c['usage'], 'prompt_tokens'):,}",
                   f"{tok(c['usage'], 'completion_tokens'):,}", f"{(c['latency_ms'] or 0) / 1000:,.1f}"] for m in arms for c in m["llm_calls"]]
    model_rows = []
    for name, pi, po in PRICES:
        row = [name, f"${pi:.2f}", f"${po:.2f}"]
        for m in A:
            row += [usd(cost(pi, po, A[m]["ing_p"] / nsops, A[m]["ing_c"] / nsops)),
                    usd(cost(pi, po, A[m]["dec_p"] / A[m]["claims"], A[m]["dec_c"] / A[m]["claims"]))]
        model_rows.append(row)
    cost_cards = []
    for m in A:
        cost_cards += [{"label": f"Tokens / SOP ingest · {label[m]}", "value": f"{(A[m]['ing_p'] + A[m]['ing_c']) / nsops:,.0f}", "kind": "measured",
                        "detail": f"{A[m]['ing_calls'] / nsops:.1f} calls per SOP"},
                       {"label": f"Tokens / claim · {label[m]}", "value": f"{(A[m]['dec_p'] + A[m]['dec_c']) / A[m]['claims']:,.0f}", "kind": "measured",
                        "detail": "incl. Goldfish check" if m == "egm" else "single call"}]
    S.append({"id": "cost", "title": "Cost Analysis",
              "lead": "Token counts are measured from each API response's usage field. Prices are assumptions; this run cost $0 on a free endpoint.",
              "blocks": [
                  {"type": "cards", "items": cost_cards},
                  {"type": "table", "title": "Measured tokens per LLM call", "badge": "measured",
                   "columns": ["Arm", "Call", "Role", "Model (reported)", {"h": "Prompt", "num": True}, {"h": "Completion", "num": True}, {"h": "Latency (s)", "num": True}],
                   "rows": calls_rows},
                  {"type": "table", "title": "Cost per SOP and per claim at assumed prices", "badge": "estimate",
                   "columns": ["Model tier", {"h": "$/1M in", "num": True}, {"h": "$/1M out", "num": True},
                               *[x for m in A for x in ({"h": f"Per SOP · {label[m]}", "num": True}, {"h": f"Per claim · {label[m]}", "num": True})]],
                   "rows": model_rows},
                  {"type": "text", "text": PRICE_NOTE + " Formula: cost = prompt_tokens × input price + completion_tokens × output price."},
              ]})

    S.append({"id": "scale", "title": "Scalability Projection", "badge": "estimate",
              "lead": f"Extrapolated from the measured {label[main_arm['mode']]} run ({nsops} SOPs averaging {sum(s['chars'] for s in main_arm['sops']) / nsops:,.0f} characters). Nothing here was run at scale.",
              "blocks": [
                  {"type": "cards", "items": [
                      {"label": "Tokens for 1M SOPs", "value": f"{per_sop_tokens * 1e6 / 1e9:,.2f} B", "kind": "estimate"},
                      {"label": f"LLM time @ {CONCURRENCY} parallel", "value": rows[-1][5], "kind": "estimate", "detail": "excludes throttling and retries"},
                      {"label": "Unique schema nodes @ 1M", "value": rows[-1][6], "kind": "estimate", "detail": f"reuse at measured rate; no-reuse bound {rows[-1][7]}"},
                      {"label": "Graph storage @ 1M", "value": rows[-1][9], "kind": "estimate"},
                  ]},
                  [{"type": "chart", "title": "Ingestion cost by model tier", "x": [f"{n:,}" for n in SCALES], "prefix": "$",
                    "series": [{"name": k, "values": v} for k, v in cost_series.items()]},
                   {"type": "chart", "title": "Schema nodes: unique vs raw", "x": [f"{n:,}" for n in SCALES],
                    "series": [{"name": "unique (measured reuse rate)" if beta_fit >= 1 else "unique (Heaps fit)", "values": uniq_series}, {"name": "raw, no dedup", "values": raw_series, "dashed": True}]}],
                  {"type": "table", "title": "Projection", "columns": ["SOPs", {"h": "Tokens", "num": True}, *[{"h": n, "num": True} for n, *_ in PRICES[1:]],
                                                                       {"h": f"LLM time @{CONCURRENCY} parallel", "num": True}, {"h": "Unique schema nodes", "num": True}, {"h": "No-reuse bound", "num": True},
                                                                       {"h": "Graph nodes", "num": True}, {"h": "Storage", "num": True}], "rows": rows},
                  {"type": "list", "title": "Assumptions", "items": [
                      f"Tokens and LLM latency per SOP = measured average of this run ({per_sop_tokens:,.0f} tokens, {lat_per_sop_s:,.0f} s); real SOPs are often longer, and cost scales roughly linearly with length.",
                      f"{CONCURRENCY} parallel LLM requests (paid tier); free tiers cannot sustain this.",
                      f"Schema growth: Heaps' law fit on {len(cum)} points gives β = {beta_fit:.2f}; " + (f"β ≥ 1 is noise, so unique nodes grow at the measured {uniq_rate:.0f} per SOP (no-reuse bound: {raw_per_sop:.0f} per SOP). A single domain's vocabulary usually saturates, so real growth is likely lower." if beta_fit >= 1 else "capped at the raw count."),
                      "LLM time = measured per-call model latency only. It excludes rate-limit throttling (the free tier allowed 1 reply / 45 s, which dominated this run's wall time), retries and queueing; measured wall time on the free tier is not a throughput figure.",
                      "Estimates are rounded to 2 significant figures.",
                      f"Instance nodes per SOP = paragraphs + rules + 1 ({inst_per_sop:,.0f}); {BYTES_PER_NODE:,} bytes per node incl. text and indexes.",
                      "Claim decisions are not in the ingestion totals; see per-claim cost.",
                      PRICE_NOTE]},
                  {"type": "table", "title": "Bottlenecks", "columns": ["Bottleneck", "Why it bites at 1M", "Mitigation"], "rows": [
                      ["LLM throughput and rate limits", "Billions of tokens; provider TPM/RPM caps and retries dominate wall time", "Batch APIs, several providers behind a router, content-hash caching, a cheaper model for drafts and a stronger one for Goldfish review"],
                      ["Deduplication / entity resolution", "Name matching is linear, but synonyms need similarity search; naive pairwise comparison is O(n²)", "Blocking + ANN embedding search, a canonical-ID registry (the Elephant memory) with human-approved merges"],
                      ["Graph database", "Semantica Explorer keeps the graph in memory in one process", "Persistent graph store partitioned by SOP family; Explorer as a view"],
                      ["Review capacity", "Deferred Goldfish findings grow linearly with SOPs", "Severity triage, sampling of Nit findings, auto-apply only cited rule additions"],
                      ["Provenance and versioning", "SOPs change; each rule must trace to a paragraph version", "Store paragraph hashes and SOP versions on every rule; re-run only changed sections"]]},
              ]})

    S.append({"id": "stack", "title": "Tech Stack",
              "lead": "Recommended for 1M SOPs. Each choice trades cost, control and operational load.",
              "blocks": [{"type": "table", "columns": ["Layer", "Recommendation", "Why", "Tradeoffs", "Alternatives"], "rows": [
                  ["Ingestion & parsing", "Docling / Unstructured workers on a queue", "Layout-aware PDF/DOCX parsing; Semantica already wraps Docling", "CPU-heavy; OCR adds cost", "Apache Tika, cloud document AI"],
                  ["Orchestration", "Temporal (or Airflow for batch)", "Durable, retryable per-SOP workflows with idempotent steps", "Another service to run", "Prefect, Step Functions, Ray"],
                  ["LLM (Elephant draft)", "Mid-size open-weights model on vLLM, or a batch API", "Cheap at volume; drafts are reviewed anyway", "Self-hosting needs GPUs and ops", "Small proprietary models via batch APIs"],
                  ["LLM (Goldfish review)", "A stronger model from a different family than the drafter", "Reviewer independence is the point of EGM", "Higher cost per token; runs only on drafts", "Same model with a fresh context (weaker independence, as in this run)"],
                  ["LLM gateway", "LiteLLM (production) or FreeLLMAPI (experiments)", "One API, quotas, content-hash cache, failover", "Extra hop; free-tier aggregation is for experiments only", "Direct provider SDKs"],
                  ["Vector store", "pgvector up to ~100M vectors, else Qdrant", "Synonym search for dedup and rule retrieval", "pgvector tuning at the top end", "Milvus, OpenSearch k-NN"],
                  ["Graph database", "Neo4j or FalkorDB; an RDF store (GraphDB, Stardog) if OWL reasoning is required", "Persistent, queryable, scales beyond one process", "Licensing; RDF vs property-graph split", "Amazon Neptune, Semantica graph_store backends"],
                  ["Rules / decisions", "Deterministic rule engine over extracted IF/THEN rules; LLM only to extract facts from claims", "Auditable and repeatable", "Rules need curation", "Drools, OPA; LLM-only decisions (not auditable)"],
                  ["Monitoring", "OpenTelemetry + Langfuse (LLM traces, cost) + Prometheus/Grafana", "Cost, latency, error and finding rates per SOP", "Trace storage cost", "Arize Phoenix, Helicone, Datadog"],
                  ["Human review", "Queue fed by deferred Goldfish findings and flagged decisions", "Keeps a person as the final approver, as EGM intends", "Reviewer time", "Label Studio, Argilla"]]}]})

    S.append({"id": "risks", "title": "Risks and Limitations", "lead": "What this evaluation cannot show, and where the platform needs people.",
              "blocks": [
                  {"type": "table", "columns": ["Risk", "Severity", "Detail"], "rows": [
                      ["Tiny sample", {"text": "high", "badge": "high"}, "3 SOPs and 3 claims, one sample per call; one answer can swing a rate. Re-run with ≥3 uncached repeats before relying on them."],
                      ["Free endpoints", {"text": "high", "badge": "high"}, "Served model, rate limits and output caps change without notice; replies were capped at 1,500 completion tokens, so the baseline prompt carries a size cap."],
                      ["Same model in both EGM roles", {"text": "medium", "badge": "medium"}, "Goldfish independence comes from a fresh context only, not from a different model."],
                      ["LLM fact extraction", {"text": "high", "badge": "high"}, "The rule engine runs on facts the LLM wrote. For baseline claim-A the LLM set certification = false although the claim says present, and diagnosis coding = false because 424.32(a)(2) still says ICD-9-CM while the claim has ICD-10-CM codes; the engine then inferred deny for a payable claim. Facts should be derived in code from structured claim fields."],
                      ["Stale SOP text", {"text": "medium", "badge": "medium"}, "The eCFR text of 424.32(a)(2) names ICD-9-CM; applied literally it rejects every current claim. A person must map regulation wording to current practice."],
                      ["Lexical coverage", {"text": "medium", "badge": "medium"}, "Coverage counts citations and term mentions; it does not prove a rule is right."],
                      ["Outcome vocabulary", {"text": "medium", "badge": "medium"}, "pay/deny/return/pend are this evaluation's labels; the regulations do not name outcomes."],
                      ["Platform gaps", {"text": "medium", "badge": "medium"}, "No SOP-upload-to-ontology UI and no decision engine in Semantica Explorer; the Explorer graph is in memory."],
                      ["Regulations ≠ SOPs", {"text": "low", "badge": "low"}, "Public regulations stand in for SOPs; internal SOPs are longer and less formal."]]},
                  {"type": "list", "title": "Where a human must step in", "items": [
                      "Approve or reject deferred Goldfish findings (ungrounded nodes, ambiguity).",
                      "Decide every claim the Goldfish flagged, and confirm any adverse decision (deny/return) before it is sent.",
                      "Confirm merges of nodes that share a name but may differ in meaning, and merge synonyms.",
                      "Own the outcome vocabulary and the mapping from regulation text to operational actions.",
                      "Re-validate rules when an SOP changes."]},
                  {"type": "details", "title": "Goldfish review of this report", "items": [{
                      "title": "14 findings (1 Blocker, 9 Major, 4 Nit): 13 fixed, 1 partly fixed; resolutions in TEST_PLAN.md", "badges": ["blocker", "major"],
                      "list": ["Node projection 'upper bound' was below the measured value → measured rate used, raw shown as bound",
                               "Rule engine's deny on baseline claim-A was hidden by the outcome parser → parser fixed, shown as fail",
                               "Goldfish flag accuracy vs suggested-outcome accuracy separated; usefulness verdict and arm caveat added to the summary",
                               "Missed paragraphs listed per arm; coverage bars show the 424.44 drop; SPARQL trace gap explained",
                               "Deferred: excluding '—' lead-ins from the coverage denominator needs a pipeline re-run"]}]},
              ]})

    S.append({"id": "sources", "title": "Sources", "blocks": [{"type": "table", "columns": ["Item", "URL", "License / terms"], "rows": [
        *[[s["title"], {"href": s["url"]}, s["license"]] for s in main_arm["sops"]],
        ["eCFR API (source XML)", {"href": "https://www.ecfr.gov/developers/documentation/api/v1"}, "US government service"],
        ["Semantica 0.8.0", {"href": "https://github.com/semantica-agi/semantica"}, "See repository license"],
        ["Elephant-Goldfish Model", {"href": "https://github.com/google/elephant-goldfish-model"}, "Apache-2.0"],
        ["FreeLLMAPI", {"href": "https://github.com/tashfeenahmed/freellmapi"}, "MIT; personal experimentation only, per its README"],
        ["LLM endpoint used for this run", {"href": R["endpoint"]}, "Free tier; the provider's terms"],
    ]}]})

    data = {"meta": {"title": "SOP → Ontology → Claim Decision: Functional Test and Analysis",
                     "subtitle": f"Semantica Explorer + Elephant-Goldfish Model · endpoint {R['endpoint']} · run {R['run_at']}",
                     "short_title": "SOP Evaluation", "run_date": R["run_at"][:10],
                     "footer": "Generated by sop-eval/build_report.py from out/results.json and out/ui-results.json. Template: sop-eval/report-template.html."},
            "sections": S}
    tpl = (HERE / "report-template.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    out = HERE / "report.html"
    out.write_text(tpl.replace("/*__REPORT_DATA__*/", payload), encoding="utf-8")
    assert "/*__REPORT_DATA__*/" not in out.read_text(encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB): {len(S)} sections, {len(UI)} UI results")


if __name__ == "__main__":
    main()
