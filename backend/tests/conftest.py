import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db, make_engine
from app.main import app
from app.seed import seed_demo


@pytest.fixture(autouse=True)
def disable_external_model_in_tests(monkeypatch):
    """自动化测试默认隔离本地 .env，避免误调真实云端模型或污染离线断言。"""
    monkeypatch.setenv("YXH_LLM_PROVIDER", "disabled")
    monkeypatch.setenv("YXH_VLM_MODEL", "")


def _make_test_env(tmp_path):
    engine = make_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        seed_demo(db)

    def override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    return engine, factory


@pytest.fixture
def anon_client(tmp_path):
    """未登录测试客户端，用于测试注册、登录与权限隔离。"""
    engine, factory = _make_test_env(tmp_path)
    test_client = TestClient(app)
    yield test_client, factory
    test_client.close()
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture
def client(tmp_path):
    """默认以演示护士身份登录的独立数据库测试客户端。"""
    engine, factory = _make_test_env(tmp_path)
    test_client = TestClient(app)
    resp = test_client.post("/api/auth/login", json={"username": "nurse_demo", "password": "123456", "role": "nurse"})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    test_client.headers.update({"Authorization": f"Bearer {token}"})
    yield test_client, factory
    test_client.close()
    app.dependency_overrides.clear()
    engine.dispose()
