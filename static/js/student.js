// student.js — search, add, drop, weekly timetable and credit meter.

const DAY_START = 8;   // timetable starts at 08:00 (period 1 is 08:10)
const DAY_END = 18;    // and ends at 18:00, or later when a class meets in the evening (periods A-D)
let enrolledIds = new Set();
let lastQuery = '';
// 加退選開放時段：regOpen 為 false 時只能瀏覽，加選與退選按鈕停用
let period = null;
let regOpen = true;
let clockOffset = 0;   // 伺服器時間 - 瀏覽器時間，倒數用伺服器的時間
// 搜尋結果的換頁狀態：全部結果、目前頁數、每頁筆數（預設 20）
let allResults = [];
let page = 1;
let pageSize = 20;

// 把 HH:MM 轉成分鐘數，方便計算課表區塊位置
function toMinutes(hhmm) {
  const [h, m] = hhmm.split(':').map(Number);
  return h * 60 + m;
}

/* ---------- credit meter in the header ---------- */
// 更新右上角學分條：已選學分 / 18
function renderCredits(total) {
  const meter = document.getElementById('credit-meter');
  meter.querySelector('.label').textContent = `${total} / ${MAX_CREDITS} credits`;
  meter.querySelector('.fill').style.width = Math.min(100, total / MAX_CREDITS * 100) + '%';
  meter.classList.toggle('full', total >= MAX_CREDITS);
  // 剛好 18 學分時在數字旁顯示「Max reached」
  meter.querySelector('.max-tag').classList.toggle('hidden', total < MAX_CREDITS);
  // 頁首大標題下方的一句話：目前學分與還能選幾學分
  const sub = document.getElementById('hero-sub');
  if (sub) {
    sub.textContent = total >= MAX_CREDITS ? `You have ${total} of ${MAX_CREDITS} credits. Your schedule is full.`
      : `You have ${total} of ${MAX_CREDITS} credits, so ${MAX_CREDITS - total} more fit. Find courses below or ask the assistant.`;
  }
}

// 依台北時間的問候語
function greeting() {
  const h = Number(new Intl.DateTimeFormat('en-US', { timeZone: 'Asia/Taipei', hour: 'numeric', hour12: false }).format(new Date())) % 24;
  return h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
}

/* ---------- weekly timetable ---------- */
/** Consecutive periods of one section on one day in the same room -> one block (W6,W7,W8 -> W6-8). */
// 同一天、同一教室的連續節次合併成一個區塊
function blocksOf(meetings) {
  const blocks = [];
  for (const m of meetings) {
    const last = blocks[blocks.length - 1];
    if (last && last.day === m.day && last.room === m.room && toMinutes(m.start) - toMinutes(last.end) <= 20) {
      last.end = m.end;
      last.codes.push(m.code);
    } else {
      blocks.push({ ...m, codes: [m.code] });
    }
  }
  return blocks;
}

