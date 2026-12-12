"""Administrator (registrar office): every rule for the admin pages lives here.

- open a new course or section, cancel a section (its students are dropped and emailed), reopen it
- edit a section: capacity, instructors, time slots and rooms, notes, who may take it
  (checks: room and instructor double bookings, capacity below enrolled, students whose
  timetable would clash -> NEEDS_CONFIRM until the administrator confirms)
- the add / drop period of the term
- overview of the term, the activity log, add / drop for a student (with a reason), accounts

Every change writes one admin_log row in the SAME transaction as the change, so the log
never says something happened that was rolled back. Emails go through email_outbox like
add / drop, so the notifier (Gmail MCP) sends them after COMMIT.
"""
import json
import re
from datetime import datetime

from app import registration_service as svc
from app.auth import Principal, hash_password
from app.config import CURRENT_TERM
from app.db import pool
from app.registration_service import Reject, _norm, _sections

DAYS = "MTWRFSU"
COURSE_RE = re.compile(r"^[A-Z]{2}[0-9G][0-9]{2}[0-9A-Z]$")
LEVELS = ("undergraduate", "graduate", "general")


# 寫入一筆操作紀錄：誰（管理者）、做了什麼、對象、修改前後的內容
def _log(conn, admin: Principal, action: str, target: str, detail: dict) -> None:
    conn.execute("INSERT INTO admin_log (user_id, action, target, detail) VALUES (%s, %s, %s, %s::jsonb)",
                 (admin.user_id, action, target, json.dumps(detail, default=str, ensure_ascii=False)))


def _need_reason(reason: str | None) -> str:
    reason = (reason or "").strip()
    if not reason:
        raise Reject("REASON_REQUIRED")
    return reason[:300]


# ---------------------------------------------------------------- lookups for the forms
# 表單需要的選項：系所、教師、節次、通識向度、課程
def lookups() -> dict:
    with pool.connection() as conn:
        return {
            "departments": conn.execute(
                "SELECT dept_code AS code, name, id_code IS NOT NULL AS has_students FROM departments "
                "ORDER BY dept_code").fetchall(),
            "instructors": conn.execute(
                "SELECT instructor_id AS id, name FROM instructors ORDER BY name").fetchall(),
            "periods": conn.execute(
                """SELECT period, to_char(start_time, 'HH24:MI') AS start, to_char(end_time, 'HH24:MI') AS "end"
                   FROM periods ORDER BY sort_order""").fetchall(),
            "ge_areas": conn.execute("SELECT area, name FROM ge_areas ORDER BY area").fetchall(),
            "courses": conn.execute(
                "SELECT course_id, title, credits, level, dept_code AS department FROM courses "
                "ORDER BY course_id").fetchall(),
            "term": CURRENT_TERM,
        }


# ---------------------------------------------------------------- sections
# 班級列表：關鍵字、系所、狀態（open / cancelled）篩選，包含已取消開課的班
def list_sections(keyword: str = "", dept: str = "", status: str = "") -> list[dict]:
    kw = (keyword or "").strip()
    pattern = "%" + kw.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
    with pool.connection() as conn:
        return _sections(
            conn,
            """s.term = %(term)s AND (%(kw)s = '' OR c.title ILIKE %(pat)s OR s.section_id ILIKE %(pat)s
                 OR EXISTS (SELECT 1 FROM section_instructors si JOIN instructors i USING (instructor_id)
                            WHERE si.section_id = s.section_id AND i.name ILIKE %(pat)s))
               AND (%(dept)s = '' OR c.dept_code = %(dept)s) AND (%(status)s = '' OR s.status = %(status)s)""",
            {"term": CURRENT_TERM, "kw": kw, "pat": pattern, "dept": (dept or "").upper(),
             "status": status or ""})


