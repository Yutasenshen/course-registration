// Administrator page: overview, sections (new course / section, edit, cancel, reopen), add / drop period,
// add / drop for a student, accounts, activity log. Every rule is checked again by the server.
let L = null;                     // lookups: departments, instructors, periods, ge_areas, courses, term
let me = null;
const PAGE = 20;
const DAY_OPTIONS = [['M', 'Mon'], ['T', 'Tue'], ['W', 'Wed'], ['R', 'Thu'], ['F', 'Fri'], ['S', 'Sat']];
const ACTION_NAMES = {
  create_course: 'New course', create_section: 'New section', update_section: 'Edit section',
  cancel_section: 'Cancel section', reopen_section: 'Reopen section', set_period: 'Add / drop period',
  add_for_student: 'Add for student', drop_for_student: 'Drop for student', reset_password: 'Reset password',
  enable_account: 'Enable account', disable_account: 'Disable account',
};

/* ---------- small helpers ---------- */
// 換頁列：顯示第幾筆到第幾筆，以及上一頁／下一頁
function renderPager(box, total, page, onPage) {
  box.replaceChildren();
  if (!total) return;
  const pages = Math.max(1, Math.ceil(total / PAGE));
  const from = (page - 1) * PAGE;
  box.append(
    el('span', { class: 'muted' }, `Showing ${from + 1}–${Math.min(total, from + PAGE)} of ${total}`),
    el('div', { class: 'pager-controls' },
      el('button', { class: 'btn btn-sm', type: 'button', disabled: page <= 1, onclick: () => onPage(page - 1) }, '‹ Prev'),
      el('span', { class: 'page-label' }, `Page ${page} of ${pages}`),
      el('button', { class: 'btn btn-sm', type: 'button', disabled: page >= pages, onclick: () => onPage(page + 1) }, 'Next ›')));
}

function statusTag(status) {
  return status === 'open' ? el('span', { class: 'status-tag ok' }, 'Open') : el('span', { class: 'status-tag full' }, 'Cancelled');
}

function seats(s) {
  const ratio = s.capacity ? s.enrolled / s.capacity : 0;
  return el('div', { class: 'seat-meter' + (ratio >= 1 ? ' full' : ratio >= 0.8 ? ' busy' : '') },
    el('div', { class: 'count' }, `${s.enrolled}/${s.capacity}`),
    el('div', { class: 'track' }, el('div', { style: { width: Math.min(100, ratio * 100) + '%' } })));
}

// datetime-local 的值（台北時間）轉成 ISO 字串，例如 2027-01-05T09:00:00+08:00
function toTaipeiIso(local) { return `${local}:00+08:00`; }

// ISO 時間轉成 datetime-local 輸入框用的台北時間，例如 2027-01-05T09:00
function toLocalInput(iso) {
  const t = new Date(new Date(iso).getTime() + 8 * 3600 * 1000);
  return t.toISOString().slice(0, 16);
}

function periodText(p) {
  if (!p || p.state === 'always') return 'Add / drop: no period set (always open)';
  const label = { not_open: 'Not open yet', open: 'Open now', closed: 'Closed' }[p.state];
  return `${label} · ${formatDateTime(p.opens_at)} – ${formatDateTime(p.closes_at)}`;
}

function periodPill(p) {
  const pill = document.getElementById('period-pill');
  pill.textContent = p.state === 'open' ? 'Add / drop open' : p.state === 'not_open' ? 'Add / drop not open yet'
    : p.state === 'closed' ? 'Add / drop closed' : 'Add / drop always open';
  pill.className = 'period-pill ' + p.state;
  pill.title = periodText(p);
}

// 對話框：標題、內容、底部按鈕；回傳 close 函式
function sheet(title, body, footer, { wide = false } = {}) {
  const dlg = el('dialog', { class: 'sheet' + (wide ? ' wide' : '') },
    el('div', { class: 'sheet-head' }, el('h3', {}, title),
      el('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Close', onclick: () => close() }, ICONS.close())),
    el('div', { class: 'sheet-body' }, body),
    el('div', { class: 'sheet-foot' }, footer));
  function close() { dlg.close(); dlg.remove(); }
  dlg.addEventListener('cancel', (e) => { e.preventDefault(); close(); });
  document.body.append(dlg);
  dlg.showModal();
  return close;
}

/* ---------- tabs ---------- */
// 分頁切換：網址的 #sections 等記住目前分頁，重新整理後停在同一頁
const LOADERS = {};
function showTab(name) {
  if (!LOADERS[name]) name = 'overview';
  for (const b of document.querySelectorAll('.tab')) b.setAttribute('aria-selected', String(b.dataset.tab === name));
  for (const p of document.querySelectorAll('.tab-panel')) p.classList.toggle('hidden', p.id !== 'tab-' + name);
  history.replaceState(null, '', '#' + name);
  LOADERS[name]();
}

