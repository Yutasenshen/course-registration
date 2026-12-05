// ui.js — small DOM helpers shared by every page.
// All user-visible text is inserted as text nodes (never innerHTML) to avoid XSS.

const DAY_NAMES = ['', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const GRADES = ['A+', 'A', 'A-', 'B+', 'B', 'B-', 'C+', 'C', 'C-', 'D', 'F'];
const MAX_CREDITS = 18;

/** el('div', {class: 'x', onclick: fn}, 'text', childNode, ...) */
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
    node.append(child); // strings become text nodes
  }
  return node;
}

/** One class period in NTUST notation: weekday letter (M T W R F S U) + period, e.g. W6 = Wed 13:20–14:10. */
function formatMeeting(m) {
  return `${m.code} (${DAY_NAMES[m.day]} ${m.start}–${m.end})${m.room ? ' · ' + m.room : ''}`;
}
/** [W6 TR-512, W7 TR-512, R3 IB-501] -> 'W6,W7 · TR-512; R3 · IB-501' */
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
function courseColor(courseId) {
  const hues = [217, 152, 32, 280, 350, 190, 95, 260];
  let h = 0;
  for (const ch of courseId) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  const hue = hues[h % hues.length];
  return { bg: `hsl(${hue} 70% 94%)`, border: `hsl(${hue} 55% 48%)`, text: `hsl(${hue} 45% 25%)` };
}

/* ---------- Toast ---------- */
function toast(message, type = '') {
  let root = document.getElementById('toast-root');
  if (!root) { root = el('div', { id: 'toast-root' }); document.body.append(root); }
  const t = el('div', { class: 'toast ' + type, role: 'status' }, message);
  root.append(t);
  setTimeout(() => t.remove(), 4000);
}

/* ---------- Confirm dialog (instead of window.confirm) ---------- */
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
async function initHeader(expectedRole) {
  const me = await api('GET', '/api/me');
  if (expectedRole && me.role !== expectedRole) {
    location.href = me.role === 'student' ? 'student.html' : 'instructor.html';
    return null;
  }
  document.getElementById('user-name').textContent = me.name;
  document.getElementById('user-role').textContent = me.role === 'student' ? 'Student' : 'Instructor';
  if (USE_MOCK) document.getElementById('mock-badge').classList.remove('hidden');
  document.getElementById('logout-btn').addEventListener('click', async () => {
    await api('POST', '/api/logout').catch(() => {});
    location.href = 'index.html';
  });
  return me;
}