# 單一班級的完整資料：上課時段（可編輯的格式）、教師代碼、修課學生
def section_detail(section_id: str) -> dict:
    sec_id = _norm(section_id)
    with pool.connection() as conn:
        rows = _sections(conn, "s.section_id = %(id)s", {"id": sec_id})
        if not rows:
            return {"ok": False, "code": "SECTION_NOT_FOUND"}
        return {"ok": True, **rows[0], **_editable(conn, sec_id),
                "students": conn.execute(
                    """SELECT e.student_id, st.name, e.grade FROM enrollments e
                       JOIN students st USING (student_id) WHERE e.section_id = %s ORDER BY e.student_id""",
                    (sec_id,)).fetchall()}


def _editable(conn, sec_id: str) -> dict:
    """The parts of a section the edit form changes, in the form it sends back."""
    return {
        "slots": conn.execute(
            """SELECT sl.day, sl.period, sl.room FROM section_slots sl JOIN periods p USING (period)
               WHERE sl.section_id = %s ORDER BY strpos('MTWRFSU', sl.day), p.sort_order""", (sec_id,)).fetchall(),
        "instructor_ids": [r["instructor_id"] for r in conn.execute(
            "SELECT instructor_id FROM section_instructors WHERE section_id = %s ORDER BY instructor_id",
            (sec_id,)).fetchall()],
    }


# 新班號：沿用這門課既有班號的開頭（3 或 7…），找第一個還沒用過的號碼
def _next_section_id(conn, course_id: str) -> str:
    used = {r["section_id"] for r in conn.execute(
        "SELECT section_id FROM sections WHERE course_id = %s", (course_id,)).fetchall()}
    heads = sorted({u[6] for u in used}) + ["3", "7", "0", "5"]
    for head in dict.fromkeys(heads):
        for n in range(1, 100):
            sid = f"{course_id}{head}{n:02d}"
            if sid not in used:
                return sid
    raise Reject("NO_SECTION_NUMBER")


# 檢查表單內容並整理成要寫入的格式；格式錯誤就拋出 Reject
def _clean(conn, data: dict) -> dict:
    try:
        capacity = int(data.get("capacity"))
    except (TypeError, ValueError):
        raise Reject("BAD_CAPACITY")
    if not 1 <= capacity <= 999:
        raise Reject("BAD_CAPACITY")
    open_year = data.get("open_year")
    if open_year in ("", None):
        open_year = None
    elif int(open_year) not in (1, 2, 3, 4):
        raise Reject("BAD_OPEN_YEAR")
    parity = data.get("id_parity") or None
    if parity not in (None, "odd", "even"):
        raise Reject("BAD_PARITY")

    periods = {r["period"] for r in conn.execute("SELECT period FROM periods").fetchall()}
    slots, seen = [], set()
    for sl in data.get("slots") or []:
        day, period = str(sl.get("day", "")).upper(), str(sl.get("period", "")).upper()
        if day not in DAYS or period not in periods:
            raise Reject("BAD_SLOT", slot=f"{day}{period}")
        if (day, period) in seen:
            continue
        seen.add((day, period))
        slots.append({"day": day, "period": period, "room": (sl.get("room") or "").strip() or None})

    ids = list(dict.fromkeys(i.strip().upper() for i in data.get("instructor_ids") or [] if i and i.strip()))
    if ids:
        found = {r["instructor_id"] for r in conn.execute(
            "SELECT instructor_id FROM instructors WHERE instructor_id = ANY(%s)", (ids,)).fetchall()}
        if set(ids) - found:
            raise Reject("UNKNOWN_INSTRUCTOR", instructors=sorted(set(ids) - found))

    only = sorted({d.upper() for d in data.get("only_depts") or []})
    excluded = sorted({d.upper() for d in data.get("excluded_depts") or []})
    if set(only) & set(excluded):
        raise Reject("DEPT_RULE_CONFLICT")
    known = {r["dept_code"] for r in conn.execute("SELECT dept_code FROM departments").fetchall()}
    if set(only + excluded) - known:
        raise Reject("UNKNOWN_DEPARTMENT")
    text = lambda k: (data.get(k) or "").strip() or None  # noqa: E731
    return {"capacity": capacity, "required": bool(data.get("required")), "open_year": open_year,
            "open_own_dept": bool(data.get("open_own_dept", True)), "id_parity": parity,
            "notes": text("notes"), "notes_zh": text("notes_zh"), "slots": slots, "instructor_ids": ids,
            "only_depts": only, "excluded_depts": excluded}