// 畫出週課表：每天一欄，依上課時間計算區塊的位置與高度；時間軸標出台科大節次
function renderTimetable(sections) {
  const box = document.getElementById('timetable');
  box.replaceChildren();
  const hourH = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--hour-h'));
  const all = sections.flatMap(s => s.meetings);
  // 顯示範圍：預設 08:00–18:00，有更早或更晚的課就自動延伸
  const dayStart = Math.floor(Math.min(DAY_START * 60, ...all.map(m => toMinutes(m.start))) / 60) * 60;
  const dayEnd = Math.ceil(Math.max(DAY_END * 60, ...all.map(m => toMinutes(m.end))) / 60) * 60;
  const y = min => (min - dayStart) / 60 * hourH;   // 分鐘數 → 像素位置
  const days = all.some(m => m.day === 6) ? 6 : 5;
  box.style.gridTemplateColumns = `64px repeat(${days}, minmax(0, 1fr))`;

  box.append(el('div', { class: 'tt-head' }, 'Period'));
  for (let d = 1; d <= days; d++) box.append(el('div', { class: 'tt-head' }, `${DAY_NAMES[d]} (${'MTWRFSU'[d - 1]})`));

  // 時間軸：每一節的節次代號與開始時間，例如「6 13:20」
  const periods = PERIODS.filter(([, start, end]) => toMinutes(start) >= dayStart && toMinutes(end) <= dayEnd);
  const times = el('div', { class: 'tt-times', style: { height: y(dayEnd) + 'px' } });
  for (const [p, start] of periods) {
    times.append(el('div', { class: 'tt-period', style: { top: y(toMinutes(start)) + 'px' } }, el('b', {}, p), el('span', {}, start)));
  }
  box.append(times);

  for (let d = 1; d <= days; d++) {
    const col = el('div', { class: 'tt-day', style: { height: y(dayEnd) + 'px' } });
    // 每一節開始的位置畫一條淡色格線
    for (const [, start] of periods) col.append(el('div', { class: 'tt-line', style: { top: y(toMinutes(start)) + 'px' } }));
    for (const s of sections) {
      for (const b of blocksOf(s.meetings.filter(x => x.day === d))) {
        // 區塊的 top 由開始時間決定，高度由上課長度決定
        const top = y(toMinutes(b.start));
        const height = y(toMinutes(b.end)) - top;
        const c = courseColor(s.course_id);
        const label = b.codes.length > 1 ? `${b.codes[0]}-${b.codes[b.codes.length - 1].slice(1)}` : b.codes[0];
        col.append(el('div', {
          class: 'tt-block' + (height < 50 ? ' short' : ''),
          title: `${s.section_id} ${s.title}\n${b.codes.join(',')} (${b.start}–${b.end})${b.room ? ' · ' + b.room : ''}`,
          style: { top: top + 1 + 'px', height: height - 2 + 'px', background: c.bg, borderLeftColor: c.border, color: c.text },
        }, el('b', {}, s.title),
          el('span', { class: 'line' }, `${s.section_id} · ${label}`),
          b.room ? el('span', { class: 'line' }, b.room) : null));
      }
    }
    box.append(col);
  }
  // 還沒選課時，在課表中間顯示提示
  if (!sections.length) box.append(el('div', { class: 'tt-empty' }, el('div', {}, 'No courses yet. Search below or ask the assistant.')));
}

/* ---------- my enrollments ---------- */
// 讀取我的課表，更新學分條、週課表與已選課程表格
async function loadEnrollments() {
  const data = await api('GET', '/api/enrollments');
  enrolledIds = new Set(data.sections.map(s => s.section_id));
  renderCredits(data.total_credits);
  renderTimetable(data.sections);
  // 學期代碼 1151 顯示成 Term 115-1
  document.getElementById('term-label').textContent = data.term ? `Term ${data.term.slice(0, 3)}-${data.term.slice(3)}` : '';

  const tbody = document.getElementById('enrolled-body');
  tbody.replaceChildren();
  document.getElementById('enrolled-empty').classList.toggle('hidden', data.sections.length > 0);
  for (const s of data.sections) {
    tbody.append(el('tr', {},
      el('td', { class: 'code' }, s.section_id),
      el('td', {}, s.title),
      el('td', { class: 'num' }, s.credits),
      el('td', {}, meetingsCell(s.meetings)),
      el('td', {}, s.grade || '—'),
      el('td', { class: 'actions' }, el('button', {
        // 已有成績的課不能退選，按鈕停用
        class: 'btn btn-sm btn-danger', disabled: !!s.grade || !regOpen,
        title: regOpen ? null : closedText(),
        onclick: () => dropCourse(s),
      }, 'Drop'))));
  }
}

/* ---------- course search ---------- */
/* ---------- department / general education area menus ---------- */
let areaNames = {};
let deptNames = {};   // 系所代碼 → 系所名稱，課程資訊視窗使用

