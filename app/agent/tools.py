"""Tools the agent may call (spec section 7).

The logged-in Principal is captured in a closure: the model only ever sees
arguments like section_id, never student_id, so it cannot act for someone else.
Every tool calls registration_service — the same code the web form uses.
Write tools first check that the user actually asked for that change (app/agent/guards.py).
"""
from typing import Annotated

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from app import registration_service as svc
from app.agent import guards
from app.agent.interests import ANY, extract_interests, normalize, topic_of_phrase
from app.agent.text_to_sql import CATALOG_COLUMNS, EXAMPLE_SQL, run_catalog_query
from app.auth import Principal

# 搜尋結果最多回傳 10 筆給模型
SEARCH_LIMIT = 10


# 把開班資料精簡成模型容易讀的格式：班號、課名、學分、教師、時間、名額
def _brief(section: dict) -> dict:
    """Compact form that a 3B model reads easily. time is in NTUST notation: weekday letter
    (M T W R F S U) + period, e.g. 'W6,W7,W8 (TR-512)' = Wednesday periods 6-8 in room TR-512."""
    brief = {
        "section_id": section["section_id"],
        "title": section["title"],
        "credits": section["credits"],
        "instructor": section["instructor"],
        "time": section["time"],
        "seats": f"{section['enrolled']}/{section['capacity']}",
    }
    if section.get("ge_area"):
        brief["ge_area"] = section["ge_area"]          # general education area A-F
    return brief


# ---------------------------------------------------------------- shared tools
@tool
# 【工具】課程搜尋（學生與教師共用）
def search_courses(keyword: str = "", department: str | None = None,
                   state: Annotated[dict, InjectedState] = None) -> dict:
    """Search this term's course sections by course name, course code or instructor.
    Example keyword: 'operating systems', 'CS3009', 'Yao'. department (optional): ET, CS, ME, MI, DT,
    or GEN for general education courses. Returns section_id, title, credits, time."""
    # The user's own words decide the filters ("general education courses about music", "area C",
    # "Show CS courses"); a 3B model often drops them or puts them into the keyword.
    texts = guards.recent_user_texts((state or {}).get("messages", []), 1)
    filters = guards.search_filters(texts[0]) if texts else {}
    dept = (department or "").strip().upper()
    if not filters and (dept in {"ET", "CS", "ME", "MI", "DT", svc.GENERAL}):
        filters = {"dept": dept}
    # 從關鍵字中去掉已經當成篩選條件的字，再呼叫 service 搜尋
    keyword = guards.strip_filter_words(keyword or "", filters)
    # 模型把關鍵字留空時，從使用者的原句取出要找的主題或課名，避免列出全校課程
    if not keyword.strip() and not filters and texts:
        keyword = guards.topic_search_target(texts[0]) or ""
    # 學生說過「不要通識」時排除通識（使用者明確要找通識時除外）
    no_gen = guards.no_general((state or {}).get("messages", [])) and filters.get("dept") != svc.GENERAL
    # 依課名、課號、教師搜尋；使用者問「跟某主題有關的課」（或課名搜不到）時，改依主題（course_topics）找，
    # 課名符合的班排在前面，例如 "Artificial Intelligence" -> CS3008701，再列出其他 ai 主題的課
    rows = svc.search_sections(keyword, filters.get("dept"), filters.get("area"))
    asked_topic = bool(texts) and guards.topic_search_target(texts[0]) is not None
    topic = topic_of_phrase(keyword) if (asked_topic or not rows) else None
    if not topic and keyword.strip() and not rows:
        topic = next((t for t in extract_interests(keyword) if t != ANY), None)
    if topic:
        if len(keyword.strip()) <= 3:              # "ai" would also match "Taiwan", "Chair": topic only
            rows = []
        seen = {r["section_id"] for r in rows}
        rows = rows + [r for r in svc.sections_with_topic(topic) if r["section_id"] not in seen]
        if filters.get("dept") == svc.GENERAL:
            rows = [r for r in rows if r["level"] == "general"]
        elif filters.get("dept"):
            rows = [r for r in rows if r["department"] == filters["dept"]]
    if no_gen:
        rows = [r for r in rows if r["level"] != "general"]
    extra = {**filters, **({"topic": topic} if topic else {}), **({"general_left_out": True} if no_gen else {})}
    if not rows:
        return {"ok": False, "code": "NO_MATCH", "message": f"No course matches '{keyword}'.", **extra}
    return {"sections": [_brief(r) for r in rows[:SEARCH_LIMIT]], "total": len(rows), **extra}


