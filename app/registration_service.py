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


# 在既有的連線上執行（管理者的操作在自己的交易裡呼叫加退選），離開 with 時不關閉連線
class _same:
    """Use an existing connection in a `with` block without closing it (admin calls inside their transaction)."""
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *exc):
        return False


# 規則不符時拋出 Reject：離開交易時自動 ROLLBACK，並回傳錯誤代碼
class Reject(Exception):
    """Raised inside a transaction to roll it back and report a rule violation."""

    def __init__(self, code: str, **extra):
        super().__init__(code)
        self.result = {"ok": False, "code": code, **extra}


# 課號去除空白並轉大寫
def _norm(section_id: str) -> str:
    return (section_id or "").strip().upper()


# ---------------------------------------------------------------- read helpers
# One row per section. meetings = its class periods in NTUST notation (day M..U + period 0-10, A-D)
# plus the clock times from table periods, e.g. {"code": "W6", "day": 3, "start": "13:20", ...}.
# 查詢開班完整資訊的共用 SQL：教師、已選人數、系所限制、上課時段
_SECTION_SQL = """
SELECT s.section_id, s.course_id, c.title, c.credits, c.level, c.ge_area, c.dept_code AS department, s.term,
       s.required, s.capacity, s.open_year, s.open_own_dept, s.id_parity, s.notes, s.notes_zh, s.status,
       d.name AS department_name,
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
JOIN departments d ON d.dept_code = c.dept_code
WHERE {where}
ORDER BY s.section_id
"""


# 執行 _SECTION_SQL，並把上課時段轉成 W6,W7 (TR-313) 這種文字
def _sections(conn, where: str, params: dict) -> list[dict]:
    # `where` is always a constant string written in this file, never user input.
    rows = conn.execute(_SECTION_SQL.format(where=where), params).fetchall()
    for r in rows:
        r["time"] = slot_text(r["meetings"])
    return rows


# 把同一教室的連續節次合併成一段文字
def slot_text(meetings: list[dict]) -> str:
    """[W6 TR-512, W7 TR-512, R3 IB-501] -> 'W6,W7 (TR-512); R3 (IB-501)' (NTUST notation)."""
    groups: list[list] = []
    for m in meetings:
        if groups and groups[-1][1] == m.get("room"):
            groups[-1][0].append(m["code"])
        else:
            groups.append([[m["code"]], m.get("room")])
    return "; ".join(",".join(codes) + (f" ({room})" if room else "") for codes, room in groups)


# 計算學生本學期已選的總學分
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


# 鎖住學生這一列：同一位學生同時從網頁和聊天加選時，會排隊一個一個處理
def _lock_student(conn, student_id: str) -> None:
    # Serialises concurrent add/drop requests of the same student (chat + web at once).
    conn.execute("SELECT 1 FROM students WHERE student_id = %s FOR UPDATE", (student_id,))


# 取得學生的學制、系所與座號，並算出目前是幾年級
def _student(conn, student_id: str) -> dict:
    """The parts of the student ID: degree B/M, department, year of study (1 = first year), seat number."""
    row = conn.execute(
        """SELECT st.student_id, st.degree, st.entry_year, st.seat_no, d.dept_code AS department
           FROM students st JOIN departments d ON d.id_code = st.id_dept
           WHERE st.student_id = %s""",
        (student_id,),
    ).fetchone()
    # 年級 = 目前學年 - 入學年 + 1，例如 115 - 112 + 1 = 4
    row["year"] = ACADEMIC_YEAR - row["entry_year"] + 1
    return row


