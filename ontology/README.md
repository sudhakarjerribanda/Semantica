# Ontologies

| File | What it is |
| --- | --- |
| `healthcare-claims.ttl` | **Healthcare Claims Processing Ontology** (OWL, v1.0.0, CC0) |
| `samples/healthcare-claims-sample.json` | Sample claims data typed with that ontology, in Explorer import format |
| `build_claims_sample.py` | Rebuilds the sample data and checks it against the ontology |
| `queries/*.rq` | SPARQL queries that use the ontology over the sample data |
| `software-ecosystem.ttl` | Small starter ontology (software artifacts and the people who make them) |

## Healthcare Claims Processing Ontology

**Published at** (versioned, immutable):
`https://raw.githubusercontent.com/sudhakarjerribanda/Semantica/healthcare-claims-ontology-v1.0.0/ontology/healthcare-claims.ttl`

Namespace: `https://example.org/healthcare-claims#`

### What it models

```
Party ── Person ── Patient · Subscriber · Practitioner
      └─ Organization ── Payer · ProviderOrganization ── Hospital
Coverage ──enrolledIn──▶ InsurancePlan          (beneficiary, issuedBy, periodStart/End)
Claim ── ProfessionalClaim · InstitutionalClaim · DentalClaim · PharmacyClaim
  ├─ forPatient ▶ Patient      ├─ billedBy ▶ ProviderOrganization   ├─ billedTo ▶ Payer
  ├─ underCoverage ▶ Coverage  ├─ hasDiagnosis ▶ DiagnosisCode (ICD-10-CM)
  ├─ hasStatus ▶ ClaimStatus   (Submitted · Pended · Adjudicated · Paid · PartiallyPaid · Denied · Appealed)
  └─ hasLine ▶ ClaimLine ── hasProcedure ▶ ProcedureCode (HCPCS) · atPlaceOfService ▶ PlaceOfService
                          └─ adjustedFor ▶ AdjustmentReasonCode (X12 CARC)   amounts: charged/allowed/paid/patientResponsibility
ExplanationOfBenefit ──adjudicates──▶ Claim ;  hasPayment ▶ Payment ──paidTo──▶ Party
```

Classes point to the matching HL7 FHIR R4 resources with `rdfs:seeAlso`.

### Sample data

- **HL7 FHIR R4 official examples** (CC0): Claim 100150 (dental), Claim 860150 (professional),
  ExplanationOfBenefit EB3500 and Coverage 9876B1, with values as published.
- **Synthetic claims** CLM-1001 to CLM-1004: fictional people and organizations, coded with real
  public ICD-10-CM diagnoses (E11.9, J06.9, Z23, I10) and HCPCS Level II procedures
  (G0108, J0696, G0008, G0463, E0607). They cover paid, partially paid, deductible and pended outcomes.
- No real patient data.

## How to use it

### 1. Watch it in the Explorer (Playwright)

With the Explorer running (`start-explorer.ps1` and `npm.cmd run dev`):

```powershell
node .\healthcare-claims-walkthrough.mjs http://localhost:5173
```

A Chrome window opens and, with captions on screen, it:
1. imports the ontology **from its published GitHub URL** (Ontology Hub → URL Import),
2. searches it for `Claim` and opens the class editor,
3. uploads the sample claims (Import & Export),
4. runs the four queries below in the SPARQL workspace.

### 2. Query the data with the ontology

In the Explorer, data nodes become `http://semantica.local/entity/<id>`, their fields and
relationships become `http://semantica.local/prop/<ontology property name>`, and ontology
classes keep their full IRI under the entity namespace. So queries can join data to the
class hierarchy:

| Query | Question it answers |
| --- | --- |
| `1-claims-by-type.rq` | Every claim with its type and status, found via `rdfs:subClassOf hc:Claim` |
| `2-adjustments-and-denials.rq` | Which lines were reduced or denied, and the CARC reason |
| `3-coverage-check.rq` | Eligibility: service dates outside the coverage period, or wrong beneficiary |
| `4-payer-summary.rq` | Claims, total charged and total paid per payer |

Query 3 flags both FHIR example claims: their service date (2014-08-16) is after the example
coverage ended (2012-05-23). That inconsistency is in the official examples themselves.

### 3. Use it outside the Explorer

Any OWL/RDF tool can load the published URL: Protégé (File → Open from URL), rdflib
(`Graph().parse(url)`), or Semantica itself (`semantica.ontology`). Add your own data by typing
nodes with these classes and naming fields after these properties, then rebuild and validate with
`python ontology/build_claims_sample.py`.
