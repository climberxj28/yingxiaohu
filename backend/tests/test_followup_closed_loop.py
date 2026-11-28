from copy import deepcopy
from datetime import date
import json
from pathlib import Path

import pytest
from sqlalchemy import select, func
from app.models import FollowUpTask, Report, Finding, FindingLink, Patient
from app.followup_models import FollowUpPlan, FollowUpEvent, FollowUpReminder
from app.services import followup_workflow as fw


@pytest.fixture(autouse=True)
def fixed_day(monkeypatch):
    monkeypatch.setattr(fw, 'today', lambda: date(2026, 11, 28))


def login(http, role, name):
    result=http.post('/api/auth/login',json={'username':name,'password':'123456','role':role})
    assert result.status_code==200
    return {'Authorization':'Bearer '+result.json()['access_token']}


def candidate(http):
    http.post('/api/reports/3/reviews',json={'action':'information_checked','note':'已核对报告原文与提取字段，供随访复核。'})
    result=http.post('/api/patients/1/followup-candidates')
    assert result.status_code==201,result.text
    return result.json()


def plan(http, c=None, **changes):
    c=c or candidate(http)
    payload={'candidate_id':c['id'],'title':'合成复查任务','exam_item':'护士确认的复查项目',
             'instructions':'携带历年报告按本次护士确认的计划办理。','anchor_date':'2024-06-18',
             'due_date':'2026-12-15','basis_note':'合成测试个体随访计划，由护士依据临床记录确认。',
             'acknowledge_unreviewed_rules':True}
    payload.update(changes)
    return http.post('/api/patients/1/followup-plans',json=payload)


def new_report(http, patient_headers):
    payload=json.loads((Path(__file__).parents[2]/'sample_data/manual_report_demo.json').read_text(encoding='utf-8'))
    payload['report_code']='FOLLOWUP-TEST-RESULT'
    payload['exam_date']='2026-11-28'
    return http.post('/api/patients/1/reports',json=payload,headers=patient_headers)


def act(http, tid, action, headers=None, **data):
    return http.post(f'/api/followup-tasks/{tid}/actions',json={'action':action,'note':'合成闭环测试中的实际办理与审核记录。',**data},headers=headers)


def result_ready(http):
    task=plan(http).json();tid=task['id'];patient=login(http,'patient','patient_lin')
    assert act(http,tid,'performed',patient,performed_on='2026-11-28').status_code==200
    report=new_report(http,patient)
    assert report.status_code==201,report.text
    rid=report.json()['id']
    result=act(http,tid,'submit_result',patient,report_id=rid)
    assert result.status_code==200,result.text
    return tid,rid,patient


def test_candidate_uses_catalog_conditions_and_keeps_unknowns_private(client):
    http,_=client;c=candidate(http)
    assert c['details']['clinical_execution_enabled'] is False
    rules=[r for f in c['details']['findings'] for r in f['rules']]
    assert rules and all(r['enabled'] is False for r in rules)
    assert any('context.selected_guideline' in r['missing_fields'] for r in rules)
    patient=login(http,'patient','patient_lin')
    assert http.get('/api/patients/1/followup-candidates/latest',headers=patient).status_code==403
    assert http.post('/api/patients/1/followup-candidates',headers=patient).status_code==403


def test_publication_requires_review_and_rejects_duplicate_or_stale(client):
    http,factory=client
    c=http.post('/api/patients/1/followup-candidates').json()
    assert plan(http,c).status_code==409
    c=candidate(http)
    with factory() as db:
        db.get(Report,3).source_text+=' 新增核对说明';db.commit()
    assert plan(http,c).status_code==409
    fresh=candidate(http);published=plan(http,fresh)
    assert published.status_code==201,published.text
    assert plan(http,fresh).status_code==409
    t=published.json()
    assert t['workflow']['publisher_id'] and t['workflow']['basis_note']
    assert t['evidence']['rule_approval'] is False
    assert t['workflow']['events'][0]['action']=='published'


