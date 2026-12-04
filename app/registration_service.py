"""The ONLY place where registration rules live (spec section 6).

Both the web API (app/routes) and the agent tools (app/agent/tools.py) call these
functions, so the chatbot and the web form always follow the same rules.

Every function returns a dict:
    success → {"ok": True, ...}
    failure → {"ok": False, "code": "<ERROR_CODE>", ...}
"""
import psycopg

from app.auth import Principal
from app.config import ACADEMIC_YEAR, CURRENT_TERM, MAX_CREDITS
from app.db import pool

GRADES = ("A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D", "F")
DAY_ORDER = "MTWRFSU"          # NTUST weekday letters, Monday first


class Reject(Exception):
    """Raised inside a transaction to roll it back and report a rule violation."""

    def __init__(self, code: str, **extra):
        super().__init__(code)
        self.result = {"ok": False, "code": code, **extra}


def _norm(section_id: str) -> str:
    return (section_id or "").strip().upper()


# ---------------------------------------------------------------- read helpers
# One row per section. meetings = its class periods in NTUST notation (day M..U + period 0-10, A-D)
# plus the clock times from table periods, e.g. {"code": "W6", "day": 3, "start": "13:20", ...}.
_SECTION_SQL = """
SELECT s.section_id, s.course_id, c.title, c.credits, c.level, c.ge_area, c.dept_code AS department, s.term,
       s.required, s.capacity, s.open_year, s.open_own_dept, s.id_parity, s.notes,
       COALESCE((SELECT string_agg(i.name, ', ' ORDER BY i.name)
                   FROM section_instructors si JOIN instructors i ON i.instructor_id = si.instructor_id
                  WHERE si.section_id = s.section_id), 'TBA') AS instructor,
       (SELECT count(*) FROM enrollments e WHERE e.section_id = s.section_id) AS enrolled,
       COALESCE((SELECT array_agg(r.dept_code::text ORDER BY r.dept_code) FROM section_dept_rules r
                  WHERE r.section_id = s.section_id AND r.rule = 'only'), ARRAY[]::text[]) AS only_depts,
       COALESCE((SELECT array_agg(r.dept_code::text ORDER BY r.dept_code) FROM section_dept_rules r
                  WHERE r.section_id = s.section_id AND r.rule = 'excluded'), ARRAY[]::text[]) AS excluded_depts,
       COALESCE((SELECT json_agg(json_build_object(
                     'code', sl.day || sl.period,
                     'day', strpos('MTWRFSU', sl.day),
                     'period', sl.period,
                     'start', to_char(p.start_time, 'HH24:MI'),
                     'end', to_char(p.end_time, 'HH24:MI'),
                     'room', sl.room)
                   ORDER BY strpos('MTWRFSU', sl.day), p.sort_order)
                   FROM section_slots sl JOIN periods p ON p.period = sl.period
                  WHERE sl.section_id = s.section_id), '[]') AS meetings
FROM sections s
JOIN courses c ON c.course_id = s.course_id
WHERE {where}
ORDER BY s.section_id
"""


def _sections(conn, where: str, params: dict) -> list[dict]:
    # `where` is always a constant string written in this file, never user input.
    rows = conn.execute(_SECTION_SQL.format(where=where), params).fetchall()
    for r in rows:
        r["time"] = slot_text(r["meetings"])
    return rows


def slot_text(meetings: list[dict]) -> str:
    """[W6 TR-512, W7 TR-512, R3 IB-501] -> 'W6,W7 (TR-512); R3 (IB-501)' (NTUST notation)."""
    groups: list[list] = []
    for m in meetings:
        if groups and groups[-1][1] == m.get("room"):
            groups[-1][0].append(m["code"])
        else:
            groups.append([[m["code"]], m.get("room")])
    return "; ".join(",".join(codes) + (f" ({room})" if room else "") for codes, room in groups)