// 載入系所與通識向度下拉選單；選了通識才顯示向度選單
async function loadFilters() {
  const f = await api('GET', '/api/course-filters');
  const dept = document.getElementById('dept-select');
  for (const d of f.departments) deptNames[d.code] = d.name;
  for (const d of f.departments) dept.append(el('option', { value: d.code }, `${d.name} (${d.code})`));
  dept.append(el('option', { value: f.general.code }, `${f.general.name} (${f.general.sections})`));
  const area = document.getElementById('area-select');
  for (const a of f.areas) {
    areaNames[a.area] = a.name;
    area.append(el('option', { value: a.area }, `${a.area} - ${a.name} (${a.sections})`));
  }
  dept.addEventListener('change', () => {
    const general = dept.value === f.general.code;
    area.classList.toggle('hidden', !general);
    if (!general) area.value = '';
    searchCourses(document.getElementById('search-input').value.trim());
  });
  area.addEventListener('change', () => searchCourses(document.getElementById('search-input').value.trim()));
}

// 組出搜尋 API 的網址與查詢參數
function searchUrl(q) {
  const params = new URLSearchParams({ q });
  const dept = document.getElementById('dept-select').value;
  const area = document.getElementById('area-select').value;
  if (dept) params.set('dept', dept);
  if (area) params.set('area', area);
  return '/api/courses?' + params.toString();
}

function courseCell(s) {
  if (!s.ge_area) return el('td', {}, s.title);
  return el('td', {}, s.title, el('span', { class: 'ge-tag', title: areaNames[s.ge_area] || '' }, `GE ${s.ge_area}`));
}

// 搜尋課程：取得全部結果後交給 renderResults 依頁數顯示；keepPage 為 true 時停在原本那一頁
async function searchCourses(q, keepPage = false) {
  lastQuery = q;
  closeCourseInfo();
  hideHoverCard();
  allResults = await api('GET', searchUrl(q));
  if (!keepPage) page = 1;
  renderResults();
}

// 顯示目前這一頁的課程列，並更新下方的換頁列
function renderResults() {
  const tbody = document.getElementById('results-body');
  tbody.replaceChildren();
  document.getElementById('results-empty').classList.toggle('hidden', allResults.length > 0);
  const pages = Math.max(1, Math.ceil(allResults.length / pageSize));
  page = Math.min(Math.max(1, page), pages);
  const from = (page - 1) * pageSize;
  const rows = allResults.slice(from, from + pageSize);
  for (const s of rows) {
    // 已選或額滿的班級，加選按鈕停用
    const isMine = enrolledIds.has(s.section_id);
    const isFull = s.enrolled >= s.capacity;
    if (s.department_name) deptNames[s.department] = s.department_name;
    // 已選顯示「✓ Added」、額滿顯示「Full」，其餘是外框樣式的 Add 按鈕
    const action = isMine ? el('span', { class: 'status-tag ok' }, '✓ Added')
      : isFull ? el('span', { class: 'status-tag full' }, 'Full')
      : !regOpen ? el('button', { class: 'btn btn-sm btn-outline', disabled: true, title: closedText() }, 'Add')
      : el('button', { class: 'btn btn-sm btn-outline', onclick: (e) => addCourse(s, e.currentTarget) }, 'Add');
    const row = el('tr', {},
      el('td', { class: 'code' }, s.section_id),
      courseCell(s),
      el('td', { class: 'num' }, s.credits),
      el('td', {}, meetingsCell(s.meetings)),
      el('td', {}, s.instructor),
      // 名額欄：數字、細進度條，旁邊是開啟課程資訊的垂直三點按鈕
      el('td', {}, el('div', { class: 'seats' }, seatMeter(s), el('button', {
        type: 'button', class: 'icon-btn', 'aria-label': `Details of ${s.section_id}`, 'aria-haspopup': 'dialog',
        title: 'Course details', onclick: (e) => { e.stopPropagation(); toggleCourseInfo(s, e.currentTarget); },
      }, ICONS.more()))),
      el('td', { class: 'actions' }, action));
    attachHoverCard(row, s);
    tbody.append(row);
  }
  // 換頁列：顯示第幾筆到第幾筆、共幾筆，以及目前頁數
  document.getElementById('pager').classList.toggle('hidden', allResults.length === 0);
  document.getElementById('pager-info').textContent = allResults.length
    ? `Showing ${from + 1}–${from + rows.length} of ${allResults.length} sections` : '';
  document.getElementById('page-label').textContent = `Page ${page} of ${pages}`;
  document.getElementById('page-prev').disabled = page <= 1;
  document.getElementById('page-next').disabled = page >= pages;
}

