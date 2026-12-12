# 大學選課系統（AI Agent + PostgreSQL）

學生可以用**英文自然語言聊天**或**網頁表單**加退選，教師可以查修課名單、登錄成績，加選成功會收到 **Gmail 確認信**。
兩種介面共用同一套選課規則和同一個 PostgreSQL 資料庫。完整需求見 [`docs/Spec.md`](docs/Spec.md)。

**技術**：HTML / CSS / JavaScript · Python FastAPI · PostgreSQL · LangGraph · Llama 3.2 3B（Ollama）· Gmail API + MCP

**目前狀態**：作業要求的必做功能全部完成，並已在 Windows 上實測（網頁、聊天、Gmail 寄信）。剩下的是加分與報告項目，見最下方「任務分工」。

---

## 功能

| 功能 | 網頁 | 聊天 | 狀態 |
| --- | --- | --- | --- |
| 登入 / 登出，學生、教師、管理者權限分開 | ✅ | — | 完成 |
| 搜尋課程 | ✅ | ✅ | 完成 |
| 加選、退選 | ✅ | ✅ | 完成 |
| 聊天退選：說課號、課名，或星期幾（“drop the course on Monday” 會先列出當天自己的課，選了編號才退） | — | ✅ | 完成 |
| 真實課程資料：台科大 115 學年第 1 學期，電子、資工、機械、資管、設計系與全校通識共 528 班 | ✅ | ✅ | 完成 |
| 依系所 / 通識（含向度 A～F）篩選課程：網頁下拉選單；聊天說 “general education courses about music”、“area C”、“Show CS courses” | ✅ | ✅ | 完成 |
| 上課時間用台科大節次（`W6` = 週三第 6 節），衝堂 = 同一天同一節 | ✅ | ✅ | 完成 |
| 每學期最多 18 學分（大學部、碩士班相同） | ✅ | ✅ | 完成 |
| 學號規則：學士（B）不能修研究所課（除非該課開放其系所年級），碩士（M）只能修研究所課；限本系、限學號單 / 雙號 | ✅ | ✅ | 完成 |
| 重複加選、同課不同班、額滿檢查 | ✅ | ✅ | 完成 |
| 週課表、學分進度條 | ✅ | — | 完成 |
| 教師：修課名單、登錄 / 修改成績 | ✅ | ✅ | 完成 |
| Text-to-SQL 唯讀查詢課程目錄（例：Which courses have 4 credits?） | — | ✅ | 完成 |
| 自動選課：從現有學分補到 18，依興趣挑課，回 `yes` 才加選 | — | ✅ | 完成 |
| 加選 / 退選成功寄 Gmail 確認信（COMMIT 後才寄） | ✅ | ✅ | 完成，已實測 |
| 管理者：開新課程與新班、編輯班級（教師、上課時段與教室、人數、備註、修課限制）、取消開課（已選學生自動退選並寄信）、重新開課 | ✅ | — | 完成 |
| 管理者：設定加退選開放時段；開放前學生看到開放時間與倒數，可以瀏覽但不能加退選 | ✅ | ✅ | 完成 |
| 管理者：選課總覽、操作紀錄、代學生加退選（需填原因）、重設密碼與停用帳號 | ✅ | — | 完成 |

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
| 使用者只說課名，模型自己挑一班加選 | 有多班時必須是使用者打出的課程代碼，或回答「哪一班？」時打的編號（`2`）或授課教師姓名（`Hsieh`）；否則回 `NEED_USER_CHOICE` 列出編號、教師、節次請使用者選。學生不能修的班不會列出 | `app/agent/guards.py` |
| 使用者沒說的加選 / 退選 / 改成績（例：`auto select course to 18 credits` 時模型自己加選又退選） | 寫入前檢查使用者最近兩句話：加選、退選要提到班號、課號或課名；改成績要提到學號和成績。不符合就不寫入（`NOT_REQUESTED`） | `app/agent/guards.py` |
| 加退選結果講錯 | 加選 / 退選 / 改成績後的回覆由程式依資料庫結果產生 | `app/agent/replies.py` |
| 查詢結果講錯（編造上課時間、名額，把搜尋結果說成「你有修」） | 查詢類工具的回覆也由程式依查詢結果產生，只列出工具回傳的欄位 | `app/agent/replies.py`、`graph.py` `answer` |
| 「Add + 課名」時模型改去搜尋、或把工具名稱當成課號（`add_course(section_id="search_courses")`） | 「Add Operating Systems」「Add CS3009301」這種句子由程式直接對應到課程，不經過模型；有多班就出編號選單 | `app/agent/guards.py` `add_request_target`、`graph.py` `direct_add` |
| 「Show my schedule」時把工具名稱當課號（`get_section_schedule(section_id="list_my_enrollments")`），再說「你沒有修課」 | 「Show my schedule」「my courses」由程式直接列出課表；`get_section_schedule` 收到不是課號的參數也改回學生自己的課表 | `app/agent/guards.py` `is_schedule_request`、`graph.py` `direct_schedule`、`tools.py` |
| 老師說「an A」模型傳 `A+`；把工具呼叫當文字印出（`{"name":"set_grade",...}`）；被拒絕時編理由 | 「List my sections」「Show the roster of …」「Who is enrolled in …」「Give/Change … to B+」由程式直接處理；印成文字的工具呼叫改成真的呼叫（照樣經過防呆）；看別人名單被拒時用固定說明 | `app/agent/guards.py` `roster_request`、`grade_request`，`graph.py` `direct_instructor`、`_repair_text_tool_call` |
| 學生說「drop the course which on monday」，模型把 `query_catalog` 的 JSON 直接印給使用者（參數沒包在 `parameters` 裡，修復沒認出） | 「Drop + 課號 / 課名」只在**自己的課**裡找，找到一門就直接退；「Drop + 星期幾」一律先列出當天自己的課 (1)(2)…，回編號、課號或 yes 才退，回 no 不動作；兩種 JSON 寫法都會修復，修不了的 JSON 改成固定說明，不會顯示給使用者 | `app/agent/guards.py` `drop_request`、`drop_matches`、`drop_choice`，`graph.py` `direct_drop`、`_text_call`、`verify` |
| SQL 裡把文字寫成雙引號（`WHERE day = "F"`） | 不是欄位名稱的雙引號字自動改成單引號 | `app/agent/text_to_sql.py` |
| 把問句當成 SQL 傳給 `query_catalog`（`"What is taught on Friday?"`） | 錯誤訊息附上 SQL 範例和星期代號，模型可以在同一輪重試 | `app/agent/text_to_sql.py` |
| 沒有用工具就說出時間、名額 | `verify` 檢查時間和名額必須出現在工具結果裡，否則退回一次，再錯就回固定的「無法確認」 | `app/agent/graph.py` `verify` |
| 編造課號（SE201-A） | 回覆中的課號都要存在於資料庫，否則退回重寫一次 | `app/agent/graph.py` `verify` |
| 沒呼叫工具就說「已加選」 | 這一輪沒有執行寫入工具就退回；再錯就改回「沒有做任何更動」 | `app/agent/graph.py` `verify` |