/* ---------- overview ---------- */
LOADERS.overview = async function () {
  const o = await api('GET', '/api/admin/overview');
  periodPill(o.period);
  const tile = (label, value, sub, cls = '') => el('div', { class: 'stat ' + cls },
    el('div', { class: 'stat-label' }, label), el('div', { class: 'stat-value' }, String(value)),
    sub ? el('div', { class: 'stat-sub' }, sub) : null);
  const p = o.period;
  const state = { open: 'Open', not_open: 'Not open yet', closed: 'Closed', always: 'Always open' }[p.state];
  document.getElementById('stat-grid').replaceChildren(
    tile('Add / drop', state, p.opens_at ? `${formatDateTime(p.opens_at)} – ${formatDateTime(p.closes_at)}` : 'No period set',
      'period ' + p.state),
    tile('Open sections', o.sections_open, `${o.sections_cancelled} cancelled`),
    tile('Enrollments', o.enrollments, `${o.students_registered} of ${o.students} students registered`),
    tile('Full sections', o.full.length, 'no seats left'),
    tile('No students yet', o.sections_empty, 'open sections with 0 enrolled'));
  const fill = (id, list) => {
    const body = document.getElementById(id);
    body.replaceChildren(...list.map(s => el('tr', {}, el('td', { class: 'code' }, s.section_id), el('td', {}, s.title),
      el('td', {}, s.instructor), el('td', {}, seats(s)))));
    if (!list.length) body.append(el('tr', {}, el('td', { colspan: 4, class: 'empty' }, 'None')));
  };
  document.getElementById('full-count').textContent = `${o.full.length} sections`;
  fill('full-body', o.full);
  fill('busy-body', o.busiest);
};

/* ---------- sections ---------- */
let secRows = [];
let secPage = 1;
LOADERS.sections = async function () {
  const q = document.getElementById('sec-q').value.trim();
  const params = new URLSearchParams({ q, dept: document.getElementById('sec-dept').value,
    status: document.getElementById('sec-status').value });
  secRows = await api('GET', '/api/admin/sections?' + params);
  renderSections();
};

function renderSections() {
  const body = document.getElementById('sec-body');
  const pages = Math.max(1, Math.ceil(secRows.length / PAGE));
  secPage = Math.min(Math.max(1, secPage), pages);
  body.replaceChildren(...secRows.slice((secPage - 1) * PAGE, secPage * PAGE).map(s => el('tr', { class: s.status === 'open' ? '' : 'row-muted' },
    el('td', { class: 'code' }, s.section_id),
    el('td', {}, s.title, el('div', { class: 'muted small' }, `${s.credits} credits · ${LEVEL_NAMES[s.level] || s.level}`)),
    el('td', {}, meetingsCell(s.meetings)),
    el('td', {}, s.instructor),
    el('td', {}, seats(s)),
    el('td', {}, statusTag(s.status)),
    el('td', { class: 'actions' },
      el('button', { class: 'btn btn-sm', type: 'button', onclick: () => openEditor(s.section_id) }, 'Edit'),
      ' ',
      s.status === 'open'
        ? el('button', { class: 'btn btn-sm btn-danger', type: 'button', onclick: () => cancelSection(s) }, 'Cancel section')
        : el('button', { class: 'btn btn-sm btn-outline', type: 'button', onclick: () => reopenSection(s) }, 'Reopen')))));
  if (!secRows.length) body.append(el('tr', {}, el('td', { colspan: 7, class: 'empty' }, 'No sections match.')));
  renderPager(document.getElementById('sec-pager'), secRows.length, secPage, (p) => { secPage = p; renderSections(); });
}

// 取消開課：填寫原因，已選的學生會自動退選並收到通知信
function cancelSection(s) {
  const reason = el('textarea', { class: 'input textarea', rows: 3, maxlength: 300, placeholder: 'e.g. Instructor on leave this term' });
  const error = el('div', { class: 'form-error hidden' });
  const close = sheet(`Cancel ${s.section_id}?`, [
    el('p', { style: { marginTop: 0 } }, `${s.title}. `,
      s.enrolled ? el('b', {}, `${s.enrolled} enrolled student${s.enrolled > 1 ? 's' : ''} will be dropped and emailed.`)
        : 'No student is enrolled.'),
    el('div', { class: 'form-field' }, el('label', {}, 'Reason (sent to the students and kept in the log)'), reason), error],
  [el('button', { class: 'btn', type: 'button', onclick: () => close() }, 'Keep section'),
    el('button', { class: 'btn btn-danger-solid', type: 'button', onclick: async () => {
      try {
        const r = await api('POST', `/api/admin/sections/${s.section_id}/cancel`, { reason: reason.value });
        close();
        toast(`${s.section_id} cancelled. ${r.dropped.length} student(s) dropped and emailed.`, 'ok');
        LOADERS.sections();
      } catch (err) { error.textContent = errorMessage(err); error.classList.remove('hidden'); }
    } }, 'Cancel section')]);
  reason.focus();
}