def test_full_result_review_and_next_cycle(client):
    http,factory=client;tid,rid,patient=result_ready(http)
    assert act(http,tid,'complete',patient,decision='complete_only').status_code==403
    assert act(http,tid,'complete',decision='next_cycle',next_interval_months=3).status_code==409
    http.post(f'/api/reports/{rid}/reviews',json={'action':'information_checked','note':'已核对回传报告的日期、原文和病灶提取。'})
    new_candidate=http.post('/api/patients/1/followup-candidates').json()
    response=act(http,tid,'complete',decision='next_cycle',next_interval_months=3,next_candidate_id=new_candidate['id'])
    assert response.status_code==200,response.text
    assert response.json()['status']=='completed'
    with factory() as db:
        nxt=db.scalar(select(FollowUpPlan).where(FollowUpPlan.parent_task_id==tid))
        assert nxt and nxt.anchor_date==date(2026,11,28)
        task=db.get(FollowUpTask,nxt.task_id)
        assert task.due_date==date(2027,2,28) and task.status=='published'
        assert db.scalar(select(func.count(FollowUpEvent.id)).where(FollowUpEvent.task_id==tid))==4
    assert act(http,tid,'complete',decision='complete_only').status_code==409


def test_result_return_for_correction_and_end_followup(client):
    http,factory=client;tid,rid,patient=result_ready(http)
    assert act(http,tid,'request_changes').json()['status']=='performed'
    assert act(http,tid,'submit_result',patient,report_id=rid).status_code==200
    http.post(f'/api/reports/{rid}/reviews',json={'action':'information_checked','note':'回传报告的信息修正后已经逐项核对。'})
    response=act(http,tid,'complete',decision='end_followup')
    assert response.status_code==200,response.text
    assert response.json()['workflow']['closure_decision']=='end_followup'
    with factory() as db:
        assert db.scalar(select(func.count(FollowUpPlan.id)).where(FollowUpPlan.parent_task_id==tid))==0


def test_dates_calendar_months_and_result_ownership(client):
    assert fw.add_months(date(2024,1,31),1)==date(2024,2,29)
    assert fw.add_months(date(2023,12,31),2)==date(2024,2,29)
    http,_=client;c=candidate(http)
    assert plan(http,c,anchor_date='2024-06-17').status_code==422
    assert plan(http,c,interval_months=3,due_date='2026-12-15').status_code==422
    assert plan(http,c,window_start='2027-01-01').status_code==422
    t=plan(http,c).json();p=login(http,'patient','patient_lin')
    assert act(http,t['id'],'performed',p,performed_on='2026-12-01').status_code==422
    assert act(http,t['id'],'submit_result',p,report_id=3).status_code==409
    assert act(http,t['id'],'performed',p,performed_on='2026-11-28').status_code==200
    assert act(http,t['id'],'submit_result',p,report_id=3).status_code==422


def test_reminders_are_idempotent_and_overdue_not_a_medical_grade(client):
    http,factory=client;t=plan(http,due_date='2026-11-20',allow_past_due=True).json()
    with factory() as db:
        fw.generate_reminders(db,on_date=date(2026,11,28));fw.generate_reminders(db,on_date=date(2026,11,28))
        reminders=list(db.scalars(select(FollowUpReminder).where(FollowUpReminder.task_id==t['id'])))
        assert [r.kind for r in reminders].count('overdue')==1
    tasks=http.get('/api/patients/1/tasks').json();task=next(x for x in tasks if x['id']==t['id'])
    assert task['workflow']['overdue'] is True and task['status']=='published'
    assert act(http,t['id'],'cancel').status_code==200
    assert act(http,t['id'],'cancel').status_code==409


def test_family_read_only_and_patient_cannot_publish(client):
    http,_=client;t=plan(http).json();fam=login(http,'family','family_lin')
    assert http.get('/api/patients/1/tasks',headers=fam).status_code==200
    assert act(http,t['id'],'schedule',fam,scheduled_on='2026-12-01').status_code==403
    assert http.post('/api/patients/1/followup-plans',headers=fam,json={}).status_code in (403,422)


