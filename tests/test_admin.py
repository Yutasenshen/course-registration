"""Administrator: permissions, add / drop period, cancel / reopen, editing a section (with its checks),
new course and section, add / drop for a student, accounts, overview and the activity log.

Seed: admin / demo is the administrator. Ben B11315027 takes CS3003301 (W9,R3,R4), CS3004301,
CS3009301 (M6,M7 TR-313; T8 TR-409-2; T0141), CS3025301, CS3026701, CS3901701.
"""
from fastapi.testclient import TestClient

import psycopg

from app.main import app
from tests.conftest import TEST_DB, login

AMY, BEN = "B11202012", "B11315027"


def admin_client():
    return login(TestClient(app), "admin")


def rows(statement, *params):
    with psycopg.connect(TEST_DB) as conn:
        return conn.execute(statement, params).fetchall()


def code(r):
    return r.json()["detail"]["code"]


def payload(c, section_id, **changes):
    """The edit form for a section, as GET /api/admin/sections/{id} returns it, with some fields changed."""
    d = c.get(f"/api/admin/sections/{section_id}").json()
    body = {k: d[k] for k in ("capacity", "required", "open_year", "open_own_dept", "id_parity", "notes",
                              "notes_zh", "instructor_ids", "slots", "only_depts", "excluded_depts")}
    return {**body, **changes}


def set_period(c, opens, closes):
    r = c.put("/api/admin/period", json={"opens_at": opens, "closes_at": closes})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- permissions
def test_admin_signs_in_and_others_cannot_use_admin_routes(client):
    c = admin_client()
    assert c.get("/api/me").json()["role"] == "admin"
    assert c.post("/api/chat", json={"message": "hi"}).status_code == 403       # no assistant for the admin
    student = login(TestClient(app), AMY)
    for path in ("/api/admin/sections", "/api/admin/overview", "/api/admin/users", "/api/admin/log"):
        assert student.get(path).status_code == 403, path
    assert login(TestClient(app), "T0192").put("/api/admin/period", json={
        "opens_at": "2030-01-01T09:00:00+08:00", "closes_at": "2030-02-01T09:00:00+08:00"}).status_code == 403


# ---------------------------------------------------------------- add / drop period
def test_outside_the_period_students_can_browse_but_not_add_or_drop():
    c = admin_client()
    p = set_period(c, "2030-01-05T09:00:00+08:00", "2030-01-20T17:00:00+08:00")
    assert p["state"] == "not_open"
    ben = login(TestClient(app), BEN)
    period = ben.get("/api/registration-period").json()
    assert period["state"] == "not_open" and period["opens_at"].startswith("2030-01-05T01:00:00")   # UTC
    assert ben.get("/api/courses?q=operating").status_code == 200                   # browsing still works
    r = ben.post("/api/enrollments", json={"section_id": "CS3009302"})
    assert r.status_code == 409 and code(r) == "REGISTRATION_CLOSED" and r.json()["detail"]["state"] == "not_open"
    assert code(ben.delete("/api/enrollments/CS3009301")) == "REGISTRATION_CLOSED"

    set_period(c, "2020-01-05T09:00:00+08:00", "2020-01-20T17:00:00+08:00")         # already over
    r = ben.delete("/api/enrollments/CS3009301")
    assert code(r) == "REGISTRATION_CLOSED" and r.json()["detail"]["state"] == "closed"
    assert c.put("/api/admin/period", json={"opens_at": "2030-01-05T09:00:00+08:00",
                                            "closes_at": "2030-01-01T09:00:00+08:00"}).status_code == 409


def test_the_assistant_explains_when_add_drop_opens():
    from langchain_core.messages import AIMessage
    from tests.test_agent_graph import run
    set_period(admin_client(), "2030-01-05T09:00:00+08:00", "2030-01-20T17:00:00+08:00")
    reply = run("Add CS3009302", [AIMessage(content="ok")], user_id=1)[-1].content   # Amy, direct_add route
    assert "add / drop opens on Sat 2030-01-05 09:00 (Taipei time)" in reply