async function reopenSection(s) {
  if (!await confirmDialog(`Reopen ${s.section_id} ${s.title}? Dropped students are not added back.`, 'Reopen')) return;
  try {
    await api('POST', `/api/admin/sections/${s.section_id}/reopen`);
    toast(`${s.section_id} is open again.`, 'ok');
    LOADERS.sections();
  } catch (err) { showError(err); }
}

/* ---------- section editor ---------- */
// 上課時段：資料庫是一節一列，編輯時合併成「星期、第幾節到第幾節、教室」一列
function slotsToRows(slots) {
  const order = L.periods.map(p => p.period);
  const rows = [];
  for (const s of slots) {
    const last = rows[rows.length - 1];
    if (last && last.day === s.day && (last.room || '') === (s.room || '')
        && order.indexOf(s.period) === order.indexOf(last.to) + 1) last.to = s.period;
    else rows.push({ day: s.day, from: s.period, to: s.period, room: s.room || '' });
  }
  return rows;
}

function rowsToSlots(rows) {
  const order = L.periods.map(p => p.period);
  return rows.flatMap(r => {
    const a = order.indexOf(r.from), b = order.indexOf(r.to);
    return order.slice(Math.min(a, b), Math.max(a, b) + 1).map(period => ({ day: r.day, period, room: r.room.trim() || null }));
  });
}

function select(options, value, attrs = {}) {
  const s = el('select', { class: 'input', ...attrs }, options.map(([v, label]) => el('option', { value: v }, label)));
  s.value = value == null ? '' : String(value);
  return s;
}

