"""审核草案的工程门禁与有代表性的阈值/缺失案例，不等于医学验证。"""
import json
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.services.rule_catalog import (
    Catalog, SyntheticCase, TestCondition as LeafCondition, evaluate, load_catalog, preview_catalog,
)
from app.services.rule_engine import assess_finding

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def catalog():
    return load_catalog()


def case(facts):
    return SyntheticCase(dataset="synthetic", facts=facts, evidence={key: {
        "source_id": "SYNTHETIC-TEST", "locator": key,
        "source_text": f"合成设定：{value}", "verification_status": "information_checked",
    } for key, value in facts.items()})


def incidental(size=6):
    raw = json.loads((ROOT / "sample_data/rule_boundary_case.json").read_text(encoding="utf-8"))
    raw["facts"]["measurement.mean_mm_rounded"] = size
    return case(raw["facts"])


def matched(catalog, sample):
    return set(preview_catalog(catalog, sample)["matched_draft_rule_ids"])


def test_catalog_is_disabled_and_all_references_are_reviewable(catalog):
    assert len(catalog.rules) == 63
    assert {r.organ for r in catalog.rules} >= {"lung", "liver", "breast", "thyroid"}
    assert not catalog.clinical_execution_enabled
    assert all(r.enabled is False and r.approval is None and r.clinical_review_status == "unreviewed" for r in catalog.rules)
    assert all(q.reviewer is None and q.reviewed_at is None for q in catalog.review_questions)
    assert all(q.decision and q.resolution_refs for q in catalog.review_questions if q.status != "pending")


@pytest.mark.parametrize("mutate", [
    lambda data: data.update(clinical_execution_enabled=True),
    lambda data: data["rules"][0].update(enabled=True),
    lambda data: data["rules"][0].update(clinical_review_status="approved"),
    lambda data: data["rules"][0].update(approval={"reviewer":"附件自述"}),
    lambda data: data["rules"][0]["source_refs"][0].update(source_id="unknown"),
    lambda data: data["rules"][0].update(review_question_ids=["Q-UNKNOWN"]),
    lambda data: data["rules"][0].update(rule_version="other"),
    lambda data: data["rules"].append(deepcopy(data["rules"][0])),
])
def test_reject_enabled_forged_approval_or_broken_traceability(catalog, mutate):
    data = catalog.model_dump()
    mutate(data)
    with pytest.raises(ValidationError):
        Catalog.model_validate(data)


@pytest.mark.parametrize("size,expected,excluded", [
    (5, "L01", {"L03", "L05"}), (6, "L03", {"L01", "L05"}),
    (8, "L03", {"L01", "L05"}), (9, "L05", {"L01", "L03"}),
])
def test_incidental_solid_boundaries(catalog, size, expected, excluded):
    ids = matched(catalog, incidental(size))
    assert expected in ids and not ids & excluded


@pytest.mark.parametrize("field,value", [
    ("context.discovery", "screening"), ("context.age_years", 34),
    ("context.known_primary_cancer", True), ("context.immunocompromised", True),
    ("context.nodule_count", 2), ("context.modality", "US"),
    ("measurement.unit", "cm"), ("context.selected_guideline", "Lung-RADS-2026"),
])
def test_inapplicable_patient_or_guideline_does_not_match_incidental(catalog, field, value):
    facts = incidental().facts.copy()
    facts[field] = value
    assert not matched(catalog, case(facts)) & {f"L{i:02}" for i in range(1, 11)}


@pytest.mark.parametrize("field", ["context.known_primary_cancer", "measurement.unit", "context.clinical_risk"])
def test_missing_context_or_evidence_is_unknown_not_low_risk(catalog, field):
    sample = incidental(5)
    del sample.evidence[field]
    output = preview_catalog(catalog, sample)
    assert "L01" in output["unknown_rule_ids"]
    assert "L01" not in output["matched_draft_rule_ids"]
    assert output["publishable"] is False


@pytest.mark.parametrize("value", [True, "6", None])
def test_wrong_numeric_type_is_not_coerced_to_threshold(catalog, value):
    sample = incidental()
    sample.facts["measurement.mean_mm_rounded"] = value
    assert "L03" in preview_catalog(catalog, sample)["unknown_rule_ids"]


