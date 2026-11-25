"""合成人工录入→信息核对→候选→确认的业务门禁，独立于医学规则。"""
import json
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app.models import Assessment, Finding, FindingLink, FollowUpTask, LesionTrack, Patient, Report, Review
from app.schemas import ManualReportCreate

PAYLOAD = json.loads((Path(__file__).resolve().parents[2]/"sample_data/manual_report_demo.json").read_text(encoding="utf-8"))
PAYLOAD_DATE = date(2020,1,1)


def enter(http, payload=None):
    response = http.post('/api/patients/1/reports',json=payload or deepcopy(PAYLOAD))
    assert response.status_code == 201, response.text
    return response.json()


def information_check(http, report_id):
    response = http.post(f'/api/reports/{report_id}/reviews',json={
        'action':'information_checked','note':'已核对合成报告原文、位置与人工转录尺寸。'})
    assert response.status_code == 201


def test_manual_intake_preserves_source_and_pending_status(client):
    http,factory = client
    payload = deepcopy(PAYLOAD)
    payload['source_text'] = '\n  '+payload['source_text']+'  \n'
    result = enter(http,payload)
    assert result['source_text'] == payload['source_text']
    assert result['parser_version'] == 'manual-entry-v1' and result['review_status'] == 'pending'
    assert result['evidence']['ocr_executed'] is False and result['evidence']['llm_executed'] is False
    item = result['findings'][0]
    assert item['source_text'] == payload['findings'][0]['source_text']
    assert item['evidence']['extraction'] == 'manual_entry'
    assert item['evidence']['measurement_kind'] == 'unspecified'
    assert item['evidence']['verification_status'] == 'pending'
    assert item['assessments'] == []
    assert result['reviews'][0]['action'] == 'manual_entered'
    assert result['reviews'][0]['evidence']['medical_approval'] is False
    with factory() as db:
        assert db.scalar(select(func.count(Assessment.id))) == 3
        assert db.scalar(select(func.count(FollowUpTask.id))) == 1
        assert db.scalar(select(func.count(FindingLink.id))) == 3
    assert http.get('/api/review-queue').json()[0]['id'] == result['id']


def test_duplicate_report_returns_conflict_without_overwrite(client):
    http,factory = client
    first = enter(http)
    payload = deepcopy(PAYLOAD)
    payload['title'] = '不允许覆盖的标题'
    assert http.post('/api/patients/1/reports',json=payload).status_code == 409
    reports = http.get('/api/patients/1/reports').json()
    assert len(reports) == 4 and reports[0]['title'] == first['title']
    with factory() as db:
        assert db.scalar(select(func.count(Review.id))) == 2  # seed + one intake


@pytest.mark.parametrize('modify',[
    lambda p:p.update(dataset='real'),
    lambda p:p.update(source_text=p['source_text'].replace('合成演示数据','无明确数据性质')),
    lambda p:p.update(approved=True),
    lambda p:p.update(exam_date='2025-06-18T00:00:00'),
    lambda p:p.update(exam_date=1740000000),
    lambda p:p.update(exam_date='2999-01-01'),
    lambda p:p.update(findings=[]),
    lambda p:p.update(findings=p['findings']*21),
    lambda p:p['findings'][0].update(source_text='原文没有出现的病灶直径约19mm'),
    lambda p:p['findings'][0].update(size_mm='19'),
    lambda p:p['findings'][0].update(size_mm=True),
    lambda p:p['findings'][0].update(size_mm=0),
    lambda p:p['findings'][0].update(source_unit='cm'),
    lambda p:p['findings'][0].update(clinical_risk='low'),
])
def test_intake_rejects_unsafe_or_incomplete_input(client,modify):
    payload = deepcopy(PAYLOAD)
    modify(payload)
    response = client[0].post('/api/patients/1/reports',json=payload)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize('size',[float('nan'),float('inf'),-1])
def test_nonfinite_size_rejected_at_schema(size):
    payload = deepcopy(PAYLOAD)
    payload['findings'][0]['size_mm'] = size
    with pytest.raises(ValidationError):
        ManualReportCreate.model_validate(payload)