// 編輯或新增班級的表單；mode 為 edit（sectionId）或 new
async function openEditor(sectionId) {
  const isNew = !sectionId;
  const d = isNew
    ? { capacity: 50, required: false, open_year: null, open_own_dept: true, id_parity: null, notes: '', notes_zh: '',
        instructor_ids: [], slots: [], only_depts: [], excluded_depts: [], students: [], status: 'open' }
    : await api('GET', `/api/admin/sections/${sectionId}`);

  // 課程（只有新增時可以選）
  const courseInput = el('input', { class: 'input', list: 'course-options', placeholder: 'Type a course code or name', autocomplete: 'off' });
  const codeInput = el('input', { class: 'input', placeholder: 'Automatic', maxlength: 9, autocomplete: 'off' });
  // 基本資料
  const capacity = el('input', { class: 'input', type: 'number', min: 1, max: 999, value: d.capacity });
  const required = el('input', { type: 'checkbox' }); required.checked = !!d.required;
  const notes = el('textarea', { class: 'input textarea', rows: 2, maxlength: 1000 }, d.notes || '');
  const notesZh = el('textarea', { class: 'input textarea', rows: 2, maxlength: 1000 }, d.notes_zh || '');

  // 授課教師：可以有多位，輸入名字後從清單挑選
  let teachers = [...d.instructor_ids];
  const teacherName = id => (L.instructors.find(i => i.id === id) || { name: id }).name;
  const chips = el('div', { class: 'chip-list' });
  const drawChips = () => chips.replaceChildren(...teachers.map(id => el('span', { class: 'pick-chip' }, `${teacherName(id)} (${id})`,
    el('button', { type: 'button', 'aria-label': 'Remove', onclick: () => { teachers = teachers.filter(t => t !== id); drawChips(); } }, '×'))),
    ...(teachers.length ? [] : [el('span', { class: 'muted small' }, 'No instructor (TBA)')]));
  const teacherInput = el('input', { class: 'input', list: 'teacher-options', placeholder: 'Type a name, then press Add', autocomplete: 'off' });
  const addTeacher = () => {
    const v = teacherInput.value.trim();
    const m = v.match(/\((T\d+)\)$/);
    const hit = m ? L.instructors.find(i => i.id === m[1]) : L.instructors.find(i => i.name.toLowerCase() === v.toLowerCase());
    if (!hit) { toast('Pick an instructor from the list.', 'error'); return; }
    if (!teachers.includes(hit.id)) teachers.push(hit.id);
    teacherInput.value = '';
    drawChips();
  };
  teacherInput.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); addTeacher(); } });
  drawChips();

  // 上課時段：每列是「星期、從第幾節、到第幾節、教室」
  const periodOptions = L.periods.map(p => [p.period, `${p.period} (${p.start})`]);
  const slotBox = el('div', { class: 'slot-rows' });
  let rows = slotsToRows(d.slots);
  const drawRows = () => slotBox.replaceChildren(...rows.map((r, i) => {
    const day = select(DAY_OPTIONS, r.day, { 'aria-label': 'Day' });
    const from = select(periodOptions, r.from, { 'aria-label': 'From period' });
    const to = select(periodOptions, r.to, { 'aria-label': 'To period' });
    const room = el('input', { class: 'input', value: r.room, placeholder: 'Room, e.g. TR-313', 'aria-label': 'Room' });
    day.onchange = () => { r.day = day.value; };
    from.onchange = () => { r.from = from.value; };
    to.onchange = () => { r.to = to.value; };
    room.oninput = () => { r.room = room.value; };
    return el('div', { class: 'slot-row' }, day, from, el('span', { class: 'muted' }, 'to'), to, room,
      el('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Remove time', onclick: () => { rows.splice(i, 1); drawRows(); } }, ICONS.close()));
  }), ...(rows.length ? [] : [el('div', { class: 'muted small' }, 'No class time yet (TBA).')]));
  drawRows();
  const addRow = el('button', { type: 'button', class: 'btn btn-sm', onclick: () => { rows.push({ day: 'M', from: '1', to: '2', room: '' }); drawRows(); } }, '+ Add time');

  // 修課限制
  const openYear = select([['', 'Not open to bachelor students'], ['1', 'Year 1 and above'], ['2', 'Year 2 and above'],
    ['3', 'Year 3 and above'], ['4', 'Year 4 and above']], d.open_year);
  const ownDept = el('input', { type: 'checkbox' }); ownDept.checked = d.open_own_dept !== false;
  const parity = select([['', 'Any student ID'], ['odd', 'Odd student IDs only'], ['even', 'Even student IDs only']], d.id_parity);
  const depts = L.departments.filter(x => x.has_students || d.only_depts.includes(x.code) || d.excluded_depts.includes(x.code));
  const deptChecks = (picked) => el('div', { class: 'check-list' }, depts.map(x => {
    const box = el('input', { type: 'checkbox', value: x.code }); box.checked = picked.includes(x.code);
    return el('label', { class: 'check' }, box, ` ${x.code}`, el('span', { class: 'muted small' }, ` ${x.name}`));
  }));
  const field = (label, ...inputs) => el('div', { class: 'form-field' }, el('label', {}, label), ...inputs);
  // 研究所課才有「開放給大學部幾年級以上」與「只限本系」兩個設定
  const gradYear = field('Bachelor students who may take this graduate course', openYear);
  const gradOwn = el('label', { class: 'check inline' }, ownDept, ' Bachelor students of its own department only');
  const syncGrad = (level) => { for (const n of [gradYear, gradOwn]) n.classList.toggle('hidden', level !== 'graduate'); };
  const onlyBox = deptChecks(d.only_depts);
  const exclBox = deptChecks(d.excluded_depts);
  const picked = box => [...box.querySelectorAll('input:checked')].map(i => i.value);

  const error = el('div', { class: 'form-error hidden' });
  const warn = el('div', { class: 'warn-box hidden' });
  syncGrad(isNew ? null : d.level);
  courseInput.addEventListener('change', () => {
    const c = L.courses.find(x => courseInput.value.toUpperCase().startsWith(x.course_id));
    syncGrad(c ? c.level : null);
  });
  const body = [
    isNew ? el('div', { class: 'form-grid two' }, field('Course', courseInput), field('Section code', codeInput)) : null,
    el('h4', { class: 'form-section' }, 'Basics'),
    el('div', { class: 'form-grid two' }, field('Capacity', capacity),
      el('label', { class: 'check inline' }, required, ' Required course for its department')),
    el('div', { class: 'form-grid two' }, field('Notes (English)', notes), field('備註 (Chinese)', notesZh)),
    el('h4', { class: 'form-section' }, 'Instructors'),
    chips, el('div', { class: 'inline-add' }, teacherInput, el('button', { type: 'button', class: 'btn btn-sm', onclick: addTeacher }, 'Add')),
    el('h4', { class: 'form-section' }, 'Class time and room'), slotBox, addRow,
    el('h4', { class: 'form-section' }, 'Who can take it'),
    el('div', { class: 'form-grid two' }, field('Student ID', parity), gradYear),
    gradOwn,
    el('div', { class: 'form-grid two' }, field('Only these departments', onlyBox), field('Not these departments', exclBox)),
    !isNew && d.students.length ? el('p', { class: 'muted small' }, `${d.students.length} enrolled: `,
      d.students.map(s => `${s.student_id} ${s.name}`).join(', ')) : null,
    warn, error,
  ];

  const save = async (confirm = false) => {
    error.classList.add('hidden');
    const data = {
      capacity: Number(capacity.value), required: required.checked, open_year: openYear.value ? Number(openYear.value) : null,
      open_own_dept: ownDept.checked, id_parity: parity.value || null, notes: notes.value, notes_zh: notesZh.value,
      instructor_ids: teachers, slots: rowsToSlots(rows), only_depts: picked(onlyBox), excluded_depts: picked(exclBox), confirm,
    };
    try {
      let r;
      if (isNew) {
        const m = courseInput.value.trim().toUpperCase().match(/^([A-Z]{2}[0-9G][0-9]{2}[0-9A-Z])\b/);
        if (!m) { error.textContent = 'Pick a course from the list.'; error.classList.remove('hidden'); return; }
        r = await api('POST', `/api/admin/courses/${m[1]}/sections`, { ...data, section_id: codeInput.value.trim() || null });
      } else {
        r = await api('PUT', `/api/admin/sections/${sectionId}`, data);
      }
      close();
      toast(`${r.section_id} saved.` + (r.emails ? ` ${r.emails} student(s) emailed about the new time or room.` : ''), 'ok');
      if (isNew) document.getElementById('sec-q').value = r.section_id;
      LOADERS.sections();
    } catch (err) {
      const dd = err.data || {};
      if (dd.code === 'NEEDS_CONFIRM') {
        // 已選學生會衝堂：列出來，由管理者決定是否照存
        warn.replaceChildren(el('b', {}, 'These enrolled students would have a time clash:'),
          el('ul', {}, dd.students.map(s => el('li', {}, `${s.student_id} ${s.name}: ${s.other_section} in ${s.slot}`))),
          el('button', { type: 'button', class: 'btn btn-sm btn-danger-solid', onclick: () => save(true) }, 'Save anyway'));
        warn.classList.remove('hidden');
        warn.scrollIntoView({ block: 'nearest' });
        return;
      }
      error.textContent = errorMessage(err);
      error.classList.remove('hidden');
      error.scrollIntoView({ block: 'nearest' });
    }
  };
  const title = isNew ? 'New section' : `Edit ${d.section_id} · ${d.title}`;
  const close = sheet(title, body, [
    el('button', { class: 'btn', type: 'button', onclick: () => close() }, 'Close'),
    el('button', { class: 'btn btn-primary', type: 'button', onclick: () => save(false) }, isNew ? 'Create section' : 'Save changes')],
  { wide: true });
}

