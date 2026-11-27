"""三端独立注册登录、患者端上传、护士修正字段与新建轨迹端到端测试。"""


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_unauthenticated_requests_are_rejected(anon_client):
    http, _ = anon_client
    assert http.get("/api/patients").status_code == 401
    assert http.get("/api/review-queue").status_code == 401
    assert http.get("/api/auth/me").status_code == 401


def test_three_portal_register_upload_nurse_correct_and_create_track(anon_client):
    http, _ = anon_client

    # 1. 新患者注册（无需验证码，填基本资料+密码）
    p_reg = http.post(
        "/api/auth/register",
        json={
            "role": "patient",
            "username": "zhangsan",
            "password": "pass1234",
            "display_name": "张三",
            "sex": "男",
            "birth_year": 1978,
        },
    )
    assert p_reg.status_code == 201, p_reg.text
    p_data = p_reg.json()
    p_token = p_data["access_token"]
    patient_id = p_data["user"]["patient_id"]
    patient_code = p_data["user"]["patient_code"]
    assert patient_id is not None and patient_code.startswith("PT-")

    # 角色不匹配登录被拒绝
    wrong_portal = http.post(
        "/api/auth/login",
        json={"username": "zhangsan", "password": "pass1234", "role": "nurse"},
    )
    assert wrong_portal.status_code == 403

    # 患者不能访问他人（DEMO-001）档案，也不能查看护士审核队列
    assert http.get("/api/patients/1/reports", headers=_auth_header(p_token)).status_code == 403
    assert http.get("/api/review-queue", headers=_auth_header(p_token)).status_code == 403

    # 2. 患者端上传普通报告（不含“合成演示数据”，也不填 SYN- 编号）
    upload = http.post(
        f"/api/patients/{patient_id}/reports",
        headers=_auth_header(p_token),
        json={
            "title": "胸部CT体检报告",
            "exam_date": "2026-03-10",
            "modality": "CT",
            "institution": "中山大学附属医院",
            "source_text": "胸部CT所见：左肺下叶背段见一磨玻璃结节，大小约0.8cm，边缘尚清。",
            "findings": [
                {
                    "organ": "lung",
                    "location": "左肺下叶",
                    "finding_type": "磨玻璃结节",
                    "size_mm": 8.0,
                    "source_text": "左肺下叶背段见一磨玻璃结节，大小约0.8cm",
                    "evidence_locator": "第1页",
                    "measurement_kind": "unspecified",
                    "source_unit": "mm",
                }
            ],
        },
    )
    assert upload.status_code == 201, upload.text
    report = upload.json()
    assert report["review_status"] == "pending"
    assert report["report_code"].startswith("RPT-20260310-")
    assert report["reviews"][0]["action"] == "patient_submitted"
    assert report["reviews"][0]["reviewer_name"] == "张三"
    finding_id = report["findings"][0]["id"]

    # 患者不能自己审核自己的报告
    assert (
        http.post(
            f"/api/reports/{report['id']}/reviews",
            headers=_auth_header(p_token),
            json={"action": "information_checked", "note": "患者不能替自己核对。"},
        ).status_code
        == 403
    )

    # 3. 子女端通过患者档案号注册绑定，只读查看，不能上传
    f_reg = http.post(
        "/api/auth/register",
        json={
            "role": "family",
            "username": "zhang_son",
            "password": "pass1234",
            "display_name": "张小明",
            "patient_code": patient_code,
            "relation": "儿子",
        },
    )
    assert f_reg.status_code == 201, f_reg.text
    f_token = f_reg.json()["access_token"]
    assert len(http.get(f"/api/patients/{patient_id}/reports", headers=_auth_header(f_token)).json()) == 1
    assert http.get("/api/patients/1/reports", headers=_auth_header(f_token)).status_code == 403

    # 4. 护士端登录，审核队列看到新患者报告，直接修正病灶位置，核对通过并新建轨迹
    n_login = http.post(
        "/api/auth/login",
        json={"username": "nurse_demo", "password": "123456", "role": "nurse"},
    )
    assert n_login.status_code == 200
    n_token = n_login.json()["access_token"]
    queue = http.get("/api/review-queue", headers=_auth_header(n_token)).json()
    target_in_queue = next(r for r in queue if r["id"] == report["id"])
    assert target_in_queue["patient_name"] == "张三"
    assert target_in_queue["patient_code"] == patient_code

    # 护士直接修正位置（左肺下叶 -> 左肺下叶背段）
    patched = http.patch(
        f"/api/findings/{finding_id}",
        headers=_auth_header(n_token),
        json={
            "organ": "lung",
            "location": "左肺下叶背段",
            "finding_type": "磨玻璃结节",
            "size_mm": 8.0,
            "source_text": "左肺下叶背段见一磨玻璃结节，大小约0.8cm",
            "note": "补全具体肺段名称与原文一致",
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["location"] == "左肺下叶背段"

    # 核对通过
    checked = http.post(
        f"/api/reports/{report['id']}/reviews",
        headers=_auth_header(n_token),
        json={"action": "information_checked", "note": "已核对原文与修正后的病灶位置尺寸。"},
    )
    assert checked.status_code == 201

    # 查看未归轨观察并新建轨迹
    cands = http.get(
        f"/api/patients/{patient_id}/association-candidates",
        headers=_auth_header(n_token),
    ).json()
    assert len(cands["unlinked_findings"]) == 1
    assert cands["unlinked_findings"][0]["requires_information_check"] is False

    created_track = http.post(
        f"/api/findings/{finding_id}/tracks",
        headers=_auth_header(n_token),
        json={"label": "肺部观察记录 · 左肺下叶背段", "note": "新患者首份报告，建立基线观察轨迹。"},
    )
    assert created_track.status_code == 201, created_track.text

    # 患者端与子女端时间轴立即可见该新轨迹
    timeline = http.get(f"/api/patients/{patient_id}/timeline", headers=_auth_header(p_token)).json()
    assert len(timeline["tracks"]) == 1
    assert timeline["tracks"][0]["location"] == "左肺下叶背段"
    assert timeline["tracks"][0]["points"][0]["size_mm"] == 8.0
