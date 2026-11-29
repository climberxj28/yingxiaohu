"""仅使用合成文本验证项目范围，不评价医学准确率。"""
from types import SimpleNamespace
import pytest
from sqlalchemy import select, func
from app.followup_scope import is_target_finding, scoped_excerpt, SCOPE_VERSION
from app.services.report_parser import _extract_findings_fallback, _LLMFindingCandidate, verify_extracted_findings
from app.services.followup_triage_service import evaluate_patient_followup
from app.models import Patient, Report, Finding, FindingLink, LesionTrack, FollowUpAssessmentSnapshot, ClarificationTicket
from app.advice_models import FollowupAdvice


@pytest.mark.parametrize('organ,kind', [('lung','实性结节'),('lung','纯磨玻璃结节'),('thyroid','囊性结节'),('breast','低回声结节'),('liver','肝囊肿'),('kidney','肾囊肿')])
def test_target_families(organ,kind):
    assert is_target_finding(SimpleNamespace(organ=organ,finding_type=kind))


@pytest.mark.parametrize('organ,kind', [('lung','纤维条索'),('liver','肝结节'),('liver','血管瘤'),('liver','脂肪肝'),('kidney','结石'),('kidney','占位'),('kidney','囊肿/结石'),('gallbladder','囊肿'),('heart','结节'),('thyroid','淋巴结')])
def test_excluded_conditions_even_on_target_organs(organ,kind):
    assert not is_target_finding(SimpleNamespace(organ=organ,finding_type=kind))


def test_offline_extraction_only_target_conditions_and_correct_measurements():
    text='右肺实性结节5mm。甲状腺右叶结节6mm。左乳腺结节7mm。肝囊肿8mm，胆囊结石30mm。右肾囊肿9mm，左肾结石25mm。胸椎骨质增生。心包积液10mm。'
    found=_extract_findings_fallback(text)
    assert [(f.organ,f.finding_type,f.size_mm) for f in found]==[('lung','结节',5),('thyroid','结节',6),('breast','结节',7),('liver','囊肿',8),('kidney','囊肿',9)]
    assert all(f.source_text in text for f in found)


def test_model_extra_findings_and_renamed_stones_are_filtered():
    text='右肺结节5mm。肝血管瘤8mm。肾结石9mm。胆囊结石10mm。'
    candidates=[_LLMFindingCandidate(organ=org,location='合成位置',finding_type=kind,size_mm=size,source_text=quote) for org,kind,size,quote in [
        ('lung','结节',5,'右肺结节5mm'),('liver','囊肿',8,'肝血管瘤8mm'),('kidney','结石',9,'肾结石9mm'),('gallbladder','结石',10,'胆囊结石10mm')]]
    found=verify_extracted_findings(text,candidates,[],0.85)
    assert len(found)==1 and found[0].organ=='lung'


def test_normal_and_negated_mentions_do_not_create_observations():
    text='甲状腺未见结节，正常径线约12mm。'
    candidate=_LLMFindingCandidate(organ='thyroid',location='甲状腺右叶',finding_type='结节',size_mm=12,source_text=text)
    assert verify_extracted_findings(text,[candidate],[],0.85)==[]


def test_redflag_from_other_organ_not_in_target_context():
    f=SimpleNamespace(organ='lung',source_text='右肺结节5mm。胃占位，恶性可能，建议活检。')
    assert '肺结节' in scoped_excerpt(f) and '恶性' not in scoped_excerpt(f)


