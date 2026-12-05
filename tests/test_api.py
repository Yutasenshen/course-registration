"""Acceptance tests from spec section 13, run through the REST API.

Seed (db/seed.sql, real NTUST term 1151): Amy B11202012 (ET, 4th year, even ID, 0 credits),
Ben B11315027 (CS, 3rd year, odd ID, 16 credits), Frank M11402005 (ET master).
Instructor T0192 teaches CS3026701 and CS3901701 (Ben is in both); T0141 teaches CS3009301.
"""
import threading

import psycopg

from app import registration_service as svc
from app.auth import Principal
from tests.conftest import TEST_DB, login

AMY, BEN, FRANK = "B11202012", "B11315027", "M11402005"


def outbox_count():
    with psycopg.connect(TEST_DB) as conn:
        return conn.execute("SELECT count(*) FROM email_outbox WHERE event_type = 'ENROLLED'").fetchone()[0]


def sql(statement):
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(statement)


def add(client, section_id):
    return client.post("/api/enrollments", json={"section_id": section_id})


def code(r):
    return r.json()["detail"]["code"]


# ---------- login & permissions ----------
def test_not_logged_in_is_401(client):
    assert client.get("/api/enrollments").status_code == 401


def test_wrong_password(client):
    r = client.post("/api/login", json={"username": AMY, "password": "nope"})
    assert r.status_code == 401 and r.json()["detail"]["code"] == "BAD_LOGIN"


def test_login_with_lower_case_student_id(client):
    r = client.post("/api/login", json={"username": "b11202012", "password": "demo"})
    assert r.status_code == 200 and r.json()["name"] == "Amy Wang"


def test_student_cannot_see_roster(client):
    login(client, AMY)
    assert client.get("/api/sections/CS3026701/roster").status_code == 403


def test_instructor_cannot_touch_other_instructors_section(client):
    login(client, "T0192")               # CS3009301 belongs to T0141
    assert client.get("/api/sections/CS3009301/roster").status_code == 403
    r = client.put(f"/api/sections/CS3009301/grades/{BEN}", json={"grade": "A"})
    assert r.status_code == 403


# ---------- registration rules ----------
def test_add_success_queues_email(client):
    login(client, AMY)
    r = add(client, "cs3009301")                                       # lower case is fine
    assert r.status_code == 201 and r.json()["total_credits"] == 3
    assert outbox_count() == 1
    assert "CS3009301" in [s["section_id"] for s in client.get("/api/enrollments").json()["sections"]]


def test_section_shows_ntust_periods(client):
    login(client, AMY)
    s = next(x for x in client.get("/api/courses?q=CS3009301").json())
    assert s["time"] == "M6,M7 (TR-313); T8 (TR-409-2)"
    assert [m["code"] for m in s["meetings"]] == ["M6", "M7", "T8"]
    assert s["meetings"][0] == {"code": "M6", "day": 1, "period": "6", "start": "13:20", "end": "14:10",
                                "room": "TR-313"}


def test_schedule_conflict_no_email(client):
    login(client, AMY)
    add(client, "CS3009301")                                           # M6,M7,T8
    r = add(client, "ET4209701")                                       # T8,W3,W4
    assert r.status_code == 409
    assert r.json()["detail"] == {"ok": False, "code": "SCHEDULE_CONFLICT", "conflict_with": "CS3009301",
                                  "conflict_title": "Operating Systems", "conflict_slot": "T8"}
    assert outbox_count() == 1   # only the first, successful add


def test_next_period_is_not_a_conflict(client):
    login(client, AMY)
    add(client, "CS3009301")                                           # M6,M7 (ends 15:10)
    assert add(client, "ET4803301").status_code == 201                 # M8,M9,M10 (starts 15:30)


def test_credit_limit(client):
    login(client, BEN)   # already 16 credits
    r = add(client, "CS3008701")
    assert r.status_code == 409 and code(r) == "CREDIT_LIMIT"
    assert r.json()["detail"]["current_credits"] == 16


def test_exactly_18_is_allowed(client):
    login(client, AMY)
    plan = svc.plan_sections(Principal(user_id=1, role="student", name="Amy", student_id=AMY))
    for s in plan["sections"]:
        assert add(client, s["section_id"]).status_code == 201
    assert client.get("/api/enrollments").json()["total_credits"] == 18
    assert code(add(client, "ET161A002")) == "CREDIT_LIMIT"


def test_duplicate_and_same_course(client):
    login(client, AMY)
    add(client, "CS3009301")
    assert code(add(client, "CS3009301")) == "ALREADY_ENROLLED"
    assert code(add(client, "CS3009302")) == "SAME_COURSE"


def test_full_section(client):
    sql("UPDATE sections SET capacity = 1 WHERE section_id = 'CS3009302'")
    sql(f"INSERT INTO enrollments (student_id, section_id) VALUES ('{FRANK}', 'CS3009302')")   # seed-level data
    login(client, AMY)
    assert code(add(client, "CS3009302")) == "SECTION_FULL"


