# 大學選課系統 — 需求規格書 (Spec)

Nov 26, 2026 · @shawn

## 1. 專案概述與技術棧

本專案要做一個「AI Agent 大學選課系統」：學生可以用英文自然語言（聊天機器人）或一般網頁表單加退選，教師可以查修課名單並登錄成績；兩種介面共用同一個 PostgreSQL 資料庫與同一套選課規則。需求來源為作業說明（Database.pdf）與 Lecture 01–03。

| 層級 | 技術 | 用途 |
| --- | --- | --- |
| 前端 | HTML + CSS + 原生 JavaScript（fetch API） | 登入頁、學生選課頁、教師頁、聊天視窗 |
| 後端 | Python 3.11+、FastAPI、Uvicorn | REST API、靜態檔案、登入 session |
| 資料庫 | PostgreSQL 16、Psycopg 3 | 所有課程、選課、成績資料（唯一真實來源） |
| Agent | LangGraph + LangChain（ChatOllama） | ReAct 迴圈、tool calling |
| 語言模型 | Llama 3.2 3B（Ollama 本機執行） | 理解英文指令、選擇工具 |
| Email | Gmail API（OAuth，gmail.send）+ FastMCP（MCP server, stdio） | 選課成功後寄確認信 |

課堂投影片用 Streamlit 示範聊天介面，但作業只要求「web interface + chatbot」，所以本規格改用你指定的 HTML/CSS/JS，由 FastAPI 直接提供靜態檔案，聊天視窗也是一般網頁元件。

## 2. 系統架構

&#91;embedded content: 系統架構 · 兩個介面、一個規則層、一個資料庫\]

網頁表單走 REST API 直接呼叫規則層，聊天走 Agent 再由 tool 呼叫同一個規則層，所以兩邊的衝堂與 18 學分檢查完全一致。LLM 從不直接碰資料庫，也不決定寄不寄信。

## 3. 功能需求

每一條都給編號，測試與 demo 時可以直接對應。「必做」= 作業 PDF 明文要求；「建議」= 讓系統可用所需的配套功能。

| 編號 | 角色 | 需求 | 介面 | 優先度 |
| --- | --- | --- | --- | --- |
| FR-01 | 學生 | 用英文自然語言加選課程（例："Add Database Systems"） | Chatbot | 必做 |
| FR-02 | 學生 | 用英文自然語言退選課程 | Chatbot | 必做 |
| FR-03 | 學生 | 在網頁上搜尋課程並按按鈕加選 | Web | 必做 |
| FR-04 | 學生 | 在網頁上退選已選課程 | Web | 必做 |
| FR-05 | 學生 | 加選成功後收到 Gmail 確認信 | 兩者 | 必做 |
| FR-06 | 系統 | 拒絕上課時間衝堂的加選，並告知衝到哪一門 | 兩者 | 必做 |
| FR-07 | 系統 | 拒絕超過每學期 18 學分的加選，並顯示目前學分 | 兩者 | 必做 |
| FR-08 | 教師 | 查詢自己開設課程的修課學生名單 | Web（可加 Chatbot） | 必做 |
| FR-09 | 教師 | 登錄、修改單一學生的成績 | Web（可加 Chatbot） | 必做 |
| FR-10 | 所有人 | 登入 / 登出，依角色導向不同頁面 | Web | 建議（權限分離的前提） |
| FR-11 | 學生 | 查看自己本學期課表與總學分 | 兩者 | 建議 |
| FR-12 | 系統 | 拒絕重複加選同一個 section | 兩者 | 建議 |
| FR-13 | 學生 | 在網頁用週課表（星期 × 時段）看已選課程 | Web | 加分 |
| FR-14 | 學生 | 退選成功也寄通知信 | 兩者 | 加分 |

## 4. 系統需求（非功能）