def _credits(conn, student_id: str) -> int:
    row = conn.execute(
        """SELECT COALESCE(SUM(c.credits), 0) AS total
           FROM enrollments e
           JOIN sections s ON s.section_id = e.section_id
           JOIN courses c  ON c.course_id = s.course_id
           WHERE e.student_id = %s AND s.term = %s""",
        (student_id, CURRENT_TERM),
    ).fetchone()
    return int(row["total"])


def _lock_student(conn, student_id: str) -> None:
    # Serialises concurrent add/drop requests of the same student (chat + web at once).
    conn.execute("SELECT 1 FROM students WHERE student_id = %s FOR UPDATE", (student_id,))


def _student(conn, student_id: str) -> dict:
    """The parts of the student ID: degree B/M, department, year of study (1 = first year), seat number."""
    row = conn.execute(
        """SELECT st.student_id, st.degree, st.entry_year, st.seat_no, d.dept_code AS department
           FROM students st JOIN departments d ON d.id_code = st.id_dept
           WHERE st.student_id = %s""",
        (student_id,),
    ).fetchone()
    row["year"] = ACADEMIC_YEAR - row["entry_year"] + 1
    return row


# ---------------------------------------------------------------- eligibility
def eligibility(student: dict, section: dict) -> dict | None:
    """None if the student may take the section, else the rejection {"code": ..., details}.
    Rules (add/drop period of NTUST, simplified):
      - master students take graduate courses only; bachelor students take undergraduate and general courses,
        and a graduate course only if it is open to their year (open_year), and to their department if
        open_own_dept;
      - department rules: 'only' = listed departments only, 'excluded' = listed departments may not;
      - id_parity: odd / even seat number (last two digits of the student ID)."""
    level = section["level"]
    if student["degree"] == "M":
        if level != "graduate":
            return {"code": "UNDERGRADUATE_ONLY", "level": level}
    elif level == "graduate":
        oy = section.get("open_year")
        own_ok = not section.get("open_own_dept") or section["department"] == student["department"]
        if oy is None or student["year"] < oy or not own_ok:
            return {"code": "GRADUATE_ONLY", "open_year": oy, "open_own_dept": section.get("open_own_dept"),
                    "department": section["department"], "your_year": student["year"]}
    only = section.get("only_depts") or []
    if (only and student["department"] not in only) or student["department"] in (section.get("excluded_depts") or []):
        return {"code": "DEPARTMENT_RESTRICTED", "only_depts": only,
                "excluded_depts": section.get("excluded_depts") or [], "your_department": student["department"]}
    parity = section.get("id_parity")
    if parity and (student["seat_no"] % 2 == 1) != (parity == "odd"):
        return {"code": "ID_PARITY", "id_parity": parity}
    return None


def can_take(principal: Principal, section: dict) -> bool:
    """The student passes the eligibility rules for this section (time, credits and seats not checked)."""
    if principal.role != "student":
        return False
    with pool.connection() as conn:
        return eligibility(_student(conn, principal.student_id), section) is None


def _rank(student: dict, section: dict) -> tuple:
    """Order for suggestions and auto-select: own department first, then general education, then the
    rest; within that the course's year closest to the student's year (course number 1xxx = 1st year,
    graduate courses count as year 5)."""
    cid = section["course_id"]
    if section["level"] == "general":
        group, course_year = 1, student["year"]
    else:
        group = 0 if section["department"] == student["department"] else 2
        course_year = int(cid[2]) if section["level"] == "undergraduate" else 5
    my_year = student["year"] if student["degree"] == "B" else 5
    return group, abs(course_year - my_year), section["section_id"]


# ---------------------------------------------------------------- catalog
GENERAL = "GEN"                 # department filter value for "all general education courses"


