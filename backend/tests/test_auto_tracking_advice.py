"""合成数据覆盖自动关联与单次随访卡，模型接口关闭。"""
from datetime import date
import pytest
from sqlalchemy import select, func
from app.models import Report, Finding, FindingLink, Patient, FollowUpAssessmentSnapshot, FollowUpTask, Review
from app.advice_models import AdviceReview
from app.services.auto_association import prepare_associations
from app.services.knowledge_rules_v11 import load_v11_rules


def add_report(factory, when='2025-06-18', organ='lung', location='右肺上叶尖段', kind='结节', sizes=(19,), patient_id=1, modality='CT'):
    with factory() as db:
        report=Report(patient_id=patient_id,report_code=f'TEST-{when}-{organ}-{location}-{kind}-{modality}',title='合成演示数据',exam_date=date.fromisoformat(when),modality=modality,institution='合成机构',source_text='合成演示数据，仅作软件测试')
        db.add(report);db.flush()
        for size in sizes:db.add(Finding(report_id=report.id,organ=organ,location=location,finding_type=kind,size_mm=size,source_text=f'合成结节{size}mm'))
        db.commit();return report.id


def snapshot(factory,report_id,color='yellow',organ='lung'):
    rule=next(r for r in load_v11_rules().rules if r.organ==organ and r.recommended_action)
    with factory() as db:
        db.add(FollowUpAssessmentSnapshot(patient_id=1,trigger_report_id=report_id,rule_version='synthetic-test',retrieval_mode='local:target-lesions-v1',organ_statuses={organ:{'latest_report_id':report_id,'color_level':color,'recommended_interval':'本次建议3个月内复查','followup_project':'合成复查项目','summary':'合成演示，仅验证护士确认流程。'}},matched_rules=[{'rule_id':rule.id,'organ':organ,'title':'合成规则检索证据','reason':'合成测试，不作为医学结论'}]))
        db.commit()


def login(http,role='patient',name='patient_lin'):
    result=http.post('/api/auth/login',json={'role':role,'username':name,'password':'123456'})
    assert result.status_code==200,result.text
    return {'Authorization':'Bearer '+result.json()['access_token']}


def card(http):
    response=http.get('/api/patients/1/followup-advice')
    assert response.status_code==200,response.text
    return next(x for x in response.json() if x['organ']=='lung')


def approve(http,advice,**changes):
    payload={'project':'合成复查项目','frequency':'本次建议3个月内复查','explanation':'合成演示，护士核对后确认本次安排。','color_level':'yellow','note':'已核对原报告及自动关联，仅作软件测试。','report_and_associations_checked':True}
    payload.update(changes)
    return http.post(f"/api/followup-advice/{advice['id']}/confirm",json=payload)


def test_auto_unique_growth_no_size_identity_and_whole_report_review(client):
    http,factory=client
    rid=add_report(factory,sizes=(37,))
    rows=http.get('/api/patients/1/lesion-tracking').json()
    row=next(r for r in rows if r['report_id']==rid)
    assert row['track_id']==1 and row['status']=='pending'
    assert len(http.get('/api/patients/1/lesion-tracking').json())==4
    with factory() as db:assert db.scalar(select(func.count(FindingLink.id)))==4
    checked=http.post(f'/api/reports/{rid}/reviews',json={'action':'information_checked','note':'已核对原文、位置与系统自动关联。'})
    assert checked.status_code==201,checked.text
    assert next(r for r in http.get('/api/patients/1/lesion-tracking').json() if r['report_id']==rid)['status']=='association_confirmed'
    assert load_v11_rules().clinical_execution_enabled is False


@pytest.mark.parametrize('change',[{'location':'左肺上叶尖段'},{'kind':'磨玻璃结节'},{'modality':'MRI'}])
def test_auto_same_name_different_position_type_or_modality_separated(client,change):
    http,factory=client;rid=add_report(factory,**change)
    row=next(r for r in http.get('/api/patients/1/lesion-tracking').json() if r['report_id']==rid)
    assert row['track_id']!=1