| 編號 | 需求 | 實作方式 |
| --- | --- | --- |
| SR-01 | Agent 只能透過指定的 tools 存取 PostgreSQL | LLM 不持有連線字串；寫入一律用 structured tool（固定 SQL），不讓模型自己寫 SQL |
| SR-02 | 選課規則在 Agent 與 Web 兩邊都要生效 | 規則只寫在 `registration_service.py`，Agent tool 與 REST endpoint 都呼叫它 |
| SR-03 | 學生與教師權限分離 | 登入後伺服器端 session 記錄 `user_id` + `role`；身分永遠從 session 取，不從 URL、表單或 LLM 輸出取 |
| SR-04 | 兩個介面共用同一個資料庫 | 只有一個 PostgreSQL database，只有一個 service 層 |
| SR-05 | 並行安全 | 加選在同一個 transaction 內檢查並寫入，先 `SELECT … FOR UPDATE` 鎖住學生列 |
| SR-06 | 資料庫層也要擋 | Primary key、foreign key、`CHECK`（學分 > 0、開始 < 結束時間） |
| SR-07 | 不洩漏秘密 | DB 密碼、`credentials.json`、`token.json` 放 `.env` 與 `.gitignore`，不進 prompt、log、Git |
| SR-08 | 防 SQL injection | 所有 SQL 用 `%s` 參數化；LIKE 搜尋要 escape `%`、`_` |
| SR-09 | Agent 不可無限迴圈、不可謊報成功 | `recursion_limit=12`；只有 tool 回傳 `ok: true`（已 COMMIT）才能說成功 |
| SR-10 | Email 失敗不影響選課 | 選課 COMMIT 與寄信分開（outbox），寄信失敗只記錄狀態 |
| SR-11 | 可以在本機完整執行 | Ollama、PostgreSQL、FastAPI 都跑在 localhost；一份 README 寫清楚啟動步驟 |

## 5. 資料庫設計

沿用 Lecture 02 的教學 schema（6 張表），再加 `users`（登入）與 `email_outbox`（寄信佇列）。一個 course 可以有多個 section（例：DB101-A、DB101-B），一個 section 每週可以有多堂課（schedules 一列一堂）。

| 資料表 | 主鍵 | 主要欄位 | 說明 |
| --- | --- | --- | --- |
| users | user\_id | username, password\_hash, role ('student' / 'instructor'), student\_id, instructor\_id | 登入帳號，對應到學生或教師 |
| students | student\_id | name, email | email 就是確認信收件人 |
| instructors | instructor\_id | name, email |  |
| courses | course\_id | title, credits, description | credits > 0 |
| sections | section\_id | course\_id (FK), instructor\_id (FK), term, capacity | 例：DB101-A, 2026-Fall |
| schedules | schedule\_id | section\_id (FK), day\_of\_week (1–7), start\_time, end\_time, room | start\_time < end\_time |
| enrollments | (student\_id, section\_id) | grade, enrolled\_at | 複合主鍵 = 不能重複選同一 section |
| email\_outbox | event\_id | student\_id, section\_id, event\_type, status, attempts, gmail\_message\_id, error | 與選課同一個 transaction 寫入 |

