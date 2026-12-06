"""Build ontology/samples/healthcare-claims-sample.json for the Semantica Explorer.

The data uses the classes and properties of healthcare-claims.ttl and is checked
against it before writing. Sources:
- HL7 FHIR R4 examples (CC0): Claim 100150 (dental), Claim 860150 (professional),
  ExplanationOfBenefit EB3500 and Coverage 9876B1, values copied as published.
- Synthetic claims CLM-1001..1004 (fictional people and organizations) coded with
  real public ICD-10-CM diagnosis and HCPCS Level II procedure codes.

Usage: python ontology/build_claims_sample.py   (needs rdflib)
"""
import json
from pathlib import Path

import rdflib
from rdflib.namespace import OWL, RDF

HERE = Path(__file__).parent
HC = "https://example.org/healthcare-claims#"
FHIR = "HL7 FHIR R4 example (CC0)"
SYN = "synthetic sample"

nodes, edges = {}, []


def node(id, cls, label, source, **props):
    nodes[id] = {"id": id, "type": HC + cls, "content": label, "properties": {"source": source, **props}}


def edge(src, prop, dst):
    edges.append({"source": src, "target": dst, "type": prop})


# ---- reference codes (public code sets) ----
for code, label in [("1", "Deductible amount"), ("2", "Coinsurance amount"),
                     ("50", "Not covered: not deemed medically necessary"),
                     ("197", "Precertification / authorization absent")]:
    node(f"carc-{code}", "AdjustmentReasonCode", f"CARC {code}: {label}", "X12 CARC (paraphrased)", code=code)
for code, label in [("11", "Office"), ("12", "Home"), ("22", "On Campus-Outpatient Hospital")]:
    node(f"pos-{code}", "PlaceOfService", f"POS {code}: {label}", "CMS Place of Service", code=code)
for status in ["Submitted", "Pended", "Adjudicated", "Paid", "PartiallyPaid", "Denied"]:
    node(f"status-{status}", "ClaimStatus", status, "ontology")

ICD = "http://hl7.org/fhir/sid/icd-10-cm"
HCPCS = "https://www.cms.gov/medicare/coding-billing/healthcare-common-procedure-system"
for code, label in [("E11.9", "Type 2 diabetes mellitus without complications"),
                    ("J06.9", "Acute upper respiratory infection, unspecified"),
                    ("Z23", "Encounter for immunization"),
                    ("I10", "Essential (primary) hypertension")]:
    node(f"dx-{code}", "DiagnosisCode", f"{code} {label}", "ICD-10-CM", code=code, codeSystem=ICD)
for code, label in [("G0108", "Diabetes self-management training, individual, per 30 min"),
                    ("J0696", "Injection, ceftriaxone sodium, per 250 mg"),
                    ("G0008", "Administration of influenza virus vaccine"),
                    ("G0463", "Hospital outpatient clinic visit"),
                    ("E0607", "Home blood glucose monitor")]:
    node(f"proc-{code}", "ProcedureCode", f"{code} {label}", "HCPCS Level II", code=code, codeSystem=HCPCS)

# ---- HL7 FHIR R4 examples ----
node("org-1", "ProviderOrganization", "Organization/1 (FHIR example provider)", FHIR)
node("org-2", "Payer", "Organization/2 (FHIR example insurer)", FHIR)
node("practitioner-example", "Practitioner", "Practitioner/example", FHIR)
node("patient-1", "Patient", "Patient/1", FHIR)
node("patient-4", "Patient", "Patient/4", FHIR)
node("plan-B37FC", "InsurancePlan", "B37FC Full Coverage: Medical, Dental, Pharmacy, Vision, EHC", FHIR,
     groupNumber="CB135", groupName="Corporate Baker's Inc. Local #35", planClass="SILVER")
node("coverage-9876B1", "Coverage", "Coverage 9876B1", FHIR,
     memberId="12345", periodStart="2011-05-23", periodEnd="2012-05-23")
edge("coverage-9876B1", "beneficiary", "patient-4")
edge("coverage-9876B1", "issuedBy", "org-2")
edge("coverage-9876B1", "enrolledIn", "plan-B37FC")
node("dx-123456", "DiagnosisCode", "123456 (FHIR example placeholder)", FHIR, code="123456")
node("dx-654456", "DiagnosisCode", "654456 (FHIR example placeholder)", FHIR, code="654456")
node("proc-1200", "ProcedureCode", "1200 (FHIR dental example)", FHIR, code="1200")
node("proc-exam", "ProcedureCode", "exam (FHIR ex-serviceproduct)", FHIR, code="exam",
     codeSystem="http://hl7.org/fhir/ex-serviceproduct")

node("claim-100150", "DentalClaim", "Claim 100150 (dental)", FHIR, claimNumber="12345", createdDate="2014-08-16")
node("line-100150-1", "ClaimLine", "100150 line 1", FHIR, sequence=1, serviceDate="2014-08-16",
     chargedAmount=135.57, allowedAmount=120.00, paidAmount=96.00, patientResponsibility=24.00, currency="USD")
node("eob-EB3500", "ExplanationOfBenefit", "EOB EB3500", FHIR, outcome="complete",
     disposition="Claim settled as per contract.", paidAmount=96.00, currency="USD")
edge("eob-EB3500", "adjudicates", "claim-100150")
edge("line-100150-1", "hasProcedure", "proc-1200")
edge("line-100150-1", "renderedBy", "practitioner-example")
edge("claim-100150", "hasStatus", "status-Paid")

node("claim-860150", "ProfessionalClaim", "Claim 860150 (professional)", FHIR, claimNumber="8612345",
     createdDate="2014-08-16")