// 換頁按鈕與每頁筆數選單；換頁後捲回表格頂端
function initPager() {
  const size = document.getElementById('page-size');
  try { const saved = Number(localStorage.getItem('pageSize')); if ([10, 20, 50, 100].includes(saved)) pageSize = saved; } catch (e) { /* storage unavailable */ }
  size.value = String(pageSize);
  const go = (p) => {
    page = p;
    renderResults();
    document.getElementById('results-body').closest('.card').scrollIntoView({ block: 'start', behavior: 'smooth' });
  };
  document.getElementById('page-prev').addEventListener('click', () => go(page - 1));
  document.getElementById('page-next').addEventListener('click', () => go(page + 1));
  size.addEventListener('change', () => {
    pageSize = Number(size.value);
    try { localStorage.setItem('pageSize', String(pageSize)); } catch (e) { /* storage unavailable */ }
    go(1);
  });
}

/* ---------- seats, eligibility, hover box and details popover ---------- */
// 名額：已選人數 / 上限，加上細進度條；八成以上變橘色，額滿變紅色
function seatMeter(s) {
  const ratio = s.capacity ? s.enrolled / s.capacity : 0;
  const cls = ratio >= 1 ? ' full' : ratio >= 0.8 ? ' busy' : '';
  return el('div', { class: 'seat-meter' + cls, title: `${Math.max(0, s.capacity - s.enrolled)} seats left` },
    el('div', { class: 'count' }, `${s.enrolled}/${s.capacity}`),
    el('div', { class: 'track' }, el('div', { style: { width: Math.min(100, ratio * 100) + '%' } })));
}

// 把備註文字依分隔符號拆成清單
function noteList(text, sep) {
  return el('ul', { class: 'notes' }, text.split(sep).map(t => t.trim()).filter(Boolean).map(t => el('li', {}, t)));
}

function deptLabel(code) {
  return deptNames[code] ? `${deptNames[code]} (${code})` : code;
}

// 可選學生：依課程層級、開放年級、系所限制與單雙號，整理成文字（規則和後端 eligibility() 相同）
function eligibilityLines(s) {
  const lines = [];
  if (s.level === 'graduate') {
    lines.push('Master students');
    if (s.open_year) {
      lines.push(`Bachelor students in year ${s.open_year} or above` + (s.open_own_dept ? ` of ${deptLabel(s.department)}` : ''));
    } else {
      lines.push('Not open to bachelor students');
    }
  } else {
    lines.push('Bachelor students, all years');
    lines.push('Not open to master students');
  }
  if (s.only_depts && s.only_depts.length) lines.push('Only students of ' + s.only_depts.map(deptLabel).join(', '));
  if (s.excluded_depts && s.excluded_depts.length) lines.push('Not open to ' + s.excluded_depts.map(deptLabel).join(', '));
  if (s.id_parity) lines.push(`${s.id_parity === 'odd' ? 'Odd' : 'Even'} student IDs only (last two digits)`);
  return lines;
}