## 檔案說明

| 路徑 | 內容 |
| --- | --- |
| `docs/Spec.md` | 需求規格書（全組以這份為準） |
| `db/schema.sql` | 建立資料表與 `course_catalog` view：系所、節次表、學號拆欄（generated columns）、課程、班級、多位教師、節次、系所限制 |
| `db/seed.sql` | **由 `scripts/build_seed.py` 產生，不要手改**：台科大 1151 學期 5 個系與全校通識共 528 班、285 位教師、課程主題、6 位示範學生（密碼都是 `demo`） |
| `data/ntust/` | 從台科大課程查詢系統匯出的 Excel：`en/`（英文課名、備註；`GEN.xlsx` 是全校通識，含向度）、`zh/`（中文備註，用來判斷限本系、單雙號等規則） |
| `scripts/build_seed.py` | Excel → `db/seed.sql`；排除無節次、0 學分、在職專班、授權碼、不開放電腦選課、交換生專班、臺大 / 臺師大校際通識的課，並列出被排除的班 |
| `app/main.py` | FastAPI 進入點，同時提供 `static/` 網頁 |
| `app/config.py` | 從 `.env` 讀設定 |
| `app/db.py` | PostgreSQL 連線池 |
| `app/auth.py` | 登入、密碼檢查、權限（`require_student` / `require_instructor` / `require_admin`）、停用帳號 |
| `app/registration_service.py` | **選課規則**：加選、退選（含開放時段、取消開課檢查）、名單、成績 |
| `app/admin_service.py` | **管理者規則**：開課 / 取消 / 重新開課、編輯班級（教室與教師撞期、人數、學生衝堂需確認）、開放時段、總覽、操作紀錄、代學生加退選、帳號 |
| `app/routes/` | REST API：`session.py`、`courses.py`、`enrollments.py`、`instructor.py`、`chat.py`、`admin.py`（`/api/admin/...`） |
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
| `tests/` | 自動測試 166 項（含 `test_admin.py`）：API、選課規則、學號規則、權限、Agent 防呆（含編造時間 / 節次 / 名額）、寄信流程、歷史修剪、`seed.sql` 與 Excel 一致 |
| `scripts/bench_chat.py` | 聊天速度與正確率量測：每句話各步驟的時間、呼叫的工具、token 數、是否答對；預設跑學生對話，`--role instructor` 跑老師對話（T0192：名單、給分、改分、看別人的課）；`--compare` 比較兩次結果 |