# 衝突檢查：同一教室同一節、同一教師同一節、已選學生的課表衝堂
def _conflicts(conn, sec_id: str, d: dict) -> tuple[list, list, list]:
    slot_list = [f"{s['day']}{s['period']}" for s in d["slots"]]
    rooms = [{"slot": f"{s['day']}{s['period']}", "room": s["room"]} for s in d["slots"] if s["room"]]
    room_clash = conn.execute(
        """SELECT DISTINCT sl.section_id, sl.day || sl.period AS slot, sl.room
           FROM section_slots sl JOIN sections s ON s.section_id = sl.section_id
           JOIN jsonb_to_recordset(%(rooms)s::jsonb) AS x(slot text, room text)
             ON x.slot = sl.day || sl.period AND upper(x.room) = upper(sl.room)
           WHERE s.term = %(term)s AND s.status = 'open' AND sl.section_id <> %(id)s
           ORDER BY 1, 2""",
        {"rooms": json.dumps(rooms), "term": CURRENT_TERM, "id": sec_id}).fetchall() if rooms else []
    teacher_clash = conn.execute(
        """SELECT DISTINCT si.section_id, i.name AS instructor, sl.day || sl.period AS slot
           FROM section_instructors si JOIN instructors i USING (instructor_id)
           JOIN sections s ON s.section_id = si.section_id
           JOIN section_slots sl ON sl.section_id = si.section_id
           WHERE si.instructor_id = ANY(%(ids)s) AND sl.day || sl.period = ANY(%(slots)s)
             AND s.term = %(term)s AND s.status = 'open' AND si.section_id <> %(id)s
           ORDER BY 1, 3""",
        {"ids": d["instructor_ids"], "slots": slot_list, "term": CURRENT_TERM, "id": sec_id},
    ).fetchall() if d["instructor_ids"] and slot_list else []
    # 已選這班的學生：新的時段和他們其他已選的課重疊
    students = conn.execute(
        """SELECT DISTINCT e.student_id, st.name, sl.section_id AS other_section, sl.day || sl.period AS slot
           FROM enrollments e JOIN students st USING (student_id)
           JOIN enrollments e2 ON e2.student_id = e.student_id AND e2.section_id <> e.section_id
           JOIN section_slots sl ON sl.section_id = e2.section_id
           WHERE e.section_id = %(id)s AND sl.day || sl.period = ANY(%(slots)s)
           ORDER BY 1, 4""",
        {"id": sec_id, "slots": slot_list}).fetchall() if slot_list else []
    return room_clash, teacher_clash, students


def _slot_text(slots: list[dict]) -> str:
    if not slots:
        return "TBA"
    return "; ".join(f"{s['day']}{s['period']}" + (f" ({s['room']})" if s.get("room") else "") for s in slots)


# 寫入班級資料：sections 欄位、上課時段、授課教師、系所限制（先刪後加）
def _write(conn, sec_id: str, d: dict) -> None:
    conn.execute(
        """UPDATE sections SET capacity = %(capacity)s, required = %(required)s, open_year = %(open_year)s,
                  open_own_dept = %(open_own_dept)s, id_parity = %(id_parity)s, notes = %(notes)s,
                  notes_zh = %(notes_zh)s
           WHERE section_id = %(id)s""", {**d, "id": sec_id})
    conn.execute("DELETE FROM section_slots WHERE section_id = %s", (sec_id,))
    for s in d["slots"]:
        conn.execute("INSERT INTO section_slots (section_id, day, period, room) VALUES (%s, %s, %s, %s)",
                     (sec_id, s["day"], s["period"], s["room"]))
    conn.execute("DELETE FROM section_instructors WHERE section_id = %s", (sec_id,))
    for i in d["instructor_ids"]:
        conn.execute("INSERT INTO section_instructors (section_id, instructor_id) VALUES (%s, %s)", (sec_id, i))
    conn.execute("DELETE FROM section_dept_rules WHERE section_id = %s", (sec_id,))
    for rule, depts in (("only", d["only_depts"]), ("excluded", d["excluded_depts"])):
        for dept in depts:
            conn.execute("INSERT INTO section_dept_rules (section_id, dept_code, rule) VALUES (%s, %s, %s)",
                         (sec_id, dept, rule))