@pytest.mark.parametrize('value',[float('nan'),float('inf'),-float('inf')])
def test_raw_nonfinite_json_is_safe_422_without_source_echo(client,value):
    payload = deepcopy(PAYLOAD)
    payload['source_text'] += '原文不得出现在校验错误响应中的标记。'
    payload['findings'][0]['size_mm'] = value
    result = client[0].post('/api/patients/1/reports',content=json.dumps(payload,ensure_ascii=False),
                          headers={'Content-Type':'application/json'})
    assert result.status_code == 422
    data = result.json()
    assert isinstance(data['detail'],str) and '输入校验失败' in data['detail']
    assert all(set(error) == {'loc','msg','type'} for error in data['errors'])
    assert '原文不得出现在校验错误响应中的标记' not in result.text
    assert 'NaN' not in result.text and 'Infinity' not in result.text


@pytest.mark.parametrize('quote',['直径约1.9cm','体积约19mm³','直径约-19mm','直径约19（单位不明）'])
def test_measurement_requires_explicit_linear_mm_evidence(client,quote):
    payload = deepcopy(PAYLOAD)
    payload['source_text'] = f'【合成演示数据】右肺上叶尖段见一结节，{quote}，仅作软件录入示例。'
    payload['findings'][0]['source_text'] = f'右肺上叶尖段见一结节，{quote}'
    assert client[0].post('/api/patients/1/reports',json=payload).status_code == 422


def test_candidates_are_readonly_and_require_information_check(client):
    http,factory = client
    report = enter(http)
    output = http.get('/api/patients/1/association-candidates').json()
    assert output['demo_only'] is True and '人工' in output['notice']
    assert len(output['items']) == 1
    candidate = output['items'][0]
    assert candidate['finding_id'] == report['findings'][0]['id']
    assert candidate['reference_exam_date'] == '2024-06-18'
    assert candidate['requires_information_check'] is True
    with factory() as db:
        assert db.scalar(select(func.count(FindingLink.id))) == 3
    response = http.post(f"/api/findings/{candidate['finding_id']}/associations",json={'track_id':candidate['track_id'],'note':'尚未信息核对，不可确认。'})
    assert response.status_code == 409


def test_confirm_association_appends_audit_and_keeps_medical_state(client):
    http,factory = client
    report = enter(http)
    information_check(http,report['id'])
    candidate = http.get('/api/patients/1/association-candidates').json()['items'][0]
    assert candidate['requires_information_check'] is False
    finding_id = candidate['finding_id']
    response = http.post(f'/api/findings/{finding_id}/associations',json={
        'track_id':candidate['track_id'],'note':'核对位置、类型和前后报告，确认此合成信息关联。'})
    assert response.status_code == 201, response.text
    assert response.json()['review_status'] == 'association_confirmed'
    points = http.get('/api/patients/1/timeline').json()['tracks'][0]['points']
    assert [p['size_mm'] for p in points] == [6,11,18,19]
    assert points[-1]['delta_mm'] == 1 and points[-1]['link_review_status'] == 'association_confirmed'
    assert all(p['link_review_status'] == 'pending' for p in points[:3])
    assert not http.get('/api/patients/1/association-candidates').json()['items']
    reread = http.get('/api/patients/1/reports').json()[0]
    assert reread['review_status'] == 'information_checked'
    assert [r['action'] for r in reread['reviews']] == ['manual_entered','information_checked','association_confirmed']
    assert reread['source_text'] == PAYLOAD['source_text']
    with factory() as db:
        assert db.scalar(select(func.count(Assessment.id))) == 3
        assert all(a.risk_level is None and a.rule_review_status == 'unreviewed' for a in db.scalars(select(Assessment)))
        assert all(t.due_date is None for t in db.scalars(select(FollowUpTask)))
        audit = db.scalar(select(Review).where(Review.finding_id == finding_id))
        assert audit.evidence['medical_approval'] is False
    repeated = http.post(f'/api/findings/{finding_id}/associations',json={
        'track_id':candidate['track_id'],'note':'重复提交不会创建第二条关联。'})
    assert repeated.status_code == 409


