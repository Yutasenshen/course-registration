// student.js — search, add, drop, weekly timetable and credit meter.

const DAY_START = 8;   // timetable starts at 08:00
const DAY_END = 18;    // and ends at 18:00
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
function renderTimetable(sections) {
  const box = document.getElementById('timetable');
  box.replaceChildren();
  const hourH = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--hour-h'));
  const hours = DAY_END - DAY_START;

  box.append(el('div', { class: 'tt-head' }));
  for (let d = 1; d <= 5; d++) box.append(el('div', { class: 'tt-head' }, DAY_NAMES[d]));

  const times = el('div', { class: 'tt-times' });
  for (let h = DAY_START; h < DAY_END; h++) times.append(el('div', { class: 'tt-time' }, `${String(h).padStart(2, '0')}:00`));
  box.append(times);

  for (let d = 1; d <= 5; d++) {
    const col = el('div', { class: 'tt-day', style: { height: hours * hourH + 'px' } });
    for (const s of sections) {
      for (const m of s.meetings.filter(x => x.day === d)) {
        const top = (toMinutes(m.start) - DAY_START * 60) / 60 * hourH;
        const height = (toMinutes(m.end) - toMinutes(m.start)) / 60 * hourH;
        const c = courseColor(s.course_id);
        col.append(el('div', {
          class: 'tt-block',
          title: `${s.section_id} ${s.title}\n${formatMeeting(m)}`,
          style: { top: top + 'px', height: height - 2 + 'px', background: c.bg, borderLeftColor: c.border, color: c.text },
        }, el('b', {}, s.section_id), `${m.start}–${m.end}`, m.room ? ` · ${m.room}` : ''));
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
async function searchCourses(q) {
  lastQuery = q;
  const results = await api('GET', '/api/courses?q=' + encodeURIComponent(q));
  const tbody = document.getElementById('results-body');
  tbody.replaceChildren();
  document.getElementById('results-empty').classList.toggle('hidden', results.length > 0);
  for (const s of results) {
    const isMine = enrolledIds.has(s.section_id);
    const isFull = s.enrolled >= s.capacity;
    tbody.append(el('tr', {},
      el('td', { class: 'code' }, s.section_id),
      el('td', {}, s.title),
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
    examples: ['Add Database Systems', 'Drop AI201-A', 'Find courses about data', 'Show my schedule'],
    onReply: refreshAll,
  });

  await loadEnrollments();
  await searchCourses('');
})().catch(err => toast(errorMessage(err), 'error'));
