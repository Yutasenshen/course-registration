"""Read-only Text-to-SQL for the course catalog (Lecture 02, spec section 7).

The LLM writes a SELECT; this module decides whether it may run.
Defence in depth — every layer fails closed:
  1. Parse  : exactly one SELECT statement (sqlglot syntax tree, not string matching)
  2. Authorize: the only relation allowed is the view `course_catalog`
  3. Limit  : LIMIT forced to <= 20, READ ONLY transaction, 2 s statement timeout
  4. Execute: rows returned as plain JSON-friendly values; errors sanitised
TODO (task list): also connect with a database role that can only read course_catalog.
"""
from datetime import date, time
from decimal import Decimal

import sqlglot
from sqlglot import exp

from app.db import pool

ALLOWED_TABLES = {"course_catalog"}
MAX_ROWS = 20
CATALOG_COLUMNS = ("section_id, course_id, title, credits, term, capacity, instructor, "
                   "day_of_week (1=Mon..7=Sun), start_time, end_time, room")


class UnsafeQuery(ValueError):
    pass


def validate_catalog_select(sql: str) -> str:
    """Return a safe, normalised SQL string or raise UnsafeQuery."""
    sql = (sql or "").strip().strip("`").removeprefix("sql").strip().rstrip(";")
    try:
        statements = sqlglot.parse(sql, read="postgres")
    except sqlglot.errors.ParseError as e:
        raise UnsafeQuery(f"SQL syntax error: {e.errors[0]['description'] if e.errors else e}") from None
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise UnsafeQuery("Exactly one SQL statement is allowed.")
    tree = statements[0]
    if not isinstance(tree, exp.Select):
        raise UnsafeQuery("Only a single SELECT is allowed.")
    for node in tree.walk():
        if isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter,
                             exp.Into, exp.Command, exp.Union)):
            raise UnsafeQuery("Only a plain read-only SELECT is allowed.")
    tables = {t.name.lower() for t in tree.find_all(exp.Table)}
    if not tables or not tables <= ALLOWED_TABLES or any(t.db for t in tree.find_all(exp.Table)):
        raise UnsafeQuery("You may only query the view course_catalog.")

    limit = tree.args.get("limit")
    try:
        current = int(limit.expression.this) if limit is not None else None
    except (AttributeError, TypeError, ValueError):
        current = None
    if current is None or current > MAX_ROWS:
        tree = tree.limit(MAX_ROWS)
    return tree.sql(dialect="postgres")


def _plain(value):
    if isinstance(value, (time, date)):
        return value.isoformat(timespec="minutes") if isinstance(value, time) else value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def run_catalog_query(sql: str) -> dict:
    try:
        safe_sql = validate_catalog_select(sql)
    except UnsafeQuery as e:
        return {"ok": False, "code": "REJECTED_SQL", "message": str(e)}
    try:
        with pool.connection() as conn, conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute("SET LOCAL statement_timeout = '2s'")
            rows = conn.execute(safe_sql).fetchmany(MAX_ROWS)
    except Exception as e:  # sanitised: no stack trace or connection info to the LLM
        return {"ok": False, "code": "SQL_ERROR", "message": str(e).splitlines()[0][:200]}
    return {"ok": True, "sql": safe_sql, "rows": [{k: _plain(v) for k, v in r.items()} for r in rows]}
