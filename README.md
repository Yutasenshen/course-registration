# 大學選課系統（AI Agent + PostgreSQL）

學生可以用**英文自然語言聊天**或**網頁表單**加退選，教師可以查修課名單、登錄成績，加選成功會收到 **Gmail 確認信**。
兩種介面共用同一套選課規則和同一個 PostgreSQL 資料庫。完整需求見 [`docs/Spec.md`](docs/Spec.md)。

**技術**：HTML / CSS / JavaScript · Python FastAPI · PostgreSQL · LangGraph · Llama 3.2 3B（Ollama）· Gmail API + MCP

**目前狀態**：作業要求的必做功能全部完成，並已在 Windows 上實測（網頁、聊天、Gmail 寄信）。剩下的是加分與報告項目，見最下方「任務分工」。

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
| Text-to-SQL 唯讀查詢課程目錄（例：Which courses have 2 credits?） | — | ✅ | 完成 |
| 加選 / 退選成功寄 Gmail 確認信（COMMIT 後才寄） | ✅ | ✅ | 完成，已實測 |

## 系統怎麼運作

```
瀏覽器 (static/)  ──fetch──▶  FastAPI (app/routes/)  ──┐
                                                    ├──▶ registration_service.py ──▶ PostgreSQL
聊天視窗 ──/api/chat──▶ LangGraph Agent (app/agent/) ─┘        （唯一的選課規則）     （email_outbox）
                                                                                     │
                                    mail/notifier.py ◀──┘ ──MCP──▶ mail/gmail_server.py ──▶ Gmail API
```

- **所有選課規則只寫在 `app/registration_service.py`**。網頁 API 和聊天機器人的工具都呼叫它，規則才會一致。要改規則就改這裡。
- 登入者身分只從 session cookie 取得。Agent 的工具看不到、也不能指定 `student_id`。
- 加選成功時，在同一個資料庫交易裡寫一筆 `email_outbox`。交易失敗就不會有這筆，也就不會寄信。
- `mail/notifier.py` 在背景讀取待寄信件，透過 MCP 呼叫 `gmail_server.py` 寄出，並記錄 SENT / FAILED。

### 聊天機器人的防呆

Llama 3.2 3B 實測時會選錯班、編造課號、沒呼叫工具就說「已加選」。所以這些檢查寫在程式裡，不靠 prompt：

```
使用者 → assistant（LLM 理解問題、選工具和參數）→ tools ─┬─ 查詢類，成功 → answer（程式依查詢結果產生回覆）→ 回覆
                                                    ├─ 查詢類，失敗 → assistant（看到錯誤訊息，可以重試）
                                                    └─ 加選 / 退選 / 改成績 → confirm（程式產生固定回覆）→ 回覆
LLM 沒有呼叫工具就直接回答時 → verify 檢查 → 回覆
```

| 問題 | 擋法 | 位置 |
| --- | --- | --- |
| 使用者只說課名，模型自己挑一班加選 | 有多班時必須是使用者打出的班號，或回答「哪一班？」時打的字母（`B`）；否則回 `NEED_USER_CHOICE` 請使用者選 | `app/agent/guards.py` |
| 使用者沒說的加選 / 退選 / 改成績（例：`auto select course to 18 credits` 時模型自己加選又退選） | 寫入前檢查使用者最近兩句話：加選、退選要提到班號、課號或課名；改成績要提到學號和成績。不符合就不寫入（`NOT_REQUESTED`） | `app/agent/guards.py` |
| 加退選結果講錯 | 加選 / 退選 / 改成績後的回覆由程式依資料庫結果產生 | `app/agent/replies.py` |
| 查詢結果講錯（編造上課時間、名額，把搜尋結果說成「你有修」） | 查詢類工具的回覆也由程式依查詢結果產生，只列出工具回傳的欄位 | `app/agent/replies.py`、`graph.py` `answer` |
| 把問句當成 SQL 傳給 `query_catalog`（`"What is taught on Friday?"`） | 錯誤訊息附上 SQL 範例和星期代號，模型可以在同一輪重試 | `app/agent/text_to_sql.py` |
| 沒有用工具就說出時間、名額 | `verify` 檢查時間和名額必須出現在工具結果裡，否則退回一次，再錯就回固定的「無法確認」 | `app/agent/graph.py` `verify` |
| 編造課號（SE201-A） | 回覆中的課號都要存在於資料庫，否則退回重寫一次 | `app/agent/graph.py` `verify` |
| 沒呼叫工具就說「已加選」 | 這一輪沒有執行寫入工具就退回；再錯就改回「沒有做任何更動」 | `app/agent/graph.py` `verify` |