# ---------------------------------------------------------------- cancel / reopen
def test_cancel_drops_the_students_emails_them_and_hides_the_section():
    c = admin_client()
    assert code(c.post("/api/admin/sections/CS3009301/cancel", json={"reason": " "})) == "REASON_REQUIRED"
    r = c.post("/api/admin/sections/CS3009301/cancel", json={"reason": "Instructor on leave"})
    assert r.status_code == 200 and r.json()["dropped"] == [BEN]
    assert rows("SELECT count(*) FROM enrollments WHERE section_id = 'CS3009301'")[0][0] == 0
    assert rows("SELECT student_id, event_type, note FROM email_outbox WHERE section_id = 'CS3009301'") == \
        [(BEN, "CANCELLED", "Instructor on leave")]
    ben = login(TestClient(app), BEN)
    assert "CS3009301" not in [s["section_id"] for s in ben.get("/api/courses?q=operating").json()]
    amy = login(TestClient(app), AMY)
    assert code(amy.post("/api/enrollments", json={"section_id": "CS3009301"})) == "SECTION_CANCELLED"
    assert code(c.post("/api/admin/sections/CS3009301/cancel", json={"reason": "again"})) == "ALREADY_CANCELLED"

    assert c.post("/api/admin/sections/CS3009301/reopen").status_code == 200
    assert "CS3009301" in [s["section_id"] for s in ben.get("/api/courses?q=operating").json()]
    actions = [e["action"] for e in c.get("/api/admin/log").json()]
    assert actions[:2] == ["reopen_section", "cancel_section"]


def test_a_section_with_grades_cannot_be_cancelled():
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("UPDATE enrollments SET grade = 'A' WHERE section_id = 'CS3026701'")
    assert code(admin_client().post("/api/admin/sections/CS3026701/cancel", json={"reason": "x"})) == "HAS_GRADES"


# ---------------------------------------------------------------- editing a section
def test_edit_checks_rooms_instructors_and_capacity():
    c = admin_client()
    # TR-313 is used by CS3009301 in M6 and M7
    r = c.put("/api/admin/sections/ET4104701", json=payload(c, "ET4104701", slots=[
        {"day": "M", "period": "6", "room": "tr-313"}]))
    assert code(r) == "ROOM_CONFLICT" and r.json()["detail"]["conflicts"][0]["section_id"] == "CS3009301"
    # T0141 teaches CS3009301 in M6
    r = c.put("/api/admin/sections/ET4104701", json=payload(c, "ET4104701", instructor_ids=["T0141"], slots=[
        {"day": "M", "period": "6", "room": None}]))
    assert code(r) == "INSTRUCTOR_CONFLICT"
    assert login(TestClient(app), AMY).post("/api/enrollments", json={"section_id": "ET4104701"}).status_code == 201
    assert c.put("/api/admin/sections/ET4104701", json=payload(c, "ET4104701", capacity=1)).status_code == 200
    with psycopg.connect(TEST_DB, autocommit=True) as conn:       # a second student in the section
        conn.execute("INSERT INTO enrollments (student_id, section_id) VALUES ('M11402005', 'ET4104701')")
    r = c.put("/api/admin/sections/ET4104701", json=payload(c, "ET4104701", capacity=1))
    assert code(r) == "CAPACITY_BELOW_ENROLLED" and r.json()["detail"]["enrolled"] == 2


def test_moving_a_section_onto_a_students_other_course_needs_confirmation_and_emails_them():
    c = admin_client()
    new_slots = [{"day": "W", "period": "9", "room": "TR-313"}]           # Ben has CS3003301 in W9
    r = c.put("/api/admin/sections/CS3009301", json=payload(c, "CS3009301", slots=new_slots))
    assert code(r) == "NEEDS_CONFIRM"
    assert r.json()["detail"]["students"] == [{"student_id": BEN, "name": "Ben Lee", "other_section": "CS3003301",
                                                "slot": "W9"}]
    assert rows("SELECT count(*) FROM section_slots WHERE section_id = 'CS3009301'")[0][0] == 3   # unchanged
    r = c.put("/api/admin/sections/CS3009301", json=payload(c, "CS3009301", slots=new_slots, confirm=True))
    assert r.status_code == 200 and r.json()["emails"] == 1
    assert rows("SELECT day, period, room FROM section_slots WHERE section_id = 'CS3009301'") == [("W", "9", "TR-313")]
    note = rows("SELECT note FROM email_outbox WHERE event_type = 'CHANGED'")[0][0]
    assert note == "Time / room changed: M6 (TR-313); M7 (TR-313); T8 (TR-409-2) -> W9 (TR-313)"
    log = c.get("/api/admin/log").json()[0]
    assert log["action"] == "update_section" and log["detail"]["before"]["slots"][0]["day"] == "M"


def test_editing_capacity_and_rules_without_changing_the_time_sends_no_email():
    c = admin_client()
    r = c.put("/api/admin/sections/CS3009301", json=payload(c, "CS3009301", capacity=80, only_depts=["CS"],
                                                             notes="Moved to a bigger room next term"))
    assert r.status_code == 200 and r.json()["emails"] == 0
    d = c.get("/api/admin/sections/CS3009301").json()
    assert d["capacity"] == 80 and d["only_depts"] == ["CS"] and d["notes"].startswith("Moved")
    assert code(login(TestClient(app), AMY).post("/api/enrollments", json={"section_id": "CS3009301"})) == \
        "DEPARTMENT_RESTRICTED"