def test_empty_scoped_report_saves_original_without_advice_or_grades(client):
    http,factory=client
    with factory() as db:
        p=Patient(display_name='合成范围测试',patient_code='SCOPE-EMPTY',birth_year=1980,sex='其他',is_synthetic=True);db.add(p);db.commit();pid=p.id
    source='【合成演示数据】胆囊结石8mm，心包积液10mm。'
    response=http.post(f'/api/patients/{pid}/reports',json={'title':'合成范围外报告','exam_date':'2026-01-01','modality':'US','institution':'合成机构','source_text':source,'findings':[{'organ':'gallbladder','location':'胆囊腔内','finding_type':'结石','size_mm':8.0,'source_text':'胆囊结石8mm','evidence_locator':'第1页'}]})
    assert response.status_code==201,response.text
    assert response.json()['findings']==[] and response.json()['source_text']==source
    assert response.json()['evidence']['excluded_finding_count']==1
    assert http.get(f'/api/patients/{pid}/followup-advice').json()==[]
    assert http.get(f'/api/patients/{pid}/timeline').json()['tracks']==[]
    snapshot=http.get(f'/api/patients/{pid}/followup-assessment').json()
    assert snapshot['organ_statuses']=={} and snapshot['matched_rules']==[] and snapshot['color_level']=='unclassified'
    assert snapshot['recommended_interval']=='' and snapshot['llm_executed'] is False
    exp=http.get(f"/api/reports/{response.json()['id']}/patient-explanation")
    assert exp.status_code==200,exp.text
    assert exp.json()['side_by_side_items']==[] and exp.json()['ticket_ids']==[]
    with factory() as db:assert not db.scalar(select(Finding).join(Report).where(Report.patient_id==pid))


def test_historical_out_of_scope_records_stay_stored_but_do_not_surface(client):
    http,factory=client
    with factory() as db:
        f=Finding(report_id=3,organ='heart',location='心包',finding_type='积液',size_mm=10,source_text='合成心包积液10mm');db.add(f);db.flush()
        t=LesionTrack(patient_id=1,organ='heart',location='心包',label='历史合成记录');db.add(t);db.flush();db.add(FindingLink(finding_id=f.id,track_id=t.id))
        db.add(FollowupAdvice(patient_id=1,report_id=3,organ='heart',fingerprint='old-policy',draft={},status='confirmed',project='历史记录',frequency='历史频次',explanation='合成历史',color_level='red'))
        db.commit()
    assert all(f['organ']!='heart' for r in http.get('/api/patients/1/reports').json() for f in r['findings'])
    assert all(t['organ']!='heart' for t in http.get('/api/patients/1/timeline').json()['tracks'])
    assert all(a['organ']!='heart' for a in http.get('/api/patients/1/followup-advice').json())
    with factory() as db:
        assert db.scalar(select(Finding).where(Finding.organ=='heart'))
        assert db.scalar(select(FollowupAdvice).where(FollowupAdvice.organ=='heart')).status=='confirmed'


def test_old_overall_grade_cannot_be_reused_after_scope_change(client):
    http,factory=client
    with factory() as db:
        db.add(FollowUpAssessmentSnapshot(patient_id=1,color_level='red',risk_tier='high',organ_statuses={'heart':{'risk_tier':'high'}},summary='合成旧版评估'))
        db.commit()
    res=http.get('/api/patients/1/followup-assessment')
    assert res.status_code==200,res.text
    body=res.json()
    assert body['color_level']=='unclassified' and body['organ_statuses']=={} and not body['llm_executed']
    with factory() as db:assert db.scalar(select(func.count(FollowUpAssessmentSnapshot.id)))==2


def test_historical_non_target_points_do_not_change_target_growth(client):
    from datetime import date
    from app.services.followup_triage_service import _build_track_growth_by_finding
    from app.services.report_explainer_service import _compute_finding_delta_map
    _,factory=client
    with factory() as db:
        report=Report(patient_id=1,report_code='SYN-OLD-NON-TARGET',title='合成历史',exam_date=date(2021,1,1),modality='CT',institution='合成机构',source_text='合成条索100mm')
        db.add(report);db.flush()
        finding=Finding(report_id=report.id,organ='lung',location='右肺上叶尖段',finding_type='纤维条索',size_mm=100,source_text='合成条索100mm')
        db.add(finding);db.flush();old_id=finding.id
        db.add(FindingLink(finding_id=old_id,track_id=1,review_status='association_confirmed'))
        db.scalar(select(FindingLink).where(FindingLink.finding_id==1)).review_status='association_confirmed'
        db.commit()
        growth=_build_track_growth_by_finding(db,1)
        explanations=_compute_finding_delta_map(db,1)
        assert old_id not in growth and old_id not in explanations
        assert growth[1]['delta_mm'] is None and explanations[1]['delta_mm'] is None
