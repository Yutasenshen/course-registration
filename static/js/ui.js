// ui.js — small DOM helpers shared by every page.
// All user-visible text is inserted as text nodes (never innerHTML) to avoid XSS.

// 星期名稱（索引 1 = 星期一）
const DAY_NAMES = ['', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const GRADES = ['A+', 'A', 'A-', 'B+', 'B', 'B-', 'C+', 'C', 'C-', 'D', 'F'];
const MAX_CREDITS = 18;
// 各角色登入後的頁面與顯示名稱
const HOME_PAGES = { student: 'student.html', instructor: 'instructor.html', admin: 'admin.html' };
const ROLE_NAMES = { student: 'Student', instructor: 'Instructor', admin: 'Administrator' };
// 台科大節次與上課時間（和資料庫 periods 表相同），課表時間軸用
const PERIODS = [
  ['0', '07:10', '08:00'], ['1', '08:10', '09:00'], ['2', '09:10', '10:00'], ['3', '10:20', '11:10'],
  ['4', '11:20', '12:10'], ['5', '12:20', '13:10'], ['6', '13:20', '14:10'], ['7', '14:20', '15:10'],
  ['8', '15:30', '16:20'], ['9', '16:30', '17:20'], ['10', '17:30', '18:20'], ['A', '18:25', '19:15'],
  ['B', '19:20', '20:10'], ['C', '20:15', '21:05'], ['D', '21:10', '22:00'],
];
const LEVEL_NAMES = { undergraduate: 'Undergraduate', graduate: 'Graduate', general: 'General education' };

// 建立 SVG 圖示（垂直三點、關閉），用 createElementNS 產生，不使用 innerHTML
function svgIcon(shapes) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('aria-hidden', 'true');
  for (const [tag, attrs] of shapes) {
    const node = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    svg.append(node);
  }
  return svg;
}
const ICONS = {
  more: () => svgIcon([3, 8, 13].map(cy => ['circle', { cx: 8, cy, r: 1.5, fill: 'currentColor' }])),
  close: () => svgIcon([['path', { d: 'M4 4l8 8M12 4l-8 8', stroke: 'currentColor', 'stroke-width': 1.6, 'stroke-linecap': 'round' }]]),
};

// 把浮動元素放在指定位置附近；超出視窗時改放到上方或往內移
function placeFloating(node, anchor, { gap = 8, alignRight = false } = {}) {
  const w = node.offsetWidth, h = node.offsetHeight;
  let left = alignRight ? anchor.right - w : anchor.left;
  let top = anchor.bottom + gap;
  if (top + h > window.innerHeight - 12) top = Math.max(12, anchor.top - gap - h);
  left = Math.min(Math.max(12, left), window.innerWidth - w - 12);
  node.style.left = left + 'px';
  node.style.top = top + 'px';
}

/** el('div', {class: 'x', onclick: fn}, 'text', childNode, ...) */
// 建立 DOM 元素：設定屬性、事件與子元素
function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === false || value == null) continue;
    if (key === 'class') node.className = value;
    else if (key === 'style' && typeof value === 'object') Object.assign(node.style, value);
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    // 文字一律以 text node 加入，不使用 innerHTML，避免 XSS
    node.append(child); // strings become text nodes
  }
  return node;
}

/** One class period in NTUST notation: weekday letter (M T W R F S U) + period, e.g. W6 = Wed 13:20–14:10. */
function formatMeeting(m) {
  return `${m.code} (${DAY_NAMES[m.day]} ${m.start}–${m.end})${m.room ? ' · ' + m.room : ''}`;
}
/** [W6 TR-512, W7 TR-512, R3 IB-501] -> 'W6,W7 · TR-512; R3 · IB-501' */
// 把上課時段整理成「W6,W7 · TR-313」的格式
function formatMeetings(meetings) {
  const groups = [];
  for (const m of meetings || []) {
    const last = groups[groups.length - 1];
    if (last && last.room === m.room) last.codes.push(m.code);
    else groups.push({ codes: [m.code], room: m.room });
  }
  return groups.map(g => g.codes.join(',') + (g.room ? ' · ' + g.room : '')).join('; ');
}

/** A stable pastel colour per course, used by the timetable. */
// 表格用的上課時段：每一段（同教室的節次）不在中間換行，例如「M2,M3,M4 · RB-509」
function meetingsCell(meetings) {
  return formatMeetings(meetings).split('; ').flatMap((g, i) => [i ? '; ' : null, el('span', { class: 'nowrap' }, g)]);
}

