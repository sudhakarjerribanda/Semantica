"""SOP -> ontology -> claim decision pipeline on Semantica, with measurements.

Stages per SOP: parse eCFR XML into paragraphs -> LLM ontology with Semantica's own
prompt (LLMOntologyGenerator._build_prompt) -> Semantica normalisation -> LLM rule
extraction -> OWL via Semantica OWLGenerator. Then: merge + node reuse, coverage,
claim decisions (LLM) cross-checked with the Explorer rule engine (/api/reason).

LLM: free keyless OpenAI-compatible endpoint (text.pollinations.ai). Responses are
cached in out/llm/ so re-runs reuse the measured calls instead of re-billing them.

Usage: semantica/.venv/Scripts/python.exe sop-eval/pipeline.py
Modes: baseline (one call per SOP, no memory, no review) and egm (Elephant-Goldfish Model: draft with memory, fresh-context review, resolve).
Usage: ... pipeline.py [baseline] [egm]. Writes out/results.json, merged ontologies, out/explorer-import.json.
"""
import hashlib
import json
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from semantica.ontology.llm_generator import LLMOntologyGenerator
from semantica.ontology.owl_generator import OWLGenerator

HERE = Path(__file__).parent
OUT = HERE / "out"
(OUT / "llm").mkdir(parents=True, exist_ok=True)
import os

def _env_local():
    f = HERE.parent / ".env.local"
    return dict(l.split("=", 1) for l in f.read_text().splitlines() if "=" in l and not l.startswith("#")) if f.exists() else {}

# FreeLLMAPI (self-hosted router over free providers) when its unified key is in .env.local, else the keyless endpoint.
_KEY = os.environ.get("FREELLMAPI_KEY") or _env_local().get("FREELLMAPI_KEY", "")
LLM_URL = "http://127.0.0.1:3001/v1/chat/completions" if _KEY else "https://text.pollinations.ai/openai"
LLM_MODEL = os.environ.get("LLM_MODEL", "auto" if _KEY else "openai")
PACE_S = 2 if _KEY else 46  # the keyless endpoint allows 1 reply per 45 s per IP
API = "http://127.0.0.1:8000"
BASE = "https://example.org/claims-sop#"  # one namespace for all SOPs so shared concepts collide
LICENSE = "Public domain (US federal government work, 17 U.S.C. 105)"
SOPS = [
    ("424.5", "Basic conditions (for payment)"),
    ("424.32", "Basic requirements for all claims"),
    ("424.44", "Time limits for filing claims"),
]


# ---------- parsing ----------
def parse_sop(section):
    root = ET.parse(HERE / "sops" / f"cfr-{section}.xml").getroot()
    title = " ".join(root.findtext("HEAD", "").split())
    paras, path = [], []
    for p in root.iter("P"):
        text = " ".join("".join(p.itertext()).split())
        if not text:
            continue
        m = re.match(r"^\(([a-zA-Z]+|\d+)\)", text)
        if m:
            mark = m.group(1)
            if mark.isdigit():
                level = 1
            elif mark.isupper():  # (A), (B) under a roman numeral
                level = 3
            elif re.fullmatch(r"[ivx]+", mark) and len(path) >= 2:
                level = 2
            else:
                level = 0
            path = path[:level] + [mark]
            # "(a) Title. (1) text" opens two levels in one paragraph
            m2 = re.match(r"^\([a-z]+\)\s*[^()]*?[.—-]\s*\((\d+)\)", text)  # "(d) Title.(1)" or "(d) Title—(1)"
            if level == 0 and m2:
                path.append(m2.group(1))
        pid = f"{section}" + "".join(f"({x})" for x in path)
        paras.append({"id": pid, "text": text})
    md = f"# {title}\n\nSource: {source_url(section)}\n\n" + "\n\n".join(f"**{p['id']}** {p['text']}" for p in paras)
    (HERE / "sops" / f"cfr-{section}.md").write_text(md, encoding="utf-8")
    return title, paras


def source_url(section):
    return f"https://www.ecfr.gov/current/title-42/chapter-IV/subchapter-B/part-424/section-{section}"


