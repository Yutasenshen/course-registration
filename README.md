# 大學選課系統（AI Agent + PostgreSQL）

學生可以用**英文自然語言聊天**或**網頁表單**加退選，教師可以查修課名單、登錄成績。
兩種介面共用同一套選課規則和同一個 PostgreSQL 資料庫。完整需求見 [`docs/Spec.md`](docs/Spec.md)。

**技術**：HTML / CSS / JavaScript · Python FastAPI · PostgreSQL · LangGraph · Llama 3.2 3B（Ollama）· Gmail API + MCP

---

## 功能

| 功能 | 網頁 | 聊天 | 狀態 |
| --- | --- | --- | --- |
| 登入 / 登出，學生與教師權限分開 | ✅ | — | 完成 |
| 搜尋課程 | ✅ | ✅ | 完成 |
| 加選、退選 | ✅ | ✅ | 完成 |
| 衝堂檢查（相鄰時段不算衝堂） | ✅ | ✅ | 完成 |
| 每學期最多 18 學分 | ✅ | ✅ | 完成 |
| 重複加選、同課不同班、額滿檢查 | ✅ | ✅ | 完成 |
| 週課表、學分進度條 | ✅ | — | 完成 |
| 教師：修課名單、登錄 / 修改成績 | ✅ | ✅ | 完成 |
| Text-to-SQL 唯讀查詢課程目錄 | — | ✅ | 完成（待用 Ollama 實測） |
| 加選成功寄 Gmail 確認信 | ✅ | ✅ | **未完成**：已寫入 `email_outbox`，寄信程式待做 |

## 系統怎麼運作

```
瀏覽器 (static/)  ──fetch──▶  FastAPI (app/routes/)  ──┐
                                                    ├──▶ registration_service.py ──▶ PostgreSQL
聊天視窗 ──/api/chat──▶ LangGraph Agent (app/agent/) ─┘        （唯一的選課規則）     （email_outbox）
                                                                                     │
                                                         mail/notifier.py（待做）◀───┘ ──▶ Gmail
```

- **所有選課規則只寫在 `app/registration_service.py`**。網頁 API 和聊天機器人的 tool 都呼叫它，規則才會一致。要改規則就改這裡。
- 登入者身分只從 session cookie 取得。Agent 的 tool 看不到、也不能指定 `student_id`。
- 加選成功時，在同一個資料庫交易裡寫一筆 `email_outbox`。交易失敗就不會有這筆，也就不會寄信。

## 檔案說明

| 路徑 | 內容 |
| --- | --- |
| `docs/Spec.md` | 需求規格書（全組以這份為準） |
| `db/schema.sql` | 建立資料表與 `course_catalog` view |
| `db/seed.sql` | 測試資料：3 位學生、2 位教師、10 門課（密碼都是 `demo`） |
| `app/main.py` | FastAPI 進入點，同時提供 `static/` 網頁 |
| `app/config.py` | 從 `.env` 讀設定 |
| `app/db.py` | PostgreSQL 連線池 |
| `app/auth.py` | 登入、密碼檢查、權限（`require_student` / `require_instructor`） |
| `app/registration_service.py` | **選課規則**：加選、退選、名單、成績 |
| `app/routes/` | REST API：`session.py`、`courses.py`、`enrollments.py`、`instructor.py`、`chat.py` |
| `app/agent/tools.py` | Agent 能用的工具（依角色不同） |
| `app/agent/graph.py` | LangGraph ReAct 流程、對話記憶 |
| `app/agent/prompts.py` | System prompt |
| `app/agent/text_to_sql.py` | Text-to-SQL 安全檢查（只允許查 `course_catalog`） |
| `static/` | 前端，說明見 [`static/README.md`](static/README.md) |
| `tests/` | 自動測試（規則、權限、Agent 工具與防呆） |

## 第一次安裝（Windows，在 Git Bash 執行）

