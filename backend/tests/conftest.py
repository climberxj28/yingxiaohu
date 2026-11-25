import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db, make_engine
from app.main import app
from app.seed import seed_demo


@pytest.fixture
def client(tmp_path):
    """每个测试独立文件库；不触碰演示数据库，也不执行生产 lifespan。"""
    engine = make_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        seed_demo(db)

    def override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    test_client = TestClient(app)
    yield test_client, factory
    test_client.close()
    app.dependency_overrides.clear()
    engine.dispose()
