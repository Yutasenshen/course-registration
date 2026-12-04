// instructor.js — list my sections, view the roster, assign or update grades.

let currentSection = null;

async function loadSections() {
  const sections = await api('GET', '/api/instructor/sections');
  const box = document.getElementById('section-list');
  box.replaceChildren();
  if (!sections.length) {
    box.append(el('div', { class: 'empty' }, 'You have no sections this term.'));
    return;
  }
  for (const s of sections) {
    box.append(el('button', {
      type: 'button',
      class: 'section-card' + (s.section_id === currentSection ? ' active' : ''),
      'data-id': s.section_id,
      onclick: () => loadRoster(s.section_id),
    },
      el('div', { class: 'code' }, s.section_id),
      el('div', {}, s.title),
      el('div', { class: 'meta' }, `${s.enrolled}/${s.capacity} students · ${formatMeetings(s.meetings)}`)));
  }
}

async function loadRoster(sectionId) {
  currentSection = sectionId;
  document.querySelectorAll('.section-card').forEach(c => c.classList.toggle('active', c.dataset.id === sectionId));

  const data = await api('GET', `/api/sections/${encodeURIComponent(sectionId)}/roster`);
  document.getElementById('roster-card').classList.remove('hidden');
  document.getElementById('roster-title').textContent = `${data.section_id} ${data.title}`;
  document.getElementById('roster-count').textContent = `${data.students.length} student(s)`;

  const tbody = document.getElementById('roster-body');
  tbody.replaceChildren();
  document.getElementById('roster-empty').classList.toggle('hidden', data.students.length > 0);

  for (const st of data.students) {
    const select = el('select', { class: 'input', 'aria-label': `Grade for ${st.name}` },
      el('option', { value: '' }, '—'),
      GRADES.map(g => el('option', { value: g, selected: g === st.grade }, g)));
    const savedTag = el('span', { class: 'saved-tag hidden' }, 'Saved');
    const saveBtn = el('button', { class: 'btn btn-sm', disabled: true }, 'Save');

    select.addEventListener('change', () => {
      saveBtn.disabled = select.value === (st.grade || '');
      savedTag.classList.add('hidden');
    });
    saveBtn.addEventListener('click', async () => {
      saveBtn.disabled = true;
      try {
        const res = await api('PUT',
          `/api/sections/${encodeURIComponent(sectionId)}/grades/${encodeURIComponent(st.student_id)}`,
          { grade: select.value || null });
        st.grade = res.grade;
        savedTag.classList.remove('hidden');
      } catch (err) {
        toast(errorMessage(err), 'error');
        saveBtn.disabled = false;
      }
    });

    tbody.append(el('tr', {},
      el('td', { class: 'code' }, st.student_id),
      el('td', {}, st.name),
      el('td', { class: 'muted' }, st.email),
      el('td', {}, el('div', { class: 'grade-cell' }, select, saveBtn, savedTag))));
  }
}

async function refreshAll() {
  await loadSections();
  if (currentSection) await loadRoster(currentSection);
}

(async function main() {
  const me = await initHeader('instructor');
  if (!me) return;

  initChat({
    greeting: `Hello ${me.name}. Ask me about your rosters or grades (in English).`,
    examples: ['List my sections', 'Show the roster of CS3026701', 'Give B11315027 an A in CS3026701'],
    onReply: refreshAll,
  });

  await loadSections();
})().catch(err => toast(errorMessage(err), 'error'));