## 檔案說明

| 路徑 | 內容 |
| --- | --- |
| `docs/Spec.md` | 需求規格書（全組以這份為準） |
| `db/schema.sql` | 建立資料表與 `course_catalog` view |
| `db/seed.sql` | 測試資料：3 位學生、2 位教師、10 門課與課程主題（密碼都是 `demo`） |
| `db/add_course_topics.sql` | 舊資料庫升級用：加上 `course_topics`（課程主題）資料表，**不會清掉資料**，跑兩次也沒關係 |
| `app/main.py` | FastAPI 進入點，同時提供 `static/` 網頁 |
| `app/config.py` | 從 `.env` 讀設定 |
| `app/db.py` | PostgreSQL 連線池 |
| `app/auth.py` | 登入、密碼檢查、權限（`require_student` / `require_instructor`） |
| `app/registration_service.py` | **選課規則**：加選、退選、名單、成績 |
| `app/routes/` | REST API：`session.py`、`courses.py`、`enrollments.py`、`instructor.py`、`chat.py` |
| `app/agent/tools.py` | Agent 能用的工具（依角色不同），含唯讀的 `suggest_courses`（列出還能加的班）和 `plan_courses`（排出一組不衝堂、補滿學分的課，使用者回 `yes` 才加選） |
| `app/agent/interests.py` | 把學生說的興趣（英文或中文）對應到課程主題；模型沒有正確呼叫工具時的備援 |
| `app/agent/guards.py` | 寫入工具的防呆：只能加選 / 退選 / 改成績使用者自己說出的對象；選班可以只打字母 |
| `app/agent/graph.py` | LangGraph 流程：assistant / tools / confirm / verify、對話記憶 |
| `app/agent/replies.py` | 加選 / 退選 / 改成績的固定回覆 |
| `app/agent/prompts.py` | System prompt |
| `app/agent/text_to_sql.py` | Text-to-SQL 安全檢查（只允許查 `course_catalog`） |
| `mail/authorize.py` | 一次性 Gmail 授權，產生 `mail/token.json` |
| `mail/gmail_sender.py` | 呼叫 Gmail API 寄一封信 |
| `mail/gmail_server.py` | MCP server：唯一的工具 `send_registration_email(event_id)`，收件人和內容由資料庫決定 |
| `mail/notifier.py` | 背景程式：讀 `email_outbox`，透過 MCP 寄信並記錄結果 |
| `static/` | 前端，說明見 [`static/README.md`](static/README.md) |
| `tests/` | 自動測試 95 項：API、選課規則、權限、Agent 防呆（含編造時間 / 名額）、寄信流程、送進模型的歷史修剪 |
| `scripts/bench_chat.py` | 聊天速度量測：每句話各步驟的時間、呼叫的工具、token 數；`--compare` 比較兩次結果 |

## 第一次安裝（Windows，在 Git Bash 執行）