def _snapshot(conn, sec_id: str) -> dict:
    row = _sections(conn, "s.section_id = %(id)s", {"id": sec_id})[0]
    keep = ("capacity", "required", "open_year", "open_own_dept", "id_parity", "notes", "notes_zh",
            "only_depts", "excluded_depts", "status")
    return {**{k: row[k] for k in keep}, **_editable(conn, sec_id)}


def _save(admin: Principal, sec_id: str, data: dict, *, new_course: str | None = None) -> dict:
    """Create (new_course = its course_id) or update a section. Room / instructor double bookings are
    refused; clashes in enrolled students' timetables need data["confirm"] = true."""
    try:
        with pool.connection() as conn, conn.transaction():
            if new_course:
                course = conn.execute("SELECT course_id FROM courses WHERE course_id = %s",
                                      (new_course,)).fetchone()
                if course is None:
                    raise Reject("COURSE_NOT_FOUND")
                sec_id = _norm(data.get("section_id")) or _next_section_id(conn, new_course)
                if not (len(sec_id) == 9 and sec_id.startswith(new_course) and sec_id[6] in "0357"
                        and sec_id[7:].isdigit()):
                    raise Reject("BAD_SECTION_ID")
                if conn.execute("SELECT 1 FROM sections WHERE section_id = %s", (sec_id,)).fetchone():
                    raise Reject("SECTION_EXISTS", section_id=sec_id)
                d = _clean(conn, data)
                conn.execute("""INSERT INTO sections (section_id, course_id, term, required, capacity)
                                VALUES (%s, %s, %s, %s, %s)""",
                             (sec_id, new_course, CURRENT_TERM, d["required"], d["capacity"]))
                before = None
            else:
                if conn.execute("SELECT 1 FROM sections WHERE section_id = %s FOR UPDATE",
                                (sec_id,)).fetchone() is None:
                    raise Reject("SECTION_NOT_FOUND")
                before = _snapshot(conn, sec_id)
                d = _clean(conn, data)
                enrolled = conn.execute("SELECT count(*) AS n FROM enrollments WHERE section_id = %s",
                                        (sec_id,)).fetchone()["n"]
                if d["capacity"] < enrolled:
                    raise Reject("CAPACITY_BELOW_ENROLLED", enrolled=enrolled)

            rooms, teachers, students = _conflicts(conn, sec_id, d)
            if rooms:
                raise Reject("ROOM_CONFLICT", conflicts=rooms)
            if teachers:
                raise Reject("INSTRUCTOR_CONFLICT", conflicts=teachers)
            if students and not data.get("confirm"):
                raise Reject("NEEDS_CONFIRM", students=students)
            _write(conn, sec_id, d)

            # 上課時間或教室有變動時，通知已選這班的學生（CHANGED 信件）
            emails = 0
            if before is not None:
                old_slots = [dict(s) for s in before["slots"]]
                if [(s["day"], s["period"], s["room"]) for s in old_slots] != \
                        [(s["day"], s["period"], s["room"]) for s in d["slots"]]:
                    note = f"Time / room changed: {_slot_text(old_slots)} -> {_slot_text(d['slots'])}"
                    emails = conn.execute(
                        """INSERT INTO email_outbox (student_id, section_id, event_type, note)
                           SELECT student_id, section_id, 'CHANGED', %s FROM enrollments WHERE section_id = %s""",
                        (note, sec_id)).rowcount
            after = _snapshot(conn, sec_id)
            _log(conn, admin, "create_section" if before is None else "update_section", sec_id,
                 {"before": before, "after": after, "emails": emails,
                  **({"timetable_clashes": students} if students else {})})
        return {"ok": True, "section_id": sec_id, "emails": emails}
    except Reject as r:
        return r.result


