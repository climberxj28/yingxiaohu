"""合成数据验证体检分组、多页、SQLite兼容迁移与综合优先级；不调用外部模型。"""
import io
from copy import deepcopy
from datetime import date
from uuid import uuid4
from PIL import Image
from sqlalchemy import select,func
from app.models import Report, Finding, Review, FollowUpTask, Patient
from app.examination_models import Examination,ExaminationReport,ReportPage,ExaminationFollowupCard
from app.examination_migration import migrate_examinations
from app.services.ocr_service import OcrTextBlock


def report(organ='lung',location='右肺上叶尖段',kind='结节',size=6,when='2026-01-01',code=None,extra=''):
    quote=f'{location}见{kind}，直径约{size}mm{extra}'
    data={'dataset':'synthetic','title':f'合成{organ}报告','exam_date':when,'modality':'CT' if organ=='lung' else 'US','institution':'合成机构','source_text':'【合成演示数据】'+quote+'。仅验证软件流程。','findings':[{'organ':organ,'location':location,'finding_type':kind,'size_mm':float(size),'source_text':quote,'evidence_locator':'第1页'}],'entry_method':'manual_entry'}
    if code:data['report_code']=code
    return {'report':data,'original_files':[]}


def submit(http,items,when='2026-01-01',key=None):
    response=http.post('/api/patients/1/examinations',json={'request_id':key or str(uuid4()),'exam_date':when,'reports':items})
    assert response.status_code==201,response.text
    return response.json()


def exams(http):
    response=http.get('/api/patients/1/examinations');assert response.status_code==200,response.text
    return response.json()


def test_valid_examination_date_does_not_hide_invalid_individual_report_date(client):
    http, factory = client
    body = {'request_id': 'date-correction-001', 'exam_date': '2026-11-11',
            'reports': [report(when='2026-11-11'), report('liver', '肝右后叶', '囊肿', when='2099-11-13')]}
    response = http.post('/api/patients/1/examinations', json=body)
    assert response.status_code == 422
    assert '报告2的检查日期' in response.json()['detail']
    assert 'source_text' not in response.json()['detail']
    with factory() as db:
        assert db.scalar(select(func.count(Report.id))) == 3
    body['reports'][1]['report']['exam_date'] = '2026-11-10'
    response = http.post('/api/patients/1/examinations', json=body)
    assert response.status_code == 201, response.text
    with factory() as db:
        saved = [db.get(Report, report_id).exam_date.isoformat() for report_id in response.json()['report_ids']]
        assert saved == ['2026-11-11', '2026-11-10']


def approve(http,item,color='blue',frequency='本次护士确认的合成复查间隔'):
    response=http.post(f"/api/followup-advice/{item['id']}/confirm",json={'project':'合成复查项目','frequency':frequency,'explanation':'合成测试个体核实记录，不作为医学建议。','color_level':color,'note':'已核对合成原文、病灶归属与本次个体安排。','report_and_associations_checked':True})
    assert response.status_code==200,response.text
    return response.json()


def login(http,role,name):
    r=http.post('/api/auth/login',json={'username':name,'role':role,'password':'123456'});assert r.status_code==200
    return {'Authorization':'Bearer '+r.json()['access_token']}


def test_examination_groups_multiple_reports_without_modality_regrouping(client):
    http,factory=client;result=submit(http,[report(),report('thyroid','甲状腺右叶',size=8)])
    current=exams(http)[0]
    assert current['id']==result['examination_id'] and len(current['report_ids'])==2
    assert len(current['card']['items'])==2
    original_card=current['card']['id']
    submit(http,[report('kidney','右肾','囊肿',9)],key='append-same-day')
    again=exams(http)[0]
    assert again['id']==current['id'] and again['card']['id']==original_card and len(again['report_ids'])==3
    assert again['card']['priority']=='unclassified' and again['radar']=={}
    assert all(row['status']=='pending' for row in again['card']['items'])
    with factory() as db:assert db.scalar(select(func.count(ExaminationFollowupCard.id)).where(ExaminationFollowupCard.examination_id==current['id']))==1


def test_batch_submission_retry_is_idempotent_and_different_body_rejected(client):
    http,factory=client;items=[report()];key='synthetic-retry-001'
    first=submit(http,items,key=key);again=submit(http,items,key=key)
    assert first['report_ids']==again['report_ids'] and again['replayed'] is True
    changed=http.post('/api/patients/1/examinations',json={'request_id':key,'exam_date':'2026-02-01','reports':items})
    assert changed.status_code==409
    with factory() as db:assert db.scalar(select(func.count(Report.id)))==4