## 第一次安裝（Windows，在 Git Bash 執行）

需要先裝好：Python 3.11 以上、PostgreSQL、[Ollama](https://ollama.com/download)（不用註冊帳號）。

```bash
cd 專案資料夾

# 1. Python 環境（擇一）
python -m venv .venv                 # A. venv（Git Bash）
source .venv/Scripts/activate        #    Mac: source .venv/bin/activate
# conda create -n coursereg python=3.11   # B. conda（命令提示字元 cmd / Anaconda Prompt）
# conda activate coursereg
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
6. **收件人**：信寄到資料庫裡學生的 email。測試資料的 email 是假的 `@example.edu`，展示前用 pgAdmin 打開 `course_reg` → `students` 表，把要登入的學生（例如 Amy B11202012）的 `email` 改成自己的信箱並儲存。
   只有想把**所有**信集中寄到同一個信箱時，才在 `.env` 加上 `MAIL_REDIRECT_TO=你的信箱`（這行優先於資料庫的 email；範本裡預設是註解掉的，填了假地址信就會寄丟）。

## 每次啟動（3 個終端機視窗）

每個視窗都先進入專案資料夾並啟動 Python 環境：

```bash
cd 專案資料夾
source .venv/Scripts/activate        # Git Bash + venv
# conda activate coursereg           # cmd / Anaconda Prompt + conda（提示字元前已有 (coursereg) 就不用再做）
```

cmd 沒有 `source` 指令；用 conda 的話也不需要它。

| 視窗 | 指令 | 用途 | 可以關嗎 |
| --- | --- | --- | --- |
| A | （下指令用） | 重置資料、查詢、git、pytest | 可以 |
| B | `uvicorn app.main:app --reload` | 網站與 API | 不行，關了網頁打不開 |
| C | `python -m mail.notifier` | 寄確認信 | 不行，關了信會排隊，重開才補寄 |

偷懶的做法：直接雙擊專案根目錄的 `start.bat`，它會用 conda 環境 `coursereg` 自動開好視窗 B、C（已經在跑的不會重複開），等網站好了再自動打開瀏覽器。

Ollama 在右下角背景執行，不用開視窗。打開 <http://localhost:8000/>，用 `B11202012` / `demo` 登入（學號大小寫都可以）。

- 重置資料（視窗 A，伺服器開著也可以）：再跑一次 `schema.sql` 和 `seed.sql`。想省略輸入密碼可先 `export PGPASSWORD=密碼`（只在該視窗有效）。
- 換學期或加系所：把新的 Excel 放進 `data/ntust/en/`（和 `zh/`），在 `scripts/build_seed.py` 的 `DEPARTMENTS` 加上系所代碼，執行 `python scripts/build_seed.py`，再重建資料庫。
- API 文件：<http://localhost:8000/docs>
- 不開後端也能看畫面：直接雙擊 `static/index.html`（模擬模式，假資料）。
- 不測聊天時可以關掉 Ollama（右下角圖示 → Quit），電腦比較安靜。

### 測試帳號

密碼都是 `demo`。學號格式：`B11202012` = 學士（B）、112 學年入學、02 電子系、0 班、座號 12；115 學年時是大四。

| 帳號 | 身分 | 適合測試 |
| --- | --- | --- |
| B11202012 | Amy，電子系大四，學號雙號，0 學分 | 加選、衝堂、自動選課；開放電子系大四的研究所課（ET6408701）可以選 |
| B11315027 | Ben，資工系大三，學號單號，16 學分 | 18 學分上限：再加任何 3 學分課都會被擋 |
| B11403008 | Cathy，機械系大二 | 通識課（DTG008301） |
| B11509031 | David，資管系大一 | 限資管系的課（MI1002301） |
| B11310015 | Emma，設計系大三 | 設計系的課 |
| M11402005 | Frank，電子所碩一 | 只能修研究所課；加大學部的課會被擋 |
| T0192 | Yu-Chi Lai | 名單、成績：CS3026701、CS3901701（Ben 有修）；不能看別人的課 |
| T0141 | Shin-Ming Cheng | CS3009301（Ben 有修） |
| admin | 管理者（Registrar Office） | 進入管理頁：取消 CS3009301 → Ben 被退選並收到信；把開放時段改到未來 → 學生登入看到開放時間 |

預設的加退選開放時段是 2026/12/01 09:00 到 2027/01/31 17:00（台北時間），由 `admin` 在 Add / drop period 修改；在時段外，學生只能瀏覽，網頁和聊天都不能加退選。

教師帳號是 `T0001` 起的編號，每位授課教師都有（共 209 位），可以在資料庫查：
`psql -U postgres -d course_reg -c "SELECT instructor_id, name FROM instructors WHERE name ILIKE '%lai%'"`

## 測試

**自動測試**（會清空 `course_reg_test`，不會動到 `course_reg`）：

```bash
pytest -v        # 應該是 166 passed
```

**手動測試**（B11202012 登入，視窗 B、C 開著）：

| 操作 | 預期結果 |
| --- | --- |
| 加選 CS3009301 | 課表出現 M6–7、T8，3 學分；視窗 C 顯示 `sent`；收到 `... CS3009301 Operating Systems confirmed` |
| 加選 ET4209701 | 被擋：和 CS3009301 都在 T8；**不會**收到信 |
| 加選 ET161A001 | 被擋：只限學號單號（Amy 是雙號）；ET161A002 可以 |
| 加選 CS5017701 | 被擋：研究所課，只開放資工系大四 |
| 聊天：`Add Operating Systems` | 列出 (1) (2) 兩班的教師和節次，不會自己選；接著打 `2` 或 `Hsieh` 就加選那一班 |
| 聊天：`What can I still take?` | 列出還放得下、而且你能修的班（本系、同年級優先），**不會**自動加選 |
| 聊天：`auto select course to 18 credits` → `I want to strengthen my hardware skills` → `yes` | 先問想加強什麼，再從**現有學分**補到 18：優先挑主題相符的電子系大四課，回 `yes` 才加選 |
| 聊天：`Which courses have 4 credits?` | CS161A001、ET161A001、ET161A002（Calculus） |
| 聊天：`What is taught on Friday?` | 列出星期五（F）的課和節次 |
| Find courses 下拉選 General Education → 向度 C | 只列出美感與人生探索的通識課，課名旁有 `GE C` 標籤 |
| 聊天：`Find general education courses about music` | 只列出通識課裡和 music 有關的班 |
| 退選 CS3009301 | 收到 `... dropped` 信 |
| 聊天：`drop the course on Monday` → `1` | 先列出自己星期一的課 (1)(2)…，**還沒退**；回編號、課號或 `yes` 才退選，回 `no` 不動作。用 B11315027 登入會列出 3 門 |
| 用 `T0192` / `demo` 登入（教師），聊天：`Show the roster of CS3026701` | 列出 B11315027 Ben Lee；查 `CS3009301`（不是他教的）會被拒絕 |
| 教師聊天：`Give B11315027 an A in CS3026701` | 成績存成 A，網頁名單同步更新 |
| B11315027 加選 CS3008701 | 被擋：16 + 3 > 18 |
| M11402005 加選 CS3009301 | 被擋：碩士生只能修研究所課 |
| `admin` 登入 → Sections → CS3009301 → Cancel section（填原因） | Ben 被退選，`email_outbox` 多一筆 `CANCELLED`；學生搜尋不到這班；操作紀錄有一筆 |
| `admin` → Sections → 編輯 CS3009301，把時間改到 W9 | 跳出「Ben 會和 CS3003301 衝堂」的確認；按 Save anyway 後 Ben 收到 `CHANGED` 信 |
| `admin` → Add / drop period 改成明天開放 → 用 B11202012 登入 | 顯示「Course registration is not open yet」、開放時間與倒數；按 Browse 可以看課但不能加退選 |
| `admin` → Accounts → 停用 B11202012 | Amy 立刻被登出，之後無法登入；重新啟用後恢復 |

查看寄信紀錄：在 pgAdmin 打開 `course_reg` → `email_outbox` 表（右鍵 → View/Edit Data → All Rows），或在終端機執行

```bash
psql -U postgres -d course_reg -c "SELECT event_id, event_type, section_id, status, attempts, error FROM email_outbox"
```

`status` 的意思：`PENDING` 排隊中（寄信程式沒開，或 `error` 欄有授權錯誤）· `SENT` 已寄出 · `FAILED` 重試 3 次仍失敗。
加退選只負責把信記進這張表，真正寄信的是視窗 C 的 `mail.notifier`，所以它沒開時信只會排隊，不會遺失。

## 常見問題

| 錯誤訊息 | 原因與解法 |
| --- | --- |
| `createdb: command not found` / `psql: command not found` | PostgreSQL 不在 PATH：`echo 'export PATH="$PATH:/c/Program Files/PostgreSQL/版本/bin"' >> ~/.bashrc && source ~/.bashrc` |
| `UnicodeDecodeError: 'cp950' codec` | 檔案裡有中文或全形符號。`requirements.txt`、`.sql`、`.env` 只用英文字元 |
| `password authentication failed` | `.env` 的資料庫密碼錯誤 |
| `ModuleNotFoundError` | 忘了啟動環境：`source .venv/Scripts/activate`（venv）或 `conda activate coursereg`（conda） |
| `'source' is not recognized as an internal or external command` | 你在 cmd 不是 Git Bash。用 conda 的話執行 `conda activate coursereg`（已顯示 `(coursereg)` 就不用）；用 venv 的話執行 `.venv\Scripts\activate` |
| 網頁 `ERR_CONNECTION_REFUSED` | 視窗 B 的 uvicorn 沒在跑 |
| 聊天 `The assistant is unavailable: cannot reach Ollama` | Ollama 沒開，或沒有 `ollama pull llama3.2:3b` |
| 聊天 `Server error (500)` | 看視窗 B 最下面的紅字 |
| notifier `Stopped: AUTH: mail/token.json not found` | 還沒執行 `python mail/authorize.py`，或 `credentials.json` 檔名不對 |
| `Missing ...\mail\credentials.json` | 檔名其實是 `credentials.json.json`（Windows 隱藏了副檔名）：`ren mail\credentials.json.json credentials.json`。新 clone 的資料夾沒有這個檔，要從 Google Cloud Console 重新下載 |
| `email_outbox` 一直是 `PENDING`、沒收到信 | 視窗 C 的 `python -m mail.notifier` 沒開；不想常開就在展示前執行 `python -m mail.notifier --once` 一次寄完。也檢查 `.env` 沒有填錯的 `MAIL_REDIRECT_TO` |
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