node("line-860150-1", "ClaimLine", "860150 line 1", FHIR, sequence=1, serviceDate="2014-08-16",
     chargedAmount=75.00, currency="USD")
edge("line-860150-1", "hasProcedure", "proc-exam")
edge("line-860150-1", "renderedBy", "practitioner-example")
edge("claim-860150", "hasStatus", "status-Submitted")

for claim, dx in [("claim-100150", "dx-123456"), ("claim-860150", "dx-654456")]:
    edge(claim, "forPatient", "patient-1")
    edge(claim, "billedBy", "org-1")
    edge(claim, "billedTo", "org-2")
    edge(claim, "underCoverage", "coverage-9876B1")
    edge(claim, "hasDiagnosis", dx)
    edge(claim, "hasLine", "line-" + claim.split("-")[1] + "-1")

# ---- synthetic claims (fictional parties, real public codes) ----
node("payer-acme", "Payer", "Acme Health Plan", SYN)
node("prov-riverside", "ProviderOrganization", "Riverside Family Medicine", SYN)
node("prov-lakeside", "Hospital", "Lakeside Community Hospital", SYN)
node("practitioner-chen", "Practitioner", "Dr. Maya Chen", SYN)
node("patient-A", "Patient", "Member A-2001", SYN)
node("patient-B", "Patient", "Member B-2002", SYN)
node("plan-acme-silver", "InsurancePlan", "Acme Silver PPO", SYN, groupNumber="ACME-100")
for pat in ["A", "B"]:
    cov = f"coverage-acme-{pat}"
    node(cov, "Coverage", f"Acme coverage {pat}", SYN, memberId=f"{pat}-2001",
         periodStart="2026-01-01", periodEnd="2026-12-31")
    edge(cov, "beneficiary", f"patient-{pat}")
    edge(cov, "issuedBy", "payer-acme")
    edge(cov, "enrolledIn", "plan-acme-silver")


def synthetic_claim(num, cls, patient, provider, created, status, dxs, lines):
    cid = f"claim-{num}"
    node(cid, cls, f"Claim {num}", SYN, claimNumber=num, createdDate=created)
    for prop, target in [("forPatient", f"patient-{patient}"), ("billedBy", provider),
                         ("billedTo", "payer-acme"), ("underCoverage", f"coverage-acme-{patient}"),
                         ("hasStatus", f"status-{status}")]:
        edge(cid, prop, target)
    for dx in dxs:
        edge(cid, "hasDiagnosis", f"dx-{dx}")
    for seq, (proc, pos, qty, charged, allowed, paid, patient_resp, reason) in enumerate(lines, 1):
        lid = f"line-{num}-{seq}"
        node(lid, "ClaimLine", f"{num} line {seq}", SYN, sequence=seq, serviceDate=created, quantity=qty,
             chargedAmount=charged, allowedAmount=allowed, paidAmount=paid,
             patientResponsibility=patient_resp, currency="USD")
        edge(cid, "hasLine", lid)
        edge(lid, "hasProcedure", f"proc-{proc}")
        edge(lid, "atPlaceOfService", f"pos-{pos}")
        edge(lid, "renderedBy", "practitioner-chen")
        if reason:
            edge(lid, "adjustedFor", f"carc-{reason}")


#               proc     pos qty charged allowed paid  pt-resp reason
synthetic_claim("CLM-1001", "ProfessionalClaim", "A", "prov-riverside", "2026-03-02", "Paid", ["E11.9"],
                [("G0108", "11", 2, 180.00, 140.00, 112.00, 28.00, "2")])
synthetic_claim("CLM-1002", "ProfessionalClaim", "B", "prov-riverside", "2026-03-09", "PartiallyPaid", ["J06.9", "Z23"],
                [("J0696", "11", 1, 45.00, 0.00, 0.00, 0.00, "50"),
                 ("G0008", "11", 1, 30.00, 30.00, 30.00, 0.00, None)])
synthetic_claim("CLM-1003", "InstitutionalClaim", "A", "prov-lakeside", "2026-04-15", "Adjudicated", ["I10"],
                [("G0463", "22", 1, 350.00, 210.00, 0.00, 210.00, "1")])
synthetic_claim("CLM-1004", "ProfessionalClaim", "A", "prov-riverside", "2026-05-20", "Pended", ["E11.9"],
                [("E0607", "12", 1, 95.00, 0.00, 0.00, 0.00, "197")])

# ---- check the data against the ontology before writing ----
onto = rdflib.Graph().parse(HERE / "healthcare-claims.ttl")
classes = {str(c) for c in onto.subjects(RDF.type, OWL.Class)}
props = {str(p).removeprefix(HC) for t in (OWL.ObjectProperty, OWL.DatatypeProperty) for p in onto.subjects(RDF.type, t)}
for n in nodes.values():
    assert n["type"] in classes, f"{n['id']}: {n['type']} is not an ontology class"
    for key in n["properties"]:
        assert key in props | {"source", "groupName", "planClass"}, f"{n['id']}: unknown property {key}"
for e in edges:
    assert e["source"] in nodes and e["target"] in nodes, f"dangling edge {e}"
    assert e["type"] in props, f"{e['type']} is not an ontology property"
claims = [n["id"] for n in nodes.values() if n["type"].endswith("Claim")]
for cid in claims:
    out = {e["type"] for e in edges if e["source"] == cid}
    assert {"forPatient", "billedTo", "hasLine", "hasDiagnosis", "hasStatus"} <= out, f"{cid} incomplete: {out}"

out = HERE / "samples" / "healthcare-claims-sample.json"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps({"nodes": list(nodes.values()), "edges": edges}, indent=2), encoding="utf-8")
print(f"wrote {out.relative_to(HERE.parent)}: {len(nodes)} nodes, {len(edges)} edges, {len(claims)} claims")