需要先裝好：Python 3.11 以上、PostgreSQL、[Ollama](https://ollama.com/download)（不用註冊帳號）。

```bash
cd 專案資料夾

# 1. Python 環境
python -m venv .venv
source .venv/Scripts/activate        # Mac: source .venv/bin/activate
pip install -r requirements.txt

# 2. 資料庫（會問 postgres 的密碼）
createdb -U postgres course_reg
createdb -U postgres course_reg_test
psql -U postgres -d course_reg -f db/schema.sql
psql -U postgres -d course_reg -f db/seed.sql

# 3. 設定檔：複製後填入 PostgreSQL 密碼和你的測試信箱
#    OLLAMA_BASE_URL 請用 127.0.0.1，不要用 localhost（Windows 上每句聊天會多等約 2 秒）
cp .env.example .env
notepad .env

# 4. 語言模型（約 2 GB）
ollama pull llama3.2:3b
```

### Gmail 寄信設定（一次）

1. [Google Cloud Console](https://console.cloud.google.com/) 建立專案 → 啟用 **Gmail API**。
2. **Google Auth Platform**：目標對象選 **External**，發布狀態維持「**測試**」，在「測試使用者」加入寄件的 Gmail。
3. **用戶端** → 建立用戶端 → 類型選 **電腦版應用程式** → 下載 JSON。
4. 改名成 `credentials.json`，放到 `mail/`（注意 Windows 隱藏副檔名，別變成 `credentials.json.json`）。
5. 授權：`python mail/authorize.py` → 瀏覽器登入 → 「Google 尚未驗證」按**繼續** → 允許傳送郵件。會產生 `mail/token.json`。
6. `.env` 設定 `MAIL_REDIRECT_TO=你的信箱`（測試資料的學生 email 是假的，信會改寄到這裡）。

## 每次啟動（3 個 Git Bash 視窗）

每個視窗都先執行：

```bash
cd 專案資料夾
source .venv/Scripts/activate
```

| 視窗 | 指令 | 用途 | 可以關嗎 |
| --- | --- | --- | --- |
| A | （下指令用） | 重置資料、查詢、git、pytest | 可以 |
| B | `uvicorn app.main:app --reload` | 網站與 API | 不行，關了網頁打不開 |
| C | `python -m mail.notifier` | 寄確認信 | 不行，關了信會排隊，重開才補寄 |

Ollama 在右下角背景執行，不用開視窗。打開 <http://localhost:8000/>，用 `student1` / `demo` 登入。

- 重置資料（視窗 A，伺服器開著也可以）：再跑一次 `schema.sql` 和 `seed.sql`。想省略輸入密碼可先 `export PGPASSWORD=密碼`（只在該視窗有效）。
- API 文件：<http://localhost:8000/docs>
- 不開後端也能看畫面：直接雙擊 `static/index.html`（模擬模式，假資料）。
- 不測聊天時可以關掉 Ollama（右下角圖示 → Quit），電腦比較安靜。

### 測試帳號

| 帳號 | 身分 | 適合測試 |
| --- | --- | --- |
| student1 | Amy（3 學分） | 加選、衝堂：DB101-A 和 AI201-A 衝堂，DB101-A 和 WEB110-A 相鄰不衝堂 |
| student2 | Ben（16 學分） | 18 學分上限：再加任何 3 學分課都會被擋 |
| teacher1 | Dr. Lin | 名單、成績；不能看 teacher2 的課 |
| teacher2 | Dr. Chen | 同上 |

## 測試

**自動測試**（會清空 `course_reg_test`，不會動到 `course_reg`）：

```bash
pytest -v        # 應該是 95 passed
```

**手動測試**（student1 登入，視窗 B、C 開著）：

| 操作 | 預期結果 |
| --- | --- |
| 加選 DB101-A | 課表出現，6 學分；視窗 C 顯示 `sent`；收到 `... DB101-A Database Systems confirmed` |
| 加選 AI201-A | 被擋：衝堂；**不會**收到信 |
| 聊天：`Add Database Systems` | 問你要 DB101-A 還是 DB101-B，不會自己選；接著打 `B` 就加選 DB101-B |
| 聊天：`What can I still take?` | 列出還放得下的班，**不會**自動加選 |
| 聊天：`auto select course to 18 credits` → `I want to strengthen my hardware skills` → `yes` | 先問想加強什麼，再從**現有學分**補到 18：優先挑主題相符的課（例：Operating Systems、Computer Networks），並標出 `matches: hardware`；回 `yes` 才全部加選（每一班都照常檢查並寄信）。也可以用中文回答，例如「想加強硬體」 |
| 聊天：`Add Web Programming` → `yes` | `Registration confirmed: WEB110-A ...`，課表更新，收到信 |
| 聊天：`Which courses have 2 credits?` | SE230-A、ST150-A |
| 退選 WEB110-A | 收到 `... dropped` 信 |
| student2 加選 DB101-B | 被擋：16 + 3 > 18 |

查看寄信紀錄：

```bash
psql -U postgres -d course_reg -c "SELECT event_id, event_type, section_id, status, attempts FROM email_outbox"
```

## 常見問題

| 錯誤訊息 | 原因與解法 |
| --- | --- |
| `createdb: command not found` / `psql: command not found` | PostgreSQL 不在 PATH：`echo 'export PATH="$PATH:/c/Program Files/PostgreSQL/版本/bin"' >> ~/.bashrc && source ~/.bashrc` |
| `UnicodeDecodeError: 'cp950' codec` | 檔案裡有中文或全形符號。`requirements.txt`、`.sql`、`.env` 只用英文字元 |
| `password authentication failed` | `.env` 的資料庫密碼錯誤 |
| `ModuleNotFoundError` | 忘了 `source .venv/Scripts/activate` |
| 網頁 `ERR_CONNECTION_REFUSED` | 視窗 B 的 uvicorn 沒在跑 |
| 聊天 `The assistant is unavailable: cannot reach Ollama` | Ollama 沒開，或沒有 `ollama pull llama3.2:3b` |
| 聊天 `Server error (500)` | 看視窗 B 最下面的紅字 |
| notifier `Stopped: AUTH: mail/token.json not found` | 還沒執行 `python mail/authorize.py`，或 `credentials.json` 檔名不對 |
| notifier `AUTH: ... expired or revoked` | 測試中的 OAuth app 授權約 7 天過期，重跑 `python mail/authorize.py`；排隊的信不會遺失 |
| 風扇很吵 | 模型在跑是正常的；不用時 `ollama stop llama3.2:3b` |
| 聊天很慢 | 先確認 `.env` 是 `OLLAMA_BASE_URL=http://127.0.0.1:11434`（舊的 `.env` 要手動改）。再跑 `python scripts/bench_chat.py` 看每一步花多久、模型跑在 GPU 還是 CPU |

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
| 8 | 用 Ollama 實測聊天、加上防呆（選班、課號、假成功） | `app/agent/` |  | ✅ |
| 9 | **Agent 測試集**：20 句英文指令，記錄工具選擇與結果正確率 | `tests/agent_eval.md` |  | ⬜ |
| 10 | Gmail OAuth 設定 | `mail/authorize.py` |  | ✅ |
| 11 | Gmail 寄信 + MCP server（固定範本，收件人由資料庫決定） | `mail/gmail_sender.py`、`gmail_server.py` |  | ✅ |
| 12 | 寄信 worker（COMMIT 後才寄、重試、授權失效不遺失） | `mail/notifier.py` |  | ✅ |
| 13 | Text-to-SQL 改用只能讀 `course_catalog` 的資料庫帳號 | `db/`、`app/agent/text_to_sql.py` |  | ⬜ |
| 14 | 上線：Cloudflare Tunnel + 自己的網域（spec 第 12 節） | — |  | ⬜ |
| 15 | Demo 腳本、報告、截圖 | `docs/` |  | ⬜ |

## 協作規則

1. 不直接改 `main`。每個任務開一個分支：`git checkout -b feature/任務名稱`。
2. 寫完 push 分支，開 Pull Request，請一位組員看過再合併。**一個分支全部 push 完再合併**，合併後要繼續改就開新分支。
3. 開工前先 `git checkout main && git pull` 拿最新版本。
4. **絕對不要 commit**：`.env`、`mail/credentials.json`、`mail/token.json`（已在 `.gitignore`）。commit 前用 `git status` 確認。
5. 改到選課規則或 Agent，記得跑 `pytest`。