需要先裝好：Python 3.11 以上、PostgreSQL、[Ollama](https://ollama.com)。

```bash
# 1. Python 環境
python -m venv .venv
source .venv/Scripts/activate        # Mac: source .venv/bin/activate
pip install -r requirements.txt

# 2. 資料庫（會問 postgres 的密碼；psql 找不到的話見下方說明）
createdb -U postgres course_reg
psql -U postgres -d course_reg -f db/schema.sql
psql -U postgres -d course_reg -f db/seed.sql

# 3. 設定檔：複製後把 YOUR_PASSWORD 改成你的 PostgreSQL 密碼
cp .env.example .env

# 4. 語言模型
ollama pull llama3.2:3b

# 5. 啟動
uvicorn app.main:app --reload
```

打開 <http://localhost:8000/>，用 `student1` / `demo` 登入。

- `psql` 或 `createdb` 找不到：把 `C:\Program Files\PostgreSQL\<版本>\bin` 加進環境變數 PATH，或直接打完整路徑。
- 資料想重置：再跑一次第 2 步的 `schema.sql` 和 `seed.sql`。
- API 文件：<http://localhost:8000/docs>
- 不開後端也能看畫面：直接雙擊 `static/index.html`（模擬模式）。

### 測試帳號

| 帳號 | 身分 | 適合測試 |
| --- | --- | --- |
| student1 | Amy（3 學分） | 加選、衝堂：DB101-A 和 AI201-A 衝堂，DB101-A 和 WEB110-A 相鄰不衝堂 |
| student2 | Ben（16 學分） | 18 學分上限：再加任何 3 學分課都會被擋 |
| teacher1 | Dr. Lin | 名單、成績；不能看 teacher2 的課 |
| teacher2 | Dr. Chen | 同上 |

## 跑測試

測試會**清空**資料庫，所以要另外建一個測試用的：

```bash
createdb -U postgres course_reg_test
# .env 裡設定 TEST_DATABASE_URL
pytest -v
```

## 任務分工

狀態：✅ 完成 · 🔧 進行中 · ⬜ 未開始。認領任務就把名字填進「負責人」，最好也開一個 GitHub Issue。

| # | 任務 | 檔案 | 負責人 | 狀態 |
| --- | --- | --- | --- | --- |
| 1 | 需求規格書 | `docs/Spec.md` |  | ✅ |
| 2 | 前端三個頁面 + 模擬模式 | `static/` |  | ✅ |
| 3 | 資料庫 schema 與測試資料 | `db/` |  | ✅ |
| 4 | 選課規則（衝堂、18 學分、權限、交易） | `app/registration_service.py` |  | ✅ |
| 5 | REST API 與登入 | `app/routes/`、`app/auth.py` |  | ✅ |
| 6 | Agent 工具與 LangGraph 流程 | `app/agent/` |  | ✅ |
| 7 | 自動測試 | `tests/` |  | ✅ |
| 8 | **用 Ollama 實測聊天**，調整 prompt 與 tool 說明 | `app/agent/prompts.py`、`tools.py`、`replies.py` |  | ✅ |
| 9 | **Agent 測試集**：20 句英文指令，記錄 tool 選擇與結果正確率 | `tests/agent_eval.md` |  | ⬜ |
| 10 | **Gmail OAuth**：Google Cloud 專案、`credentials.json`、`authorize.py` | `mail/` |  | ⬜ |
| 11 | **Gmail 寄信 + MCP server**（固定範本，收件人由資料庫決定） | `mail/gmail_sender.py`、`gmail_server.py` |  | ⬜ |
| 12 | **寄信 worker**：讀 `email_outbox`，COMMIT 後才寄，記錄成功 / 失敗 | `mail/notifier.py` |  | ⬜ |
| 13 | Text-to-SQL 改用只能讀 `course_catalog` 的資料庫帳號 | `db/`、`app/agent/text_to_sql.py` |  | ⬜ |
| 14 | 上線：Cloudflare Tunnel + 自己的網域（spec 第 12 節） | — |  | ⬜ |
| 15 | Demo 腳本、報告、截圖 | `docs/` |  | ⬜ |

## 協作規則

1. 不直接改 `main`。每個任務開一個分支：`git checkout -b feature/任務名稱`。
2. 寫完 push 分支，開 Pull Request，請一位組員看過再合併。
3. 開工前先 `git checkout main && git pull` 拿最新版本。
4. **絕對不要 commit**：`.env`、`credentials.json`、`token.json`（已在 `.gitignore`）。
5. 改到選課規則，記得跑 `pytest`。