def search_sections(keyword: str = "", dept: str | None = None, area: str | None = None) -> list[dict]:
    """Sections whose title, section ID, course ID or instructor contains the keyword.
    dept: a department code (ET, CS, ...; courses it offers) or GEN (all general education courses).
    area: a general education area A-F (only general education courses of that area)."""
    kw = (keyword or "").strip()
    pattern = "%" + kw.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
    dept = (dept or "").strip().upper()
    area = (area or "").strip().upper()
    with pool.connection() as conn:
        return _sections(
            conn,
            """s.term = %(term)s AND (%(kw)s = ''
                 OR c.title ILIKE %(pat)s OR s.section_id ILIKE %(pat)s OR c.course_id ILIKE %(pat)s
                 OR EXISTS (SELECT 1 FROM section_instructors si JOIN instructors i USING (instructor_id)
                            WHERE si.section_id = s.section_id AND i.name ILIKE %(pat)s))
               AND (%(dept)s = '' OR (%(dept)s = 'GEN' AND c.level = 'general') OR c.dept_code = %(dept)s)
               AND (%(area)s = '' OR c.ge_area = %(area)s)""",
            {"term": CURRENT_TERM, "kw": kw, "pat": pattern, "dept": dept, "area": area},
        )


def catalog_filters() -> dict:
    """Choices for the course search: departments with students (ET, CS, ...), then general education
    and its areas A-F. Units that only offer general education are found under General Education."""
    with pool.connection() as conn:
        depts = conn.execute(
            """SELECT d.dept_code AS code, d.name, count(s.section_id) AS sections
               FROM departments d
               JOIN courses c  ON c.dept_code = d.dept_code AND c.level <> 'general'
               JOIN sections s ON s.course_id = c.course_id AND s.term = %s
               WHERE d.id_code IS NOT NULL
               GROUP BY d.dept_code, d.name ORDER BY d.name""",
            (CURRENT_TERM,),
        ).fetchall()
        areas = conn.execute(
            """SELECT a.area, a.name, count(s.section_id) AS sections
               FROM ge_areas a
               LEFT JOIN courses c  ON c.ge_area = a.area
               LEFT JOIN sections s ON s.course_id = c.course_id AND s.term = %s
               GROUP BY a.area, a.name ORDER BY a.area""",
            (CURRENT_TERM,),
        ).fetchall()
        general = conn.execute(
            """SELECT count(*) AS n FROM sections s JOIN courses c USING (course_id)
               WHERE s.term = %s AND c.level = 'general'""", (CURRENT_TERM,),
        ).fetchone()["n"]
    return {"departments": depts, "general": {"code": GENERAL, "name": "General Education", "sections": general},
            "areas": areas}


def sections_of_course(course_id: str) -> list[dict]:
    """All sections of one course this term."""
    with pool.connection() as conn:
        return _sections(conn, "s.term = %(term)s AND s.course_id = %(cid)s",
                         {"term": CURRENT_TERM, "cid": (course_id or "").strip().upper()})


def known_ids() -> set[str]:
    """Every real section ID and course ID (used to catch IDs the model made up)."""
    with pool.connection() as conn:
        rows = conn.execute("SELECT section_id AS id FROM sections UNION SELECT course_id FROM courses").fetchall()
    return {r["id"] for r in rows}


def get_section(section_id: str) -> dict | None:
    with pool.connection() as conn:
        rows = _sections(conn, "s.section_id = %(id)s", {"id": _norm(section_id)})
    return rows[0] if rows else None


# ---------------------------------------------------------------- student
def get_enrollments(principal: Principal) -> dict:
    with pool.connection() as conn:
        sections = _sections(
            conn,
            "s.term = %(term)s AND s.section_id IN "
            "(SELECT section_id FROM enrollments WHERE student_id = %(sid)s)",
            {"term": CURRENT_TERM, "sid": principal.student_id},
        )
        grades = {
            r["section_id"]: r["grade"]
            for r in conn.execute(
                "SELECT section_id, grade FROM enrollments WHERE student_id = %s",
                (principal.student_id,),
            )
        }
        total = _credits(conn, principal.student_id)
    for s in sections:
        s["grade"] = grades.get(s["section_id"])
    return {"term": CURRENT_TERM, "total_credits": total, "max_credits": MAX_CREDITS, "sections": sections}