# ---------------------------------------------------------------- eligibility
# 檢查學號資格；可以修回傳 None，不行則回傳拒絕原因
def eligibility(student: dict, section: dict) -> dict | None:
    """None if the student may take the section, else the rejection {"code": ..., details}.
    Rules (add/drop period of NTUST, simplified):
      - master students take graduate courses only; bachelor students take undergraduate and general courses,
        and a graduate course only if it is open to their year (open_year), and to their department if
        open_own_dept;
      - department rules: 'only' = listed departments only, 'excluded' = listed departments may not;
      - id_parity: odd / even seat number (last two digits of the student ID)."""
    level = section["level"]
    # 碩士生只能修研究所課
    if student["degree"] == "M":
        if level != "graduate":
            return {"code": "UNDERGRADUATE_ONLY", "level": level}
    # 大學部修研究所課：要有開放年級、年級夠，且符合是否限本系
    elif level == "graduate":
        oy = section.get("open_year")
        own_ok = not section.get("open_own_dept") or section["department"] == student["department"]
        if oy is None or student["year"] < oy or not own_ok:
            return {"code": "GRADUATE_ONLY", "open_year": oy, "open_own_dept": section.get("open_own_dept"),
                    "department": section["department"], "your_year": student["year"]}
    # 系所限制：不在限定系所內，或在排除系所內，就不能修
    only = section.get("only_depts") or []
    if (only and student["department"] not in only) or student["department"] in (section.get("excluded_depts") or []):
        return {"code": "DEPARTMENT_RESTRICTED", "only_depts": only,
                "excluded_depts": section.get("excluded_depts") or [], "your_department": student["department"]}
    # 單雙號限制：用學號最後兩碼判斷單號或雙號
    parity = section.get("id_parity")
    if parity and (student["seat_no"] % 2 == 1) != (parity == "odd"):
        return {"code": "ID_PARITY", "id_parity": parity}
    return None


# 只檢查資格（不含衝堂、學分、名額），給選單過濾用
def can_take(principal: Principal, section: dict) -> bool:
    """The student passes the eligibility rules for this section (time, credits and seats not checked)."""
    if principal.role != "student":
        return False
    with pool.connection() as conn:
        return eligibility(_student(conn, principal.student_id), section) is None


# 推薦課程的排序：本系優先，其次通識，再來是其他系；年級越接近越前面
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


# 課程搜尋：以關鍵字比對課名、課號與教師，可再依系所或通識向度篩選
def search_sections(keyword: str = "", dept: str | None = None, area: str | None = None) -> list[dict]:
    """Sections whose title, section ID, course ID or instructor contains the keyword.
    dept: a department code (ET, CS, ...; courses it offers) or GEN (all general education courses).
    area: a general education area A-F (only general education courses of that area)."""
    kw = (keyword or "").strip()
    # 跳脫 % 與 _，讓關鍵字當成一般文字比對（ILIKE 不分大小寫）
    pattern = "%" + kw.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
    dept = (dept or "").strip().upper()
    area = (area or "").strip().upper()
    with pool.connection() as conn:
        return _sections(
            conn,
            """s.term = %(term)s AND s.status = 'open' AND (%(kw)s = ''
                 OR c.title ILIKE %(pat)s OR s.section_id ILIKE %(pat)s OR c.course_id ILIKE %(pat)s
                 OR EXISTS (SELECT 1 FROM section_instructors si JOIN instructors i USING (instructor_id)
                            WHERE si.section_id = s.section_id AND i.name ILIKE %(pat)s))
               AND (%(dept)s = '' OR (%(dept)s = 'GEN' AND c.level = 'general') OR c.dept_code = %(dept)s)
               AND (%(area)s = '' OR c.ge_area = %(area)s)""",
            {"term": CURRENT_TERM, "kw": kw, "pat": pattern, "dept": dept, "area": area},
        )