def create_section(admin: Principal, course_id: str, data: dict) -> dict:
    return _save(admin, "", data, new_course=_norm(course_id))


def update_section(admin: Principal, section_id: str, data: dict) -> dict:
    return _save(admin, _norm(section_id), data)


# 新增課程：課號前兩碼必須是系所代碼，只有通識課可以有通識向度
def create_course(admin: Principal, data: dict) -> dict:
    cid = _norm(data.get("course_id"))
    dept = _norm(data.get("department"))
    title = (data.get("title") or "").strip()
    level = data.get("level")
    area = _norm(data.get("ge_area")) or None
    try:
        credits = int(data.get("credits"))
    except (TypeError, ValueError):
        return {"ok": False, "code": "BAD_CREDITS"}
    if not COURSE_RE.match(cid):
        return {"ok": False, "code": "BAD_COURSE_ID"}
    if cid[:2] != dept:
        return {"ok": False, "code": "COURSE_DEPT_MISMATCH"}
    if not title or not 1 <= credits <= 12 or level not in LEVELS or (area and level != "general"):
        return {"ok": False, "code": "BAD_COURSE"}
    try:
        with pool.connection() as conn, conn.transaction():
            if conn.execute("SELECT 1 FROM departments WHERE dept_code = %s", (dept,)).fetchone() is None:
                raise Reject("UNKNOWN_DEPARTMENT")
            if conn.execute("SELECT 1 FROM courses WHERE course_id = %s", (cid,)).fetchone():
                raise Reject("COURSE_EXISTS")
            conn.execute("""INSERT INTO courses (course_id, dept_code, title, credits, level, ge_area)
                            VALUES (%s, %s, %s, %s, %s, %s)""", (cid, dept, title, credits, level, area))
            _log(conn, admin, "create_course", cid,
                 {"title": title, "credits": credits, "level": level, "department": dept, "ge_area": area})
        return {"ok": True, "course_id": cid}
    except Reject as r:
        return r.result


# 取消開課：已選的學生全部退選並寄信通知；已經有成績的班不能取消
def cancel_section(admin: Principal, section_id: str, reason: str) -> dict:
    sec_id = _norm(section_id)
    try:
        reason = _need_reason(reason)
        with pool.connection() as conn, conn.transaction():
            row = conn.execute("SELECT status FROM sections WHERE section_id = %s FOR UPDATE",
                               (sec_id,)).fetchone()
            if row is None:
                raise Reject("SECTION_NOT_FOUND")
            if row["status"] == "cancelled":
                raise Reject("ALREADY_CANCELLED")
            students = conn.execute(
                "SELECT student_id, grade FROM enrollments WHERE section_id = %s ORDER BY student_id",
                (sec_id,)).fetchall()
            if any(s["grade"] for s in students):
                raise Reject("HAS_GRADES")
            # 先寫入通知信（之後信件內容仍查得到這個班的課名與時間），再刪除選課紀錄
            conn.execute(
                """INSERT INTO email_outbox (student_id, section_id, event_type, note)
                   SELECT student_id, section_id, 'CANCELLED', %s FROM enrollments WHERE section_id = %s""",
                (reason, sec_id))
            conn.execute("DELETE FROM enrollments WHERE section_id = %s", (sec_id,))
            conn.execute("UPDATE sections SET status = 'cancelled' WHERE section_id = %s", (sec_id,))
            dropped = [s["student_id"] for s in students]
            _log(conn, admin, "cancel_section", sec_id, {"reason": reason, "dropped_students": dropped})
        return {"ok": True, "section_id": sec_id, "dropped": dropped, "emails": len(dropped)}
    except Reject as r:
        return r.result


# 重新開課：狀態改回 open（被退選的學生不會自動加回）
def reopen_section(admin: Principal, section_id: str) -> dict:
    sec_id = _norm(section_id)
    with pool.connection() as conn, conn.transaction():
        updated = conn.execute("UPDATE sections SET status = 'open' WHERE section_id = %s AND status = 'cancelled'",
                               (sec_id,)).rowcount
        if not updated:
            return {"ok": False, "code": "NOT_CANCELLED"}
        _log(conn, admin, "reopen_section", sec_id, {})
    return {"ok": True, "section_id": sec_id}


