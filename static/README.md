# Frontend (HTML / CSS / JavaScript)

## 怎麼打開

不需要後端：直接在檔案總管雙擊 `index.html`，用 Chrome 或 Edge 打開。
目前是 **Mock mode（模擬模式）**，資料是假的，存在瀏覽器分頁裡（關掉分頁就重置）。

測試帳號（密碼都是 `demo`）：

| 帳號 | 角色 | 用途 |
| --- | --- | --- |
| student1 | 學生 Amy | 已選 3 學分，適合測加選 |
| student2 | 學生 Ben | 已選 16 學分，再加 3 學分會被 18 學分上限擋下 |
| teacher1 | 教師 Dr. Lin | DB101、WEB110、CS210、CN220、SE230 |
| teacher2 | 教師 Dr. Chen | AI201、CS102、MA101、NLP301、ST150 |

可以測的情境：
- 衝堂：DB101-A（週一 09–12）和 AI201-A（週一 10–12）
- 相鄰不算衝堂：DB101-A 之後加 WEB110-A（週一 12–15）
- 額滿：NLP301-A
- 權限：teacher1 在聊天問 AI201-A 的名單會被拒絕

聊天機器人在 Mock mode 只是關鍵字規則，不是 LLM；接上後端後才會由 LangGraph + Llama 3.2 3B 回答。

## 檔案

| 檔案 | 內容 |
| --- | --- |
| `index.html` | 登入頁 |
| `student.html` | 學生：週課表、已選課程、搜尋加選、聊天 |
| `instructor.html` | 教師：我的課程、修課名單、登錄成績、聊天 |
| `css/style.css` | 全部樣式 |
| `js/api.js` | `api()` 呼叫後端、錯誤訊息；**`USE_MOCK` 開關在這裡** |
| `js/ui.js` | DOM 小工具、toast、確認視窗、header |
| `js/chat.js` | 聊天視窗（兩個頁面共用） |
| `js/student.js` / `js/instructor.js` | 各頁面邏輯 |
| `js/mock.js` | 假後端：同樣的 API 路徑、JSON 格式、錯誤碼與選課規則 |

## 接上真正的後端

1. 後端照 spec 第 9 節實作同樣的 API，並用 FastAPI 提供這個資料夾：
   ```python
   app.mount("/", StaticFiles(directory="static", html=True), name="static")
   ```
2. 把 `js/api.js` 的 `USE_MOCK` 改成 `false`。
3. 打開 `http://localhost:8000/`。

後端回傳的 JSON 欄位要跟 `mock.js` 一致（例如 `/api/enrollments` 回 `{term, total_credits, max_credits, sections:[…]}`，
每個 section 有 `section_id, course_id, title, credits, instructor, meetings:[{day,start,end,room}], enrolled, capacity`）。
錯誤用 HTTP 409 + `{"detail": {"code": "CREDIT_LIMIT", ...}}`，前端會自動顯示對應訊息。