@pytest.mark.parametrize('change',[{'location':'双肺'},{'sizes':(19,20)}])
def test_ambiguous_observations_stay_unlinked(client,change):
    http,factory=client;rid=add_report(factory,**change)
    rows=[r for r in http.get('/api/patients/1/lesion-tracking').json() if r['report_id']==rid]
    assert rows and all(r['track_id'] is None for r in rows)


def test_auto_patient_isolation(client):
    http,factory=client
    with factory() as db:
        p=Patient(display_name='合成测试',patient_code='AUTO-OTHER',sex='其他',birth_year=1980,is_synthetic=True);db.add(p);db.commit();pid=p.id
    rid=add_report(factory,patient_id=pid)
    rows=http.get(f'/api/patients/{pid}/lesion-tracking').json()
    assert len(rows)==1 and rows[0]['track_id']!=1


def test_nurse_correction_split_preserves_audit(client):
    http,factory=client;rid=add_report(factory)
    row=next(r for r in http.get('/api/patients/1/lesion-tracking').json() if r['report_id']==rid)
    url=f"/api/findings/{row['finding_id']}/tracking-correction"
    assert http.post(url,json={'track_id':None,'note':'合成测试：拆分独立病灶。'}).status_code==409
    http.post(f'/api/reports/{rid}/reviews',json={'action':'information_checked','note':'已核对原报告与自动归档的病灶。'})
    result=http.post(url,json={'track_id':None,'note':'合成测试：拆分独立病灶。'})
    assert result.status_code==200,result.text
    assert result.json()['track_id']!=row['track_id']
    with factory() as db:
        link=db.scalar(select(FindingLink).where(FindingLink.finding_id==row['finding_id']))
        assert link.evidence['prior_association']['track_id']==row['track_id']
        prepare_associations(db,1);db.commit();assert link.match_method=='nurse_corrected'


def test_advice_prefill_pending_gray_then_confirmed_color_and_no_legacy_tasks(client):
    http,factory=client;snapshot(factory,3)
    nurse=card(http)
    assert nurse['color_level']=='yellow' and nurse['frequency']=='本次建议3个月内复查'
    patient=login(http)
    pending=http.get('/api/patients/1/followup-advice',headers=patient).json()[0]
    assert pending['color_level']=='unclassified' and 'draft' not in pending
    before=http.get('/api/patients/1/tasks').json()
    response=approve(http,nurse,frequency='护士修订：本次建议6个月内复查')
    assert response.status_code==200,response.text
    confirmed=http.get('/api/patients/1/followup-advice',headers=patient).json()[0]
    assert confirmed['id']==nurse['id'] and confirmed['status']=='confirmed' and confirmed['color_level']=='yellow'
    assert '护士修订确认' in confirmed['attribution']
    assert confirmed['frequency']=='护士修订：本次建议6个月内复查'
    assert not any(k in confirmed for k in ['due_date','scheduled_date','performed_on'])
    assert http.get('/api/patients/1/tasks').json()==before
    with factory() as db:assert db.scalar(select(func.count(AdviceReview.id)))==1
    assert approve(http,nurse,frequency='护士修订：本次建议6个月内复查').status_code==409


def test_new_report_pending_old_and_other_organ_preserve_current(client):
    http,factory=client;snapshot(factory,3);initial=card(http)
    assert approve(http,initial).status_code==200
    add_report(factory,when='2021-01-01')
    assert card(http)['id']==initial['id'] and card(http)['status']=='confirmed'
    add_report(factory,organ='liver',location='肝右叶',kind='囊肿',modality='US')
    assert card(http)['id']==initial['id'] and card(http)['status']=='confirmed'
    rid=add_report(factory,when='2026-06-18')
    current=card(http)
    assert current['id']!=initial['id'] and current['report_id']==rid and current['status']=='pending'
    assert approve(http,initial).status_code==409
    with factory() as db:assert db.scalar(select(func.count(AdviceReview.id)))==1