# ---------- LLM ----------
def llm(prompt, tag):
    key = hashlib.sha256(((LLM_URL + LLM_MODEL) * bool(_KEY) + prompt).encode()).hexdigest()[:16]
    cache = OUT / "llm" / f"{tag}-{key}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    body = json.dumps({"model": LLM_MODEL, "max_tokens": 8000, "messages": [{"role": "user", "content": prompt}]}).encode()
    for attempt in range(6):
        req = urllib.request.Request(LLM_URL, body, {"Content-Type": "application/json", "User-Agent": "sop-eval",
                                                **({"Authorization": f"Bearer {_KEY}"} if _KEY else {})})
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                resp = json.loads(r.read())
            break
        except Exception as e:  # free tier: rate limits and transient errors
            print(f"  LLM {tag} attempt {attempt + 1} failed: {e}", file=sys.stderr)
            time.sleep(PACE_S + 4)
    else:
        raise RuntimeError(f"LLM call {tag} failed after retries")
    content = resp["choices"][0]["message"]["content"]
    rec = {"tag": tag, "endpoint": LLM_URL, "model": resp.get("model"), "usage": resp.get("usage", {}),
           "finish_reason": resp["choices"][0].get("finish_reason"),
           "latency_ms": round((time.perf_counter() - t0) * 1000), "content": content,
           "prompt_chars": len(prompt)}
    cache.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    time.sleep(PACE_S)
    return rec


def parse_json(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"no JSON in LLM output: {text[:200]}")
    return json.loads(m.group(0))


# shortcut: the free endpoint truncates replies at 1,500 completion tokens; drop SIZE_CAP with a paid key.
SIZE_CAP = ("\n\nOUTPUT LIMIT: keep the JSON under 1,000 tokens: at most 15 classes and 15 properties, "
            "omit the uri and comment fields, no prose.")

RULE_PROMPT = """You convert a claims-processing SOP into executable rules.
For every operational requirement, condition, exception or deadline in the SOP, output one rule
(at most 15 rules, summary under 15 words; the reply must stay under 1,000 tokens).
Return only JSON: {{"rules": [{{"id": "R1", "paragraph": "<paragraph id exactly as given, e.g. {ex}>",
"summary": "<plain-language rule>", "logic": "IF predicate(?c, value) AND ... THEN outcome(?c, <pay|deny|return|pend>)"}}]}}
Use snake_case predicates with ?c for the claim, e.g. signed_by(?c, beneficiary), filed_within_one_year(?c, false).

SOP paragraphs:
{paras}"""

DECISION_PROMPT = """You are a Medicare claims examiner. Decide the claim using ONLY the SOP rules below.
Return only JSON: {{"outcome": "pay|deny|return|pend", "reasoning": "<2-4 sentences>",
"cited_paragraphs": ["<paragraph ids you relied on>"], "confidence": <0..1>,
"facts": ["<the claim facts as predicate(c1, value) using the predicates that appear in the rules>"]}}

RULES:
{rules}

CLAIM:
{claim}"""

CLAIMS = [
    {"id": "claim-A", "expected": "pay", "why": "Meets 424.32(a)(1)-(3) and 424.44(a)(1) (filed within 1 calendar year of service); 424.5 conditions stated as met.",
     "facts": {"service_date": "2026-02-10", "filed_date": "2026-05-04", "form": "CMS-1500",
               "diagnosis_coding": "ICD-10-CM codes present", "signed_by": "beneficiary", "physician_certification": "present",
               "services_furnished_by": "enrolled provider", "exception_claimed": "none"}},
    {"id": "claim-B", "expected": "deny", "why": "424.44(a)(1): 'the claim must be filed no later than the close of the period ending 1 calendar year after the date of service'; filed ~16.5 months after service, no 424.44(b) exception claimed.",
     "facts": {"service_date": "2024-11-03", "filed_date": "2026-03-20", "form": "CMS-1500",
               "diagnosis_coding": "ICD-10-CM codes present", "signed_by": "beneficiary", "physician_certification": "present",
               "services_furnished_by": "enrolled provider", "exception_claimed": "none"}},
    {"id": "claim-C", "expected": "return", "why": "424.32(a)(3): 'A claim must be signed by the beneficiary or on behalf of the beneficiary'. Unsigned, it fails the basic claim requirements, so it goes back for correction rather than a merits denial (outcome names are this evaluation's, not the SOP's).",
     "facts": {"service_date": "2026-06-01", "filed_date": "2026-07-15", "form": "CMS-1500",
               "diagnosis_coding": "ICD-10-CM codes present", "signed_by": "nobody (signature missing)", "physician_certification": "present",
               "services_furnished_by": "enrolled provider", "exception_claimed": "none"}},
]