# 網頁下拉選單的選項：有學生的系所、通識與各向度，以及各自的班數
def catalog_filters() -> dict:
    """Choices for the course search: departments with students (ET, CS, ...), then general education
    and its areas A-F. Units that only offer general education are found under General Education."""
    with pool.connection() as conn:
        depts = conn.execute(
            """SELECT d.dept_code AS code, d.name, count(s.section_id) AS sections
               FROM departments d
               JOIN courses c  ON c.dept_code = d.dept_code AND c.level <> 'general'
               JOIN sections s ON s.course_id = c.course_id AND s.term = %s AND s.status = 'open'
               WHERE d.id_code IS NOT NULL
               GROUP BY d.dept_code, d.name ORDER BY d.name""",
            (CURRENT_TERM,),
        ).fetchall()
        areas = conn.execute(
            """SELECT a.area, a.name, count(s.section_id) AS sections
               FROM ge_areas a
               LEFT JOIN courses c  ON c.ge_area = a.area
               LEFT JOIN sections s ON s.course_id = c.course_id AND s.term = %s AND s.status = 'open'
               GROUP BY a.area, a.name ORDER BY a.area""",
            (CURRENT_TERM,),
        ).fetchall()
        general = conn.execute(
            """SELECT count(*) AS n FROM sections s JOIN courses c USING (course_id)
               WHERE s.term = %s AND s.status = 'open' AND c.level = 'general'""", (CURRENT_TERM,),
        ).fetchone()["n"]
    return {"departments": depts, "general": {"code": GENERAL, "name": "General Education", "sections": general},
            "areas": areas}


# 同一門課的所有班（加選時有多班就讓學生選）
def sections_of_course(course_id: str) -> list[dict]:
    """All sections of one course this term."""
    with pool.connection() as conn:
        return _sections(conn, "s.term = %(term)s AND s.status = 'open' AND s.course_id = %(cid)s",
                         {"term": CURRENT_TERM, "cid": (course_id or "").strip().upper()})


# 所有真實存在的課號與班號，用來檢查模型有沒有編造課號
def known_ids() -> set[str]:
    """Every real section ID and course ID (used to catch IDs the model made up)."""
    with pool.connection() as conn:
        rows = conn.execute("SELECT section_id AS id FROM sections UNION SELECT course_id FROM courses").fetchall()
    return {r["id"] for r in rows}


# 取得單一班級的資訊
def get_section(section_id: str) -> dict | None:
    with pool.connection() as conn:
        rows = _sections(conn, "s.section_id = %(id)s", {"id": _norm(section_id)})
    return rows[0] if rows else None


# ---------------------------------------------------------------- student
# 學生的課表：已選班級、成績與總學分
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


