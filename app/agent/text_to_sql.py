"""Read-only Text-to-SQL for the course catalog (Lecture 02, spec section 7).

The LLM writes a SELECT; this module decides whether it may run.
Defence in depth — every layer fails closed:
  1. Parse  : exactly one SELECT statement (sqlglot syntax tree, not string matching)
  2. Authorize: the only relation allowed is the view `course_catalog`
  3. Limit  : LIMIT forced to <= 20, READ ONLY transaction, 2 s statement timeout
  4. Execute: rows returned as plain JSON-friendly values; errors sanitised
TODO (task list): also connect with a database role that can only read course_catalog.
"""
import re
from datetime import date, time
from decimal import Decimal

import sqlglot
from sqlglot import exp

from app.db import pool

# 白名單：只允許查詢 course_catalog 這個 view
ALLOWED_TABLES = {"course_catalog"}
# 最多回傳 20 列
MAX_ROWS = 20
# view 的欄位說明，放進工具描述給模型參考
CATALOG_COLUMNS = ("section_id, course_id, title, credits, department (ET CS ME MI DT), "
                   "level ('undergraduate', 'graduate', 'general'), ge_area (general education area 'A'..'F'), "
                   "term, capacity, instructor, "
                   "day ('M','T','W','R','F','S','U' = Mon..Sun), period ('1'..'10', 'A'..'D'), "
                   "slot (day + period, e.g. 'W6'), start_time, end_time, room")
EXAMPLE_SQL = "SELECT DISTINCT section_id, title, slot, room FROM course_catalog WHERE day = 'F'"
# Added to every rejection: a 3B model fixes its call from an example, not from a parser message.
HINT = (" Write ONE SQL SELECT on course_catalog, for example: " + EXAMPLE_SQL
        + " . day is one letter: M=Mon T=Tue W=Wed R=Thu F=Fri S=Sat U=Sun; period is text such as '6'.")


class UnsafeQuery(ValueError):
    pass


VIEW_COLUMNS = {"section_id", "course_id", "title", "credits", "department", "level", "ge_area", "term", "capacity",
                "instructor", "day", "period", "slot", "start_time", "end_time", "room", "course_catalog"}


# 模型把字串寫成雙引號時，改成單引號（欄位名稱除外）
def _fix_double_quotes(sql: str) -> str:
    """Seen with Llama 3.2 3B: WHERE day = "F". In SQL "F" is a column name, so it failed.
    A double-quoted word that is not a column of the view is meant as text: 'F'."""
    def repl(m):
        word = m.group(1)
        return m.group(0) if word.lower() in VIEW_COLUMNS else "'" + word.replace("'", "''") + "'"
    return re.sub(r'"([^"]*)"', repl, sql)


# SQL 安全檢查：通過就回傳安全的 SQL，否則拋出 UnsafeQuery
def validate_catalog_select(sql: str) -> str:
    """Return a safe, normalised SQL string or raise UnsafeQuery."""
    sql = _fix_double_quotes((sql or "").strip().strip("`").removeprefix("sql").strip().rstrip(";"))
    first = sql.split(None, 1)[0].upper() if sql else ""
    # 第一步：開頭必須是 SELECT（或 WITH）
    if first not in ("SELECT", "WITH"):
        # Seen with Llama 3.2 3B: it passes the user's question ("What is taught on Friday?") as sql.
        raise UnsafeQuery("The sql argument must be one SQL SELECT statement "
                          "(not a question in words, not another SQL command).")
    try:
        # 第二步：用 sqlglot 解析成語法樹，不是用字串比對
        statements = sqlglot.parse(sql, read="postgres")
    except sqlglot.errors.ParseError as e:
        raise UnsafeQuery(f"SQL syntax error: {e.errors[0]['description'] if e.errors else e}") from None
    statements = [s for s in statements if s is not None]
    # 只能有一條 SQL，擋掉用分號串接的第二條指令
    if len(statements) != 1:
        raise UnsafeQuery("Exactly one SQL statement is allowed.")
    tree = statements[0]
    if not isinstance(tree, exp.Select):
        raise UnsafeQuery("Only a single SELECT is allowed.")
    # 走訪整棵語法樹，不允許任何寫入、DDL 或 UNION
    for node in tree.walk():
        if isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter,
                             exp.Into, exp.Command, exp.Union)):
            raise UnsafeQuery("Only a plain read-only SELECT is allowed.")
    # 第三步：找出所有用到的資料表，只能是 course_catalog（也不能加 schema 前綴）
    tables = {t.name.lower() for t in tree.find_all(exp.Table)}
    if not tables or not tables <= ALLOWED_TABLES or any(t.db for t in tree.find_all(exp.Table)):
        raise UnsafeQuery("You may only query the view course_catalog.")

    # 第四步：沒有 LIMIT 或超過 20 就改成 LIMIT 20
    limit = tree.args.get("limit")
    try:
        current = int(limit.expression.this) if limit is not None else None
    except (AttributeError, TypeError, ValueError):
        current = None
    if current is None or current > MAX_ROWS:
        tree = tree.limit(MAX_ROWS)
    return tree.sql(dialect="postgres")


# 把時間、日期、Decimal 轉成 JSON 可用的值
def _plain(value):
    if isinstance(value, (time, date)):
        return value.isoformat(timespec="minutes") if isinstance(value, time) else value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


# 執行查詢：先檢查，再於唯讀交易中執行
def run_catalog_query(sql: str) -> dict:
    try:
        safe_sql = validate_catalog_select(sql)
    except UnsafeQuery as e:
        return {"ok": False, "code": "REJECTED_SQL", "message": str(e) + HINT}
    try:
        with pool.connection() as conn, conn.transaction():
            # 唯讀交易：就算檢查有漏洞，資料庫也會拒絕寫入
            conn.execute("SET TRANSACTION READ ONLY")
            # 單一查詢最多執行 2 秒
            conn.execute("SET LOCAL statement_timeout = '2s'")
            rows = conn.execute(safe_sql).fetchmany(MAX_ROWS)
    # 錯誤訊息只回傳第一行，不洩漏連線資訊
    except Exception as e:  # sanitised: no stack trace or connection info to the LLM
        return {"ok": False, "code": "SQL_ERROR", "message": str(e).splitlines()[0][:200] + "." + HINT}
    return {"ok": True, "sql": safe_sql, "rows": [{k: _plain(v) for k, v in r.items()} for r in rows]}