def post(path, payload):
    req = urllib.request.Request(API + path, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


OUTCOMES = ("pay", "deny", "return", "pend")


def engine_outcomes_of(inferred):
    """Outcomes the rule engine inferred for claim c1: outcome(c1, x), or a rule that wrote the outcome as the predicate, e.g. deny(c1, deny)."""
    found = set()
    for f in inferred:
        m = re.match(r"\s*(\w+)\(\s*c1\s*(?:,\s*(\w+)\s*)?\)", f)
        if m and m.group(1) == "outcome" and m.group(2) in OUTCOMES:
            found.add(m.group(2))
        elif m and m.group(1) in OUTCOMES:
            found.add(m.group(1))
    return sorted(found)


assert engine_outcomes_of(["deny(c1, deny)", "outcome(c1, return)", "deny(c1)", "late(c1, true)"]) == ["deny", "return"]


# ---------- helpers for coverage ----------
STOP = {"the", "of", "a", "an", "and", "or", "for", "to", "in", "on", "by", "is", "has", "with", "type", "date", "has"}


def words(name):
    return [w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", name or "")]


def stem(w):
    w = re.sub(r"ies$", "y", w)
    w = re.sub(r"s$", "", w)
    return re.sub(r"(e|ing|ed)$", "", w)


def term_in(name, text):
    ws = [stem(w) for w in words(name) if w not in STOP and len(w) > 2]
    t = {stem(w) for w in re.findall(r"[a-z]+", text.lower())}
    return bool(ws) and all(w in t for w in ws)


def key(name):
    return "".join(stem(w) for w in words(name))


# ---------- Elephant-Goldfish Model (github.com/google/elephant-goldfish-model) ----------
# Elephant: holds the project context. Here it drafts each SOP's ontology and rules section by
# section with the persistent shared ontology (out/elephant-egm.json) as its memory, then resolves
# review findings. Goldfish: a fresh-context reviewer that sees ONLY the SOP text and the draft
# (no shared memory, no earlier prompts). Its persona is adapted from EGM agents/comprehension.md
# and agents/design_critic.md (paraphrase first; Blocker/Major/Nit findings). Judgment calls stay
# with a human: only missing/wrong rules are applied automatically, everything else is logged.
ELEPHANT_PROMPT = """You are the Elephant: you hold the shared claims-processing ontology and extend it from ONE SOP section.
SHARED ONTOLOGY (your memory; reuse these exact names when the concept is the same, do not redefine them):
{known}

Return only JSON, under 1,000 tokens:
{{"classes": [{{"name": "PascalCase", "parent": "ClassName or null"}}],
"properties": [{{"name": "camelCase", "type": "object|data", "domain": ["ClassName"], "range": ["ClassName|xsd:string"]}}],
"rules": [{{"id": "R1", "paragraph": "<paragraph id exactly as given>", "summary": "<under 15 words>",
"logic": "IF predicate(?c, value) AND ... THEN outcome(?c, <pay|deny|return|pend>)"}}]}}
List the shared nodes you use (name only) plus any NEW nodes this section needs. One rule per requirement,
condition, exception or deadline. Use snake_case predicates with ?c for the claim; reuse predicates already in the memory: {preds}

SOP SECTION:
{chunk}"""

GOLDFISH_REVIEW_PROMPT = """You are a Goldfish reviewer in the Elephant-Goldfish Model. You have NO conversation history and NO
project knowledge beyond what is below. You are read-only, skeptical and precise; no chitchat.
Audit the DRAFT (an ontology and executable rules extracted from the SOP) against the SOP TEXT.
1. Paraphrase first: in 2-3 sentences say what the SOP requires. If you cannot, report a Blocker.
2. Find: requirements, conditions, exceptions or deadlines in the SOP with no rule (missing_rule); rules that
   misstate the SOP or cite the wrong paragraph (wrong_rule); classes/properties with no basis in the SOP
   (ungrounded_node); vague or ambiguous rules a claims examiner could not apply (ambiguity).
Return only JSON, under 1,000 tokens:
{{"paraphrase": "...", "findings": [{{"severity": "Blocker|Major|Nit", "type": "missing_rule|wrong_rule|ungrounded_node|ambiguity",
"paragraph": "<paragraph id>", "target": "<rule id or node name, if any>", "detail": "<one sentence>",
"fix_rule": {{"paragraph": "<id>", "summary": "<under 15 words>", "logic": "IF ... THEN outcome(?c, <pay|deny|return|pend>)"}} }}]}}
Include fix_rule only for missing_rule and wrong_rule. At most 10 findings, most severe first.

SOP TEXT:
{sop}

DRAFT:
classes: {classes}
properties: {props}
rules:
{rules}"""

GOLDFISH_DECISION_PROMPT = """You are a Goldfish reviewer in the Elephant-Goldfish Model with NO prior context. Check a claim
decision against the SOP paragraphs it cites, and nothing else. Be skeptical; no chitchat.
Return only JSON: {{"verdict": "agree|disagree", "correct_outcome": "pay|deny|return|pend", "severity": "Blocker|Major|Nit|none",
"detail": "<one or two sentences>"}}

CLAIM: {claim}
DECISION: {outcome} because: {reasoning}
CITED SOP PARAGRAPHS:
{paras}"""


def chunks_of(paras):
    groups = defaultdict(list)
    for p in paras:
        m = re.match(r"^[\d.]+\(([a-z]+)\)", p["id"])
        groups[m.group(1) if m else "_"].append(p)
    return list(groups.values())


def relevant(elephant, text, limit=30):
    hits = [n for n in elephant["nodes"].values() if term_in(n["name"], text)]
    hits.sort(key=lambda n: -len(n["sops"]))
    return hits[:limit]


def remember(elephant, kind, item, section):
    k = f"{kind}:{key(item['name'])}"
    node = elephant["nodes"].setdefault(k, {"name": item["name"], "kind": kind, "sops": [], "item": item})
    hit = bool(node["sops"]) and section not in node["sops"]  # reused from an earlier SOP
    if section not in node["sops"]:
        node["sops"].append(section)
    return node["item"], hit


def predicates(rules):
    return sorted({m for r in rules for m in re.findall(r"([a-z_]+)\(\?c", r.get("logic", ""))})


def rules_for_claim(rules, facts, limit=12):
    words_ = {stem(w) for v in [*facts.keys(), *map(str, facts.values())] for w in re.findall(r"[a-z]+", v.lower()) if len(w) > 3}
    scored = [(len(words_ & {stem(w) for w in re.findall(r"[a-z]+", (r.get("summary", "") + " " + r.get("logic", "")).lower())}), r)
              for r in rules]
    return [r for s, r in sorted(scored, key=lambda x: -x[0])[:limit] if s > 0]


def extract_baseline(gen, section, paras, text, calls, elephant):
    rec_o = llm(gen._build_prompt(text=text, name=f"Claims SOP {section}", base_uri=BASE) + SIZE_CAP, f"onto-{section}")
    onto = gen._normalize_output(parse_json(rec_o["content"]), name=f"42 CFR {section}", base_uri=BASE, version="1.0")
    rec_r = llm(RULE_PROMPT.format(ex=paras[0]["id"], paras=text), f"rules-{section}")
    rules = parse_json(rec_r["content"]).get("rules", [])
    calls += [{**rec_o, "role": "draft"}, {**rec_r, "role": "draft"}]
    return onto, rules, {"hits": 0, "lookups": 0}


def extract_elephant(gen, section, paras, text, calls, elephant):
    onto = {"classes": [], "properties": []}
    rules, seen, stats = [], set(), {"hits": 0, "lookups": 0}
    for chunk in chunks_of(paras):
        ctext = "\n".join(f"{p['id']} {p['text']}" for p in chunk)
        known = relevant(elephant, ctext)
        known_txt = "\n".join(f"- {n['kind']} {n['name']}" for n in known) or "(empty: first section)"
        rec = llm(ELEPHANT_PROMPT.format(known=known_txt, preds=", ".join(elephant.get("predicates", [])[:40]) or "(none yet)",
                                         chunk=ctext), f"elephant-{chunk[0]['id']}")
        calls.append({**rec, "role": "draft"})
        out = parse_json(rec["content"])
        norm = gen._normalize_output(out, name=f"42 CFR {section}", base_uri=BASE, version="1.0")
        for kind, items, dest in (("class", norm["classes"], onto["classes"]), ("property", norm["properties"], onto["properties"])):
            for it in items:
                stats["lookups"] += 1
                stored, hit = remember(elephant, kind, it, section)
                stats["hits"] += hit
                if f"{kind}:{key(it['name'])}" not in seen:
                    seen.add(f"{kind}:{key(it['name'])}")
                    dest.append(stored)
        rules += out.get("rules", [])
        elephant["predicates"] = sorted(set(elephant.get("predicates", [])) | set(predicates(rules)))
    return onto, rules, stats


def goldfish_review(section, text, onto, rules, calls):
    """Fresh-context review of one SOP's draft; the Elephant then resolves the findings."""
    rules_txt = "\n".join(f"{r['id']} [{r.get('paragraph')}] {r.get('summary', '')} :: {r.get('logic', '')}" for r in rules)
    rec = llm(GOLDFISH_REVIEW_PROMPT.format(sop=text, classes=", ".join(c["name"] for c in onto["classes"]),
                                            props=", ".join(p["name"] for p in onto["properties"]), rules=rules_txt),
              f"goldfish-review-{section}")
    calls.append({**rec, "role": "goldfish"})
    review = parse_json(rec["content"])
    applied, deferred = [], []
    by_id = {r["id"]: r for r in rules}
    for i, f in enumerate(review.get("findings", [])):
        fix = f.get("fix_rule") or {}
        if f.get("type") == "missing_rule" and fix.get("logic"):
            rules.append({"id": f"{section}-G{i}", "paragraph": fix.get("paragraph") or f.get("paragraph"),
                          "summary": fix.get("summary", ""), "logic": fix["logic"], "origin": "goldfish"})
            applied.append(f)
        elif f.get("type") == "wrong_rule" and fix.get("logic") and f.get("target") in by_id:
            by_id[f["target"]].update({"summary": fix.get("summary", by_id[f["target"]].get("summary")),
                                       "logic": fix["logic"], "paragraph": fix.get("paragraph") or by_id[f["target"]].get("paragraph"),
                                       "origin": "goldfish-corrected"})
            applied.append(f)
        else:
            deferred.append(f)  # ungrounded nodes, ambiguity, unfixable: a human decides (EGM "You")
    return {"paraphrase": review.get("paraphrase", ""), "findings": review.get("findings", []),
            "applied": len(applied), "deferred": deferred}


def coverage(paras, text, onto, rules):
    paras = [p for p in paras if not p["text"].rstrip().endswith(":")] or paras
    terms = [c["name"] for c in onto["classes"]] + [p["name"] for p in onto["properties"]]
    cited = {r.get("paragraph") for r in rules}
    term_cov = [p["id"] for p in paras if any(term_in(t, p["text"]) for t in terms)]
    return {
        "normative_paragraphs": len(paras),
        "coverage_rules_pct": round(100 * sum(p["id"] in cited for p in paras) / len(paras), 1),
        "coverage_terms_pct": round(100 * len(term_cov) / len(paras), 1),
        "uncovered_paragraphs": [p for p in paras if p["id"] not in cited and p["id"] not in term_cov],
        "paragraphs_without_rule": [p["id"] for p in paras if p["id"] not in cited],
        "lexically_ungrounded_terms": [t for t in terms if not term_in(t, text)],
    }


CALL_KEYS = ("tag", "role", "endpoint", "model", "usage", "latency_ms", "prompt_chars", "finish_reason")


def run_mode(mode, gen, owl, parsed):
    """mode 'baseline': one Semantica-prompt call + one rule call per SOP, no memory, no review.
    mode 'egm': Elephant drafts per section with shared memory, Goldfish reviews, Elephant resolves."""
    res = {"mode": mode, "sops": [], "claims": [], "llm_calls": []}
    per_sop_onto, all_rules, all_paras = {}, [], {}
    elephant = {"nodes": {}, "predicates": []}
    for section, (title, paras, parse_ms) in parsed.items():
        t_sop = time.perf_counter()
        text = "\n".join(f"{p['id']} {p['text']}" for p in paras)
        for p in paras:
            all_paras[p["id"]] = p["text"]
        calls = []
        extract = extract_baseline if mode == "baseline" else extract_elephant
        onto, rules, mem = extract(gen, section, paras, text, calls, elephant)
        for i, r in enumerate(rules):
            r["id"] = f"{section}-{r.get('id', i)}-{i}"
        draft_cov = coverage(paras, text, onto, rules)
        review = goldfish_review(section, text, onto, rules, calls) if mode == "egm" else None
        assert all(c.get("finish_reason") != "length" for c in calls), f"{section}: LLM reply truncated"
        for r in rules:
            r["sop"] = section
            r["paragraph_valid"] = r.get("paragraph") in all_paras
        t0 = time.perf_counter()
        onto = {**onto, "uri": BASE, "name": f"42 CFR {section}", "version": "1.0"}
        (OUT / f"onto-{mode}-{section}.ttl").write_text(owl.generate_owl(onto, format="turtle"), encoding="utf-8", newline="\n")
        build_ms = round((time.perf_counter() - t0) * 1000)
        all_rules += rules
        per_sop_onto[section] = onto
        res["llm_calls"] += [{"sop": section, **{k: c.get(k) for k in CALL_KEYS}} for c in calls]
        tok = lambda f, role=None: sum((c.get("usage") or {}).get(f, 0) or 0 for c in calls if role in (None, c["role"]))
        final_cov = coverage(paras, text, onto, rules)
        res["sops"].append({
            "section": section, "title": title, "url": source_url(section), "license": LICENSE,
            "chars": len(text), "paragraphs": len(paras), "llm_calls": len(calls),
            "classes": len(onto["classes"]), "properties": len(onto["properties"]),
            "object_properties": sum(1 for p in onto["properties"] if p.get("type") == "object"),
            "subclass_links": sum(1 for c in onto["classes"] if c.get("parent")),
            "rules": len(rules), "rules_with_valid_paragraph": sum(r["paragraph_valid"] for r in rules),
            "rules_from_goldfish": sum(1 for r in rules if str(r.get("origin", "")).startswith("goldfish")),
            **final_cov,
            "draft_coverage_rules_pct": draft_cov["coverage_rules_pct"],
            "review": review,
            "class_names": [c["name"] for c in onto["classes"]],
            "property_names": [p["name"] for p in onto["properties"]],
            "prompt_tokens": tok("prompt_tokens"), "completion_tokens": tok("completion_tokens"),
            "goldfish_tokens": tok("prompt_tokens", "goldfish") + tok("completion_tokens", "goldfish"),
            "memory_reuse_hits": mem["hits"], "memory_lookups": mem["lookups"],
            "latency_ms": {"parse": parse_ms, "llm": sum(c["latency_ms"] for c in calls), "normalize_owl": build_ms,
                           "total_wall": round((time.perf_counter() - t_sop) * 1000) + parse_ms},
        })
        extra = f", goldfish {len(review['findings'])} findings ({review['applied']} applied)" if review else ""
        print(f"[{mode}] {section}: {len(paras)} paras, {len(onto['classes'])} classes, {len(onto['properties'])} props, "
              f"{len(rules)} rules, rule coverage {draft_cov['coverage_rules_pct']}% -> {final_cov['coverage_rules_pct']}%{extra}")
    if mode == "egm":
        (OUT / "elephant-egm.json").write_text(json.dumps(elephant, indent=1), encoding="utf-8")

    # ---- node reuse across SOPs (normalised-name key) ----
    occ = defaultdict(lambda: {"names": set(), "sops": set()})
    cumulative, raw_so_far = [], 0
    for section, onto in per_sop_onto.items():
        for kind, items in (("class", onto["classes"]), ("property", onto["properties"])):
            for it in items:
                k = f"{kind}:{key(it['name'])}"
                occ[k]["names"].add(it["name"])
                occ[k]["sops"].add(section)
        raw_so_far += len(onto["classes"]) + len(onto["properties"])
        cumulative.append({"label": f"+ {section}", "unique": len(occ), "raw": raw_so_far})
    shared = {k: v for k, v in occ.items() if len(v["sops"]) > 1}
    res["reuse"] = {
        "raw_nodes": raw_so_far, "unique_nodes": len(occ), "shared_nodes": len(shared),
        "unique_to_one_sop": len(occ) - len(shared),
        "reuse_rate_pct": round(100 * len(shared) / max(len(occ), 1), 1),
        "dedup_saving_pct": round(100 * (raw_so_far - len(occ)) / max(raw_so_far, 1), 1),
        "exact_name_matches": sum(1 for v in shared.values() if len(v["names"]) == 1),
        "merged_by_normalisation": sum(1 for v in occ.values() if len(v["names"]) > 1),
        "cumulative": cumulative,
        "shared": sorted([{"key": k, "names": sorted(v["names"]), "sops": sorted(v["sops"])} for k, v in shared.items()],
                         key=lambda x: (-len(x["sops"]), x["key"])),
        "per_sop_unique": {s: sorted(next(iter(v["names"])) for v in occ.values() if v["sops"] == {s}) for s in per_sop_onto},
    }

    # ---- merged ontology (first-seen definition wins) ----
    merged = {"uri": BASE, "name": "Claims SOP Ontology (42 CFR 424.5, 424.32, 424.44)", "version": "1.0",
              "classes": [], "properties": []}
    seen = set()
    for onto in per_sop_onto.values():
        for kind, items in (("classes", onto["classes"]), ("properties", onto["properties"])):
            for it in items:
                k = f"{kind}:{key(it['name'])}"
                if k not in seen:
                    seen.add(k)
                    merged[kind].append(it)
    (OUT / f"merged-ontology-{mode}.ttl").write_text(owl.generate_owl(merged, format="turtle"), encoding="utf-8", newline="\n")

    # ---- claim decisions: Elephant decides; in egm mode a Goldfish re-checks against cited text only ----
    logic_rules = [r["logic"] for r in all_rules if r.get("logic")]
    for c in CLAIMS:
        chosen = all_rules if mode == "baseline" else rules_for_claim(all_rules, c["facts"])
        rules_text = "\n".join(f"[{r.get('paragraph')}] {r.get('summary', '')} :: {r.get('logic', '')}" for r in chosen)
        claim_text = json.dumps({"claim_id": "c1", **c["facts"]}, indent=1)
        rec = llm(DECISION_PROMPT.format(rules=rules_text, claim=claim_text), f"decide-{c['id']}" if mode == "baseline" else f"decide-{mode}-{c['id']}")
        d = parse_json(rec["content"])
        res["llm_calls"].append({"sop": "claim", **{k: {**rec, "role": "draft"}.get(k) for k in CALL_KEYS}})
        t0 = time.perf_counter()
        try:
            reasoned = post("/api/reason", {"facts": d.get("facts", []), "rules": logic_rules})
        except Exception as e:
            reasoned = {"error": str(e), "inferred_facts": []}
        reason_ms = round((time.perf_counter() - t0) * 1000)
        engine_outcomes = engine_outcomes_of(reasoned.get("inferred_facts", []))
        cited = [p for p in d.get("cited_paragraphs", []) if isinstance(p, str)]
        gf = None
        if mode == "egm":
            paras_txt = "\n".join(f"{p} {all_paras[p]}" for p in cited if p in all_paras) or "(no valid citations)"
            grec = llm(GOLDFISH_DECISION_PROMPT.format(claim=claim_text, outcome=d.get("outcome"), reasoning=d.get("reasoning"),
                                                       paras=paras_txt), f"goldfish-decision-{c['id']}")
            res["llm_calls"].append({"sop": "claim", **{k: {**grec, "role": "goldfish"}.get(k) for k in CALL_KEYS}})
            gf = parse_json(grec["content"])
        flagged = bool(gf and gf.get("verdict") == "disagree")
        res["claims"].append({
            "id": c["id"], "facts": c["facts"], "expected": c["expected"], "expected_why": c["why"],
            "llm_outcome": d.get("outcome"), "correct": d.get("outcome") == c["expected"],
            "reasoning": d.get("reasoning"), "confidence": d.get("confidence"), "cited_paragraphs": cited,
            "citations_valid": bool(cited) and all(p in all_paras for p in cited), "rules_sent": len(chosen),
            "llm_facts": d.get("facts", []), "engine_inferred": reasoned.get("inferred_facts", []),
            # the engine runs on facts the LLM wrote, so this is LLM self-consistency, not an independent check
            "engine_outcomes": engine_outcomes, "engine_agrees": d.get("outcome") in engine_outcomes,
            "goldfish": gf, "flagged_for_human": flagged,
            "goldfish_tokens": (grec["usage"] if gf else None),
            "truncated": rec.get("finish_reason") == "length" or (bool(gf) and grec.get("finish_reason") == "length"),
            # EGM: a flagged decision is not auto-finalised; a correct catch = flagged wrong decision or agreed right one
            "goldfish_correct": None if gf is None else (flagged != (d.get("outcome") == c["expected"])),
            "tokens": rec["usage"], "latency_ms": {"llm": rec["latency_ms"], "rule_engine": reason_ms},
        })
        print(f"[{mode}] {c['id']}: expected {c['expected']}, LLM {d.get('outcome')}, engine {engine_outcomes}, "
              f"rules sent {len(chosen)}" + (f", goldfish {gf.get('verdict')} -> {gf.get('correct_outcome')}" if gf else ""))
    res["rules"] = all_rules
    res["paragraphs"] = all_paras
    res["models_seen"] = sorted({c.get("model") or "?" for c in res["llm_calls"]})
    return res


def explorer_graph(res):
    """SOPs, paragraphs, rules, claims and decisions in the Explorer import format."""
    nodes, edges = [], []
    for s in res["sops"]:
        nodes.append({"id": f"sop-{s['section']}", "type": "SOP", "content": s["title"], "properties": {"url": s["url"], "license": LICENSE}})
    for pid, text in res["paragraphs"].items():
        nodes.append({"id": f"para-{pid}", "type": "SOPParagraph", "content": pid, "properties": {"text": text}})
        edges.append({"source": f"para-{pid}", "target": f"sop-{pid.split('(')[0]}", "type": "partOf"})
    for r in res["rules"]:
        nodes.append({"id": f"rule-{r['id']}", "type": "Rule", "content": r.get("summary", r["id"]),
                      "properties": {"logic": r.get("logic", ""), "paragraph": r.get("paragraph", "")}})
        if r["paragraph_valid"]:
            edges.append({"source": f"rule-{r['id']}", "target": f"para-{r['paragraph']}", "type": "derivedFrom"})
    for c in res["claims"]:
        nodes.append({"id": c["id"], "type": "Claim", "content": c["id"], "properties": c["facts"]})
        did = f"decision-{c['id']}"
        nodes.append({"id": did, "type": "decision", "content": f"{c['id']}: {c['llm_outcome']}",
                      "properties": {"category": "claim_adjudication", "scenario": json.dumps(c["facts"]),
                                     "reasoning": c["reasoning"], "outcome": c["llm_outcome"],
                                     "confidence": c["confidence"] or 0, "timestamp": "2026-12-06T12:00:00Z",
                                     "expected": c["expected"], "cited": ", ".join(c["cited_paragraphs"])}})
        edges.append({"source": did, "target": c["id"], "type": "decides"})
        for p in c["cited_paragraphs"]:
            if p in res["paragraphs"]:
                edges.append({"source": did, "target": f"para-{p}", "type": "cites"})
    ids = {n["id"] for n in nodes}
    assert all(e["source"] in ids and e["target"] in ids for e in edges), "dangling edge in import graph"
    return {"nodes": nodes, "edges": edges}


# ---------- run ----------
def main():
    gen = LLMOntologyGenerator.__new__(LLMOntologyGenerator)  # Semantica's prompt + normaliser; HTTP done in llm()
    gen.provider_name = "freellmapi" if _KEY else "pollinations"
    owl = OWLGenerator()
    parsed = {}
    for section, _ in SOPS:
        t0 = time.perf_counter()
        title, paras = parse_sop(section)
        parsed[section] = (title, paras, round((time.perf_counter() - t0) * 1000))
    modes = sys.argv[1:] or ["baseline", "egm"]
    results = {"endpoint": LLM_URL, "requested_model": LLM_MODEL, "run_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "modes": {m: run_mode(m, gen, owl, parsed) for m in modes}}
    primary = results["modes"].get("egm") or next(iter(results["modes"].values()))
    graph = explorer_graph(primary)
    (OUT / "explorer-import.json").write_text(json.dumps(graph, indent=1), encoding="utf-8")
    (OUT / "merged-ontology.ttl").write_text((OUT / f"merged-ontology-{primary['mode']}.ttl").read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    results["graph_import"] = {"mode": primary["mode"], "nodes": len(graph["nodes"]), "edges": len(graph["edges"])}
    for m in results["modes"].values():
        assert all(s["paragraphs"] > 0 and s["classes"] > 0 for s in m["sops"]), f"{m['mode']}: empty SOP or ontology"
        assert len(m["claims"]) == len(CLAIMS)
        assert not any(c["truncated"] for c in m["claims"]), f"{m['mode']}: truncated decision reply"
        print(f"[{m['mode']}] reuse:", {k: m["reuse"][k] for k in ("raw_nodes", "unique_nodes", "shared_nodes", "reuse_rate_pct")})
    seen_models = {m["mode"]: m["models_seen"] for m in results["modes"].values()}
    results["same_model_all_arms"] = len({tuple(v) for v in seen_models.values()}) == 1
    results["models_seen"] = seen_models
    (OUT / "results.json").write_text(json.dumps(results, indent=2, default=list), encoding="utf-8")


if __name__ == "__main__":
    main()