# 推薦還能加選的班級（唯讀）：條件和加選相同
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
        # 查詢條件：學分不超過剩餘學分、排除已選過的課程、排除額滿班級、排除和已選課程衝堂的班級
        remaining = MAX_CREDITS - current
        rows = _sections(
            conn,
            """s.term = %(term)s AND s.status = 'open'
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
    # 再用學號資格過濾，並依 _rank 排序
    rows = sorted((r for r in rows if eligibility(student, r) is None), key=lambda r: _rank(student, r))
    return {"ok": True, "current_credits": current, "max_credits": MAX_CREDITS,
            "remaining_credits": remaining, "sections": rows, "student": student}


# 兩個班是否有相同的節次
def _overlap(a: dict, b: dict) -> bool:
    """Two sections share a class period (same weekday letter and period number)."""
    return bool({m["code"] for m in a["meetings"]} & {m["code"] for m in b["meetings"]})


MAX_PLAN_CANDIDATES = 20     # exhaustive search over the 20 best-ranked sections
MAX_SECTIONS_PER_COURSE = 2  # keep a second time option of a course in the candidates


# 讀取每門課的興趣主題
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


# 自動選課（唯讀，只提出建議）：在剩餘學分內挑出一組不衝堂的班級
def plan_sections(principal: Principal, interests: list[str] | None = None, exclude_general: bool = False) -> dict:
    """Read-only: one set of sections that fills the remaining credits (18 - current) as far as possible.
    No two of them overlap, at most one section per course, each one also passes suggest_sections.
    Candidates: each interest in turn gives its best-ranked sections (so every interest gets a chance,
    not only the one with the most courses in the student's department), then the rest by _rank.
    Best plan = most credits; then most different interests covered; then most interest matches;
    then fewest sections; then best ranks. exclude_general: leave general education courses out."""
    s = suggest_sections(principal)
    if not s.get("ok"):
        return s
    wanted = [i.strip().lower().replace(" ", "-") for i in (interests or []) if i and i.strip()]
    topics = course_topics() if wanted else {}
    remaining = s["remaining_credits"]
    sections = [c for c in s["sections"] if not (exclude_general and c["level"] == "general")]
    for c in sections:
        c["matches"] = [w for w in wanted if w in topics.get(c["course_id"], [])]

    # 候選名單：每個興趣輪流挑一班（同一門課最多 2 班），最後再用其他課補到 20 班
    cands, per_course, taken = [], {}, set()

    def take(c) -> bool:
        if c["section_id"] in taken or per_course.get(c["course_id"], 0) >= MAX_SECTIONS_PER_COURSE:
            return False
        taken.add(c["section_id"])
        per_course[c["course_id"]] = per_course.get(c["course_id"], 0) + 1
        cands.append(c)
        return True

    queues = [sorted((c for c in sections if w in c["matches"]), key=lambda r: -len(r["matches"])) for w in wanted]
    pos = [0] * len(queues)
    while len(cands) < MAX_PLAN_CANDIDATES and any(pos[k] < len(q) for k, q in enumerate(queues)):
        for k, q in enumerate(queues):
            while pos[k] < len(q) and not take(q[pos[k]]):
                pos[k] += 1
            if len(cands) == MAX_PLAN_CANDIDATES:
                break
    for c in sections:
        if len(cands) == MAX_PLAN_CANDIDATES:
            break
        take(c)
    rank = {c["section_id"]: i for i, c in enumerate(cands)}
    best: list[dict] = []

    # 比較方案的優先順序：學分最多 > 涵蓋的興趣種類最多 > 符合興趣的班數最多 > 班級數最少 > 排名最前
    def key(plan):
        return (-sum(p["credits"] for p in plan), -len({m for p in plan for m in p["matches"]}),
                -sum(len(p["matches"]) for p in plan), len(plan), sorted(rank[p["section_id"]] for p in plan))

    # 回溯搜尋所有組合，跳過超過學分、同一門課或衝堂的班級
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
    covered = {m for p in best for m in p["matches"]}
    missing = [interest_status(s["student"], w, sections, exclude_general)
               for w in wanted if w in known and w not in covered]
    return {**s, "sections": best, "plan_credits": added, "total_after": s["current_credits"] + added,
            "interests": wanted, "unknown_interests": [w for w in wanted if w not in known],
            "missing_interests": missing, "exclude_general": exclude_general,
            "smallest_credits": min((c["credits"] for c in s["sections"]), default=None)}


# 某個興趣沒有排進方案時，說明原因：資格不符、衝堂或額滿，或是可以加選但湊不進 18 學分
def interest_status(student: dict, topic: str, available: list[dict], exclude_general: bool = False) -> dict:
    """Why no course of `topic` is in the plan. available = the sections the student could add right now.
    status: "fits_alone"   some fit on their own (options), but not together with a full plan;
            "general_only" only general education courses would fit, and the student left those out;
            "busy"         the student may take some, but they overlap the schedule, are full or too big;
            "not_eligible" every course of the topic is closed to this student (department, year, degree)."""
    options = [c for c in available if topic in c["matches"]]
    if options:
        return {"interest": topic, "status": "fits_alone", "options": options[:3]}
    with pool.connection() as conn:
        rows = _sections(conn, """s.term = %(term)s AND s.status = 'open' AND s.course_id IN
                                   (SELECT course_id FROM course_topics WHERE topic = %(t)s)""",
                         {"term": CURRENT_TERM, "t": topic})
    eligible = [r for r in rows if eligibility(student, r) is None]
    if exclude_general and eligible and all(r["level"] == "general" for r in eligible):
        return {"interest": topic, "status": "general_only", "options": []}
    return {"interest": topic, "status": "busy" if eligible else "not_eligible", "options": []}


# 依主題找課：course_topics 中有這個主題的所有班級
def sections_with_topic(topic: str, exclude_general: bool = False) -> list[dict]:
    with pool.connection() as conn:
        rows = _sections(conn, """s.term = %(term)s AND s.status = 'open' AND s.course_id IN
                                   (SELECT course_id FROM course_topics WHERE topic = %(t)s)""",
                         {"term": CURRENT_TERM, "t": topic})
    return [r for r in rows if not (exclude_general and r["level"] == "general")]


# 學生系上有哪些主題：每個主題的班數，以及學生可以修的班數
def department_topics(principal: Principal) -> dict:
    if principal.role != "student":
        return {"ok": False, "code": "FORBIDDEN"}
    with pool.connection() as conn:
        student = _student(conn, principal.student_id)
        rows = _sections(conn, "s.term = %(term)s AND s.status = 'open' AND c.dept_code = %(dept)s",
                         {"term": CURRENT_TERM, "dept": student["department"]})
        name = conn.execute("SELECT name FROM departments WHERE dept_code = %s",
                            (student["department"],)).fetchone()["name"]
    topics = course_topics()
    counts: dict[str, list[int]] = {}
    for r in rows:
        for t in topics.get(r["course_id"], []):
            c = counts.setdefault(t, [0, 0])
            c[0] += 1
            c[1] += eligibility(student, r) is None
    return {"ok": True, "department": student["department"], "department_name": name,
            "topics": [{"topic": t, "sections": n, "you_can_take": k}
                       for t, (n, k) in sorted(counts.items(), key=lambda kv: (-kv[1][1], -kv[1][0], kv[0]))]}


# ---------------------------------------------------------------- add / drop period
# 加退選開放時段：state 為 not_open（還沒開始）、open（開放中）、closed（已截止）或 always（沒有設定）
def registration_period(conn=None) -> dict:
    """The add / drop period of this term, with the database clock (now) so every check uses one time."""
    def read(c):
        row = c.execute(
            """SELECT opens_at, closes_at, now() AS now,
                      CASE WHEN now() < opens_at THEN 'not_open' WHEN now() >= closes_at THEN 'closed'
                           ELSE 'open' END AS state
               FROM registration_periods WHERE term = %s""", (CURRENT_TERM,)).fetchone()
        if row is None:
            return {"term": CURRENT_TERM, "state": "always", "opens_at": None, "closes_at": None,
                    "now": c.execute("SELECT now() AS now").fetchone()["now"]}
        return {"term": CURRENT_TERM, **row}
    if conn is not None:
        return read(conn)
    with pool.connection() as c:
        return read(c)


# 不在開放時段內就拒絕加退選，並回傳開放與截止時間
def _check_period(conn) -> None:
    p = registration_period(conn)
    if p["state"] in ("not_open", "closed"):
        raise Reject("REGISTRATION_CLOSED", state=p["state"], opens_at=p["opens_at"].isoformat(),
                     closes_at=p["closes_at"].isoformat())


# 加選：8 項檢查與寫入都在同一個交易裡，任何一項不符就拋出 Reject 並 ROLLBACK
def add_enrollment(principal: Principal, section_id: str) -> dict:
    if principal.role != "student":
        return {"ok": False, "code": "FORBIDDEN"}
    return _add(principal.student_id, section_id)


def _add(sid: str, section_id: str, *, override: bool = False, conn=None) -> dict:
    """The 8 checks + insert, in one transaction. override=True (administrator, with a reason):
    skips the add / drop period and the capacity check; every other rule still applies."""
    sec_id = _norm(section_id)
    try:
        with (pool.connection() if conn is None else _same(conn)) as conn, conn.transaction():
            _lock_student(conn, sid)
            # 0. 只有在加退選開放時段內可以加選（管理者代為加選時略過）
            if not override:
                _check_period(conn)
            # 1. section exists in this term (lock it too: protects the capacity check)
            if conn.execute(
                # FOR UPDATE 鎖住這個班，兩人同時搶最後一個名額時，第二人會等第一人完成
                "SELECT 1 FROM sections WHERE section_id = %s AND term = %s FOR UPDATE",
                (sec_id, CURRENT_TERM),
            ).fetchone() is None:
                raise Reject("SECTION_NOT_FOUND")
            target = _sections(conn, "s.section_id = %(id)s", {"id": sec_id})[0]
            # 取消開課的班不能加選
            if target["status"] != "open":
                raise Reject("SECTION_CANCELLED")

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
            # 已選學分加上新課學分超過 18 就拒絕；剛好 18 允許
            if current + target["credits"] > MAX_CREDITS:
                raise Reject("CREDIT_LIMIT", current_credits=current, section_credits=target["credits"])

            # 6. schedule conflict: a class period (day + period) both sections use
            # 找出已選班級中，和新班有相同 (day, period) 的節次；有就是衝堂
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

            # 7. capacity（管理者代為加選時可以超過上限）
            if target["enrolled"] >= target["capacity"] and not override:
                raise Reject("SECTION_FULL")

            # 8. write enrollment + email event in the SAME transaction
            # 寫入選課紀錄，並在同一交易寫入一筆待寄信件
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


# 退選：確認有選這門課且尚未有成績，刪除紀錄並寫入退選通知信
def drop_enrollment(principal: Principal, section_id: str) -> dict:
    if principal.role != "student":
        return {"ok": False, "code": "FORBIDDEN"}
    return _drop(principal.student_id, section_id)


def _drop(sid: str, section_id: str, *, override: bool = False, conn=None) -> dict:
    """override=True (administrator, with a reason): allowed outside the add / drop period."""
    sec_id = _norm(section_id)
    try:
        with (pool.connection() if conn is None else _same(conn)) as conn, conn.transaction():
            _lock_student(conn, sid)
            if not override:
                _check_period(conn)
            row = conn.execute(
                """SELECT e.grade FROM enrollments e JOIN sections s ON s.section_id = e.section_id
                   WHERE e.student_id = %s AND e.section_id = %s AND s.term = %s""",
                (sid, sec_id, CURRENT_TERM),
            ).fetchone()
            if row is None:
                raise Reject("NOT_ENROLLED")
            # 已經有成績的課不能退選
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
# 教師自己授課的班級
def instructor_sections(principal: Principal) -> list[dict]:
    with pool.connection() as conn:
        return _sections(
            conn,
            "s.term = %(term)s AND s.status = 'open' AND s.section_id IN "
            "(SELECT section_id FROM section_instructors WHERE instructor_id = %(iid)s)",
            {"term": CURRENT_TERM, "iid": principal.instructor_id},
        )


# 權限檢查：班級必須存在，而且登入的教師必須是這個班的授課教師
def _own_section(conn, principal: Principal, sec_id: str) -> None:
    if conn.execute("SELECT 1 FROM sections WHERE section_id = %s", (sec_id,)).fetchone() is None:
        raise Reject("SECTION_NOT_FOUND")
    teaches = conn.execute(
        "SELECT 1 FROM section_instructors WHERE section_id = %s AND instructor_id = %s",
        (sec_id, principal.instructor_id),
    ).fetchone()
    if principal.role != "instructor" or teaches is None:
        raise Reject("FORBIDDEN")


# 修課名單：先確認是自己的班，再列出學生與成績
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


# 登錄或修改成績：成績必須是固定等第，且只能改自己班上的學生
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
            # 沒有更新到任何一列，表示這位學生沒有修這個班
            if updated == 0:
                raise Reject("NOT_ENROLLED")
        return {"ok": True, "section_id": sec_id, "student_id": stu_id, "grade": grade}
    except Reject as r:
        return r.result