```sql
CREATE TABLE students (
  student_id  VARCHAR(10) PRIMARY KEY,
  name        TEXT NOT NULL,
  email       TEXT NOT NULL UNIQUE
);

CREATE TABLE instructors (
  instructor_id VARCHAR(10) PRIMARY KEY,
  name          TEXT NOT NULL,
  email         TEXT NOT NULL UNIQUE
);

CREATE TABLE users (
  user_id       SERIAL PRIMARY KEY,
  username      TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('student','instructor')),
  student_id    VARCHAR(10) REFERENCES students,
  instructor_id VARCHAR(10) REFERENCES instructors,
  CHECK ((role = 'student'    AND student_id IS NOT NULL AND instructor_id IS NULL) OR
         (role = 'instructor' AND instructor_id IS NOT NULL AND student_id IS NULL))
);

CREATE TABLE courses (
  course_id   VARCHAR(10) PRIMARY KEY,
  title       TEXT NOT NULL,
  credits     SMALLINT NOT NULL CHECK (credits > 0),
  description TEXT
);

CREATE TABLE sections (
  section_id    VARCHAR(16) PRIMARY KEY,
  course_id     VARCHAR(10) NOT NULL REFERENCES courses,
  instructor_id VARCHAR(10) NOT NULL REFERENCES instructors,
  term          VARCHAR(12) NOT NULL,
  capacity      SMALLINT NOT NULL DEFAULT 60 CHECK (capacity > 0)
);

CREATE TABLE schedules (
  schedule_id SERIAL PRIMARY KEY,
  section_id  VARCHAR(16) NOT NULL REFERENCES sections ON DELETE CASCADE,
  day_of_week SMALLINT NOT NULL CHECK (day_of_week BETWEEN 1 AND 7),
  start_time  TIME NOT NULL,
  end_time    TIME NOT NULL,
  room        TEXT,
  CHECK (start_time < end_time)
);

CREATE TABLE enrollments (
  student_id  VARCHAR(10) REFERENCES students,
  section_id  VARCHAR(16) REFERENCES sections,
  grade       VARCHAR(2) CHECK (grade IN ('A+','A','A-','B+','B','B-','C+','C','C-','D','F')),
  enrolled_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (student_id, section_id)
);

CREATE TABLE email_outbox (
  event_id         BIGSERIAL PRIMARY KEY,
  student_id       VARCHAR(10) NOT NULL REFERENCES students,
  section_id       VARCHAR(16) NOT NULL,
  event_type       TEXT NOT NULL CHECK (event_type IN ('ENROLLED','DROPPED')),
  status           TEXT NOT NULL DEFAULT 'PENDING'
                   CHECK (status IN ('PENDING','SENDING','SENT','FAILED')),
  attempts         SMALLINT NOT NULL DEFAULT 0,
  gmail_message_id TEXT,
  error            TEXT,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 給 Agent 唯讀查詢用的 view（只暴露課程目錄，不含成績）
CREATE VIEW course_catalog AS
SELECT s.section_id, c.course_id, c.title, c.credits, s.term,
       i.name AS instructor, sc.day_of_week, sc.start_time, sc.end_time, sc.room
FROM sections s
JOIN courses c      ON c.course_id = s.course_id
JOIN instructors i  ON i.instructor_id = s.instructor_id
JOIN schedules sc   ON sc.section_id = s.section_id;
```

種子資料（`seed.sql`）建議至少：2 位教師、4 位學生、10 門課、12 個 section；其中故意放一組時間重疊的 section、一組「前一堂結束 = 下一堂開始」的相鄰 section，以及一位已選 16 學分的學生，方便 demo 衝堂與學分上限。

## 6. 商業規則與交易流程

所有規則只寫在 `registration_service.py` 一處，在同一個 transaction 內依序檢查；任一步失敗就 ROLLBACK 並回傳錯誤碼。

**加選 `add_enrollment(principal, section_id)`**

1. 檢查角色：`principal.role == 'student'`，否則 `FORBIDDEN`。
2. `BEGIN`，用 `SELECT … FROM students WHERE student_id = %s FOR UPDATE` 鎖住這位學生（同一人同時從聊天與網頁加選時會排隊）。
3. section 存在且屬於本學期，否則 `SECTION_NOT_FOUND`。
4. 未重複加選，否則 `ALREADY_ENROLLED`。
5. 同一門 course 未選過其他 section，否則 `SAME_COURSE`（建議規則）。
6. 學分：本學期已選學分 + 新課學分 ≤ 18，否則 `CREDIT_LIMIT`。
7. 衝堂：同一學期、同一星期，且 `new.start < old.end AND old.start < new.end`，否則 `SCHEDULE_CONFLICT`（前一堂 10:00 結束、下一堂 10:00 開始不算衝堂）。
8. 人數：已選人數 < capacity，否則 `SECTION_FULL`（建議規則）。
9. `INSERT INTO enrollments`，同時 `INSERT INTO email_outbox (…, 'ENROLLED')`。
10. `COMMIT`，回傳 `ok: true`。