@pytest.mark.parametrize('modify',[
    lambda p:p['findings'][0].update(location='左肺上叶尖段'),
    lambda p:p['findings'][0].update(location='右肺上叶'),
    lambda p:p['findings'][0].update(finding_type='纯磨玻璃结节'),
    lambda p:p['findings'][0].update(organ='liver'),
    lambda p:p.update(modality='MRI'),
    lambda p:p.update(exam_date='2024-06-18'),
    lambda p:p.update(exam_date='2023-01-01'),
])
def test_candidate_exact_match_and_latest_date_boundaries(client,modify):
    http,_ = client
    payload = deepcopy(PAYLOAD)
    modify(payload)
    report = enter(http,payload)
    information_check(http,report['id'])
    assert not http.get('/api/patients/1/association-candidates').json()['items']
    assert http.post(f"/api/findings/{report['findings'][0]['id']}/associations",json={
        'track_id':1,'note':'错配不应通过关联确认。'}).status_code == 422


def test_same_report_cannot_add_two_findings_to_one_track(client):
    http,_ = client
    payload = deepcopy(PAYLOAD)
    second = deepcopy(payload['findings'][0])
    second.update(size_mm=20,source_text='右肺上叶尖段另见一结节，直径约20mm')
    payload['source_text'] += second['source_text']+'。'
    payload['findings'].append(second)
    report = enter(http,payload)
    information_check(http,report['id'])
    assert len(http.get('/api/patients/1/association-candidates').json()['items']) == 2
    for i,finding in enumerate(report['findings']):
        response = http.post(f"/api/findings/{finding['id']}/associations",json={
            'track_id':1,'note':'同报告每条轨迹只允许一条观察。'})
        assert response.status_code == (201 if i == 0 else 409)


def test_cross_patient_and_real_patient_guards(client):
    http,factory = client
    report = enter(http)
    information_check(http,report['id'])
    with factory() as db:
        other = Patient(display_name='另一合成患者',patient_code='DEMO-OTHER',birth_year=1970,sex='女',is_synthetic=True)
        db.add(other)
        db.flush()
        track = LesionTrack(patient_id=other.id,label='他人轨迹',organ='lung',location='右肺上叶尖段')
        db.add(track)
        db.commit()
        track_id = track.id
    assert http.post(f"/api/findings/{report['findings'][0]['id']}/associations",json={
        'track_id':track_id,'note':'绝不允许跨患者关联。'}).status_code == 422
    with factory() as db:
        db.get(Patient,1).is_synthetic = False
        db.commit()
    assert http.get('/api/patients/1/association-candidates').status_code == 403
    assert http.post('/api/patients/1/reports',json=PAYLOAD).status_code == 403
    assert http.post(f"/api/findings/{report['findings'][0]['id']}/associations",json={
        'track_id':1,'note':'非合成患者不允许此演示操作。'}).status_code == 403


def test_invalid_or_corrupt_track_never_becomes_candidate(client):
    http,factory = client
    enter(http)
    with factory() as db:
        other = Patient(display_name='污染测试虚构患者',patient_code='DEMO-CORRUPT',birth_year=1970,sex='女',is_synthetic=True)
        db.add(other)
        db.flush()
        report = Report(patient_id=other.id,report_code='SYN-CORRUPT',title='合成污染测试',exam_date=PAYLOAD_DATE,
                        modality='CT',institution='虚构',source_text='合成演示数据')
        db.add(report)
        db.flush()
        finding = Finding(report_id=report.id,organ='lung',location='右肺上叶尖段',finding_type='结节',size_mm=6)
        db.add(finding)
        db.flush()
        db.add(FindingLink(track_id=1,finding_id=finding.id))
        db.commit()
    assert not http.get('/api/patients/1/association-candidates').json()['items']


def test_rule_catalog_is_readonly_and_not_a_patient_assessment(client):
    http,_ = client
    result = http.get('/api/rules/review-catalog')
    assert result.status_code == 200
    data = result.json()
    assert data['demo_only'] is True and data['auth_enforced'] is False
    assert data['clinical_execution_enabled'] is False
    assert len(data['rules']) == 63 and len(data['sources']) == 16 and len(data['review_questions']) == 22
    assert all(r['enabled'] is False and r['approval'] is None for r in data['rules'])
    assert http.post('/api/rules/review-catalog',json={'enabled':True}).status_code == 405