def suggest_sections(principal: Principal) -> dict:
    """Read-only: sections the student could still add one at a time (same rules as add_enrollment:
    eligible, not the same course, credits fit, no time overlap, not full), best fit first (_rank).
    Nothing is added here."""
    if principal.role != "student":
        return {"ok": False, "code": "FORBIDDEN"}
    sid = principal.student_id
    with pool.connection() as conn:
        student = _student(conn, sid)
        current = _credits(conn, sid)
        remaining = MAX_CREDITS - current
        rows = _sections(
            conn,
            """s.term = %(term)s
               AND c.credits <= %(remaining)s
               AND s.course_id NOT IN (
                   SELECT s2.course_id FROM enrollments e2 JOIN sections s2 ON s2.section_id = e2.section_id
                   WHERE e2.student_id = %(sid)s AND s2.term = %(term)s)
               AND (SELECT count(*) FROM enrollments e3 WHERE e3.section_id = s.section_id) < s.capacity
               AND NOT EXISTS (
                   SELECT 1 FROM section_slots new_sl
                   JOIN section_slots old_sl ON old_sl.day = new_sl.day AND old_sl.period = new_sl.period
                   JOIN enrollments e4 ON e4.section_id = old_sl.section_id
                   JOIN sections s4    ON s4.section_id = e4.section_id
                   WHERE new_sl.section_id = s.section_id AND e4.student_id = %(sid)s AND s4.term = %(term)s)""",
            {"term": CURRENT_TERM, "remaining": remaining, "sid": sid},
        )
    rows = sorted((r for r in rows if eligibility(student, r) is None), key=lambda r: _rank(student, r))
    return {"ok": True, "current_credits": current, "max_credits": MAX_CREDITS,
            "remaining_credits": remaining, "sections": rows, "student": student}


def _overlap(a: dict, b: dict) -> bool:
    """Two sections share a class period (same weekday letter and period number)."""
    return bool({m["code"] for m in a["meetings"]} & {m["code"] for m in b["meetings"]})


MAX_PLAN_CANDIDATES = 20     # exhaustive search over the 20 best-ranked sections
MAX_SECTIONS_PER_COURSE = 2  # keep a second time option of a course in the candidates


def course_topics() -> dict[str, list[str]]:
    """course_id -> its topics (table course_topics). Empty if the table does not exist,
    so auto-select still works without interests."""
    try:
        with pool.connection() as conn:
            rows = conn.execute("SELECT course_id, topic FROM course_topics ORDER BY course_id, topic").fetchall()
    except psycopg.errors.UndefinedTable:
        return {}
    out: dict[str, list[str]] = {}
    for r in rows:
        out.setdefault(r["course_id"], []).append(r["topic"])
    return out


def all_topics() -> list[str]:
    return sorted({t for ts in course_topics().values() for t in ts})


def plan_sections(principal: Principal, interests: list[str] | None = None) -> dict:
    """Read-only: one set of sections that fills the remaining credits (18 - current) as far as possible.
    No two of them overlap, at most one section per course, each one also passes suggest_sections.
    Candidates: the best-ranked sections (sections matching the interests first, then _rank).
    Best plan = most credits; then most interest matches; then fewest sections; then best ranks."""
    s = suggest_sections(principal)
    if not s.get("ok"):
        return s
    wanted = [i.strip().lower().replace(" ", "-") for i in (interests or []) if i and i.strip()]
    topics = course_topics() if wanted else {}
    remaining = s["remaining_credits"]
    for c in s["sections"]:
        c["matches"] = [w for w in wanted if w in topics.get(c["course_id"], [])]
    ordered = sorted(s["sections"], key=lambda r: -len(r["matches"]))        # stable: keeps _rank order
    cands, per_course = [], {}
    for c in ordered:
        if per_course.get(c["course_id"], 0) < MAX_SECTIONS_PER_COURSE:
            per_course[c["course_id"]] = per_course.get(c["course_id"], 0) + 1
            cands.append(c)
        if len(cands) == MAX_PLAN_CANDIDATES:
            break
    rank = {c["section_id"]: i for i, c in enumerate(cands)}
    best: list[dict] = []

    def key(plan):
        return (-sum(p["credits"] for p in plan), -sum(len(p["matches"]) for p in plan),
                len(plan), sorted(rank[p["section_id"]] for p in plan))

    def search(i: int, chosen: list[dict], credits: int):
        nonlocal best
        if key(chosen) < key(best):
            best = list(chosen)
        if credits == remaining:
            return
        for j in range(i, len(cands)):
            c = cands[j]
            if credits + c["credits"] > remaining:
                continue
            if any(c["course_id"] == p["course_id"] or _overlap(c, p) for p in chosen):
                continue
            chosen.append(c)
            search(j + 1, chosen, credits + c["credits"])
            chosen.pop()

    search(0, [], 0)
    best.sort(key=lambda p: rank[p["section_id"]])
    added = sum(p["credits"] for p in best)
    known = {t for ts in topics.values() for t in ts}
    return {**s, "sections": best, "plan_credits": added, "total_after": s["current_credits"] + added,
            "interests": wanted, "unknown_interests": [w for w in wanted if w not in known],
            "smallest_credits": min((c["credits"] for c in s["sections"]), default=None)}