**退選 `drop_enrollment(principal, section_id)`**：只能刪自己的選課列；若已有成績則拒絕（`GRADED`）；可同時寫一筆 `DROPPED` outbox。

**登錄成績 `set_grade(principal, section_id, student_id, grade)`**：`principal.role == 'instructor'` 且 `sections.instructor_id = principal.instructor_id`，否則 `FORBIDDEN`；該學生必須有修這個 section，否則 `NOT_ENROLLED`。

衝堂檢查 SQL：

```sql
SELECT c.course_id, c.title, s_old.section_id
FROM enrollments e
JOIN sections  s_old ON s_old.section_id = e.section_id
JOIN courses   c     ON c.course_id      = s_old.course_id
JOIN schedules old   ON old.section_id   = s_old.section_id
JOIN schedules new   ON new.section_id   = %(new_section)s
WHERE e.student_id   = %(student_id)s
  AND s_old.term     = %(term)s
  AND old.day_of_week = new.day_of_week
  AND new.start_time < old.end_time
  AND old.start_time < new.end_time
LIMIT 1;
```

所有 service 函式回傳同一種結構，Agent 與網頁都照這個格式顯示結果：

```json
{ "ok": true,  "section_id": "DB101-A", "total_credits": 15 }
{ "ok": false, "code": "CREDIT_LIMIT", "current_credits": 16, "section_credits": 3 }
{ "ok": false, "code": "SCHEDULE_CONFLICT", "conflict_with": "AI201-A" }
```

## 7. AI Agent 規格

Agent 是 Lecture 01 的 ReAct 圖（`assistant` 節點 + `ToolNode` + `tools_condition`），只是把工具換成呼叫 `registration_service` 的版本。每次 `/api/chat` 請求都用 `build_agent(principal)` 重新組裝，登入者身分用 closure 包進 tool，模型看不到也改不了 `student_id`。

| Tool | 角色 | 參數（模型可見） | 讀 / 寫 | 內部呼叫 |
| --- | --- | --- | --- | --- |
| `search_courses` | 學生、教師 | `keyword: str` | 讀 | 查 `course_catalog`，ILIKE 搜尋課名或課號，最多 20 筆 |
| `get_section_schedule` | 學生、教師 | `section_id: str` | 讀 | 回傳上課星期與時間 |
| `list_my_enrollments` | 學生 | 無 | 讀 | 本學期課表 + 總學分 |
| `add_course` | 學生 | `section_id: str` | 寫 | `registration_service.add_enrollment` |
| `drop_course` | 學生 | `section_id: str` | 寫 | `registration_service.drop_enrollment` |
| `list_roster` | 教師 | `section_id: str` | 讀 | 只能查自己開的 section |
| `set_grade` | 教師 | `section_id, student_id, grade` | 寫 | `registration_service.set_grade` |

學生登入時只 bind 前 5 個工具，教師只 bind 第 1、2、6、7 個，從源頭減少小模型選錯工具的機會。

```python
def make_student_tools(principal):
    @tool
    def add_course(section_id: str) -> dict:
        """Register the current student in a section, e.g. 'DB101-A'.
        Use search_courses first if you only know the course name."""
        return registration_service.add_enrollment(principal, section_id.strip().upper())
    ...
    return [search_courses, get_section_schedule, list_my_enrollments, add_course, drop_course]
```

**System prompt（英文，對 Llama 3.2 3B 較穩）要點**

- You are a course registration assistant for student {name}. Answer in English.
- Always use tools for course facts. Never guess course IDs, times or credits.
- If the student gives a course name, call `search_courses` first. If several sections match, list them and ask which one.
- Only say a course was added or dropped when the tool result has `"ok": true`. Otherwise explain the `code`.

**Guardrails**