# ---------------------------------------------------------------- new course and section
def test_new_course_and_section_can_be_found_and_added():
    c = admin_client()
    assert code(c.post("/api/admin/courses", json={"course_id": "CS4999", "department": "ET", "title": "X",
                                                   "credits": 3, "level": "undergraduate"})) == "COURSE_DEPT_MISMATCH"
    r = c.post("/api/admin/courses", json={"course_id": "ET4999", "department": "ET",
                                           "title": "Edge AI Systems", "credits": 3, "level": "undergraduate"})
    assert r.status_code == 201
    r = c.post("/api/admin/courses/ET4999/sections", json={
        "capacity": 40, "instructor_ids": ["T0192"], "slots": [{"day": "F", "period": "6", "room": "EE-999"},
                                                               {"day": "F", "period": "7", "room": "EE-999"}]})
    assert r.status_code == 201 and r.json()["section_id"] == "ET4999301"
    second = c.post("/api/admin/courses/ET4999/sections", json={"capacity": 40, "slots": []}).json()
    assert second["section_id"] == "ET4999302"
    amy = login(TestClient(app), AMY)
    found = amy.get("/api/courses?q=edge ai").json()
    assert [s["section_id"] for s in found] == ["ET4999301", "ET4999302"]
    assert found[0]["time"].startswith("F6,F7")
    assert amy.post("/api/enrollments", json={"section_id": "ET4999301"}).status_code == 201


# ---------------------------------------------------------------- add / drop for a student
def test_admin_adds_beyond_capacity_and_outside_the_period_with_a_reason():
    c = admin_client()
    set_period(c, "2030-01-05T09:00:00+08:00", "2030-01-20T17:00:00+08:00")
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("UPDATE sections SET capacity = 1 WHERE section_id = 'ET4104701'")
        conn.execute("INSERT INTO enrollments (student_id, section_id) VALUES ('M11402005', 'ET4104701')")
    body = {"student_id": AMY, "section_id": "ET4104701"}
    assert code(c.post("/api/admin/enrollments", json=body)) == "REASON_REQUIRED"
    r = c.post("/api/admin/enrollments", json={**body, "reason": "Approved by the department"})
    assert r.status_code == 201, r.text
    assert c.get(f"/api/admin/students/{AMY}/enrollments").json()["total_credits"] == 3
    # every other rule still applies: Amy is ET, CS3009301 overlaps nothing, but a second section of a course does
    assert code(c.post("/api/admin/enrollments", json={"student_id": AMY, "section_id": "ET4104702",
                                                       "reason": "x"})) in ("SAME_COURSE", "SECTION_NOT_FOUND")
    r = c.post("/api/admin/enrollments/drop", json={**body, "reason": "Student asked by email"})
    assert r.status_code == 200
    log = c.get("/api/admin/log").json()
    assert [(e["action"], e["target"], e["detail"]["reason"]) for e in log[:2]] == [
        ("drop_for_student", f"{AMY} ET4104701", "Student asked by email"),
        ("add_for_student", f"{AMY} ET4104701", "Approved by the department")]


# ---------------------------------------------------------------- accounts
def test_disabled_accounts_cannot_sign_in_and_are_signed_out():
    c = admin_client()
    users = {u["username"]: u for u in c.get("/api/admin/users?q=B112").json()}
    amy_id = users[AMY]["user_id"]
    amy = login(TestClient(app), AMY)
    assert c.post(f"/api/admin/users/{amy_id}/active", json={"active": False}).status_code == 200
    assert amy.get("/api/enrollments").status_code == 401                         # signed out at once
    assert TestClient(app).post("/api/login", json={"username": AMY, "password": "demo"}).status_code == 401
    c.post(f"/api/admin/users/{amy_id}/active", json={"active": True})
    assert c.post(f"/api/admin/users/{amy_id}/password", json={"password": "new-pass"}).status_code == 200
    assert TestClient(app).post("/api/login", json={"username": AMY, "password": "demo"}).status_code == 401
    assert TestClient(app).post("/api/login", json={"username": AMY, "password": "new-pass"}).status_code == 200
    me = c.get("/api/me").json()["user_id"]
    assert code(c.post(f"/api/admin/users/{me}/active", json={"active": False})) == "CANNOT_CHANGE_SELF"
    assert all("pass" not in str(e["detail"]) for e in c.get("/api/admin/log").json())   # no password in the log


def test_overview():
    o = admin_client().get("/api/admin/overview").json()
    assert o["sections_open"] == 528 and o["sections_cancelled"] == 0
    assert o["enrollments"] == 6 and o["students_registered"] == 1 and o["students"] == 6
    assert o["period"]["state"] == "open" and o["busiest"][0]["enrolled"] == 1