def add_enrollment(principal: Principal, section_id: str) -> dict:
    if principal.role != "student":
        return {"ok": False, "code": "FORBIDDEN"}
    sid, sec_id = principal.student_id, _norm(section_id)
    try:
        with pool.connection() as conn, conn.transaction():
            _lock_student(conn, sid)

            # 1. section exists in this term (lock it too: protects the capacity check)
            if conn.execute(
                "SELECT 1 FROM sections WHERE section_id = %s AND term = %s FOR UPDATE",
                (sec_id, CURRENT_TERM),
            ).fetchone() is None:
                raise Reject("SECTION_NOT_FOUND")
            target = _sections(conn, "s.section_id = %(id)s", {"id": sec_id})[0]

            # 2. not already enrolled
            if conn.execute(
                "SELECT 1 FROM enrollments WHERE student_id = %s AND section_id = %s", (sid, sec_id)
            ).fetchone():
                raise Reject("ALREADY_ENROLLED")

            # 3. the student may take it (degree / year / department / odd-even ID)
            refused = eligibility(_student(conn, sid), target)
            if refused:
                raise Reject(**refused)

            # 4. not another section of the same course
            same = conn.execute(
                """SELECT e.section_id FROM enrollments e JOIN sections s ON s.section_id = e.section_id
                   WHERE e.student_id = %s AND s.term = %s AND s.course_id = %s""",
                (sid, CURRENT_TERM, target["course_id"]),
            ).fetchone()
            if same:
                raise Reject("SAME_COURSE", existing_section=same["section_id"])

            # 5. credit limit
            current = _credits(conn, sid)
            if current + target["credits"] > MAX_CREDITS:
                raise Reject("CREDIT_LIMIT", current_credits=current, section_credits=target["credits"])

            # 6. schedule conflict: a class period (day + period) both sections use
            clash = conn.execute(
                """SELECT s_old.section_id, c.title, old.day || old.period AS slot
                   FROM enrollments e
                   JOIN sections      s_old ON s_old.section_id = e.section_id
                   JOIN courses       c     ON c.course_id      = s_old.course_id
                   JOIN section_slots old   ON old.section_id   = s_old.section_id
                   JOIN section_slots new   ON new.section_id   = %(new)s
                                           AND new.day = old.day AND new.period = old.period
                   WHERE e.student_id = %(sid)s AND s_old.term = %(term)s
                   LIMIT 1""",
                {"new": sec_id, "sid": sid, "term": CURRENT_TERM},
            ).fetchone()
            if clash:
                raise Reject("SCHEDULE_CONFLICT", conflict_with=clash["section_id"], conflict_title=clash["title"],
                             conflict_slot=clash["slot"])

            # 7. capacity
            if target["enrolled"] >= target["capacity"]:
                raise Reject("SECTION_FULL")

            # 8. write enrollment + email event in the SAME transaction
            conn.execute("INSERT INTO enrollments (student_id, section_id) VALUES (%s, %s)", (sid, sec_id))
            conn.execute(
                "INSERT INTO email_outbox (student_id, section_id, event_type) VALUES (%s, %s, 'ENROLLED')",
                (sid, sec_id),
            )
        # leaving the `with` block = COMMIT succeeded
        return {"ok": True, "section_id": sec_id, "title": target["title"],
                "total_credits": current + target["credits"], "email": "queued"}
    except Reject as r:
        return r.result