// 滑鼠停在課程列上 0.3 秒後顯示灰色方框（可選學生），離開就消失，不需要按關閉
let hoverCard = null;
let hoverTimer = null;
function hideHoverCard() {
  clearTimeout(hoverTimer);
  if (hoverCard) { hoverCard.remove(); hoverCard = null; }
}
function attachHoverCard(row, s) {
  const show = (x, rowRect) => {
    hideHoverCard();
    if (document.querySelector('.popover')) return;   // 課程資訊視窗開著時不顯示
    hoverCard = el('div', { class: 'hover-card', role: 'tooltip' },
      el('div', { class: 'hc-title' }, `Who can take ${s.section_id}`),
      el('ul', {}, eligibilityLines(s).map(t => el('li', {}, t))));
    document.body.append(hoverCard);
    placeFloating(hoverCard, { left: x - 20, right: x, top: rowRect.top, bottom: rowRect.bottom }, { gap: 6 });
  };
  row.addEventListener('mouseenter', (e) => {
    clearTimeout(hoverTimer);
    const x = e.clientX;
    hoverTimer = setTimeout(() => show(x, row.getBoundingClientRect()), 300);
  });
  row.addEventListener('mouseleave', hideHoverCard);
}

// 點三點按鈕：開啟或關閉課程資訊視窗；按 X、Esc 或點視窗外面都會關閉
let openInfo = null;
function closeCourseInfo() {
  if (!openInfo) return;
  openInfo.node.remove();
  openInfo.button.setAttribute('aria-expanded', 'false');
  document.removeEventListener('mousedown', openInfo.onOutside);
  document.removeEventListener('keydown', openInfo.onKey);
  window.removeEventListener('scroll', openInfo.onMove, true);
  window.removeEventListener('resize', openInfo.onMove);
  openInfo = null;
}

function toggleCourseInfo(s, button) {
  const same = openInfo && openInfo.button === button;
  closeCourseInfo();
  hideHoverCard();
  if (same) return;

  const row = (k, ...v) => el('div', { class: 'pop-row' }, el('div', { class: 'k' }, k), el('div', {}, ...v));
  const level = LEVEL_NAMES[s.level] || s.level;
  const node = el('div', { class: 'popover', role: 'dialog', 'aria-label': `${s.section_id} details` },
    el('div', { class: 'pop-head' },
      el('div', { class: 'pop-title' },
        el('div', { class: 'code' }, s.section_id),
        el('h3', {}, s.title),
        el('div', { class: 'pop-tags' },
          el('span', { class: 'pop-tag accent' }, `${s.credits} credits`),
          el('span', { class: 'pop-tag' }, s.ge_area ? `${level} · ${s.ge_area} ${areaNames[s.ge_area] || ''}` : level),
          el('span', { class: 'pop-tag' }, s.required ? 'Required' : 'Elective'))),
      el('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Close', onclick: closeCourseInfo }, ICONS.close())),
    el('div', { class: 'pop-body' },
      row('Department', deptLabel(s.department)),
      row('Instructor', s.instructor || 'TBA'),
      // 上課時間：連續節次合併，列出星期、時間、節次與教室
      row('Schedule', ...(s.meetings.length ? blocksOf(s.meetings).map(b => el('div', { class: 'slot' },
        `${DAY_NAMES[b.day]} ${b.start}–${b.end} · `, el('span', { class: 'code' }, b.codes.join(',')),
        b.room ? ` · ${b.room}` : '')) : ['TBA'])),
      row('Seats', seatMeter(s), el('div', { class: 'muted', style: { fontSize: '12px', marginTop: '2px' } },
        `${Math.max(0, s.capacity - s.enrolled)} of ${s.capacity} seats left`)),
      row('Who can take', el('ul', {}, eligibilityLines(s).map(t => el('li', {}, t)))),
      // 課表 Excel 的備註：英文 Notes 與中文原始備註，各自拆成條列；兩種都沒有時顯示 —
      s.notes ? row('Notes', noteList(s.notes, ' / ')) : null,
      s.notes_zh ? row('備註', noteList(s.notes_zh, '／')) : null,
      s.notes || s.notes_zh ? null : row('Notes', '—')));

  document.body.append(node);
  const place = () => placeFloating(node, button.getBoundingClientRect(), { gap: 6, alignRight: true });
  place();
  button.setAttribute('aria-expanded', 'true');
  openInfo = {
    node, button,
    onOutside: (e) => { if (!node.contains(e.target) && !button.contains(e.target)) closeCourseInfo(); },
    onKey: (e) => { if (e.key === 'Escape') closeCourseInfo(); },
    // 捲動時跟著按鈕移動；按鈕離開畫面就關閉
    onMove: () => {
      const r = button.getBoundingClientRect();
      if (!button.isConnected || r.bottom < 0 || r.top > window.innerHeight) closeCourseInfo(); else place();
    },
  };
  document.addEventListener('mousedown', openInfo.onOutside);
  document.addEventListener('keydown', openInfo.onKey);
  window.addEventListener('scroll', openInfo.onMove, true);
  window.addEventListener('resize', openInfo.onMove);
}