def test_next_cycle_failure_rolls_back_completion(client):
    http,factory=client;tid,rid,_=result_ready(http)
    http.post(f'/api/reports/{rid}/reviews',json={'action':'information_checked','note':'回传报告的信息已经逐项核对无误。'})
    assert act(http,tid,'complete',decision='next_cycle').status_code==422
    with factory() as db:
        assert db.get(FollowUpTask,tid).status=='result_submitted'


def test_backdated_plan_requires_explicit_acknowledgement(client):
    http,_=client
    assert plan(http,due_date='2026-11-20').status_code==422


def test_legacy_candidate_does_not_publish_unreviewed_patient_risk(client):
    http,_=client;patient=login(http,'patient','patient_lin')
    public=http.get('/api/patients/1/followup-assessment',headers=patient).json()
    assert public['risk_tier']=='uncertain' and public['matched_rules']==[] and public['organ_statuses']=={}
    assert http.post('/api/patients/1/followup-assessment/refresh',headers=patient).status_code==403


def test_candidate_changes_only_from_confirmed_comparable_measurements(client):
    http,factory=client
    initial=candidate(http)['details']['findings'][0]
    assert 'context.nodule_count' not in initial['facts']
    assert 'comparison.mean_diameter_delta_mm' not in initial['facts']
    with factory() as db:
        for report in db.scalars(select(Report)):
            report.review_status='information_checked'
            report.source_text=report.source_text.replace('直径约','平均径约')
        for finding in db.scalars(select(Finding)):
            finding.evidence={**finding.evidence,'measurement_kind':'mean_diameter','source_unit':'mm'}
            finding.source_text=finding.source_text.replace('直径约','平均径约')
        for link in db.scalars(select(FindingLink)):
            link.review_status='association_confirmed'
        db.commit()
    details=http.post('/api/patients/1/followup-candidates').json()['details']['findings'][0]
    assert details['facts']['comparison.mean_diameter_delta_mm']==7
    assert details['facts']['comparison.within_12_calendar_months'] is True
    assert '前次报告 #2' in details['fact_evidence']['comparison.mean_diameter_delta_mm']
    with factory() as db:
        finding=db.get(Finding,3);finding.evidence={**finding.evidence,'measurement_kind':'max_diameter'};db.commit()
    details=http.post('/api/patients/1/followup-candidates').json()['details']['findings'][0]
    assert 'comparison.mean_diameter_delta_mm' not in details['facts']


def test_rule_content_change_invalidates_candidate(client,monkeypatch):
    http,_=client;c=candidate(http)
    monkeypatch.setattr(fw,'rule_digest',lambda:'changed-rule-content')
    assert http.get('/api/patients/1/followup-candidates/latest').json()['stale'] is True
    assert plan(http,c).status_code==409


def test_cross_patient_access_and_result_link_rejected(client):
    http,factory=client;task=plan(http).json();patient=login(http,'patient','patient_lin')
    reg=http.post('/api/auth/register',json={'username':'followup_other','password':'123456','role':'patient','display_name':'合成其他患者','birth_year':1980,'sex':'其他'}).json()
    other_headers={'Authorization':'Bearer '+reg['access_token']}
    assert http.get('/api/patients/1/tasks',headers=other_headers).status_code==403
    assert act(http,task['id'],'performed',other_headers,performed_on='2026-11-28').status_code==403
    with factory() as db:
        report=Report(patient_id=reg['user']['patient_id'],report_code='OTHER-FOLLOWUP',title='合成他人报告',exam_date=date(2026,11,28),modality='CT',institution='合成机构',source_text='合成测试资料，不属于此任务患者。')
        db.add(report);db.commit();rid=report.id
    assert act(http,task['id'],'performed',patient,performed_on='2026-11-28').status_code==200
    assert act(http,task['id'],'submit_result',patient,report_id=rid).status_code==422
