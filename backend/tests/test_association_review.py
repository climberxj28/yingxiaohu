from sqlalchemy import select
from app.models import FindingLink, Report, Review, Patient, LesionTrack


def test_pending_association_requires_report_check_and_preserves_evidence(client):
    http, factory = client
    payload = {"track_id": 1, "note": "已逐项核对原文位置、类型和检查方式。"}
    assert http.post('/api/findings/1/association-reviews', json=payload).status_code == 409
    http.post('/api/reports/1/reviews', json={"action":"information_checked", "note":"已核对报告原文及提取的尺寸和位置。"})
    response = http.post('/api/findings/1/association-reviews', json=payload)
    assert response.status_code == 201, response.text
    with factory() as db:
        link = db.scalar(select(FindingLink).where(FindingLink.finding_id == 1))
        assert link.review_status == 'association_confirmed'
        assert link.evidence['prior_review_status'] == 'pending'
        assert link.evidence['medical_approval'] is False
        review = db.get(Review, response.json()['review_id'])
        assert review.finding_id == 1 and review.action == 'association_confirmed'
    assert http.post('/api/findings/1/association-reviews', json=payload).status_code == 409


def test_association_review_does_not_redirect_or_cross_patients(client):
    http, factory = client
    with factory() as db:
        other = Patient(patient_code='OTHER-TEST', display_name='合成测试', birth_year=1980, sex='其他', is_synthetic=True)
        db.add(other); db.flush()
        track = LesionTrack(patient_id=other.id, label='其他患者轨迹', organ='lung', location='右肺上叶')
        db.add(track); db.commit(); tid = track.id
    assert http.post('/api/findings/1/association-reviews', json={"track_id":tid,"note":"用于测试跨患者关联必须拒绝。"}).status_code == 422
    assert http.post('/api/findings/9999/association-reviews', json={"track_id":1,"note":"不存在的观察应当返回未找到。"}).status_code == 404


def test_association_review_requires_nurse_role(anon_client):
    http, _ = anon_client
    auth = http.post('/api/auth/login', json={"username":"patient_lin","password":"123456","role":"patient"}).json()
    response=http.post('/api/findings/1/association-reviews', headers={"Authorization":f"Bearer {auth['access_token']}"}, json={"track_id":1,"note":"患者不能审核跨年病灶信息关联。"})
    assert response.status_code == 403
