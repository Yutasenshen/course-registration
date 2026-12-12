// instructor.js — list my sections, view the roster, assign or update grades.

// 目前正在查看名單的班級
let currentSection = null;

// 載入教師自己的授課班級，顯示成卡片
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
      el('div', { class: 'title' }, s.title),
      // 人數與上課時間分兩行，不換行
      el('div', { class: 'meta' }, `${s.enrolled}/${s.capacity} students`),
      el('div', { class: 'meta', title: formatMeetings(s.meetings) }, formatMeetings(s.meetings))));
  }
}

// 載入某班的修課名單，每位學生一個成績下拉選單與儲存按鈕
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
    const savedTag = el('span', { class: 'saved-tag hidden' }, '✓ Saved');
    const saveBtn = el('button', { class: 'btn btn-sm', disabled: true }, 'Save');

    // 成績有變動才啟用儲存按鈕
    select.addEventListener('change', () => {
      saveBtn.disabled = select.value === (st.grade || '');
      savedTag.classList.add('hidden');
    });
    // 儲存成績：呼叫 PUT /api/sections/{班號}/grades/{學號}，空白代表清除成績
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

// 聊天給分後重新整理班級與名單
async function refreshAll() {
  await loadSections();
  if (currentSection) await loadRoster(currentSection);
}

// 頁面啟動：確認是教師身分、初始化聊天面板、載入授課班級
(async function main() {
  const me = await initHeader('instructor');
  if (!me) return;
  document.getElementById('hero-title').textContent = `Hello, ${me.name}.`;

  initChat({
    greeting: `Hello ${me.name}. Ask me about your rosters or grades (in English).`,
    examples: ['List my sections', 'Show the roster of CS3026701', 'Give B11315027 an A in CS3026701'],
    onReply: refreshAll,
  });

  await loadSections();
})().catch(err => toast(errorMessage(err), 'error'));
