"""The ONLY place where registration rules live (spec section 6).

Both the web API (app/routes) and the agent tools (app/agent/tools.py) call these
functions, so the chatbot and the web form always follow the same rules.

Every function returns a dict:
    success → {"ok": True, ...}
    failure → {"ok": False, "code": "<ERROR_CODE>", ...}
"""
import psycopg

from app.auth import Principal
from app.config import CURRENT_TERM, MAX_CREDITS
from app.db import pool

GRADES = ("A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D", "F")


class Reject(Exception):
    """Raised inside a transaction to roll it back and report a rule violation."""

    def __init__(self, code: str, **extra):
        super().__init__(code)
        self.result = {"ok": False, "code": code, **extra}


def _norm(section_id: str) -> str:
    return (section_id or "").strip().upper()


# ---------------------------------------------------------------- read helpers
_SECTION_SQL = """
SELECT s.section_id, s.course_id, c.title, c.credits, s.term, i.name AS instructor, s.capacity,
       (SELECT count(*) FROM enrollments e WHERE e.section_id = s.section_id) AS enrolled,
       COALESCE(
         json_agg(json_build_object(
             'day', sc.day_of_week,
             'start', to_char(sc.start_time, 'HH24:MI'),
             'end', to_char(sc.end_time, 'HH24:MI'),
             'room', sc.room)
           ORDER BY sc.day_of_week, sc.start_time)
         FILTER (WHERE sc.schedule_id IS NOT NULL),
         '[]') AS meetings
FROM sections s
JOIN courses c          ON c.course_id = s.course_id
JOIN instructors i      ON i.instructor_id = s.instructor_id
LEFT JOIN schedules sc  ON sc.section_id = s.section_id
WHERE {where}
GROUP BY s.section_id, c.course_id, i.instructor_id
ORDER BY s.section_id
"""


def _sections(conn, where: str, params: dict) -> list[dict]:
    # `where` is always a constant string written in this file, never user input.
    return conn.execute(_SECTION_SQL.format(where=where), params).fetchall()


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


# ---------------------------------------------------------------- catalog
def search_sections(keyword: str = "") -> list[dict]:
    kw = (keyword or "").strip()
    pattern = "%" + kw.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
    with pool.connection() as conn:
        return _sections(
            conn,
            """s.term = %(term)s AND (%(kw)s = ''
                 OR c.title ILIKE %(pat)s OR s.section_id ILIKE %(pat)s
                 OR c.course_id ILIKE %(pat)s OR i.name ILIKE %(pat)s)""",
            {"term": CURRENT_TERM, "kw": kw, "pat": pattern},
        )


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
    not the same course, credits fit, no time overlap, not full). Nothing is added here."""
    if principal.role != "student":
        return {"ok": False, "code": "FORBIDDEN"}
    sid = principal.student_id
    with pool.connection() as conn:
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
                   SELECT 1 FROM schedules new_sc
                   JOIN schedules old_sc ON old_sc.day_of_week = new_sc.day_of_week
                                        AND new_sc.start_time < old_sc.end_time
                                        AND old_sc.start_time < new_sc.end_time
                   JOIN enrollments e4 ON e4.section_id = old_sc.section_id
                   JOIN sections s4    ON s4.section_id = e4.section_id
                   WHERE new_sc.section_id = s.section_id AND e4.student_id = %(sid)s AND s4.term = %(term)s)""",
            {"term": CURRENT_TERM, "remaining": remaining, "sid": sid},
        )
    return {"ok": True, "current_credits": current, "max_credits": MAX_CREDITS,
            "remaining_credits": remaining, "sections": rows}


def _overlap(a: dict, b: dict) -> bool:
    """Two sections share a weekday and their times overlap (10:00-12:00 / 12:00-13:00 do not)."""
    return any(x["day"] == y["day"] and x["start"] < y["end"] and y["start"] < x["end"]
               for x in a["meetings"] for y in b["meetings"])


MAX_PLAN_CANDIDATES = 20     # exhaustive search below this; plenty for one term's catalog