// 時間顯示成台北時間，例如 Tue, 2027/01/05 09:00
function formatDateTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: 'Asia/Taipei', weekday: 'short', year: 'numeric',
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).formatToParts(d);
  const p = Object.fromEntries(parts.map(x => [x.type, x.value]));
  return `${p.weekday}, ${p.year}/${p.month}/${p.day} ${p.hour === '24' ? '00' : p.hour}:${p.minute}`;
}

// 依課號算出固定的顏色，同一門課在課表上顏色一致
function courseColor(courseId) {
  const hues = [217, 152, 32, 280, 350, 190, 95, 260];
  let h = 0;
  for (const ch of courseId) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  const hue = hues[h % hues.length];
  return { bg: `hsl(${hue} 70% 94%)`, border: `hsl(${hue} 55% 48%)`, text: `hsl(${hue} 45% 25%)` };
}

/* ---------- Toast ---------- */
// 右下角提示訊息，4 秒後消失
function toast(message, type = '') {
  let root = document.getElementById('toast-root');
  if (!root) { root = el('div', { id: 'toast-root' }); document.body.append(root); }
  const t = el('div', { class: 'toast ' + type, role: 'status' }, message);
  root.append(t);
  setTimeout(() => t.remove(), 4000);
}

/* ---------- Confirm dialog (instead of window.confirm) ---------- */
// 確認對話框，回傳 Promise：按確定為 true、取消為 false
function confirmDialog(message, okLabel = 'Confirm') {
  return new Promise(resolve => {
    const dlg = el('dialog', { class: 'confirm' },
      el('p', { style: { margin: 0 } }, message),
      el('div', { class: 'actions' },
        el('button', { class: 'btn', onclick: () => close(false) }, 'Cancel'),
        el('button', { class: 'btn btn-primary', onclick: () => close(true) }, okLabel)));
    function close(result) { dlg.close(); dlg.remove(); resolve(result); }
    dlg.addEventListener('cancel', () => close(false));
    document.body.append(dlg);
    dlg.showModal();
  });
}

/* ---------- Header (name, role, logout, mock badge) ---------- */
// 頁首：讀取登入者資料；角色不符時導向正確頁面，並綁定登出按鈕
async function initHeader(expectedRole) {
  const me = await api('GET', '/api/me');
  if (expectedRole && me.role !== expectedRole) {
    location.href = HOME_PAGES[me.role] || 'index.html';
    return null;
  }
  sessionMe = { role: me.role, name: me.name };
  document.getElementById('user-name').textContent = me.name;
  document.getElementById('user-role').textContent = ROLE_NAMES[me.role] || me.role;
  if (USE_MOCK) document.getElementById('mock-badge').classList.remove('hidden');
  document.getElementById('logout-btn').addEventListener('click', async () => {
    await api('POST', '/api/logout').catch(() => {});
    location.href = 'index.html';
  });
  return me;
}

/* ---------- 登入狀態檢查與錯誤提示 ---------- */
// 同一個瀏覽器的所有分頁共用一個登入 cookie：在別的分頁換了帳號，這個分頁的請求就會變成新帳號的身分。
// 回到這個分頁時檢查一次目前登入的是誰，跟頁面載入時不同就提示並跳到新帳號的首頁。
let sessionMe = null;     // initHeader 載入時的登入者
let checkingSession = false;
async function checkSession() {
  if (!sessionMe || checkingSession || USE_MOCK) return;
  checkingSession = true;
  try {
    const me = await api('GET', '/api/me', null, { noRedirect: true });
    if (me.role !== sessionMe.role || me.name !== sessionMe.name) {
      sessionMe = null;
      toast('You signed in with another account in another tab. Switching to that account…', 'error');
      setTimeout(() => { location.href = HOME_PAGES[me.role] || 'index.html'; }, 1800);
    }
  } catch (err) {
    if (err.status === 401) {
      sessionMe = null;
      toast('You have been signed out. Please sign in again.', 'error');
      setTimeout(() => { location.href = 'index.html'; }, 1800);
    }
  } finally {
    checkingSession = false;
  }
}
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') checkSession(); });
window.addEventListener('focus', checkSession);

// 顯示 API 錯誤；被拒絕（403）時順便檢查是不是在別的分頁換了帳號
function showError(err) {
  toast(errorMessage(err), 'error');
  if (err && err.status === 403) checkSession();
}

// 沒有被 try/catch 接住的 API 錯誤（例如查詢失敗）也一定要提示，不能看起來像「沒反應」
window.addEventListener('unhandledrejection', e => {
  const err = e.reason;
  if (!(err instanceof ApiError)) return;
  e.preventDefault();
  if (err.status === 401) return; // api() 已經導回登入頁
  showError(err);
});