# ---------------------------------------------------------------- add / drop period
def _parse_time(value: str) -> datetime:
    try:
        t = datetime.fromisoformat(str(value))
    except ValueError:
        raise Reject("BAD_TIME")
    if t.tzinfo is None:
        raise Reject("BAD_TIME")
    return t


# 設定加退選開放時段（這學期只有一段）
def set_period(admin: Principal, opens_at: str, closes_at: str) -> dict:
    try:
        start, end = _parse_time(opens_at), _parse_time(closes_at)
        if start >= end:
            raise Reject("PERIOD_ORDER")
        with pool.connection() as conn, conn.transaction():
            before = conn.execute("SELECT opens_at, closes_at FROM registration_periods WHERE term = %s",
                                  (CURRENT_TERM,)).fetchone()
            conn.execute(
                """INSERT INTO registration_periods (term, opens_at, closes_at) VALUES (%s, %s, %s)
                   ON CONFLICT (term) DO UPDATE SET opens_at = EXCLUDED.opens_at, closes_at = EXCLUDED.closes_at""",
                (CURRENT_TERM, start, end))
            _log(conn, admin, "set_period", CURRENT_TERM, {"before": before, "after": {"opens_at": start,
                                                                                     "closes_at": end}})
            return {"ok": True, **svc.registration_period(conn)}
    except Reject as r:
        return r.result


# ---------------------------------------------------------------- overview and log
# 選課總覽：班級數、選課人次、額滿的班、選課率最高的班、還沒有人選的班數
def overview() -> dict:
    with pool.connection() as conn:
        rows = _sections(conn, "s.term = %(term)s", {"term": CURRENT_TERM})
        students = conn.execute(
            """SELECT count(*) AS total,
                      count(*) FILTER (WHERE EXISTS (SELECT 1 FROM enrollments e WHERE e.student_id = st.student_id))
                        AS registered
               FROM students st""").fetchone()
        period = svc.registration_period(conn)
    open_rows = [r for r in rows if r["status"] == "open"]
    brief = lambda r: {k: r[k] for k in ("section_id", "title", "instructor", "enrolled", "capacity")}  # noqa: E731
    full = [brief(r) for r in open_rows if r["enrolled"] >= r["capacity"]]
    busiest = sorted(open_rows, key=lambda r: (-r["enrolled"] / r["capacity"], r["section_id"]))
    return {"period": period, "sections_open": len(open_rows), "sections_cancelled": len(rows) - len(open_rows),
            "enrollments": sum(r["enrolled"] for r in open_rows), "students": students["total"],
            "students_registered": students["registered"],
            "sections_empty": sum(1 for r in open_rows if r["enrolled"] == 0),
            "full": full, "busiest": [brief(r) for r in busiest[:10] if r["enrolled"]]}


# 操作紀錄：最新的在前
def activity_log(limit: int = 200) -> list[dict]:
    with pool.connection() as conn:
        return conn.execute(
            """SELECT l.log_id, l.at, l.action, l.target, l.detail, u.username,
                      COALESCE(u.display_name, u.username) AS admin
               FROM admin_log l LEFT JOIN users u USING (user_id)
               ORDER BY l.at DESC, l.log_id DESC LIMIT %s""", (min(max(limit, 1), 1000),)).fetchall()


# ---------------------------------------------------------------- add / drop for a student
def students() -> list[dict]:
    with pool.connection() as conn:
        return conn.execute(
            """SELECT st.student_id, st.name,
                      COALESCE((SELECT SUM(c.credits) FROM enrollments e
                                JOIN sections s ON s.section_id = e.section_id
                                JOIN courses c ON c.course_id = s.course_id
                                WHERE e.student_id = st.student_id AND s.term = %s), 0) AS credits
               FROM students st ORDER BY st.student_id""", (CURRENT_TERM,)).fetchall()