// 新增課程：課號、系所、課名、學分、層級、通識向度
function openCourseForm() {
  const f = (label, input) => el('div', { class: 'form-field' }, el('label', {}, label), input);
  const code = el('input', { class: 'input', maxlength: 6, placeholder: 'e.g. ET4999', autocomplete: 'off' });
  const dept = select(L.departments.map(d => [d.code, `${d.code} ${d.name}`]), 'ET');
  const title = el('input', { class: 'input', maxlength: 200, placeholder: 'Course title in English' });
  const credits = el('input', { class: 'input', type: 'number', min: 1, max: 12, value: 3 });
  const level = select([['undergraduate', 'Undergraduate'], ['graduate', 'Graduate'], ['general', 'General education']], 'undergraduate');
  const area = select([['', '—'], ...L.ge_areas.map(a => [a.area, `${a.area} ${a.name}`])], '');
  const areaField = f('General education area', area);
  const syncArea = () => areaField.classList.toggle('hidden', level.value !== 'general');
  level.onchange = syncArea; syncArea();
  code.oninput = () => { const p = code.value.toUpperCase().slice(0, 2); if (L.departments.some(d => d.code === p)) dept.value = p; };
  const error = el('div', { class: 'form-error hidden' });
  const close = sheet('New course', [
    el('div', { class: 'form-grid two' }, f('Course code', code), f('Department', dept)),
    f('Title', title),
    el('div', { class: 'form-grid two' }, f('Credits', credits), f('Level', level)), areaField,
    el('p', { class: 'muted small' }, 'After creating the course, open a section for it with “New section”.'), error],
  [el('button', { class: 'btn', type: 'button', onclick: () => close() }, 'Close'),
    el('button', { class: 'btn btn-primary', type: 'button', onclick: async () => {
      try {
        const r = await api('POST', '/api/admin/courses', { course_id: code.value.trim().toUpperCase(), department: dept.value,
          title: title.value.trim(), credits: Number(credits.value), level: level.value, ge_area: level.value === 'general' ? area.value || null : null });
        L.courses.push({ course_id: r.course_id, title: title.value.trim(), level: level.value });
        fillDatalists();
        close();
        toast(`${r.course_id} created. Now open a section for it.`, 'ok');
      } catch (err) { error.textContent = errorMessage(err); error.classList.remove('hidden'); }
    } }, 'Create course')]);
  code.focus();
}

