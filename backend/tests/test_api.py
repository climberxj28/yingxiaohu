import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models import Assessment, Finding, FollowUpTask, Patient, Report, Review
from app.seed import seed_demo
from app.services import followup_service, lesion_matcher, report_parser, rule_engine


def test_health_checks_database(client):
    http, _ = client
    body = http.get('/api/health').json()
    assert body['status'] == 'ok' and body['database'] == 'connected'
    assert body['medical_rules'] == 'unreviewed'
    assert body['model_api_enabled'] is False
    assert body['auth_mode'] == 'demo_role_switch'


def test_reports_and_evidence_from_database(client):
    http, factory = client
    patient = http.get('/api/patients').json()[0]
    assert patient['is_synthetic'] is True
    reports = http.get(f"/api/patients/{patient['id']}/reports").json()
    assert [r['exam_date'][:4] for r in reports] == ['2024','2023','2022']
    assert [r['findings'][0]['size_mm'] for r in reports] == [18,11,6]
    assert all('合成演示数据' in r['source_text'] for r in reports)
    assert all(r['findings'][0]['evidence']['quote'] in r['source_text'] for r in reports)
    assert all(r['findings'][0]['assessments'][0]['risk_level'] is None for r in reports)
    with factory() as db:
        db.get(Report, reports[0]['id']).title = '数据库修改可见'
        db.commit()
    assert http.get('/api/patients/1/reports').json()[0]['title'] == '数据库修改可见'


def test_timeline_order_delta_and_prelinked_status(client):
    http, _ = client
    timeline = http.get('/api/patients/1/timeline').json()
    points = timeline['tracks'][0]['points']
    assert [p['size_mm'] for p in points] == [6,11,18]
    assert [p['delta_mm'] for p in points] == [None,5,7]
    assert all(p['match_method'] == 'synthetic_prelinked' and p['link_review_status'] == 'pending' for p in points)
    assert '不代表医学诊断' in timeline['disclaimer']


@pytest.mark.parametrize('suffix',['reports','timeline','tasks','authorizations'])
def test_unknown_patient_returns_404(client,suffix):
    assert client[0].get(f'/api/patients/999/{suffix}').status_code == 404


def test_authorization_is_explicitly_demo(client):
    http, _ = client
    body = http.get('/api/patients/1/authorizations').json()
    assert body['auth_enforced'] is False
    assert body['items'][0]['status'] == 'demo_only'
    assert len(body['items'][0]['scopes']) == 3


def test_followup_has_no_medical_schedule(client):
    tasks = client[0].get('/api/patients/1/tasks').json()
    assert tasks[0]['due_date'] is None
    assert tasks[0]['status'] == 'awaiting_review'
    assert tasks[0]['rule_version'] == 'draft-unreviewed-v0'


def test_review_appends_history_without_medical_approval(client):
    http, factory = client
    assert len(http.get('/api/review-queue').json()) == 3
    response = http.post('/api/reports/3/reviews',json={'action':'information_checked','note':'已逐项核对合成报告的尺寸与原文。'})
    assert response.status_code == 201
    assert response.json()['evidence']['medical_approval'] is False
    assert len(http.get('/api/review-queue').json()) == 2
    response = http.post('/api/reports/3/reviews',json={'action':'needs_correction','note':'补充核对位置描述，仍需人工确认。'})
    assert response.status_code == 201
    report = http.get('/api/patients/1/reports').json()[0]
    assert report['review_status'] == 'needs_correction'
    assert len(report['reviews']) == 2
    with factory() as db:
        assert all(a.rule_review_status == 'unreviewed' and a.risk_level is None for a in db.scalars(select(Assessment)))
        assert all(t.due_date is None for t in db.scalars(select(FollowUpTask)))


def test_review_validation_and_real_patient_guard(client):
    http, factory = client
    assert http.post('/api/reports/1/reviews',json={'action':'approved','note':'不可批准医学规则'}).status_code == 422
    assert http.post('/api/reports/1/reviews',json={'action':'information_checked','note':'     '}).status_code == 422
    assert http.post('/api/reports/999/reviews',json={'action':'information_checked','note':'合成信息核对'}).status_code == 404
    with factory() as db:
        db.get(Patient,1).is_synthetic = False
        db.commit()
    assert http.post('/api/reports/1/reviews',json={'action':'information_checked','note':'不允许操作真实记录'}).status_code == 403


def test_seed_is_idempotent_and_preserves_review(client):
    http, factory = client
    http.post('/api/reports/1/reviews',json={'action':'needs_correction','note':'保留人工信息核对历史。'})
    with factory() as db:
        assert seed_demo(db) is False
        assert db.scalar(select(func.count(Patient.id))) == 1
        assert db.scalar(select(func.count(Report.id))) == 3
        assert db.scalar(select(func.count(Review.id))) == 2


def test_report_supports_multiple_findings(client):
    http, factory = client
    with factory() as db:
        db.add(Finding(report_id=1,organ='liver',location='虚构肝脏位置',finding_type='合成观察',size_mm=8))
        db.commit()
    assert len(http.get('/api/patients/1/reports').json()[-1]['findings']) == 2
    # An unlinked observation does not appear in the existing lung track.
    assert len(http.get('/api/patients/1/timeline').json()['tracks'][0]['points']) == 3


def test_sqlite_foreign_keys_are_enabled(client):
    _, factory = client
    with factory() as db:
        db.add(Finding(report_id=999,organ='lung',location='不存在的报告',finding_type='合成',size_mm=6))
        with pytest.raises(IntegrityError):
            db.commit()


def test_extension_services_do_not_execute_ai_or_rules():
    for function, args in [(report_parser.parse_report,('合成',)),(lesion_matcher.suggest_links,(1,[1])),(rule_engine.assess_finding,(1,'unreviewed')),(followup_service.create_followup,(None,))]:
        with pytest.raises(NotImplementedError):
            function(*args)
