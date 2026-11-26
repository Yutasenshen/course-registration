"""PostgreSQL connection pool (Psycopg 3). Rows come back as dicts."""
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import DATABASE_URL

# Opened in app.main's lifespan (or by the tests).
pool = ConnectionPool(
    DATABASE_URL,
    kwargs={"row_factory": dict_row},
    min_size=1,
    max_size=10,
    open=False,
)
