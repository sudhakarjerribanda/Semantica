# Semantica workspace

A wrapper repo around [Semantica](https://github.com/semantica-agi/semantica) (MIT): scripts to run it locally on Windows, two OWL ontologies, Playwright walkthroughs of its Explorer UI, CI, and an end-to-end evaluation of turning claims SOPs into an ontology and claim decisions.

Semantica itself is **not** in this repo. It is cloned into `./semantica` (git-ignored) and pinned in CI to commit `a71639c`.

## What Semantica is

Semantica (v0.8.x, Python 3.11.5–3.13) is a graph-native semantic layer for AI:

- **Ingest and parse** documents (PDF, DOCX, HTML, XML, Markdown…) and extract entities and relations.
- **Build graphs**: knowledge graphs and *context graphs*, with RDF and labelled-property-graph support and several storage backends (in-memory, Neo4j, FalkorDB, …).
- **Ontologies**: generate them from text with an LLM (`LLMOntologyGenerator`) or from entities deterministically, export OWL/Turtle, generate SHACL shapes, version and align them.
- **Reason and decide**: IF/THEN forward-chaining rules, decision records with reasoning, causal chains and precedents ("decision provenance").
- **Explorer**: a FastAPI backend (`semantica-explorer`, port 8000) plus a React UI with these screens:
  - **Ontology Hub**: load, registry, editor, SHACL
  - **Enrich**: import, entity resolution
  - **Analyze**: SPARQL
  - **Decisions**
  - **Knowledge Explorer**: graph canvas

No LLM key or database is needed to explore a graph; LLM features need a provider key.

## What is in this repo

| Path | What it is |
| --- | --- |
| `startup_prompt_sematica setup` | The prompt used to set Semantica up locally (clone, Python 3.12 venv, editable install, tests). |
| `start-explorer.ps1` | Starts the Explorer API on `127.0.0.1:8000` from settings in `.env.local`; builds a demo graph on first run. |
| `make_sample_graph.py` | Builds a small demo context graph (languages, frameworks, projects) for the Explorer. |
| `ontology/software-ecosystem.ttl` | Small starter OWL ontology (software artifacts and the people who make them). |
| `create-sample-ontology.mjs` | Playwright, visible browser: uploads that ontology through the Explorer UI. |
| `ontology/healthcare-claims.ttl` | **Healthcare Claims Processing Ontology v1.0.0** (OWL, CC0), FHIR-aligned. See [ontology/README.md](ontology/README.md). |
| `ontology/samples/`, `ontology/build_claims_sample.py`, `ontology/queries/*.rq` | Sample claims (HL7 FHIR CC0 examples + fictional synthetic claims), the script that rebuilds and checks them, and 4 SPARQL queries. |
| `healthcare-claims-walkthrough.mjs` | Playwright: imports the published claims ontology by URL, loads the sample claims, runs the queries. |
| `.archify/…/semantica-architecture.html` | Architecture and tech-stack diagram of Semantica. |
| `sop-eval/` | SOP → ontology → claim-decision evaluation (below). |
| `.github/workflows/ci.yml` | CI on every push: validate ontologies, sample data and scripts, then run the Explorer end to end in Playwright. |
| `.gitattributes` | Keeps `.ttl` files LF (see Known issues). |

Git-ignored and local only: `semantica/` (the clone), `.env.local` (settings), `data/` (graphs), `tools/` (helper checkouts), `graphify-out/`, `.claude/`, `CLAUDE.md`.

## Run it locally (Windows)

1. Set up Semantica in `./semantica` as in `startup_prompt_sematica setup`. You need a Python 3.12 venv at `semantica\.venv`, then:

   ```powershell
   pip install -e ".[explorer]"
   ```

2. Create `.env.local` in the repo root:

   ```
   SEMANTICA_ALLOW_ANONYMOUS=true
   EXPLORER_HOST=127.0.0.1
   EXPLORER_PORT=8000
   EXPLORER_GRAPH=data/sample_graph.json
   ```

   Anonymous access is only safe because the server binds to localhost. Never put real keys in a committed file.

3. Start the API:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\start-explorer.ps1
   ```

4. Start the UI:

   ```powershell
   cd semantica\explorer; npm.cmd install; npm.cmd run dev
   ```

   The UI opens at http://localhost:5173, or 5174 if 5173 is taken.

5. Optional walkthroughs, each in a visible Chrome window:

   ```powershell
   node create-sample-ontology.mjs http://localhost:5174
   ```

   ```powershell
   node healthcare-claims-walkthrough.mjs http://localhost:5174
   ```

## SOP → ontology → claim decision evaluation (`sop-eval/`)

An end-to-end functional test asking whether Semantica can turn claims procedures into an ontology and use it to decide claims.

- **SOPs:** three public-domain Medicare claims regulations (42 CFR 424.5, 424.32, 424.44) from the eCFR API. No PHI, and the claims are synthetic.
- **Two pipelines, same model:**
  - **Baseline:** Semantica's ontology prompt plus one rule-extraction call per SOP.
  - **Elephant-Goldfish:** follows Google's [Elephant-Goldfish Model](https://github.com/google/elephant-goldfish-model). A context-holding drafter (the Elephant) works section by section with a shared ontology memory. A fresh-context reviewer (the Goldfish) checks each draft and each claim decision against the source text only. Disagreements go to a human.
- **LLM:** a free, keyless OpenAI-compatible endpoint. Every response is cached in `sop-eval/out/llm/`, so the run can be reproduced.
- **UI:** `ui-tests.mjs` drives 11 Explorer workflows with Playwright and records timing, assertions and a screenshot for each.
- **Report:** `build_report.py` fills `report-template.html`, a reusable, self-contained template, to produce **[sop-eval/report.html](sop-eval/report.html)**. Download it and open it in a browser.
- **Plan:** `TEST_PLAN.md` holds the plan, plus the Goldfish reviews of the plan and the report and how each finding was resolved.

To re-run:

```powershell
semantica\.venv\Scripts\python.exe sop-eval\pipeline.py
```

```powershell
node sop-eval\ui-tests.mjs http://localhost:5174
```

```powershell
semantica\.venv\Scripts\python.exe sop-eval\build_report.py
```

### Headline results (3 SOPs, 3 claims, one sample each, so directional only)

| | Baseline | Elephant-Goldfish |
| --- | --- | --- |
| UI tests passed | 11/11 | 11/11 |
| Rule coverage of SOP paragraphs | 54% | 71% |
| Schema-node reuse across SOPs | 5.6% | 31.1% (partly by design) |
| Claim decisions correct | 2/3 | 1/3 |
| Wrong decisions released without a human flag | 1/3 | 0/3 |
| Ingestion tokens per SOP | ~4,750 | ~9,530 |

- **Verdict:** not usable unattended. It is useful as a drafting and triage aid with a human approver. The review step's value is the safety gate, not accuracy.
- **Projection to 1M SOPs (estimate):** about 9.5 B tokens. At assumed prices that is about $2.8K on a small proprietary model or about $66K on a frontier model.
- **Bottlenecks at that scale:** LLM rate limits, deduplication, the in-memory graph, and human review capacity.
- **Platform gaps:** the Explorer has no screen for uploading an SOP to generate an ontology, and no built-in claim-decision engine. The harness uses Semantica's library for those steps.

## Known issues found in Semantica (0.8.0)

| Issue | Effect |
| --- | --- |
| Ontology upload is saved in text mode on Windows (`explorer/routes/ontology.py`) | A CRLF `.ttl` becomes CR CR LF, and the OWL ingestor silently falls back to basic parsing while still returning HTTP 200. This repo keeps `.ttl` files LF. |
| Editor "Propose" sends `author: "user"` | The draft saves, but the change log rejects the non-email author, so UI edits get no audit entry. |
| Entity-resolution scan over-flags | About 10% of all node pairs were flagged at the default threshold. |
| `/ws/graph-updates` returns 403 in anonymous mode | The graph view gets no live updates. |
| eCFR text of 42 CFR 424.32(a)(2) still says ICD-9-CM | This is a source-data problem, not a Semantica bug. Read literally, it rejects current ICD-10 claims, so a human must map regulation wording to current practice. |

## Licenses and data

- Semantica: MIT.
- The Healthcare Claims ontology and samples: CC0. The HL7 FHIR examples are CC0, and the synthetic claims use fictional people with public code sets.
- The eCFR regulations are US government works in the public domain.
- Elephant-Goldfish Model: Apache-2.0.
- No PHI or real patient data is used anywhere in this repo.