def drop_enrollment(principal: Principal, section_id: str) -> dict:
    if principal.role != "student":
        return {"ok": False, "code": "FORBIDDEN"}
    sid, sec_id = principal.student_id, _norm(section_id)
    try:
        with pool.connection() as conn, conn.transaction():
            _lock_student(conn, sid)
            row = conn.execute(
                """SELECT e.grade FROM enrollments e JOIN sections s ON s.section_id = e.section_id
                   WHERE e.student_id = %s AND e.section_id = %s AND s.term = %s""",
                (sid, sec_id, CURRENT_TERM),
            ).fetchone()
            if row is None:
                raise Reject("NOT_ENROLLED")
            if row["grade"]:
                raise Reject("GRADED")
            conn.execute("DELETE FROM enrollments WHERE student_id = %s AND section_id = %s", (sid, sec_id))
            conn.execute(
                "INSERT INTO email_outbox (student_id, section_id, event_type) VALUES (%s, %s, 'DROPPED')",
                (sid, sec_id),
            )
            total = _credits(conn, sid)
        return {"ok": True, "section_id": sec_id, "total_credits": total}
    except Reject as r:
        return r.result


# ---------------------------------------------------------------- instructor
def instructor_sections(principal: Principal) -> list[dict]:
    with pool.connection() as conn:
        return _sections(
            conn,
            "s.term = %(term)s AND s.section_id IN "
            "(SELECT section_id FROM section_instructors WHERE instructor_id = %(iid)s)",
            {"term": CURRENT_TERM, "iid": principal.instructor_id},
        )


def _own_section(conn, principal: Principal, sec_id: str) -> None:
    if conn.execute("SELECT 1 FROM sections WHERE section_id = %s", (sec_id,)).fetchone() is None:
        raise Reject("SECTION_NOT_FOUND")
    teaches = conn.execute(
        "SELECT 1 FROM section_instructors WHERE section_id = %s AND instructor_id = %s",
        (sec_id, principal.instructor_id),
    ).fetchone()
    if principal.role != "instructor" or teaches is None:
        raise Reject("FORBIDDEN")


def get_roster(principal: Principal, section_id: str) -> dict:
    sec_id = _norm(section_id)
    try:
        with pool.connection() as conn:
            _own_section(conn, principal, sec_id)
            info = _sections(conn, "s.section_id = %(id)s", {"id": sec_id})[0]
            students = conn.execute(
                """SELECT st.student_id, st.name, st.email, e.grade
                   FROM enrollments e JOIN students st ON st.student_id = e.student_id
                   WHERE e.section_id = %s ORDER BY st.student_id""",
                (sec_id,),
            ).fetchall()
        return {"ok": True, **info, "students": students}
    except Reject as r:
        return r.result


def set_grade(principal: Principal, section_id: str, student_id: str, grade: str | None) -> dict:
    sec_id, stu_id = _norm(section_id), (student_id or "").strip().upper()
    grade = (grade or "").strip().upper() or None
    if grade is not None and grade not in GRADES:
        return {"ok": False, "code": "BAD_GRADE", "message": f"Grade must be one of {', '.join(GRADES)}."}
    try:
        with pool.connection() as conn, conn.transaction():
            _own_section(conn, principal, sec_id)
            updated = conn.execute(
                "UPDATE enrollments SET grade = %s WHERE section_id = %s AND student_id = %s",
                (grade, sec_id, stu_id),
            ).rowcount
            if updated == 0:
                raise Reject("NOT_ENROLLED")
        return {"ok": True, "section_id": sec_id, "student_id": stu_id, "grade": grade}
    except Reject as r:
        return r.result