def course_topics() -> dict[str, list[str]]:
    """course_id -> its topics (table course_topics). Empty if the table does not exist yet
    (an older database: run db/add_course_topics.sql), so auto-select still works without interests."""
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
    Best = most credits; then most matches with `interests` (course topics); then fewest sections;
    then the alphabetically first section IDs (so the same request gives the same plan)."""
    s = suggest_sections(principal)
    if not s.get("ok"):
        return s
    wanted = [i.strip().lower().replace(" ", "-") for i in (interests or []) if i and i.strip()]
    topics = course_topics() if wanted else {}
    remaining = s["remaining_credits"]
    cands = sorted(s["sections"], key=lambda r: r["section_id"])[:MAX_PLAN_CANDIDATES]
    for c in cands:
        c["matches"] = [w for w in wanted if w in topics.get(c["course_id"], [])]
    best: list[dict] = []

    def key(plan):
        return (-sum(p["credits"] for p in plan), -sum(len(p["matches"]) for p in plan),
                len(plan), [p["section_id"] for p in plan])

    def search(i: int, chosen: list[dict], credits: int):
        nonlocal best
        if key(chosen) < key(best):
            best = list(chosen)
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
            target = conn.execute(
                """SELECT s.section_id, s.course_id, s.capacity, c.credits, c.title
                   FROM sections s JOIN courses c ON c.course_id = s.course_id
                   WHERE s.section_id = %s AND s.term = %s
                   FOR UPDATE OF s""",
                (sec_id, CURRENT_TERM),
            ).fetchone()
            if target is None:
                raise Reject("SECTION_NOT_FOUND")

            # 2. not already enrolled
            if conn.execute(
                "SELECT 1 FROM enrollments WHERE student_id = %s AND section_id = %s", (sid, sec_id)
            ).fetchone():
                raise Reject("ALREADY_ENROLLED")

            # 3. not another section of the same course
            same = conn.execute(
                """SELECT e.section_id FROM enrollments e JOIN sections s ON s.section_id = e.section_id
                   WHERE e.student_id = %s AND s.term = %s AND s.course_id = %s""",
                (sid, CURRENT_TERM, target["course_id"]),
            ).fetchone()
            if same:
                raise Reject("SAME_COURSE", existing_section=same["section_id"])

            # 4. credit limit
            current = _credits(conn, sid)
            if current + target["credits"] > MAX_CREDITS:
                raise Reject("CREDIT_LIMIT", current_credits=current, section_credits=target["credits"])

            # 5. schedule conflict (adjacent classes do not overlap)
            clash = conn.execute(
                """SELECT s_old.section_id, c.title
                   FROM enrollments e
                   JOIN sections  s_old ON s_old.section_id = e.section_id
                   JOIN courses   c     ON c.course_id      = s_old.course_id
                   JOIN schedules old   ON old.section_id   = s_old.section_id
                   JOIN schedules new   ON new.section_id   = %(new)s
                   WHERE e.student_id = %(sid)s AND s_old.term = %(term)s
                     AND old.day_of_week = new.day_of_week
                     AND new.start_time < old.end_time
                     AND old.start_time < new.end_time
                   LIMIT 1""",
                {"new": sec_id, "sid": sid, "term": CURRENT_TERM},
            ).fetchone()
            if clash:
                raise Reject("SCHEDULE_CONFLICT", conflict_with=clash["section_id"], conflict_title=clash["title"])

            # 6. capacity
            taken = conn.execute(
                "SELECT count(*) AS n FROM enrollments WHERE section_id = %s", (sec_id,)
            ).fetchone()["n"]
            if taken >= target["capacity"]:
                raise Reject("SECTION_FULL")

            # 7. write enrollment + email event in the SAME transaction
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
            conn, "s.term = %(term)s AND s.instructor_id = %(iid)s",
            {"term": CURRENT_TERM, "iid": principal.instructor_id},
        )


def _own_section(conn, principal: Principal, sec_id: str) -> None:
    row = conn.execute("SELECT instructor_id FROM sections WHERE section_id = %s", (sec_id,)).fetchone()
    if row is None:
        raise Reject("SECTION_NOT_FOUND")
    if principal.role != "instructor" or row["instructor_id"] != principal.instructor_id:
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