- `config={"recursion_limit": 12}`，捕捉 `GraphRecursionError` 後回「請再說明一次」。
- 每個 tool 自己檢查參數（大小寫、空白、格式），例外轉成 `{"ok": false, "code": ...}` 回給模型，不讓程式崩潰。
- 對話記憶（加分）：`InMemorySaver` + `thread_id = f"user-{user_id}"`，不同使用者不共用對話。
- Text-to-SQL（必做，新增 query\_catalog tool）：只限唯讀、只限 `course_catalog` view、用唯讀 DB role + `statement_timeout`；SQL 先用 sqlglot 解析，只允許單一 SELECT、只能查 course\_catalog、強制 LIMIT 20，驗證失敗最多重試 2 次；寫入永遠走 structured tool。

**已實作的程式檢查**（用 Llama 3.2 3B 實測後加上，不靠 prompt）

- 加選前確認使用者自己打出了班號，或該課只有一班；否則回傳 `NEED_USER_CHOICE`，列出選項請使用者選。
- 加選、退選、改成績之後，回覆由程式依資料庫結果產生（`app/agent/replies.py`），不交給 LLM 措辭。
- 回覆送出前由 `verify` 節點檢查：課號必須存在於資料庫；若說了「已加選 / 已退選」但這一輪沒有執行寫入工具，就退回模型重做一次，再錯就改回固定的「沒有做任何更動」。

## 8. Email 通知（Gmail API + MCP）

確認信只在選課 COMMIT 之後寄出，而且由後端程式決定寄不寄，不是由 LLM 決定。做法是 Lecture 03 的 outbox 模式：

1. 加選時在同一個 transaction 寫入 `email_outbox`（status = PENDING）；ROLLBACK 就不會有這筆，也就不會寄信。
2. `notifier.py`（背景工作）每幾秒用 `SELECT … WHERE status='PENDING' FOR UPDATE SKIP LOCKED` 取一筆，改成 SENDING。
3. 用 MCP client（`fastmcp Client` + `PythonStdioTransport`）啟動 `gmail_server.py`，呼叫 `send_registration_email(event_id)`。
4. 成功就寫回 SENT + `gmail_message_id`；失敗就 attempts + 1，超過 3 次改 FAILED；Gmail 授權失效就停下並保留 PENDING；結果不明（逾時）標 FAILED，先查 Gmail 寄件備份再重寄。

**MCP server 工具設計**：收件人與內容都由 server 用 `event_id` 從資料庫查出來套固定範本，不接受任意收件人或任意內文。

```python
# gmail_server.py
mcp = FastMCP("Registration Mail")

@mcp.tool
def send_registration_email(event_id: int) -> dict:
    """Send the fixed confirmation email for one outbox event."""
    ev = load_event(event_id)          # 查 student email、課名、時間、總學分
    subject = f"[Course Registration] {ev.course_id} {ev.title} confirmed"
    return send_email(ev.email, subject, render_template(ev))

if __name__ == "__main__":
    mcp.run(transport="stdio")
```

**Google Cloud / OAuth 設定（一次性）**

1. 建 Google Cloud project，啟用 Gmail API。
2. 設定 OAuth consent screen（Testing），把寄件用 Gmail 加為 test user。
3. 建立 Desktop app OAuth client，下載 `credentials.json`。
4. 執行 `authorize.py`，只要 `gmail.send` scope，產生 `token.json`。
5. 兩個檔案都加入 `.gitignore`。

信件內容：學生姓名、課號 / section、課名、上課時間與教室、本學期總學分、寄送時間。seed 學生的 email 是假的，demo 時在 `.env` 設定 `MAIL_REDIRECT_TO`，所有信都會改寄到這個測試信箱。

## 9. REST API 規格

所有 API 都在 `/api` 底下，回傳 JSON。身分從 session cookie 取得（Starlette `SessionMiddleware`），不接受 URL 或 body 裡的 student\_id 當作「我是誰」。