def test_unknown_draft_does_not_guess_frequency_or_grade(client):
    advice=card(client[0]);assert advice['color_level']=='unclassified'
    assert advice['frequency']=='' and advice['project']==''


def test_advice_source_correction_invalidates_old_confirmation(client):
    http,factory=client;snapshot(factory,3);old=card(http);assert approve(http,old).status_code==200
    with factory() as db:
        f=db.get(Finding,3);f.size_mm=20;db.commit()
    new=card(http);assert new['id']!=old['id'] and new['status']=='pending'
    assert approve(http,old).status_code==409


@pytest.mark.parametrize('role,name',[('patient','patient_lin'),('family','family_lin')])
def test_nurse_only_actions_are_protected(client,role,name):
    http,_=client;advice=card(http);headers=login(http,role,name)
    assert http.post(f"/api/followup-advice/{advice['id']}/confirm",headers=headers,json={}).status_code==403
    assert http.post('/api/patients/1/followup-advice/refresh',headers=headers).status_code==403
    assert http.get('/api/patients/1/lesion-tracking',headers=headers).status_code==403
    assert http.post('/api/findings/1/tracking-correction',headers=headers,json={'note':'合成测试患者不能改关联'}).status_code==403


def test_work_queue_matches_current_cards(client):
    http,_=client;current=card(http)
    queue=http.get('/api/followup-advice/work-queue')
    assert queue.status_code==200,queue.text
    assert queue.json()[0]['id']==current['id'] and queue.json()[0]['patient_name']


def test_corrupt_cross_patient_track_cannot_be_auto_extended_or_confirmed(client):
    http,factory=client
    with factory() as db:
        p=Patient(display_name='合成隔离样本',patient_code='CORRUPT-AUTO',sex='其他',birth_year=1980,is_synthetic=True);db.add(p);db.commit();pid=p.id
    foreign_report=add_report(factory,patient_id=pid,when='2020-01-01')
    with factory() as db:
        f=db.scalar(select(Finding).where(Finding.report_id==foreign_report));db.add(FindingLink(track_id=1,finding_id=f.id));db.commit()
    rid=add_report(factory)
    rows=http.get('/api/patients/1/lesion-tracking').json()
    assert next(r for r in rows if r['report_id']==rid)['track_id'] is None
    http.post('/api/reports/1/reviews',json={'action':'information_checked','note':'合成测试，跨患者污染不可自动确认。'})
    with factory() as db:assert db.scalar(select(FindingLink).where(FindingLink.finding_id==1)).review_status=='pending'


def test_edited_source_requires_fresh_agent_draft(client):
    http,factory=client;snapshot(factory,3);initial=card(http);assert approve(http,initial).status_code==200
    finding=http.get('/api/patients/1/reports').json()[0]['findings'][0]
    result=http.patch(f"/api/findings/{finding['id']}",json={**{k:finding[k] for k in ['organ','location','finding_type','source_text']},'size_mm':finding['size_mm'],'location':finding['location']+'（已核实）','note':'合成测试，校正位置后原建议失效。'})
    assert result.status_code==200,result.text
    current=card(http)
    assert current['id']!=initial['id'] and current['color_level']=='unclassified' and current['frequency']==''
    with factory() as db:assert db.scalar(select(FindingLink).where(FindingLink.finding_id==finding['id'])).review_status=='pending'


def test_advice_confirmation_requires_explicit_attestation_and_valid_fields(client):
    http,_=client;advice=card(http)
    assert approve(http,advice,report_and_associations_checked=False).status_code==422
    assert approve(http,advice,frequency=' ').status_code==422
    assert approve(http,advice,color_level='unclassified').status_code==422
    assert approve(http,advice,due_date='2026-12-01').status_code==422
