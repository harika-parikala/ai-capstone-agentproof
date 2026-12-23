import os

import pytest
from fastapi.testclient import TestClient

from agentproof import accounts, db


@pytest.fixture
def client(tmp_path, monkeypatch):
    # set TEST_DATABASE_URL to an EMPTY disposable Postgres database to run the suite there
    url = os.getenv("TEST_DATABASE_URL")
    if url:
        engine = db.make_engine(url)
        db.Base.metadata.drop_all(engine)
        with engine.begin() as c:
            c.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
        engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url or f"sqlite:///{tmp_path / 't.db'}")
    monkeypatch.setenv("WORKER", "off")
    monkeypatch.delenv("JUDGE", raising=False)
    from agentproof.api import app
    with TestClient(app) as c:
        c.tenant_a = accounts.ensure_tenant("a", "key-a", 5_000_000)
        c.tenant_b = accounts.ensure_tenant("b", "key-b", 5_000_000)
        yield c