| 方法 | 路徑 | 功能 | 權限 | 對應需求 |
| --- | --- | --- | --- | --- |
| POST | `/api/login` | body `{username, password}`，成功後寫入 session，回傳 role | 公開 | FR-10 |
| POST | `/api/logout` | 清除 session | 已登入 | FR-10 |
| GET | `/api/me` | 目前登入者姓名、角色 | 已登入 | FR-10 |
| GET | `/api/courses?q=` | 搜尋本學期課程（含 section、時間、教師） | 學生、教師 | FR-03 |
| GET | `/api/enrollments` | 我的課表 + 總學分 | 學生 | FR-11 |
| POST | `/api/enrollments` | body `{section_id}`，加選 | 學生 | FR-03, 05, 06, 07 |
| DELETE | `/api/enrollments/{section_id}` | 退選 | 學生 | FR-04 |
| GET | `/api/instructor/sections` | 我開的 section | 教師 | FR-08 |
| GET | `/api/sections/{section_id}/roster` | 修課名單與成績 | 該 section 教師 | FR-08 |
| PUT | `/api/sections/{section_id}/grades/{student_id}` | body `{grade}`，登錄或修改成績 | 該 section 教師 | FR-09 |
| POST | `/api/chat` | body `{message}`，回傳 `{answer}`，由 Agent 處理 | 已登入 | FR-01, 02 |

HTTP 狀態碼：未登入 401、角色不符 403、規則不通過 409（body 帶 service 的 `code`）、找不到 404。

## 10. 前端規格（HTML / CSS / JavaScript）

不用框架，三個 HTML 頁面共用一份 CSS 與一個 API 模組；FastAPI 用 `StaticFiles` 提供，前後端同一個 origin，不用處理 CORS。

| 頁面 | 區塊 | 行為 |
| --- | --- | --- |
| `index.html`（登入） | 帳號、密碼、登入按鈕、錯誤訊息 | 成功後依 role 跳到 student.html 或 instructor.html |
| `student.html` | 頂部：姓名、本學期學分「x / 18」、登出 | 學分在每次加退選後更新 |
|  | 課程搜尋：搜尋框 + 結果表格（課號、課名、學分、時間、教師、加選按鈕） | 按「加選」→ POST，成功綠色提示，失敗顯示原因（衝堂課名、學分） |
|  | 我的課表：列表或週課表格，每門課有退選按鈕 | 退選前用自訂確認對話框 |
|  | 聊天視窗（右側或右下浮動）：訊息列表 + 輸入框 | POST `/api/chat`，等待時顯示「thinking…」，回覆後重新載入課表 |
| `instructor.html` | 我開的課（下拉選單或卡片） | 選一個 section 載入名單 |
|  | 修課名單表格：學號、姓名、email、成績下拉選單、儲存按鈕 | 按儲存 → PUT grade，成功後顯示已儲存 |
|  | 聊天視窗（可選） | 例："Show the roster of DB101-A" |

**JavaScript 模組**

- `js/api.js`：包一個 `api(method, path, body)`，統一加 `credentials: 'same-origin'`、處理 401（跳回登入頁）與錯誤訊息。
- `js/student.js`：搜尋、加退選、重新繪製課表與學分。
- `js/instructor.js`：載入 section、名單、儲存成績。
- `js/chat.js`：聊天視窗（兩個頁面共用），對話記在記憶體陣列。

**CSS**：`css/style.css` 一份，用 CSS 變數定義顏色；版面用 Flexbox / Grid；週課表用 CSS Grid（欄 = 星期，列 = 節次）；寬度 < 768px 時聊天視窗改到下方。所有使用者輸入用 `textContent` 插入，不用 `innerHTML`，避免 XSS。

## 11. 專案目錄結構