def test_unknown_section(client):
    login(client, AMY)
    assert add(client, "XX9999999").status_code == 404


def test_drop_and_graded_drop(client):
    login(client, BEN)
    r = client.delete("/api/enrollments/CS3901701")
    assert r.status_code == 200 and r.json()["total_credits"] == 15
    assert client.delete("/api/enrollments/CS3901701").status_code == 404
    sql(f"UPDATE enrollments SET grade = 'A' WHERE student_id = '{BEN}' AND section_id = 'CS3026701'")
    assert code(client.delete("/api/enrollments/CS3026701")) == "GRADED"


# ---------- who may take what (student ID rules) ----------
def test_bachelor_cannot_take_a_closed_graduate_course(client):
    login(client, AMY)
    r = add(client, "ET5003701")                                       # graduate, not open to undergraduates
    assert r.status_code == 409 and code(r) == "GRADUATE_ONLY" and r.json()["detail"]["open_year"] is None


def test_graduate_course_open_to_fourth_years_of_the_department(client):
    login(client, AMY)                                                 # ET, 4th year
    assert add(client, "ET6408701").status_code == 201                 # open to ET 4th years
    r = add(client, "CS5017701")                                       # open to CS 4th years only
    assert code(r) == "GRADUATE_ONLY" and r.json()["detail"]["department"] == "CS"


def test_third_year_and_open_year_three(client):
    login(client, BEN)                                                 # CS, 3rd year
    assert code(add(client, "CS5017701")) == "GRADUATE_ONLY"           # open from 4th year
    assert code(add(client, "CS5095701")) == "CREDIT_LIMIT"            # open from 3rd year: passes, then 16 + 3


def test_master_student_only_takes_graduate_courses(client):
    login(client, FRANK)
    assert code(add(client, "CS3009301")) == "UNDERGRADUATE_ONLY"
    assert add(client, "ET5009701").status_code == 201
    assert add(client, "CS5017701").status_code == 201                 # other department: fine for masters


def test_department_rules(client):
    login(client, AMY)
    r = add(client, "MI1002301")                                       # only MI students
    assert code(r) == "DEPARTMENT_RESTRICTED" and r.json()["detail"]["only_depts"] == ["MI"]
    login(client, BEN)
    r = add(client, "MIG004301")                                       # general course, ET/CS/MI excluded
    assert code(r) == "DEPARTMENT_RESTRICTED" and "CS" in r.json()["detail"]["excluded_depts"]
    login(client, "B11509031")                                         # David, MI
    assert add(client, "MI1002301").status_code == 201


def test_odd_and_even_student_ids(client):
    login(client, AMY)                                                 # ...12: even
    r = add(client, "ET161A001")                                       # odd IDs only
    assert code(r) == "ID_PARITY" and r.json()["detail"]["id_parity"] == "odd"
    assert add(client, "ET161A002").status_code == 201                 # even IDs


def test_general_education_is_open_to_other_departments(client):
    login(client, "B11403008")                                         # Cathy, ME
    assert add(client, "DTG008301").status_code == 201


def test_concurrent_adds_respect_credit_limit():
    """Chat and web at the same time: only one of two 3-credit adds may pass 18."""
    ben = Principal(user_id=2, role="student", name="Ben", student_id=BEN)
    assert svc.drop_enrollment(ben, "CS3901701")["ok"]                 # 16 -> 15 credits
    results = []
    threads = [threading.Thread(target=lambda s=s: results.append(svc.add_enrollment(ben, s)))
               for s in ("CS3016701", "CS5095701")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r["ok"] for r in results) == [False, True]
    assert svc.get_enrollments(ben)["total_credits"] == 18


# ---------- instructor ----------
def test_roster_and_grade(client):
    login(client, "T0192")
    sections = [s["section_id"] for s in client.get("/api/instructor/sections").json()]
    assert sections == ["CS3026701", "CS3901701"]
    r = client.put(f"/api/sections/CS3026701/grades/{BEN}", json={"grade": "a"})
    assert r.status_code == 200 and r.json()["grade"] == "A"
    roster = client.get("/api/sections/CS3026701/roster").json()
    assert roster["students"][0]["grade"] == "A" and roster["instructor"] == "Yu-Chi Lai"
    assert client.put(f"/api/sections/CS3026701/grades/{BEN}", json={"grade": "Z"}).status_code == 422
    assert client.put(f"/api/sections/CS3026701/grades/{AMY}", json={"grade": "A"}).status_code == 404


def test_every_instructor_of_a_shared_section_sees_it():
    with psycopg.connect(TEST_DB) as conn:
        teachers = [r[0] for r in conn.execute(
            "SELECT instructor_id FROM section_instructors WHERE section_id = 'ME3300301' ORDER BY 1")]
    assert len(teachers) == 3
    for t in teachers:
        p = Principal(user_id=9, role="instructor", name="t", instructor_id=t)
        assert "ME3300301" in [s["section_id"] for s in svc.instructor_sections(p)]


def test_frontend_is_served(client):
    assert "Course" in client.get("/").text