@pytest.mark.parametrize("delta,expected", [(1.5,False),(1.51,True),(2,True)])
def test_lungrads_2022_strict_growth_boundary(catalog, delta, expected):
    sample = case({"organ":"lung", "context.discovery":"screening", "measurement.unit":"mm",
                  "context.selected_guideline":"Lung-RADS-2022", "comparison.same_lesion_confirmed":True,
                  "comparison.measurements_comparable":True, "comparison.within_12_calendar_months":True,
                  "comparison.mean_diameter_delta_mm":delta})
    assert ("L23" in matched(catalog,sample)) is expected
    sample.facts["comparison.within_12_calendar_months"] = False
    assert "L23" not in matched(catalog,sample)


def ggo(size=20, ctr=0.25):
    return case({"organ":"lung", "context.selected_guideline":"CN-Precision-2026",
                 "context.low_risk_ggo_confirmed_by_clinician":True, "finding.density":"pure_ggo",
                 "context.active_surveillance_ggo_confirmed_by_clinician":True,
                 "measurement.unit":"mm", "measurement.consensus_measurement_basis_confirmed":True,
                 "measurement.consensus_diameter_mm":size,"measurement.ctr":ctr,
                 "comparison.same_lesion_confirmed":True,"comparison.measurements_comparable":True})


@pytest.mark.parametrize("size,ctr,expected", [(20,0.25,True),(20.01,0.25,False),(20,0.251,False)])
def test_ggo_scope_limits_require_clinician_context(catalog,size,ctr,expected):
    sample = ggo(size,ctr)
    assert ("L17" in matched(catalog,sample)) is expected
    sample.facts["context.low_risk_ggo_confirmed_by_clinician"] = None
    assert "L17" not in matched(catalog,sample)


@pytest.mark.parametrize("delta,expected", [(1.99,False),(2,True)])
def test_solid_component_growth_boundary(catalog,delta,expected):
    sample = ggo()
    facts = {**sample.facts,"comparison.solid_component_delta_mm":delta}
    assert ("L18" in matched(catalog,case(facts))) is expected


@pytest.mark.parametrize("density,size,expected", [("pure_ggo",9.9,"L21"),("pure_ggo",10,"L22"),
                                                  ("part_solid",7.9,"L21"),("part_solid",8,"L22")])
def test_stable_five_years_is_scoped_and_never_stops_a_task(catalog,density,size,expected):
    facts = {**ggo().facts,"finding.density":density,"measurement.consensus_diameter_mm":size,
             "comparison.continuous_stability_confirmed_years":5}
    output = preview_catalog(catalog,case(facts))
    assert expected in output["matched_draft_rule_ids"]
    assert "T08" not in output["matched_draft_rule_ids"]
    assert output["publishable"] is False and "due_date" not in output


def test_report_birads_is_not_automatically_upgraded(catalog):
    facts = {"organ":"breast", "context.modality":"US", "classification.system":"BI-RADS",
             "classification.version":"v2025", "classification.from_report_confirmed":True,
             "classification.category":"3", "comparison.diameter_growth_percent":25}
    sample = case(facts)
    original = sample.model_dump()
    assert "B03" in matched(catalog,sample)
    assert not matched(catalog,sample) & {"B04","B05","B07"}
    assert sample.model_dump() == original


@pytest.mark.parametrize("confirmed,symptoms,expected", [(True,"absent_confirmed",True),
    (None,"absent_confirmed",False),(True,None,False),(True,"present_confirmed",False)])
def test_simple_liver_cyst_requires_explicit_facts(catalog,confirmed,symptoms,expected):
    assert ("H01" in matched(catalog,case({"organ":"liver", "finding.report_explicit_simple_cyst":confirmed,
                                        "context.symptoms_status":symptoms}))) is expected


def test_unverified_thyroid_thresholds_stay_blocked_even_when_conditions_match(catalog):
    sample = case({"organ":"thyroid", "classification.system":"C-TIRADS",
                  "classification.from_report_confirmed":True,"measurement.unit":"mm",
                  "classification.category":"4A","measurement.max_mm":15})
    rule = next(rule for rule in catalog.rules if rule.id == "T03")
    assert evaluate(rule.condition,sample) is True  # 仅核对草案表达式；未获医学批准。
    output = preview_catalog(catalog,sample)
    assert "T03" in output["blocked_or_non_executable_rule_ids"]
    assert "T03" not in output["matched_draft_rule_ids"]