function fillDatalists() {
  document.getElementById('course-options').replaceChildren(...L.courses.map(c => el('option', { value: `${c.course_id} ${c.title}` })));
  document.getElementById('teacher-options').replaceChildren(...L.instructors.map(i => el('option', { value: `${i.name} (${i.id})` })));
}

/* ---------- add / drop period ---------- */
LOADERS.period = async function () {
  const p = await api('GET', '/api/registration-period');
  periodPill(p);
  const state = document.getElementById('period-state');
  state.textContent = { open: 'Open now', not_open: 'Not open yet', closed: 'Closed', always: 'No period set' }[p.state];
  state.className = 'sub period-text ' + p.state;
  if (p.opens_at) {
    document.getElementById('opens-at').value = toLocalInput(p.opens_at);
    document.getElementById('closes-at').value = toLocalInput(p.closes_at);
  }
  drawPeriodPreview();
};

// 預覽學生在開放前會看到的文字
function drawPeriodPreview() {
  const a = document.getElementById('opens-at').value, b = document.getElementById('closes-at').value;
  const box = document.getElementById('period-preview');
  box.replaceChildren(el('div', { class: 'muted small' }, 'Before it opens, students see:'),
    a ? el('div', {}, 'Course registration opens on ', el('b', {}, formatDateTime(toTaipeiIso(a))), ' (Taipei time)') : '—',
    ...(b ? [el('div', { class: 'muted' }, `Add / drop closes on ${formatDateTime(toTaipeiIso(b))}`)] : []));
}

/* ---------- add / drop for a student ---------- */
// 用學號查詢學生（不分大小寫）；查到後顯示課表，並打開下方的代為加選表單
let stuId = null;
LOADERS.students = async function () {
  if (stuId) await loadStudentSchedule();
};

async function loadStudentSchedule() {
  const box = document.getElementById('stu-schedule');
  const addForm = document.getElementById('stu-add');
  let data;
  try {
    data = await api('GET', `/api/admin/students/${encodeURIComponent(stuId)}/enrollments`);
  } catch (err) {
    if (err.status === 403) checkSession();
    const msg = err.data && err.data.code === 'STUDENT_NOT_FOUND' ? `No student with ID ${stuId}.` : errorMessage(err);
    box.replaceChildren(el('p', { class: 'empty' }, msg));
    addForm.classList.add('hidden');
    stuId = null;
    return;
  }
  const rows = data.sections.map(s => el('tr', {},
    el('td', { class: 'code' }, s.section_id), el('td', {}, s.title), el('td', { class: 'num' }, s.credits),
    el('td', {}, meetingsCell(s.meetings)), el('td', {}, s.grade || '—'),
    el('td', { class: 'actions' }, el('button', { class: 'btn btn-sm btn-danger', type: 'button', disabled: !!s.grade,
      onclick: () => dropForStudent(s) }, 'Drop'))));
  box.replaceChildren(
    el('h3', { class: 'stu-title' }, `${stuId} ${data.name}`),
    el('div', { class: 'table-wrap' }, el('table', { class: 'data enrolled' },
      el('thead', {}, el('tr', {}, ['Code', 'Course', 'Credits', 'Time', 'Grade', ''].map(h => el('th', {}, h)))),
      el('tbody', {}, rows.length ? rows : el('tr', {}, el('td', { colspan: 6, class: 'empty' }, `${data.name} has no courses yet.`))))),
    el('p', { class: 'muted small' }, `${data.name}: ${data.total_credits} / ${MAX_CREDITS} credits`));
  addForm.classList.remove('hidden');
}

async function dropForStudent(s) {
  const reason = document.getElementById('stu-reason').value;
  if (!reason.trim()) { toast('Please write the reason first.', 'error'); document.getElementById('stu-reason').focus(); return; }
  if (!await confirmDialog(`Drop ${s.section_id} ${s.title} for ${stuId}? The student is emailed.`, 'Drop')) return;
  try {
    await api('POST', '/api/admin/enrollments/drop', { student_id: stuId, section_id: s.section_id, reason });
    toast(`Dropped ${s.section_id} for ${stuId}.`, 'ok');
    LOADERS.students();
  } catch (err) { showError(err); }
}