// 加選、退選或聊天操作後，重新整理課表與搜尋結果
async function refreshAll() {
  await loadEnrollments();
  await searchCourses(lastQuery, true);
}

/* ---------- add / drop ---------- */
// 網頁加選：呼叫 POST /api/enrollments，失敗時顯示錯誤原因
async function addCourse(s, btn) {
  btn.disabled = true;
  try {
    const res = await api('POST', '/api/enrollments', { section_id: s.section_id });
    toast(`Added ${res.section_id} ${s.title}. You now have ${res.total_credits} credits. A confirmation email will be sent.`, 'ok');
    await refreshAll();
  } catch (err) {
    toast(errorMessage(err), 'error');
    btn.disabled = false;
  }
}

// 網頁退選：先跳出確認視窗，再呼叫 DELETE /api/enrollments/{班號}
async function dropCourse(s) {
  const yes = await confirmDialog(`Drop ${s.section_id} ${s.title}?`, 'Drop');
  if (!yes) return;
  try {
    const res = await api('DELETE', '/api/enrollments/' + encodeURIComponent(s.section_id));
    toast(`Dropped ${s.section_id}. You now have ${res.total_credits} credits.`, 'ok');
    await refreshAll();
  } catch (err) {
    toast(errorMessage(err), 'error');
  }
}

/* ---------- start ---------- */
// 頁面啟動：確認是學生身分、初始化聊天面板、載入選單、課表與課程清單
/* ---------- add / drop period ---------- */
function closedText() {
  if (!period) return '';
  return period.state === 'not_open' ? `Add / drop opens on ${formatDateTime(period.opens_at)} (Taipei time)`
    : `Add / drop closed on ${formatDateTime(period.closes_at)} (Taipei time)`;
}

const CALENDAR_ICON = () => svgIcon([
  ['rect', { x: 2, y: 3, width: 12, height: 11, rx: 2, fill: 'none', stroke: 'currentColor', 'stroke-width': 1.4 }],
  ['path', { d: 'M2 6.5h12M5 1.5v3M11 1.5v3', stroke: 'currentColor', 'stroke-width': 1.4, 'stroke-linecap': 'round' }],
  ['circle', { cx: 8, cy: 10, r: 1.2, fill: 'currentColor' }]]);

