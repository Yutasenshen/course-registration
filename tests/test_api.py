"""Acceptance tests from spec section 13, run through the REST API."""
import threading

import psycopg

from app import registration_service as svc
from app.auth import Principal
from tests.conftest import TEST_DB, login


def outbox_count():
    with psycopg.connect(TEST_DB) as conn:
        return conn.execute("SELECT count(*) FROM email_outbox WHERE event_type = 'ENROLLED'").fetchone()[0]


# ---------- login & permissions ----------
def test_not_logged_in_is_401(client):
    assert client.get("/api/enrollments").status_code == 401


def test_wrong_password(client):
    r = client.post("/api/login", json={"username": "student1", "password": "nope"})
    assert r.status_code == 401 and r.json()["detail"]["code"] == "BAD_LOGIN"


def test_student_cannot_see_roster(client):
    login(client, "student1")
    assert client.get("/api/sections/DB101-A/roster").status_code == 403


def test_instructor_cannot_touch_other_instructors_section(client):
    login(client, "teacher1")  # AI201-A belongs to teacher2
    assert client.get("/api/sections/AI201-A/roster").status_code == 403
    r = client.put("/api/sections/AI201-A/grades/S002", json={"grade": "A"})
    assert r.status_code == 403


# ---------- registration rules ----------
def test_add_success_queues_email(client):
    login(client, "student1")
    r = client.post("/api/enrollments", json={"section_id": "db101-a"})   # lower case is fine
    assert r.status_code == 201 and r.json()["total_credits"] == 6
    assert outbox_count() == 1
    assert "DB101-A" in [s["section_id"] for s in client.get("/api/enrollments").json()["sections"]]


def test_schedule_conflict_no_email(client):
    login(client, "student1")
    client.post("/api/enrollments", json={"section_id": "DB101-A"})       # Mon 09-12
    r = client.post("/api/enrollments", json={"section_id": "AI201-A"})   # Mon 10-12
    assert r.status_code == 409
    assert r.json()["detail"] == {"ok": False, "code": "SCHEDULE_CONFLICT",
                                  "conflict_with": "DB101-A", "conflict_title": "Database Systems"}
    assert outbox_count() == 1   # only the first, successful add


def test_adjacent_classes_are_not_a_conflict(client):
    login(client, "student1")
    client.post("/api/enrollments", json={"section_id": "DB101-A"})       # Mon 09-12
    assert client.post("/api/enrollments", json={"section_id": "WEB110-A"}).status_code == 201  # Mon 12-15


def test_credit_limit(client):
    login(client, "student2")   # already 16 credits
    r = client.post("/api/enrollments", json={"section_id": "DB101-B"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "CREDIT_LIMIT"
    assert r.json()["detail"]["current_credits"] == 16


def test_exactly_18_is_allowed(client):
    login(client, "student1")   # starts with 3 credits
    for s in ("CS102-A", "MA101-A", "CN220-A", "CS210-A"):
        assert client.post("/api/enrollments", json={"section_id": s}).status_code == 201   # -> 15
    r = client.post("/api/enrollments", json={"section_id": "DB101-B"})
    assert r.status_code == 201 and r.json()["total_credits"] == 18
    r = client.post("/api/enrollments", json={"section_id": "SE230-A"})                       # 18 + 2
    assert r.json()["detail"]["code"] == "CREDIT_LIMIT"


def test_duplicate_and_same_course(client):
    login(client, "student1")
    client.post("/api/enrollments", json={"section_id": "DB101-A"})
    assert client.post("/api/enrollments", json={"section_id": "DB101-A"}).json()["detail"]["code"] == "ALREADY_ENROLLED"
    assert client.post("/api/enrollments", json={"section_id": "DB101-B"}).json()["detail"]["code"] == "SAME_COURSE"


def test_full_section(client):
    login(client, "student2")
    client.delete("/api/enrollments/ST150-A")
    r = client.post("/api/enrollments", json={"section_id": "NLP301-A"})
    assert r.json()["detail"]["code"] == "SECTION_FULL"


def test_unknown_section(client):
    login(client, "student1")
    assert client.post("/api/enrollments", json={"section_id": "XX999-Z"}).status_code == 404


def test_drop_and_graded_drop(client):
    login(client, "student2")
    r = client.delete("/api/enrollments/ST150-A")
    assert r.status_code == 200 and r.json()["total_credits"] == 14
    assert client.delete("/api/enrollments/ST150-A").status_code == 404


def test_concurrent_adds_respect_credit_limit():
    """Chat and web at the same time: only one of two 3-credit adds may pass 18."""
    amy = Principal(user_id=1, role="student", name="Amy", student_id="S001")
    for s in ("CS102-A", "MA101-A", "CN220-A", "CS210-A"):       # 3 + 12 = 15 credits
        assert svc.add_enrollment(amy, s)["ok"]
    results = []
    threads = [threading.Thread(target=lambda s=s: results.append(svc.add_enrollment(amy, s)))
               for s in ("DB101-B", "WEB110-A")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r["ok"] for r in results) == [False, True]
    assert svc.get_enrollments(amy)["total_credits"] == 18


# ---------- instructor ----------
def test_roster_and_grade(client):
    login(client, "teacher1")
    sections = [s["section_id"] for s in client.get("/api/instructor/sections").json()]
    assert "DB101-A" in sections and "AI201-A" not in sections
    r = client.put("/api/sections/DB101-A/grades/S003", json={"grade": "a"})
    assert r.status_code == 200 and r.json()["grade"] == "A"
    roster = client.get("/api/sections/DB101-A/roster").json()
    assert roster["students"][0]["grade"] == "A"
    assert client.put("/api/sections/DB101-A/grades/S003", json={"grade": "Z"}).status_code == 422
    assert client.put("/api/sections/DB101-A/grades/S001", json={"grade": "A"}).status_code == 404


def test_frontend_is_served(client):
    assert "Course" in client.get("/").text