@pytest.mark.parametrize("rule_id,category,size,expected", [
    ("T02","3",19.99,False),("T02","3",20,True),
    ("T03","4A",14.99,False),("T03","4A",15,True),
    ("T04","4B",9.99,False),("T04","4B",10,True),
])
def test_blocked_thyroid_draft_boundaries_do_not_publish(catalog,rule_id,category,size,expected):
    sample = case({"organ":"thyroid","classification.system":"C-TIRADS",
                  "classification.from_report_confirmed":True,"classification.category":category,
                  "measurement.unit":"mm","measurement.max_mm":size})
    rule = next(r for r in catalog.rules if r.id == rule_id)
    assert evaluate(rule.condition,sample) is expected
    assert rule_id not in matched(catalog,sample)


def test_new_solid_nodule_is_distinct_from_new_component(catalog):
    facts = {**ggo().facts,"comparison.new_solid_component_confirmed":True}
    assert "L20" not in matched(catalog,case(facts))
    facts["comparison.new_solid_nodule_confirmed"] = True
    assert "L20" in matched(catalog,case(facts))


def test_progression_does_not_require_current_size_to_remain_low_risk(catalog):
    # 监测期间进展后可能已超过最初低风险尺寸，不能因此屏蔽进展核对条目。
    facts = {**ggo(21,0.3).facts,"comparison.solid_component_delta_mm":2}
    ids = matched(catalog,case(facts))
    assert "L17" not in ids and "L18" in ids


@pytest.mark.parametrize("bad", [-1,0,float("nan"),float("inf")])
def test_invalid_size_rejected(bad):
    with pytest.raises(ValidationError):
        case({"measurement.mean_mm":bad})


def test_no_real_data_and_no_clinical_entry_enabled(catalog):
    with pytest.raises(ValidationError):
        SyntheticCase(dataset="real",facts={},evidence={})
    with pytest.raises(NotImplementedError):
        assess_finding(1,catalog.package_version)
    output = preview_catalog(catalog,case({}))
    assert not output["matched_draft_rule_ids"]
    assert not {"risk_level","diagnosis","due_date","patient_message"} & output.keys()


def test_conditions_reject_boolean_numeric_threshold():
    with pytest.raises(ValidationError):
        LeafCondition(field="size",op="gte",value=True)


def test_generated_schema_has_no_drift():
    stored = json.loads((ROOT/"backend/rules/rule_catalog.schema.json").read_text(encoding="utf-8"))
    assert stored == Catalog.model_json_schema()
    stored_case = json.loads((ROOT/"backend/rules/synthetic_case.schema.json").read_text(encoding="utf-8"))
    assert stored_case == SyntheticCase.model_json_schema()


def test_resolved_sources_do_not_fake_medical_approval(catalog):
    questions = {q.id:q for q in catalog.review_questions}
    assert questions['Q06'].status == 'source_resolved'
    assert questions['Q05'].status == 'workflow_confirmed'
    assert questions['Q07'].status == 'partially_resolved'
    assert all(r.approval is None and r.enabled is False for r in catalog.rules)
    growth = next(r for r in catalog.rules if r.id == 'T07')
    assert growth.parameters['combination'] == 'AND' and growth.condition is None


@pytest.mark.parametrize('symptoms,mdt,expected', [('absent_confirmed',True,True),('present_confirmed',True,False),('absent_confirmed',False,False)])
def test_complex_liver_cyst_restored_with_prerequisites(catalog,symptoms,mdt,expected):
    sample = case({'organ':'liver','finding.report_complex_features_confirmed':True,
                   'context.symptoms_status':symptoms,'context.mdt_recommendation_confirmed':mdt})
    result = preview_catalog(catalog,sample)
    assert ('H04' in result['matched_draft_rule_ids']) is expected
    assert result['publishable'] is False


def test_versions_scope_and_phase_response_are_preserved(catalog):
    rules={r.id:r for r in catalog.rules}
    paths=rules['L13'].parameters['response_paths']
    assert paths['baseline_partial_absorption']['hrct_months'] == [3,6]
    assert paths['annual_new_nodule_partial_absorption']['hrct_months'] == [6,6]
    assert rules['K01'].lifecycle == 'blocked' and rules['K01'].kind == 'medical'
    assert rules['T08'].parameters['automatic_stop'] is False


def test_resolved_question_requires_traceable_evidence(catalog):
    data=catalog.model_dump()
    item=next(q for q in data['review_questions'] if q['id']=='Q06')
    item['resolution_refs']=[]
    with pytest.raises(ValidationError):
        Catalog.model_validate(data)