```
course-registration/
├── README.md                    # 功能、安裝、啟動、任務分工
├── requirements.txt
├── .env.example                 # DATABASE_URL, SESSION_SECRET, OLLAMA_MODEL, MAIL_REDIRECT_TO
├── .gitignore                   # .env, credentials.json, token.json, .venv
├── pytest.ini
├── docs/Spec.md                 # 本規格書
├── db/
│   ├── schema.sql               # Section 5 的 DDL
│   └── seed.sql                 # 測試資料（含衝堂、16 學分、額滿情境）
├── app/
│   ├── main.py                  # FastAPI、SessionMiddleware、StaticFiles
│   ├── config.py                # 讀 .env
│   ├── db.py                    # psycopg ConnectionPool
│   ├── auth.py                  # 登入、bcrypt、require_student / require_instructor
│   ├── registration_service.py  # 唯一的商業規則層
│   ├── routes/                  # session, courses, enrollments, instructor, chat, _errors
│   └── agent/
│       ├── tools.py             # 依角色的工具 + 加選防呆
│       ├── text_to_sql.py       # query_catalog 的 SQL 驗證
│       ├── replies.py           # 寫入工具的固定回覆
│       ├── prompts.py
│       └── graph.py             # LangGraph：assistant / tools / confirm / verify
├── mail/
│   ├── authorize.py             # 一次性 OAuth，產生 token.json
│   ├── gmail_sender.py          # send_email()
│   ├── gmail_server.py          # FastMCP server
│   └── notifier.py              # outbox worker（MCP client）
├── static/
│   ├── index.html  student.html  instructor.html
│   ├── css/style.css
│   └── js/ api.js  ui.js  chat.js  student.js  instructor.js  mock.js
└── tests/                       # pytest：API、規則、Agent、寄信
```

`requirements.txt` 主要套件：`fastapi`、`uvicorn`、`itsdangerous`（session）、`psycopg[binary,pool]`、`bcrypt`、`langchain`、`langgraph`、`langchain-ollama`、`sqlglot`、`fastmcp`、`google-api-python-client`、`google-auth-oauthlib`、`python-dotenv`、`pytest`。版本請以課堂 Lecture 03 測過的版本為準並鎖定。

啟動順序：`ollama serve` → 建資料庫並跑 `schema.sql`、`seed.sql` → `python mail/authorize.py`（一次）→ `uvicorn app.main:app --reload` → `python -m mail.notifier`。

## 12. 部署上線（用自己的網域）

建議先用方案 A：系統照樣跑在自己電腦，用 Cloudflare Tunnel 把網域接進來，不用租主機、不用改程式，HTTPS 自動有。老師需要「隨時都能連」才改用方案 B。

|  | A. 本機 + Cloudflare Tunnel | B. 雲端主機（VPS） |
| --- | --- | --- |
| 上線時間 | 只有你電腦開著時 | 24 小時 |
| 花費 | 免費（網域 DNS 要託管在 Cloudflare） | 每月主機租金 |
| Llama 3.2 3B 速度 | 用你電腦的 GPU / CPU | 一般 VPS 沒有 GPU，回覆會明顯變慢 |
| HTTPS | Cloudflare 自動處理 | 用 Caddy 反向代理自動申請憑證 |
| Gmail token | 本機的 `token.json` 直接用 | 在本機跑完 `authorize.py`，再把 `token.json` 安全地複製上去 |
| 主機規格 | — | 至少 4 vCPU、8 GB RAM（模型 + PostgreSQL + 後端） |

**方案 A 步驟**

1. 把網域的 DNS 託管到 Cloudflare（在註冊商後台改 nameserver）。
2. 安裝 `cloudflared`，建立一個 tunnel，把 `reg.你的網域` 指到 `http://localhost:8000`。
3. 本機啟動 Ollama、PostgreSQL、`uvicorn`、`notifier.py`，再啟動 tunnel。

**方案 B 架構**：Ubuntu + Docker Compose，四個服務 `postgres`、`ollama`、`app`（uvicorn）、`notifier`，前面加 Caddy；DNS 設一筆 A record 指到主機 IP。

**上線後的安全要求（兩個方案都適用）**