def test_batch_atomicity_when_second_report_conflicts(client):
    http,factory=client
    body={'request_id':'atomic-test-001','exam_date':'2026-01-01','reports':[report(code='SYN-BATCH-DUP'),report('thyroid','甲状腺左叶',code='SYN-BATCH-DUP')]}
    response=http.post('/api/patients/1/examinations',json=body)
    assert response.status_code==409,response.text
    with factory() as db:
        assert db.scalar(select(func.count(Report.id)))==3
        assert db.scalar(select(func.count(Examination.id)))==0


def test_explicit_examination_date_survives_restart_migration(client):
    http,factory=client;created=submit(http,[report(when='2026-01-31'),report('thyroid','甲状腺左叶',when='2026-02-02')],when='2026-02-01')
    with factory() as db:migrate_examinations(db.get_bind())
    rows=exams(http)
    assert rows[0]['id']==created['examination_id'] and rows[0]['exam_date']=='2026-02-01'
    assert not any(row['exam_date'] in ['2026-01-31','2026-02-02'] for row in rows)


def test_reviewed_work_priority_not_medical_category_numbers_controls_card(client):
    http,_=client
    submit(http,[report('thyroid','甲状腺右叶',extra='，C-TIRADS 5类'),report('breast','左侧乳腺外上象限',extra='，BI-RADS 3类')])
    current=exams(http)[0];items=current['card']['items']
    thyroid=next(i for i in items if i['organ']=='thyroid');breast=next(i for i in items if i['organ']=='breast')
    assert '5' in thyroid['source_medical_grade'] and '3' in breast['source_medical_grade']
    approve(http,thyroid,'green')
    partial=exams(http)[0]
    assert partial['card']['priority']=='unclassified' and partial['radar']=={'thyroid':'green'}
    approve(http,breast,'red')
    final=exams(http)[0]
    assert final['card']['status']=='confirmed' and final['card']['priority']=='red'
    assert final['radar']=={'thyroid':'green','breast':'red'}
    assert final['radar_axes']==['lung','thyroid','breast','liver','kidney']
    assert final['radar_scale']==['green','blue','yellow','red']


def test_two_lesions_same_organ_have_separate_rows_and_tracks(client):
    http,_=client;item=report();second=report(location='左肺下叶背段',size=4)['report']['findings'][0]
    item['report']['source_text']+=second['source_text'];item['report']['findings'].append(second)
    submit(http,[item]);current=exams(http)[0]
    assert len(current['card']['items'])==2
    assert len({r['id'] for r in current['card']['items']})==2
    assert len({r['track_id'] for r in current['card']['items']})==2
    approve(http,current['card']['items'][0])
    assert exams(http)[0]['card']['status']=='pending'


def test_same_lesion_across_reports_and_backfilled_old_date_continues_track(client):
    http,_=client
    submit(http,[report(size=7),report(size=8)])
    rows=exams(http)[0]['card']['items'];assert len({r['track_id'] for r in rows})==1
    assert rows[0]['track_id']==1
    for row in rows:approve(http,row)
    submit(http,[report(size=5,when='2021-01-01')],when='2021-01-01')
    backfill=next(e for e in exams(http) if e['exam_date']=='2021-01-01')
    assert backfill['card']['items'][0]['track_id']==1
    assert backfill['card']['items'][0]['association_status']=='pending'


def test_stale_examination_item_cannot_be_confirmed_after_source_edit(client):
    http,factory=client;submit(http,[report()]);old=exams(http)[0]['card']['items'][0]
    with factory() as db:
        finding=db.get(Finding,old['finding_id']);finding.location='右肺下叶';db.commit()
    response=http.post(f"/api/followup-advice/{old['id']}/confirm",json={'project':'合成复查','frequency':'合成间隔','explanation':'合成说明','color_level':'blue','note':'旧资料不可确认的合成测试','report_and_associations_checked':True})
    assert response.status_code==409
    assert exams(http)[0]['card']['items'][0]['id']!=old['id']


def test_family_cannot_create_or_scan_and_other_patient_cannot_read(client):
    http,_=client;created=submit(http,[report()]);family=login(http,'family','family_lin')
    assert http.post('/api/patients/1/examinations',headers=family,json={'request_id':'family-denied','exam_date':'2026-01-01','reports':[report()]}).status_code==403
    assert http.post('/api/reports/scan-pages',headers=family,files=[('files',('test.png',b'bad','image/png'))]).status_code==403
    registration=http.post('/api/auth/register',json={'role':'patient','username':'exam_other','password':'test1234','display_name':'合成隔离样本','birth_year':1980,'sex':'其他'})
    headers={'Authorization':'Bearer '+registration.json()['access_token']}
    assert http.get('/api/patients/1/examinations',headers=headers).status_code==403
    assert http.get(f"/api/reports/{created['report_ids'][0]}/pages",headers=headers).status_code==403