# 模型有時把課號包成 list，這裡統一轉成單一字串
def _one_id(section_id) -> str:
    """The model sometimes sends [] or ["CS3009301"] instead of "CS3009301"."""
    if isinstance(section_id, (list, tuple)):
        section_id = section_id[0] if section_id else ""
    return str(section_id or "").strip()


def _schedule_of(section_id: str) -> dict:
    s = svc.get_section(section_id)
    if s is None:
        return {"ok": False, "code": "SECTION_NOT_FOUND"}
    return _brief(s)


@tool
# 【工具】查詢單一班級的上課時段
def get_section_schedule(section_id: str | list[str] | None = None) -> dict:
    """Return the class periods, credits and instructor of one section, e.g. 'CS3009301'."""
    sec = _one_id(section_id)
    if not sec:
        return {"ok": False, "code": "NEED_SECTION_ID",
                "message": "Give one course code such as CS3009301, or call list_my_sections for your own sections."}
    return _schedule_of(sec)


# 【工具】Text-to-SQL：模型自己寫 SELECT 查 course_catalog；安全檢查在 text_to_sql.py
@tool(description=(
    "Run ONE read-only PostgreSQL SELECT on the view course_catalog("
    + CATALOG_COLUMNS + "). One row per class period. Use it for catalog questions such as "
    "'Which courses have 2 credits?' or 'What is taught on Friday?'. No other tables exist for you. "
    "The sql argument must be SQL, never the user's question. Example for 'What is taught on Friday?': "
    + EXAMPLE_SQL + ". Always include section_id and title in the SELECT list."
))
def query_catalog(sql: str) -> dict:
    return run_catalog_query(sql)


# ---------------------------------------------------------------- per-role tools
# 學生的工具：principal 透過閉包綁定，模型的參數裡沒有學號，所以不能替別人操作
def make_student_tools(principal: Principal) -> list:
    @tool
    # 【工具】我的課表與總學分
    def list_my_enrollments() -> dict:
        """List the current student's enrolled sections and total credits this term."""
        data = svc.get_enrollments(principal)
        return {"total_credits": data["total_credits"], "max_credits": data["max_credits"],
                "sections": [_brief(s) for s in data["sections"]]}

    @tool("get_section_schedule")
    # 【工具】學生版的查時段：沒有給正確班號時，改回傳自己的課表
    def student_section_schedule(section_id: str | list[str] | None = None) -> dict:
        """Return the class periods, credits and instructor of one section, e.g. 'CS3009301'."""
        sec = _one_id(section_id)
        if not guards.SECTION_RE.fullmatch(sec.upper()):
            # Seen with Llama 3.2 3B: "Show my schedule" -> get_section_schedule(section_id=[]) and
            # get_section_schedule(section_id="list_my_enrollments"): no course code -> the student's own schedule.
            return list_my_enrollments.invoke({})
        return _schedule_of(sec)

    @tool
    # 【工具】推薦還能加選的課（唯讀）
    def suggest_courses() -> dict:
        """List sections the current student can still add: allowed for them, no time conflict, not full,
        not a course they already take, and within the 18-credit limit. Read-only: it adds nothing.
        Use it for requests like 'what else can I take?'."""
        r = svc.suggest_sections(principal)
        if not r.get("ok"):
            return r
        return {**{k: r[k] for k in ("current_credits", "max_credits", "remaining_credits")},
                "sections": [_brief(s) for s in r["sections"][:SEARCH_LIMIT]], "total": len(r["sections"])}

    @tool
    # 【工具】自動選課方案（唯讀）：沒有興趣時先回傳 need_interests，讓系統詢問學生
    def plan_courses(interests: list[str] | None = None, state: Annotated[dict, InjectedState] = None) -> dict:
        """Propose courses that fill the student's credits up to 18 (auto select). Adds nothing.
        interests: English topic words the student said, e.g. ["hardware"]; empty if not said."""
        # 學生說過「不要通識」時，方案中不放通識課（記住到登出為止）
        no_gen = guards.no_general((state or {}).get("messages", []))
        if not interests:
            s = svc.suggest_sections(principal)
            if not s.get("ok"):
                return s
            if s["remaining_credits"] > 0 and s["sections"]:
                return {"ok": True, "need_interests": True, "current_credits": s["current_credits"],
                        "max_credits": s["max_credits"], "remaining_credits": s["remaining_credits"],
                        "topics": svc.all_topics()}
        wanted = [i for i in normalize(interests) if i != ANY]
        r = svc.plan_sections(principal, wanted, exclude_general=no_gen)
        if not r.get("ok"):
            return r
        keys = ("current_credits", "max_credits", "remaining_credits", "plan_credits", "total_after",
                "interests", "unknown_interests", "smallest_credits", "exclude_general")
        # 沒排進方案的興趣：原因與可以自己加選的班
        missing = [{**m, "options": [_brief(o) for o in m["options"]]} for m in r["missing_interests"]]
        return {**{k: r[k] for k in keys}, "missing_interests": missing,
                "sections": [{**_brief(x), "matches": x.get("matches", [])} for x in r["sections"]]}

    @tool
    # 【工具】學生系上有哪些主題，以及每個主題可以修的班數
    def list_department_topics() -> dict:
        """List the course topics of the student's own department this term, with how many sections
        the student may take for each topic."""
        return svc.department_topics(principal)

    @tool
    # 【工具】加選：state 由 LangGraph 注入對話內容，模型看不到也無法設定
    def add_course(section_id: str, state: Annotated[dict, InjectedState]) -> dict:
        """Register the current student in ONE section the user asked for, e.g. 'CS3009301'.
        If you only know the course name, call search_courses first.
        Registration succeeded only if the result has "ok": true."""
        # `state` is filled in by LangGraph (the conversation); the model never sees or sets it.
        messages = state.get("messages", [])
        # 學生回答編號「2」時換成對應的班號
        section_id = guards.choice_from_reply(section_id, messages) or section_id   # "2" -> "CS3009302"
        # guard 檢查：使用者這輪真的有要求加選這門課，且班號明確；否則擋下
        blocked = guards.check_add(section_id, messages, _brief, lambda sec: svc.can_take(principal, sec))
        if blocked:
            return {**blocked, "section_id": section_id.strip().upper()}
        # 通過檢查後才呼叫和網頁相同的 add_enrollment
        r = svc.add_enrollment(principal, section_id)
        return r if "section_id" in r else {**r, "section_id": section_id.strip().upper()}

    @tool
    # 【工具】退選：先由 guard 確認使用者真的要求退這門課
    def drop_course(section_id: str, state: Annotated[dict, InjectedState]) -> dict:
        """Drop the current student's enrollment in ONE section the user asked to drop, e.g. 'CS3009301'.
        The drop succeeded only if the result has "ok": true."""
        blocked = guards.check_drop(section_id, state.get("messages", []))
        if blocked:
            return blocked
        return svc.drop_enrollment(principal, section_id)

    # 學生可用的 9 個工具
    return [search_courses, student_section_schedule, query_catalog, list_my_enrollments, suggest_courses,
            plan_courses, list_department_topics, add_course, drop_course]