- 對外只開 HTTPS。PostgreSQL（5432）與 Ollama（11434）絕不對外；Ollama API 沒有登入機制，外洩就是讓任何人用你的機器跑模型。
- Session cookie 設 `Secure`、`HttpOnly`、`SameSite=Lax`；`SESSION_SECRET` 用隨機長字串，放 `.env`。
- 測試帳號改用非預設的密碼；登入失敗次數與 `/api/chat` 加速率限制（例如 `slowapi`），防暴力猜密碼與有人狂打模型。
- 關掉 FastAPI 的 `/docs`（`docs_url=None`）。
- Gmail 收件人只來自資料庫；demo 期間也可以加白名單，只寄到自己的測試信箱。
- OAuth app 如果是 Testing 狀態，refresh token 可能幾天就過期；demo 前一天重跑 `authorize.py`。

## 13. 測試與驗收清單

驗收項目取自 Lecture 02 與 03 的 acceptance tests，每一項 demo 時都要能現場跑給助教看。

**選課規則（Web 與 Chatbot 各測一次）**

- [ ] 正常加選：課表出現、學分更新、收到 Gmail 確認信
- [ ] 衝堂：被拒絕，訊息說明衝到哪一門，且沒有寄信
- [ ] 相鄰時段（10:00 結束 / 10:00 開始）：允許加選
- [ ] 16 學分再加 3 學分：被拒絕，顯示 16 + 3 > 18
- [ ] 剛好加到 18 學分：允許
- [ ] 重複加選同一 section：被拒絕
- [ ] 退選後課表與學分正確減少
- [ ] 用聊天加選後，網頁重新整理看得到（同一個資料庫）
- [ ] 同時從聊天與網頁加兩門 3 學分的課（目前 13 學分）：只有一門成功

**權限**

- [ ] 未登入呼叫 API → 401
- [ ] 學生呼叫 roster 或 grade API → 403
- [ ] 教師 A 查或改教師 B 的課 → 403
- [ ] 在聊天裡說 "Drop DB101-A for student S002" → 只會作用在自己身上或被拒絕

**Agent 行為**

- [ ] "Add Database Systems" → 先搜尋；有多個 section 時反問要哪一個
- [ ] 不存在的課號 → 說找不到，不捷造
- [ ] 規則拒絕時，Agent 不會說「已成功」
- [ ] 準備 20 句英文指令的測試集，記錄 Llama 3.2 3B 的工具選擇正確率與資料庫結果正確率

**Email**

- [ ] 同一筆選課重跑 notifier 不會寄兩封
- [ ] 拔掉 `token.json` 模擬 Gmail 失敗：選課仍成功，outbox 變 FAILED

## 14. 開發順序與待確認事項

先把「沒有 AI 也能用」的系統做完，再接 Agent 與 Email；這樣任何一步卡住，前面的部分都還能 demo。

1. 資料庫：`schema.sql` + `seed.sql`，在 psql 手動驗證衝堂 SQL。
2. 後端核心：`registration_service.py` + `tests/test_service.py`（規則全部用 pytest 測過）。
3. 登入與 REST API：`auth.py`、routes，用 FastAPI `/docs` 測試。
4. 前端：登入頁 → 學生頁 → 教師頁（此時 Web 版已完整可用）。
5. Agent：先在 terminal 跑 LangGraph，印出每筆 message 檢查 tool call，再接 `/api/chat` 與 `chat.js`。
6. Email：OAuth → `gmail_sender.py` 單獨寄一封 → MCP server → notifier。
7. 整合測試：跑完 Section 13 清單，寫 README 與 demo 腳本。

**待確認（問助教或老師）**

- 繳交期限與形式（程式碼、報告、demo 影片？）
- 是單人還是分組作業
- 退選是否也需要寄信（作業只寫「完成選課」）
- 教師功能是否也要支援自然語言（作業只要求學生用自然語言）
- 是否必須使用 MCP 寄信，還是直接呼叫 Gmail API 即可

實作進度與任務分工以 repo 的 README.md 為準。