// 尚未開放：顯示開放時間與倒數，時間到自動重新載入；已截止：顯示截止時間
function showGate() {
  const notOpen = period.state === 'not_open';
  document.getElementById('gate-card').classList.toggle('closed', !notOpen);
  document.getElementById('gate-icon').replaceChildren(CALENDAR_ICON());
  document.getElementById('gate-kicker').textContent = `Term ${period.term.slice(0, 3)}-${period.term.slice(3)} · Course add / drop`;
  document.getElementById('gate-title').textContent = notOpen ? 'Course registration is not open yet' : 'Course registration has closed';
  document.getElementById('gate-label').textContent = notOpen ? 'Opens on' : 'Closed on';
  document.getElementById('gate-time').textContent = formatDateTime(notOpen ? period.opens_at : period.closes_at);
  document.getElementById('gate-sub').textContent = notOpen
    ? `Add / drop stays open until ${formatDateTime(period.closes_at)}. Until then you can browse courses and plan your schedule.`
    : `Add / drop was open from ${formatDateTime(period.opens_at)}. Please contact the registrar office for changes.`;
  const box = document.getElementById('gate-countdown');
  box.classList.toggle('hidden', !notOpen);
  if (notOpen) {
    const target = new Date(period.opens_at).getTime();
    const tick = () => {
      const left = Math.max(0, target - (Date.now() + clockOffset));
      if (left === 0) { location.reload(); return; }
      const s = Math.floor(left / 1000);
      const parts = [[Math.floor(s / 86400), 'days'], [Math.floor(s / 3600) % 24, 'hours'], [Math.floor(s / 60) % 60, 'minutes'], [s % 60, 'seconds']];
      box.replaceChildren(...parts.map(([n, unit]) => el('div', {}, el('b', {}, String(n).padStart(2, '0')), el('span', {}, unit))));
    };
    tick();
    setInterval(tick, 1000);
  }
  document.getElementById('period-gate').classList.remove('hidden');
  document.querySelector('.layout').classList.add('hidden');
  document.getElementById('view-only-bar').classList.add('hidden');
}

// 「瀏覽課程」：回到選課頁，但只能瀏覽；上方提示列寫出開放或截止時間
function browseOnly() {
  document.getElementById('period-gate').classList.add('hidden');
  document.querySelector('.layout').classList.remove('hidden');
  const bar = document.getElementById('view-only-bar');
  bar.replaceChildren(el('b', {}, 'View only.'), ` ${closedText()}.`,
    el('button', { class: 'btn btn-sm', type: 'button', onclick: showGate }, 'Back to notice'));
  bar.classList.remove('hidden');
}

(async function main() {
  const me = await initHeader('student');
  if (!me) return;

  // 先確認加退選是否開放：沒有開放就先顯示開放時間的頁面
  period = await api('GET', '/api/registration-period').catch(() => ({ state: 'always' }));
  regOpen = period.state === 'open' || period.state === 'always';
  if (period.now) clockOffset = new Date(period.now).getTime() - Date.now();
  document.getElementById('gate-browse').addEventListener('click', browseOnly);
  // 頁首大標題：問候、學期與加退選狀態
  document.getElementById('hero-title').textContent = `${greeting()}, ${me.name.split(' ')[0]}.`;
  const term = period.term ? `Term ${period.term.slice(0, 3)}-${period.term.slice(3)}` : 'This term';
  document.getElementById('hero-kicker').textContent = period.state === 'open'
    ? `${term} · Add / drop open until ${formatDateTime(period.closes_at)}`
    : period.state === 'always' ? term : `${term} · ${closedText()}`;
  if (!regOpen) showGate();

  document.getElementById('search-form').addEventListener('submit', (e) => {
    e.preventDefault();
    searchCourses(document.getElementById('search-input').value.trim());
  });

  initChat({
    greeting: `Hi ${me.name}! I can add or drop courses for you. Please write in English.`,
    examples: ['Add Operating Systems', 'What can I still take?', 'Auto select courses to 18 credits', 'Show my schedule'],
    // 聊天機器人回覆後也重新整理畫面，讓聊天加選的結果立刻出現在課表
    onReply: refreshAll,
  });

  initPager();
  await loadFilters();
  await loadEnrollments();
  await searchCourses('');
})().catch(err => toast(errorMessage(err), 'error'));