/* ---------- accounts ---------- */
let accRows = [];
let accPage = 1;
LOADERS.accounts = async function () {
  const params = new URLSearchParams({ q: document.getElementById('acc-q').value.trim(), role: document.getElementById('acc-role').value });
  accRows = await api('GET', '/api/admin/users?' + params);
  renderAccounts();
};

function renderAccounts() {
  const body = document.getElementById('acc-body');
  const pages = Math.max(1, Math.ceil(accRows.length / PAGE));
  accPage = Math.min(Math.max(1, accPage), pages);
  body.replaceChildren(...accRows.slice((accPage - 1) * PAGE, accPage * PAGE).map(u => el('tr', { class: u.active ? '' : 'row-muted' },
    el('td', { class: 'code' }, u.username), el('td', {}, u.name),
    el('td', {}, el('span', { class: 'role-badge' }, ROLE_NAMES[u.role] || u.role)),
    el('td', {}, u.active ? el('span', { class: 'status-tag ok' }, 'Active') : el('span', { class: 'status-tag full' }, 'Disabled')),
    el('td', { class: 'actions' },
      el('button', { class: 'btn btn-sm', type: 'button', onclick: () => resetPassword(u) }, 'Reset password'), ' ',
      u.user_id === me.user_id ? null
        : el('button', { class: 'btn btn-sm' + (u.active ? ' btn-danger' : ' btn-outline'), type: 'button', onclick: () => toggleActive(u) },
          u.active ? 'Disable' : 'Enable')))));
  if (!accRows.length) body.append(el('tr', {}, el('td', { colspan: 5, class: 'empty' }, 'No accounts match.')));
  renderPager(document.getElementById('acc-pager'), accRows.length, accPage, (p) => { accPage = p; renderAccounts(); });
}

function resetPassword(u) {
  const pw = el('input', { class: 'input', type: 'text', minlength: 4, maxlength: 72, autocomplete: 'off', placeholder: 'At least 4 characters' });
  const error = el('div', { class: 'form-error hidden' });
  const close = sheet(`Reset password · ${u.username}`, [el('div', { class: 'form-field' }, el('label', {}, 'New password'), pw),
    el('p', { class: 'muted small' }, 'Tell the user the new password in person. It is not written to the activity log.'), error],
  [el('button', { class: 'btn', type: 'button', onclick: () => close() }, 'Close'),
    el('button', { class: 'btn btn-primary', type: 'button', onclick: async () => {
      try {
        await api('POST', `/api/admin/users/${u.user_id}/password`, { password: pw.value });
        close();
        toast(`Password of ${u.username} changed.`, 'ok');
      } catch (err) { error.textContent = errorMessage(err); error.classList.remove('hidden'); }
    } }, 'Save password')]);
  pw.focus();
}

async function toggleActive(u) {
  const msg = u.active ? `Disable ${u.username} (${u.name})? They are signed out and cannot sign in until enabled again.`
    : `Enable ${u.username} (${u.name}) again?`;
  if (!await confirmDialog(msg, u.active ? 'Disable' : 'Enable')) return;
  try {
    await api('POST', `/api/admin/users/${u.user_id}/active`, { active: !u.active });
    LOADERS.accounts();
  } catch (err) { showError(err); }
}

/* ---------- activity log ---------- */
let logRows = [];
let logPage = 1;
LOADERS.log = async function () {
  logRows = await api('GET', '/api/admin/log?limit=500');
  renderLog();
};

// 把紀錄的 detail 整理成一句話：修改前後的差異、原因、寄出的信件數
function logDetails(e) {
  const d = e.detail || {};
  const slots = (list) => (list && list.length ? slotsToRows(list).map(r => `${r.day}${r.from}${r.to !== r.from ? '-' + r.to : ''}${r.room ? ' ' + r.room : ''}`).join(', ') : 'TBA');
  const show = (k, v) => (k === 'slots' ? slots(v) : Array.isArray(v) ? (v.join(', ') || '—') : (v == null || v === '' ? '—' : String(v)));
  if (e.action === 'update_section' && d.before && d.after) {
    const changes = Object.keys(d.after).filter(k => JSON.stringify(d.before[k]) !== JSON.stringify(d.after[k]))
      .map(k => `${k.replace(/_/g, ' ')}: ${show(k, d.before[k])} → ${show(k, d.after[k])}`);
    return (changes.join('; ') || 'No change') + (d.emails ? ` · ${d.emails} email(s)` : '');
  }
  if (e.action === 'create_section' && d.after) return `capacity ${d.after.capacity}; ${slots(d.after.slots)}`;
  if (e.action === 'create_course') return `${d.title} · ${d.credits} credits · ${LEVEL_NAMES[d.level] || d.level}`;
  if (e.action === 'cancel_section') return `Reason: ${d.reason} · dropped ${d.dropped_students.length} student(s)`;
  if (e.action === 'set_period') {
    const t = p => (p ? `${formatDateTime(p.opens_at)} – ${formatDateTime(p.closes_at)}` : 'not set');
    return `${t(d.before)} → ${t(d.after)}`;
  }
  if (d.reason) return `Reason: ${d.reason}`;
  return '';
}