def test_continuous_photos_ocr_once_and_protected_original_pages(client,monkeypatch):
    import app.services.ocr_service as ocr
    http,_=client
    def recognize(content,page_num):
        width=Image.open(io.BytesIO(content)).width
        text='【合成演示数据】右肺上叶尖段见实性结节，直径约6mm。' if width==400 else '【合成演示数据】诊断意见：右肺上叶结节，建议结合历年报告核对。'
        return [OcrTextBlock(page=page_num,line_index=1,text=text,confidence=1,bbox=[],source='rapidocr')]
    monkeypatch.setattr(ocr,'_run_rapidocr_on_image_bytes',recognize)
    monkeypatch.setattr(ocr,'_extract_figures_from_photo',lambda *a,**k:[])
    def image(width):
        b=io.BytesIO();Image.new('RGB',(width,200),'white').save(b,format='PNG');return b.getvalue()
    scanned=http.post('/api/reports/scan-pages',files=[('files',('page1.png',image(400),'image/png')),('files',('page2.png',image(410),'image/png'))])
    assert scanned.status_code==200,scanned.text
    data=scanned.json();assert data['page_count']==2 and len(data['original_files'])==2
    assert data['page_spans'][1]['page_start']==2
    assert data['raw_text'].index('第1页')<data['raw_text'].index('第2页')
    assert len(data['findings'])==1
    item=report();item['report']['source_text']=data['raw_text'];item['report']['findings'][0]['source_text']=data['findings'][0]['source_text'];item['original_files']=data['original_files']
    submitted=submit(http,[item]);rid=submitted['report_ids'][0]
    pages=http.get(f'/api/reports/{rid}/pages').json();assert [p['position'] for p in pages]==[1,2]
    assert [p['original_file']['filename'] for p in pages]==['page1.png','page2.png']
    for page in pages:assert http.get(page['original_file']['file_url']).status_code==200
    family=login(http,'family','family_lin')
    assert http.get(pages[1]['original_file']['file_url'],headers=family).status_code==200
    registration=http.post('/api/auth/register',json={'role':'patient','username':'pages_other','password':'test1234','display_name':'合成隔离样本','birth_year':1980,'sex':'其他'})
    other={'Authorization':'Bearer '+registration.json()['access_token']}
    assert http.get(pages[1]['original_file']['file_url'],headers=other).status_code==403
    stolen=http.post(f"/api/patients/{registration.json()['user']['patient_id']}/examinations",headers=other,json={'request_id':'stolen-page-test','exam_date':'2026-01-01','reports':[item]})
    assert stolen.status_code==403


def test_additive_legacy_migration_preserves_reports_tasks_and_reviews(tmp_path):
    from app.database import Base,make_engine
    from app.seed import seed_demo
    from sqlalchemy.orm import sessionmaker
    new_tables={'examinations','examination_reports','report_pages','upload_assets','examination_advice','examination_followup_cards','examination_submissions'}
    engine=make_engine('sqlite:///'+(tmp_path/'legacy.db').as_posix())
    Base.metadata.create_all(engine,tables=[table for name,table in Base.metadata.tables.items() if name not in new_tables])
    factory=sessionmaker(bind=engine,expire_on_commit=False)
    with factory() as db:
        seed_demo(db);r=db.get(Report,1);r.evidence={**r.evidence,'original_file':{'file_id':'orig_abcdef123456','file_url':'/api/report-originals/orig_abcdef123456.pdf','filename':'合成旧报告.pdf','stored_filename':'orig_abcdef123456.pdf','size_bytes':123,'media_type':'application/pdf'},'ocr_page_count':2};db.commit()
        before=[(r.id,r.source_text,dict(r.evidence)) for r in db.scalars(select(Report).order_by(Report.id))]
        reviews=[(r.id,r.note) for r in db.scalars(select(Review))];tasks=[(t.id,t.title) for t in db.scalars(select(FollowUpTask))]
    migrate_examinations(engine);migrate_examinations(engine)
    with factory() as db:
        assert [(r.id,r.source_text,dict(r.evidence)) for r in db.scalars(select(Report).order_by(Report.id))]==before
        assert [(r.id,r.note) for r in db.scalars(select(Review))]==reviews
        assert [(t.id,t.title) for t in db.scalars(select(FollowUpTask))]==tasks
        assert db.scalar(select(func.count(ExaminationReport.report_id)))==3
        assert db.scalar(select(func.count(Examination.id)))==3
        pages=list(db.scalars(select(ReportPage)));assert len(pages)==1 and pages[0].page_count==2
        assert not db.execute(__import__('sqlalchemy').text('PRAGMA foreign_key_check')).all()
    engine.dispose()


