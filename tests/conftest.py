import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from dev.fixtures import app


@pytest.fixture(autouse=True)
def database(monkeypatch):
    """Each example gets a clone of the freshly migrated and seeded template."""
    port = os.environ.get("OFFSCRIPT_TEST_PORT")
    if not port:
        pytest.fail("Run bash tests/contracts.sh to start a disposable database")
    monkeypatch.setenv("PGHOST", "127.0.0.1")
    monkeypatch.setenv("PGPORT", port)
    monkeypatch.setenv("PGUSER", "offscript")
    monkeypatch.setenv("PGPASSWORD", "offscript-dev")
    name = "test_" + uuid4().hex
    with psycopg.connect(dbname="postgres", autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE offscript").format(
                sql.Identifier(name)
            )
        )
        monkeypatch.setenv("PGDATABASE", name)
        yield
        admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture
def client():
    with TestClient(app) as client:
        yield client
