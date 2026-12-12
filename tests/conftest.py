"""Test setup. Tests use a SEPARATE database (TEST_DATABASE_URL) and wipe it before every test.

    createdb course_reg_test
    pytest -v
"""
import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

TEST_DB = os.environ.get("TEST_DATABASE_URL")
if not TEST_DB:
    pytest.exit("Set TEST_DATABASE_URL in .env (a separate database; tests erase it).", returncode=1)
os.environ["DATABASE_URL"] = TEST_DB          # must happen before `import app...`

import psycopg  # noqa: E402

from app.db import pool  # noqa: E402

SCHEMA = (ROOT / "db" / "schema.sql").read_text(encoding="utf-8")
SEED = (ROOT / "db" / "seed.sql").read_text(encoding="utf-8")


@pytest.fixture(scope="session", autouse=True)
def open_pool():
    pool.open(wait=True, timeout=10)
    yield
    pool.close()


@pytest.fixture(autouse=True)
def fresh_db():
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("SET client_min_messages = warning")
        conn.execute(SCHEMA)
        conn.execute(SEED)
        # the seeded add / drop period has fixed dates: keep it open while the tests run, whatever the date
        conn.execute("UPDATE registration_periods SET opens_at = '2000-01-01', closes_at = '2100-01-01'")
    yield


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)   # no `with`: the pool is opened by open_pool above


def login(client, username):
    r = client.post("/api/login", json={"username": username, "password": "demo"})
    assert r.status_code == 200, r.text
    return client