def test_report_returned_for_correction_removes_grade_from_current_card_and_radar(client):
    http,_=client;submit(http,[report()]);item=exams(http)[0]['card']['items'][0];approve(http,item,'yellow')
    assert exams(http)[0]['radar']=={'lung':'yellow'}
    http.post(f"/api/reports/{item['report_id']}/reviews",json={'action':'needs_correction','note':'合成核实：报告需重新核对。'})
    current=exams(http)[0]
    assert current['card']['status']=='pending' and current['card']['priority']=='unclassified' and current['radar']=={}
    assert current['card']['items'][0]['id']==item['id']
    approve(http,item,'yellow')
    assert exams(http)[0]['radar']=={'lung':'yellow'}


def test_concurrent_simple_report_reads_reuse_one_record(client):
    from concurrent.futures import ThreadPoolExecutor
    from app.models import ReportExplanation
    http,factory=client
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda _:http.get('/api/reports/3/patient-explanation'),range(2)))
    assert all(r.status_code==200 for r in responses),[r.text for r in responses]
    assert responses[0].json()['id']==responses[1].json()['id']
    with factory() as db:assert db.scalar(select(func.count(ReportExplanation.id)).where(ReportExplanation.report_id==3))==1


def test_rules_prefill_candidate_without_global_rule_approval_gate(client):
    from app.models import FollowUpAssessmentSnapshot
    from app.services.knowledge_rules_v11 import load_v11_rules
    http,factory=client;created=submit(http,[report()]);rid=created['report_ids'][0]
    with factory() as db:
        db.add(FollowUpAssessmentSnapshot(patient_id=1,trigger_report_id=rid,retrieval_mode='local:target-lesions-v1',rule_version='synthetic-candidate',organ_statuses={'lung':{'latest_report_id':rid,'color_level':'blue','recommended_interval':'合成候选：3个月内复查','followup_project':'合成候选复查项目','summary':'依据合成规则证据整理的候选，待护士确认。'}},matched_rules=[{'organ':'lung','rule_id':'L01','title':'合成依据','reason':'只验证候选流程'}]));db.commit()
    assert load_v11_rules().clinical_execution_enabled is False
    current=exams(http)[0]
    item=current['card']['items'][0]
    assert item['status']=='pending' and item['frequency']=='合成候选：3个月内复查' and item['project']=='合成候选复查项目'
    assert item['color_level']=='blue' and '底层规则尚未审核' not in item['explanation']
    assert current['card']['priority']=='unclassified' and current['radar']=={}
    headers=login(http,'patient','patient_lin')
    patient=http.get('/api/patients/1/examinations',headers=headers).json()[0]
    assert patient['card']['items'][0]['frequency']=='合成候选：3个月内复查'
    assert patient['card']['items'][0]['color_level']=='unclassified'
    assert patient['card']['status']=='pending'


def test_missing_evidence_still_abstains_without_guessing_frequency(client):
    from app.models import FollowUpAssessmentSnapshot
    http,factory=client;created=submit(http,[report()]);rid=created['report_ids'][0]
    with factory() as db:
        db.add(FollowUpAssessmentSnapshot(patient_id=1,trigger_report_id=rid,retrieval_mode='local:target-lesions-v1',organ_statuses={'lung':{'latest_report_id':rid,'color_level':'unclassified','summary':'合成记录缺少必要条件，待护士核实。'}},matched_rules=[]));db.commit()
    item=exams(http)[0]['card']['items'][0]
    assert item['frequency']=='' and item['project']=='' and item['color_level']=='unclassified'
    assert '底层规则' not in item['explanation']


def test_lesion_explanation_cache_repairs_missing_items_and_source_edits(client):
    from app.models import ReportExplanation
    http,factory=client;created=submit(http,[report()]);rid=created['report_ids'][0]
    first=http.get(f'/api/reports/{rid}/patient-explanation');assert first.status_code==200,first.text
    assert len(first.json()['side_by_side_items'])==1
    with factory() as db:
        cached=db.scalar(select(ReportExplanation).where(ReportExplanation.report_id==rid));cached.side_by_side_items=[];db.commit()
    repaired=http.get(f'/api/reports/{rid}/patient-explanation')
    assert repaired.status_code==200 and len(repaired.json()['side_by_side_items'])==1
    assert repaired.json()['id']==first.json()['id']
    finding=http.get(f'/api/reports/{rid}').json()['findings'][0]
    corrected=http.patch(f"/api/findings/{finding['id']}",json={**{k:finding[k] for k in ['organ','finding_type','size_mm','source_text']},'location':finding['location']+'（已核实）','note':'合成核对：修正具体位置。'})
    assert corrected.status_code==200,corrected.text
    refreshed=http.get(f'/api/reports/{rid}/patient-explanation')
    assert refreshed.status_code==200 and refreshed.json()['side_by_side_items'][0]['location'].endswith('（已核实）')
    assert refreshed.json()['id']==first.json()['id']
