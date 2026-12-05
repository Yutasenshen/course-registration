// student.js — search, add, drop, weekly timetable and credit meter.

const DAY_START = 8;   // timetable starts at 08:00 (period 1 is 08:10)
const DAY_END = 18;    // and ends at 18:00, or later when a class meets in the evening (periods A-D)
const MAX_RESULTS = 30;  // rows shown in the search table
let enrolledIds = new Set();
let lastQuery = '';

function toMinutes(hhmm) {
  const [h, m] = hhmm.split(':').map(Number);
  return h * 60 + m;
}

/* ---------- credit meter in the header ---------- */
function renderCredits(total) {
  const meter = document.getElementById('credit-meter');
  meter.querySelector('.label').textContent = `${total} / ${MAX_CREDITS} credits`;
  meter.querySelector('.fill').style.width = Math.min(100, total / MAX_CREDITS * 100) + '%';
  meter.classList.toggle('full', total >= MAX_CREDITS);
}

/* ---------- weekly timetable ---------- */
/** Consecutive periods of one section on one day in the same room -> one block (W6,W7,W8 -> W6-8). */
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

function renderTimetable(sections) {
  const box = document.getElementById('timetable');
  box.replaceChildren();
  const hourH = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--hour-h'));
  const all = sections.flatMap(s => s.meetings);
  const lastEnd = Math.max(DAY_END * 60, ...all.map(m => toMinutes(m.end)));
  const dayEnd = Math.ceil(lastEnd / 60);
  const days = all.some(m => m.day === 6) ? 6 : 5;
  const hours = dayEnd - DAY_START;
  box.style.gridTemplateColumns = `52px repeat(${days}, minmax(0, 1fr))`;

  box.append(el('div', { class: 'tt-head' }));
  for (let d = 1; d <= days; d++) box.append(el('div', { class: 'tt-head' }, `${DAY_NAMES[d]} (${'MTWRFSU'[d - 1]})`));

  const times = el('div', { class: 'tt-times' });
  for (let h = DAY_START; h < dayEnd; h++) times.append(el('div', { class: 'tt-time' }, `${String(h).padStart(2, '0')}:00`));
  box.append(times);

  for (let d = 1; d <= days; d++) {
    const col = el('div', { class: 'tt-day', style: { height: hours * hourH + 'px' } });
    for (const s of sections) {
      for (const b of blocksOf(s.meetings.filter(x => x.day === d))) {
        const top = (toMinutes(b.start) - DAY_START * 60) / 60 * hourH;
        const height = (toMinutes(b.end) - toMinutes(b.start)) / 60 * hourH;
        const c = courseColor(s.course_id);
        const label = b.codes.length > 1 ? `${b.codes[0]}-${b.codes[b.codes.length - 1].slice(1)}` : b.codes[0];
        col.append(el('div', {
          class: 'tt-block',
          title: `${s.section_id} ${s.title}\n${b.codes.join(',')} (${b.start}–${b.end})${b.room ? ' · ' + b.room : ''}`,
          style: { top: top + 'px', height: height - 2 + 'px', background: c.bg, borderLeftColor: c.border, color: c.text },
        }, el('b', {}, s.title), `${s.section_id} · ${label}`, b.room ? ` · ${b.room}` : ''));
      }
    }
    box.append(col);
  }
}

/* ---------- my enrollments ---------- */
async function loadEnrollments() {
  const data = await api('GET', '/api/enrollments');
  enrolledIds = new Set(data.sections.map(s => s.section_id));
  renderCredits(data.total_credits);
  renderTimetable(data.sections);
  document.getElementById('term-label').textContent = data.term;

  const tbody = document.getElementById('enrolled-body');
  tbody.replaceChildren();
  document.getElementById('enrolled-empty').classList.toggle('hidden', data.sections.length > 0);
  for (const s of data.sections) {
    tbody.append(el('tr', {},
      el('td', { class: 'code' }, s.section_id),
      el('td', {}, s.title),
      el('td', { class: 'num' }, s.credits),
      el('td', {}, formatMeetings(s.meetings)),
      el('td', {}, s.grade || '—'),
      el('td', {}, el('button', {
        class: 'btn btn-sm btn-danger', disabled: !!s.grade,
        onclick: () => dropCourse(s),
      }, 'Drop'))));
  }
}

/* ---------- course search ---------- */
/* ---------- department / general education area menus ---------- */
let areaNames = {};

async function loadFilters() {
  const f = await api('GET', '/api/course-filters');
  const dept = document.getElementById('dept-select');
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

async function searchCourses(q) {
  lastQuery = q;
  const results = await api('GET', searchUrl(q));
  const tbody = document.getElementById('results-body');
  tbody.replaceChildren();
  document.getElementById('results-empty').classList.toggle('hidden', results.length > 0);
  // The real catalog has ~370 sections: show the first ones, the search box narrows the list.
  const more = document.getElementById('results-more');
  more.textContent = results.length > MAX_RESULTS
    ? `Showing ${MAX_RESULTS} of ${results.length} sections. Type a course name, code or instructor to narrow the list.` : '';
  more.classList.toggle('hidden', results.length <= MAX_RESULTS);
  for (const s of results.slice(0, MAX_RESULTS)) {
    const isMine = enrolledIds.has(s.section_id);
    const isFull = s.enrolled >= s.capacity;
    tbody.append(el('tr', {},
      el('td', { class: 'code' }, s.section_id),
      courseCell(s),
      el('td', { class: 'num' }, s.credits),
      el('td', {}, formatMeetings(s.meetings)),
      el('td', {}, s.instructor),
      el('td', { class: 'num' }, `${s.enrolled}/${s.capacity}`),
      el('td', {}, el('button', {
        class: 'btn btn-sm' + (isMine ? '' : ' btn-primary'),
        disabled: isMine || isFull,
        onclick: (e) => addCourse(s, e.currentTarget),
      }, isMine ? 'Added' : isFull ? 'Full' : 'Add'))));
  }
}

async function refreshAll() {
  await loadEnrollments();
  await searchCourses(lastQuery);
}

/* ---------- add / drop ---------- */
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
(async function main() {
  const me = await initHeader('student');
  if (!me) return;

  document.getElementById('search-form').addEventListener('submit', (e) => {
    e.preventDefault();
    searchCourses(document.getElementById('search-input').value.trim());
  });

  initChat({
    greeting: `Hi ${me.name}! I can add or drop courses for you. Please write in English.`,
    examples: ['Add Operating Systems', 'What can I still take?', 'Auto select courses to 18 credits', 'Show my schedule'],
    onReply: refreshAll,
  });

  await loadFilters();
  await loadEnrollments();
  await searchCourses('');
})().catch(err => toast(errorMessage(err), 'error'));