function renderLog() {
  const body = document.getElementById('log-body');
  const pages = Math.max(1, Math.ceil(logRows.length / PAGE));
  logPage = Math.min(Math.max(1, logPage), pages);
  body.replaceChildren(...logRows.slice((logPage - 1) * PAGE, logPage * PAGE).map(e => el('tr', {},
    el('td', { class: 'nowrap' }, formatDateTime(e.at)), el('td', {}, e.admin),
    el('td', {}, el('span', { class: 'log-action ' + e.action }, ACTION_NAMES[e.action] || e.action)),
    el('td', { class: 'code' }, e.target || ''), el('td', { class: 'log-detail' }, logDetails(e)))));
  if (!logRows.length) body.append(el('tr', {}, el('td', { colspan: 5, class: 'empty' }, 'No changes yet.')));
  renderPager(document.getElementById('log-pager'), logRows.length, logPage, (p) => { logPage = p; renderLog(); });
}

/* ---------- start ---------- */
(async function main() {
  me = await initHeader('admin');
  if (!me) return;
  L = await api('GET', '/api/admin/lookups');
  document.body.append(el('datalist', { id: 'course-options' }), el('datalist', { id: 'teacher-options' }));
  fillDatalists();
  document.getElementById('term-pill').textContent = `Term ${L.term.slice(0, 3)}-${L.term.slice(3)}`;
  const dept = document.getElementById('sec-dept');
  for (const d of L.departments) dept.append(el('option', { value: d.code }, `${d.code} ${d.name}`));

  for (const b of document.querySelectorAll('.tab')) b.addEventListener('click', () => showTab(b.dataset.tab));
  document.getElementById('sec-search').addEventListener('submit', e => { e.preventDefault(); secPage = 1; LOADERS.sections(); });
  for (const id of ['sec-dept', 'sec-status']) document.getElementById(id).addEventListener('change', () => { secPage = 1; LOADERS.sections(); });
  document.getElementById('new-section-btn').addEventListener('click', () => openEditor(null));
  document.getElementById('new-course-btn').addEventListener('click', openCourseForm);
  document.getElementById('acc-search').addEventListener('submit', e => { e.preventDefault(); accPage = 1; LOADERS.accounts(); });
  document.getElementById('acc-role').addEventListener('change', () => { accPage = 1; LOADERS.accounts(); });
  for (const id of ['opens-at', 'closes-at']) document.getElementById(id).addEventListener('input', drawPeriodPreview);

  document.getElementById('period-form').addEventListener('submit', async e => {
    e.preventDefault();
    try {
      const p = await api('PUT', '/api/admin/period', { opens_at: toTaipeiIso(document.getElementById('opens-at').value),
        closes_at: toTaipeiIso(document.getElementById('closes-at').value) });
      toast('Add / drop period saved.', 'ok');
      periodPill(p);
      LOADERS.period();
    } catch (err) { showError(err); }
  });
  document.getElementById('stu-search').addEventListener('submit', e => {
    e.preventDefault();
    const id = document.getElementById('stu-q').value.trim().toUpperCase();
    if (!id) return;
    stuId = id;
    loadStudentSchedule();
  });
  document.getElementById('stu-add').addEventListener('submit', async e => {
    e.preventDefault();
    const section = document.getElementById('stu-section').value.trim();
    const reason = document.getElementById('stu-reason').value;
    try {
      await api('POST', '/api/admin/enrollments', { student_id: stuId, section_id: section, reason });
      toast(`Added ${section.toUpperCase()} for ${stuId}. The student is emailed.`, 'ok');
      document.getElementById('stu-section').value = '';
      LOADERS.students();
    } catch (err) { showError(err); }
  });

  api('GET', '/api/registration-period').then(periodPill).catch(() => {});
  showTab(location.hash.slice(1) || 'overview');
})();
