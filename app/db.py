"""PostgreSQL connection pool (Psycopg 3). Rows come back as dicts."""
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import DATABASE_URL

# Opened in app.main's lifespan (or by the tests).
# 資料庫連線池：網頁 API 與 Agent 共用同一個 pool，也就是同一個資料庫
pool = ConnectionPool(
    DATABASE_URL,
    kwargs={"row_factory": dict_row},  # 查詢結果以 dict 回傳，可用欄位名稱取值
    min_size=1,
    max_size=10,  # 最多同時 10 條連線
    open=False,
)