# 教師的工具：只能查自己的班級、名單與給分
def make_instructor_tools(principal: Principal) -> list:
    @tool
    # 【工具】教師自己授課的班級
    def list_my_sections() -> list[dict]:
        """List the sections taught by the current instructor this term."""
        return [_brief(s) for s in svc.instructor_sections(principal)]

    @tool
    # 【工具】修課名單（service 會檢查是否為自己的班）
    def list_roster(section_id: str) -> dict:
        """List the students enrolled in one of the instructor's own sections, with grades."""
        r = svc.get_roster(principal, section_id)
        if not r.get("ok"):
            return r
        return {"section_id": r["section_id"], "title": r["title"],
                "students": [{"student_id": s["student_id"], "name": s["name"], "grade": s["grade"]}
                             for s in r["students"]]}

    @tool
    # 【工具】給分：guard 確認教師這句話裡的班號、學號、成績都和參數一致
    def set_grade(section_id: str, student_id: str, grade: str, state: Annotated[dict, InjectedState]) -> dict:
        """Assign or update one student's grade in one of the instructor's own sections, exactly as the
        instructor said. grade must be one of A+, A, A-, B+, B, B-, C+, C, C-, D, F.
        student_id looks like 'B11315027'."""
        blocked = guards.check_grade(section_id, student_id, grade, state.get("messages", []))
        if blocked:
            return blocked
        return svc.set_grade(principal, section_id, student_id, grade)

    # 教師可用的 6 個工具
    return [search_courses, get_section_schedule, query_catalog, list_my_sections, list_roster, set_grade]


# 依登入角色回傳對應的工具清單
def make_tools(principal: Principal) -> list:
    return make_student_tools(principal) if principal.role == "student" else make_instructor_tools(principal)