def _student_principal(conn, student_id: str) -> Principal:
    row = conn.execute("SELECT student_id, name FROM students WHERE student_id = %s",
                       (_norm(student_id),)).fetchone()
    if row is None:
        raise Reject("STUDENT_NOT_FOUND")
    return Principal(user_id=0, role="student", name=row["name"], student_id=row["student_id"])


# 某位學生目前的課表（代為加退選時顯示）
def student_enrollments(student_id: str) -> dict:
    try:
        with pool.connection() as conn:
            p = _student_principal(conn, student_id)
        return {**svc.get_enrollments(p), "name": p.name}
    except Reject as r:
        return r.result


# 代學生加選：略過開放時段與人數上限，其他規則照常；必須填寫原因並記錄
def admin_add(admin: Principal, student_id: str, section_id: str, reason: str) -> dict:
    try:
        reason = _need_reason(reason)
        with pool.connection() as conn, conn.transaction():
            p = _student_principal(conn, student_id)
            r = svc._add(p.student_id, section_id, override=True, conn=conn)
            if r.get("ok"):
                _log(conn, admin, "add_for_student", f"{p.student_id} {r['section_id']}", {"reason": reason})
        return r
    except Reject as r:
        return r.result


# 代學生退選：可以在開放時段外退選；必須填寫原因並記錄
def admin_drop(admin: Principal, student_id: str, section_id: str, reason: str) -> dict:
    try:
        reason = _need_reason(reason)
        with pool.connection() as conn, conn.transaction():
            p = _student_principal(conn, student_id)
            r = svc._drop(p.student_id, section_id, override=True, conn=conn)
            if r.get("ok"):
                _log(conn, admin, "drop_for_student", f"{p.student_id} {r['section_id']}", {"reason": reason})
        return r
    except Reject as r:
        return r.result


# ---------------------------------------------------------------- accounts
# 帳號列表：帳號、角色、名字、是否啟用
def list_users(keyword: str = "", role: str = "") -> list[dict]:
    kw = "%" + (keyword or "").strip().replace("%", r"\%").replace("_", r"\_") + "%"
    with pool.connection() as conn:
        return conn.execute(
            """SELECT u.user_id, u.username, u.role, u.active,
                      COALESCE(s.name, i.name, u.display_name, u.username) AS name
               FROM users u LEFT JOIN students s USING (student_id) LEFT JOIN instructors i USING (instructor_id)
               WHERE (%(role)s = '' OR u.role = %(role)s)
                 AND (u.username ILIKE %(kw)s OR COALESCE(s.name, i.name, u.display_name, '') ILIKE %(kw)s)
               ORDER BY CASE u.role WHEN 'admin' THEN 0 WHEN 'instructor' THEN 1 ELSE 2 END, u.username
               LIMIT 500""", {"role": role or "", "kw": kw}).fetchall()


# 重設密碼：只存 bcrypt 雜湊，紀錄中不寫密碼
def reset_password(admin: Principal, user_id: int, password: str) -> dict:
    if not 4 <= len(password or "") <= 72:
        return {"ok": False, "code": "BAD_PASSWORD"}
    with pool.connection() as conn, conn.transaction():
        row = conn.execute("UPDATE users SET password_hash = %s WHERE user_id = %s RETURNING username",
                           (hash_password(password), user_id)).fetchone()
        if row is None:
            return {"ok": False, "code": "USER_NOT_FOUND"}
        _log(conn, admin, "reset_password", row["username"], {})
    return {"ok": True, "username": row["username"]}


# 停用或啟用帳號；不能停用自己
def set_active(admin: Principal, user_id: int, active: bool) -> dict:
    if user_id == admin.user_id:
        return {"ok": False, "code": "CANNOT_CHANGE_SELF"}
    with pool.connection() as conn, conn.transaction():
        row = conn.execute("UPDATE users SET active = %s WHERE user_id = %s RETURNING username",
                           (bool(active), user_id)).fetchone()
        if row is None:
            return {"ok": False, "code": "USER_NOT_FOUND"}
        _log(conn, admin, "enable_account" if active else "disable_account", row["username"], {})
    return {"ok": True, "username": row["username"], "active": bool(active)}
