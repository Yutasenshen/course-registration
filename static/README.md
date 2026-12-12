# Frontend (HTML / CSS / JavaScript)

## 怎麼打開

有兩種打開方式，`js/api.js` 會自動判斷：

- **不開後端**：在檔案總管雙擊 `index.html` → **Mock mode（模擬模式）**，資料是假的，存在瀏覽器分頁裡（關掉分頁就重置）。
- **開後端**：`uvicorn app.main:app --reload` 後打開 `http://localhost:8000/` → 連真正的 FastAPI + PostgreSQL。

測試帳號（密碼都是 `demo`；Mock mode 只有前兩位學生和兩位教師，資料是 `db/seed.sql` 的一小部分）：

| 帳號 | 角色 | 用途 |
| --- | --- | --- |
| B11202012 | 學生 Amy（電子系大四，學號雙號） | 0 學分，適合測加選、衝堂 |
| B11315027 | 學生 Ben（資工系大三，學號單號） | 已選 16 學分，再加 3 學分會被 18 學分上限擋下 |
| T0192 | 教師 Yu-Chi Lai | CS3026701、CS3901701（Ben 有修） |
| T0141 | 教師 Shin-Ming Cheng | CS3009301（Ben 有修） |

可以測的情境：
- 衝堂：CS3009301（M6,M7,T8）和 ET4209701（T8,W3,W4）都在 T8
- 下一節不算衝堂：CS3009301 之後加 ET4803301（M8,M9,M10）
- 權限：T0192 在聊天問 CS3009301 的名單會被拒絕
- 學號規則（只有接後端才會檢查）：Amy 加 ET161A001（限學號單號）、CS5017701（研究所課，只開放資工大四）會被擋

上課時間用台科大節次：星期代號 M T W R F S U（一到日）＋節次 0–10、A–D，例如 `W6` = 週三第 6 節 13:20–14:10。

聊天機器人在 Mock mode 只是關鍵字規則，不是 LLM；接上後端後才會由 LangGraph + Llama 3.2 3B 回答。

## 檔案

| 檔案 | 內容 |
| --- | --- |
| `index.html` | 登入頁（左邊 3D 場景：老虎＋鴨子、後方大字 NTUST、環繞文字；右邊登入卡片） |
| `student.html` | 學生：週課表、已選課程、搜尋加選、聊天 |
| `instructor.html` | 教師：我的課程、修課名單、登錄成績、聊天 |
| `admin.html` | 管理者：選課總覽、班級管理（開課 / 編輯 / 取消）、加退選開放時段、代學生加退選、帳號、操作紀錄（沒有聊天機器人；Mock mode 不支援） |
| `css/style.css` | 全部樣式 |
| `js/api.js` | `api()` 呼叫後端、錯誤訊息；`USE_MOCK` 自動切換 |
| `js/ui.js` | DOM 小工具、toast、確認視窗、header |
| `js/chat.js` | 聊天視窗（兩個頁面共用） |
| `js/student.js` / `js/instructor.js` / `js/admin.js` | 各頁面邏輯（學生頁在加退選未開放時顯示開放時間與倒數） |
| `js/login-scene.js` | 登入頁 3D 場景：疊出老虎＋鴨子的厚度、排好環繞文字 |
| `img/mascot*.png` | 登入頁的老虎＋鴨子圖（正面、側邊厚度、墊底剪影） |
| `js/mock.js` | 假後端：同樣的 API 路徑、JSON 格式、錯誤碼與基本選課規則（不含學號、系所規則） |

## 前後端的約定

後端回傳的 JSON 欄位要跟 `mock.js` 一致（例如 `/api/enrollments` 回 `{term, total_credits, max_credits, sections:[…]}`，
每個 section 有 `section_id, course_id, title, credits, instructor, time, meetings:[{code,day,period,start,end,room}], enrolled, capacity`，
`code` 是節次（`W6`），`day` 是 1–7（週一 = 1），`start` / `end` 是該節的時間）。
錯誤用 HTTP 409 + `{"detail": {"code": "CREDIT_LIMIT", ...}}`，前端會自動顯示對應訊息。

搜尋：`/api/courses?q=&dept=&area=`，`dept` 是系所代碼（ET、CS、ME、MI、DT）或 `GEN`（全部通識），`area` 是通識向度 A–F。
下拉選單的選項來自 `/api/course-filters`：`{departments:[{code,name,sections}], general:{code:"GEN",...}, areas:[{area,name,sections}]}`。
通識課的 section 多一個 `ge_area` 欄位，表格裡顯示成 `GE C` 標籤。
