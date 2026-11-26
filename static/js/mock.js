// mock.js — a fake backend so the frontend can be developed before FastAPI exists.
// It answers the same URLs, with the same JSON shapes and error codes, as the
// REST API in the spec (section 9), and applies the same registration rules
// (section 6). Data lives in sessionStorage, so it resets when the tab closes.
// Once the real backend works, set USE_MOCK = false in api.js; this file can stay.

const MockServer = (() => {
  const TERM = '2026-Fall';
  const DB_KEY = 'mock_db_v1';
  const SESSION_KEY = 'mock_session_v1';

  /* ---------- seed data (mirrors db/seed.sql) ---------- */
  const SEED = {
    users: [
      { username: 'student1', password: 'demo', role: 'student', id: 'S001' },
      { username: 'student2', password: 'demo', role: 'student', id: 'S002' },
      { username: 'teacher1', password: 'demo', role: 'instructor', id: 'T001' },
      { username: 'teacher2', password: 'demo', role: 'instructor', id: 'T002' },
    ],
    students: {
      S001: { name: 'Amy Wang', email: 'amy@example.edu' },
      S002: { name: 'Ben Lee', email: 'ben@example.edu' },
      S003: { name: 'Cathy Chen', email: 'cathy@example.edu' },
    },
    instructors: {
      T001: { name: 'Dr. Lin', email: 'lin@example.edu' },
      T002: { name: 'Dr. Chen', email: 'chen@example.edu' },
    },
    courses: {
      DB101:  { title: 'Database Systems', credits: 3 },
      AI201:  { title: 'Artificial Intelligence', credits: 3 },
      WEB110: { title: 'Web Programming', credits: 3 },
      CS102:  { title: 'Data Structures', credits: 3 },
      CS210:  { title: 'Operating Systems', credits: 3 },
      MA101:  { title: 'Linear Algebra', credits: 3 },
      CN220:  { title: 'Computer Networks', credits: 3 },
      NLP301: { title: 'Natural Language Processing', credits: 3 },
      SE230:  { title: 'Software Engineering', credits: 2 },
      ST150:  { title: 'Statistics', credits: 2 },
    },
    // meetings: day 1 = Monday
    sections: {
      'DB101-A':  { course: 'DB101',  instructor: 'T001', capacity: 40, meetings: [{ day: 1, start: '09:00', end: '12:00', room: 'R301' }] },
      'DB101-B':  { course: 'DB101',  instructor: 'T001', capacity: 40, meetings: [{ day: 3, start: '13:00', end: '16:00', room: 'R301' }] },
      'AI201-A':  { course: 'AI201',  instructor: 'T002', capacity: 35, meetings: [{ day: 1, start: '10:00', end: '12:00', room: 'R402' }, { day: 4, start: '10:00', end: '11:00', room: 'R402' }] },
      'WEB110-A': { course: 'WEB110', instructor: 'T001', capacity: 30, meetings: [{ day: 1, start: '12:00', end: '15:00', room: 'Lab1' }] },
      'CS102-A':  { course: 'CS102',  instructor: 'T002', capacity: 50, meetings: [{ day: 2, start: '09:00', end: '12:00', room: 'R201' }] },
      'CS210-A':  { course: 'CS210',  instructor: 'T001', capacity: 50, meetings: [{ day: 4, start: '13:00', end: '16:00', room: 'R205' }] },
      'MA101-A':  { course: 'MA101',  instructor: 'T002', capacity: 60, meetings: [{ day: 2, start: '13:00', end: '16:00', room: 'R101' }] },
      'CN220-A':  { course: 'CN220',  instructor: 'T001', capacity: 40, meetings: [{ day: 5, start: '09:00', end: '12:00', room: 'R303' }] },
      'NLP301-A': { course: 'NLP301', instructor: 'T002', capacity: 2,  meetings: [{ day: 3, start: '09:00', end: '12:00', room: 'R404' }] },
      'SE230-A':  { course: 'SE230',  instructor: 'T001', capacity: 45, meetings: [{ day: 5, start: '13:00', end: '15:00', room: 'R206' }] },
      'ST150-A':  { course: 'ST150',  instructor: 'T002', capacity: 60, meetings: [{ day: 3, start: '16:00', end: '18:00', room: 'R102' }] },
    },
    // S002 starts with 16 credits → good for testing the 18-credit limit.
    // NLP301-A is full (capacity 2).
    enrollments: [
      { student: 'S002', section: 'CS102-A',  grade: null },
      { student: 'S002', section: 'MA101-A',  grade: null },
      { student: 'S002', section: 'CS210-A',  grade: null },
      { student: 'S002', section: 'CN220-A',  grade: null },
      { student: 'S002', section: 'SE230-A',  grade: null },
      { student: 'S002', section: 'ST150-A',  grade: null },
      { student: 'S003', section: 'DB101-A',  grade: 'A-' },
      { student: 'S003', section: 'NLP301-A', grade: null },
      { student: 'S001', section: 'NLP301-A', grade: null },
    ],
  };

  /* ---------- storage ---------- */
  function load() {
    const raw = sessionStorage.getItem(DB_KEY);
    return raw ? JSON.parse(raw) : JSON.parse(JSON.stringify(SEED));
  }
  function save(db) { sessionStorage.setItem(DB_KEY, JSON.stringify(db)); }
  function session() { return JSON.parse(sessionStorage.getItem(SESSION_KEY) || 'null'); }

  const ok = (data, status = 200) => ({ status, data });
  const fail = (status, code, extra = {}) => ({ status, data: { ok: false, code, ...extra } });
  const sleep = ms => new Promise(r => setTimeout(r, ms));

  /* ---------- helpers ---------- */
  function sectionView(db, id) {
    const s = db.sections[id];
    const c = db.courses[s.course];
    return {
      section_id: id, course_id: s.course, title: c.title, credits: c.credits, term: TERM,
      instructor: db.instructors[s.instructor].name, meetings: s.meetings,
      enrolled: db.enrollments.filter(e => e.section === id).length, capacity: s.capacity,
    };
  }
  function myEnrollments(db, studentId) {
    return db.enrollments.filter(e => e.student === studentId);
  }
  function creditsOf(db, studentId) {
    return myEnrollments(db, studentId)
      .reduce((sum, e) => sum + db.courses[db.sections[e.section].course].credits, 0);
  }
  function enrollmentSummary(db, studentId) {
    const sections = myEnrollments(db, studentId).map(e => ({ ...sectionView(db, e.section), grade: e.grade }));
    return { term: TERM, total_credits: creditsOf(db, studentId), max_credits: 18, sections };
  }
  function search(db, q) {
    const k = (q || '').trim().toLowerCase();
    return Object.keys(db.sections)
      .map(id => sectionView(db, id))
      .filter(v => !k || v.title.toLowerCase().includes(k) || v.section_id.toLowerCase().includes(k)
        || v.course_id.toLowerCase().includes(k) || v.instructor.toLowerCase().includes(k));
  }

  /* ---------- registration rules (spec section 6, same order) ---------- */
  function addEnrollment(db, me, rawId) {
    if (me.role !== 'student') return fail(403, 'FORBIDDEN');
    const sectionId = String(rawId || '').trim().toUpperCase();
    const target = db.sections[sectionId];
    if (!target) return fail(404, 'SECTION_NOT_FOUND');

    const mine = myEnrollments(db, me.id);
    if (mine.some(e => e.section === sectionId)) return fail(409, 'ALREADY_ENROLLED');

    const sameCourse = mine.find(e => db.sections[e.section].course === target.course);
    if (sameCourse) return fail(409, 'SAME_COURSE', { existing_section: sameCourse.section });

    const current = creditsOf(db, me.id);
    const add = db.courses[target.course].credits;
    if (current + add > 18) return fail(409, 'CREDIT_LIMIT', { current_credits: current, section_credits: add });

    for (const e of mine) {
      const other = db.sections[e.section];
      for (const a of other.meetings) for (const b of target.meetings) {
        // overlap: same day and new.start < old.end and old.start < new.end
        if (a.day === b.day && b.start < a.end && a.start < b.end) {
          return fail(409, 'SCHEDULE_CONFLICT', {
            conflict_with: e.section, conflict_title: db.courses[other.course].title,
          });
        }
      }
    }

    if (db.enrollments.filter(e => e.section === sectionId).length >= target.capacity) {
      return fail(409, 'SECTION_FULL');
    }

    db.enrollments.push({ student: me.id, section: sectionId, grade: null });
    save(db);
    return ok({ ok: true, section_id: sectionId, total_credits: current + add, email: 'queued' }, 201);
  }

  function dropEnrollment(db, me, rawId) {
    if (me.role !== 'student') return fail(403, 'FORBIDDEN');
    const sectionId = String(rawId || '').trim().toUpperCase();
    const i = db.enrollments.findIndex(e => e.student === me.id && e.section === sectionId);
    if (i < 0) return fail(404, 'NOT_ENROLLED');
    if (db.enrollments[i].grade) return fail(409, 'GRADED');
    db.enrollments.splice(i, 1);
    save(db);
    return ok({ ok: true, section_id: sectionId, total_credits: creditsOf(db, me.id) });
  }

  function roster(db, me, sectionId) {
    const s = db.sections[sectionId];
    if (!s) return fail(404, 'SECTION_NOT_FOUND');
    if (me.role !== 'instructor' || s.instructor !== me.id) return fail(403, 'FORBIDDEN');
    const students = db.enrollments.filter(e => e.section === sectionId)
      .map(e => ({ student_id: e.student, ...db.students[e.student], grade: e.grade }));
    return ok({ ...sectionView(db, sectionId), students });
  }

  function setGrade(db, me, sectionId, studentId, grade) {
    const s = db.sections[sectionId];
    if (!s) return fail(404, 'SECTION_NOT_FOUND');
    if (me.role !== 'instructor' || s.instructor !== me.id) return fail(403, 'FORBIDDEN');
    const e = db.enrollments.find(x => x.section === sectionId && x.student === studentId);
    if (!e) return fail(404, 'NOT_ENROLLED');
    if (grade && !GRADES.includes(grade)) return fail(422, 'BAD_GRADE', { message: 'Invalid grade.' });
    e.grade = grade || null;
    save(db);
    return ok({ ok: true, section_id: sectionId, student_id: studentId, grade: e.grade });
  }

  /* ---------- fake chatbot (keyword rules, NOT an LLM) ---------- */
  const SECTION_RE = /\b([A-Z]{2,4}\d{3})(?:-([A-Z]))?\b/i;

  function findSections(db, text) {
    const m = text.match(SECTION_RE);
    if (m) {
      const course = m[1].toUpperCase();
      if (m[2]) return [course + '-' + m[2].toUpperCase()].filter(id => db.sections[id]);
      return Object.keys(db.sections).filter(id => db.sections[id].course === course);
    }
    const words = text.toLowerCase().replace(/[^a-z0-9 ]/g, ' ')
      .replace(/\b(please|add|enroll|register|drop|remove|withdraw|me|in|into|to|from|for|the|course|class|my|schedule|i|want|would|like|can|you)\b/g, ' ')
      .trim().replace(/\s+/g, ' ');
    if (!words) return [];
    return Object.keys(db.sections).filter(id => db.courses[db.sections[id].course].title.toLowerCase().includes(words));
  }

  function chatStudent(db, me, text) {
    const t = text.toLowerCase();
    const list = ids => ids.map(id => {
      const v = sectionView(db, id);
      return `• ${id} ${v.title} (${v.credits} cr) — ${formatMeetings(v.meetings)}`;
    }).join('\n');

    if (/\b(add|enroll|register|take)\b/.test(t)) {
      const ids = findSections(db, text);
      if (!ids.length) return "I couldn't find that course. Try a course ID like DB101 or ask me to search.";
      if (ids.length > 1) return `There are ${ids.length} sections. Which one do you want?\n${list(ids)}`;
      const r = addEnrollment(db, me, ids[0]);
      if (r.data.ok) return `Registration confirmed: ${ids[0]}. You now have ${r.data.total_credits} credits. A confirmation email will be sent.`;
      return `Registration rejected: ${errorMessage({ data: r.data, status: r.status })}`;
    }
    if (/\b(drop|remove|withdraw|cancel)\b/.test(t)) {
      const mine = myEnrollments(db, me.id).map(e => e.section);
      const ids = findSections(db, text).filter(id => mine.includes(id));
      if (!ids.length) return "You are not enrolled in that course.";
      const r = dropEnrollment(db, me, ids[0]);
      if (r.data.ok) return `Dropped ${ids[0]}. You now have ${r.data.total_credits} credits.`;
      return `Could not drop: ${errorMessage({ data: r.data, status: r.status })}`;
    }
    if (/\b(schedule|my courses|enrolled|credits|timetable)\b/.test(t)) {
      const ids = myEnrollments(db, me.id).map(e => e.section);
      if (!ids.length) return 'You are not enrolled in any course yet.';
      return `You have ${creditsOf(db, me.id)} credits this term:\n${list(ids)}`;
    }
    if (/\b(search|find|show|list|what|which|any)\b/.test(t)) {
      const kw = t.replace(/\b(search|find|show|list|what|which|any|courses?|about|for|me|are|there|is|on|the|classes?)\b/g, ' ').trim();
      const ids = search(db, kw).map(v => v.section_id);
      if (!ids.length) return `No courses match "${kw}".`;
      return `I found ${ids.length} section(s):\n${list(ids.slice(0, 8))}`;
    }
    return 'I can help you add or drop courses. Try "Add Database Systems", "Drop AI201-A", "Find courses about data" or "Show my schedule".';
  }

  function chatInstructor(db, me, text) {
    const t = text.toLowerCase();
    const m = text.match(SECTION_RE);
    const sectionId = m && m[2] ? `${m[1]}-${m[2]}`.toUpperCase() : null;
    const studentM = text.match(/\bS\d{3}\b/i);
    const gradeM = text.match(/(?:^|\s)(A\+|A-|A|B\+|B-|B|C\+|C-|C|D|F)(?=\s|$|[.,!])/);

    if (/\b(grade|give|set|assign|update)\b/.test(t) && studentM && gradeM && sectionId) {
      const r = setGrade(db, me, sectionId, studentM[0].toUpperCase(), gradeM[1]);
      if (r.data.ok) return `Saved: ${r.data.student_id} got ${r.data.grade} in ${sectionId}.`;
      return `Could not save the grade: ${errorMessage({ data: r.data, status: r.status })}`;
    }
    if (/\b(roster|students|who|enrolled|list)\b/.test(t)) {
      if (!sectionId) return 'Which section? For example: "Show the roster of DB101-A".';
      const r = roster(db, me, sectionId);
      if (!r.data.students) return errorMessage({ data: r.data, status: r.status });
      if (!r.data.students.length) return `No students in ${sectionId} yet.`;
      return `${sectionId} has ${r.data.students.length} student(s):\n` +
        r.data.students.map(s => `• ${s.student_id} ${s.name} — ${s.grade || 'no grade'}`).join('\n');
    }
    return 'Try "Show the roster of DB101-A" or "Give S003 an A in DB101-A".';
  }

  /* ---------- router ---------- */
  async function handle(method, fullPath, body = {}) {
    await sleep(120);
    const [path, query] = fullPath.split('?');
    const params = new URLSearchParams(query || '');
    const db = load();
    const me = session();
    let m;

    if (method === 'POST' && path === '/api/login') {
      const u = db.users.find(x => x.username === body.username && x.password === body.password);
      if (!u) return fail(401, 'BAD_LOGIN');
      const name = u.role === 'student' ? db.students[u.id].name : db.instructors[u.id].name;
      sessionStorage.setItem(SESSION_KEY, JSON.stringify({ id: u.id, role: u.role, name }));
      return ok({ ok: true, role: u.role, name });
    }
    if (!me) return fail(401, 'NOT_LOGGED_IN');

    if (method === 'POST' && path === '/api/logout') { sessionStorage.removeItem(SESSION_KEY); return ok({ ok: true }); }
    if (method === 'GET' && path === '/api/me') return ok({ user_id: me.id, name: me.name, role: me.role });
    if (method === 'GET' && path === '/api/courses') return ok(search(db, params.get('q')));

    if (path === '/api/enrollments' && method === 'GET') {
      if (me.role !== 'student') return fail(403, 'FORBIDDEN');
      return ok(enrollmentSummary(db, me.id));
    }
    if (path === '/api/enrollments' && method === 'POST') return addEnrollment(db, me, body.section_id);
    if ((m = path.match(/^\/api\/enrollments\/([^/]+)$/)) && method === 'DELETE') {
      return dropEnrollment(db, me, decodeURIComponent(m[1]));
    }

    if (method === 'GET' && path === '/api/instructor/sections') {
      if (me.role !== 'instructor') return fail(403, 'FORBIDDEN');
      return ok(Object.keys(db.sections).filter(id => db.sections[id].instructor === me.id).map(id => sectionView(db, id)));
    }
    if ((m = path.match(/^\/api\/sections\/([^/]+)\/roster$/)) && method === 'GET') {
      return roster(db, me, decodeURIComponent(m[1]));
    }
    if ((m = path.match(/^\/api\/sections\/([^/]+)\/grades\/([^/]+)$/)) && method === 'PUT') {
      return setGrade(db, me, decodeURIComponent(m[1]), decodeURIComponent(m[2]), body.grade);
    }

    if (method === 'POST' && path === '/api/chat') {
      await sleep(500);
      const text = String(body.message || '');
      const answer = me.role === 'student' ? chatStudent(db, me, text) : chatInstructor(db, me, text);
      return ok({ answer });
    }
    return fail(404, 'NOT_FOUND', { message: `Mock has no route for ${method} ${path}` });
  }

  return { handle, accounts: SEED.users.map(u => ({ username: u.username, password: u.password, role: u.role })) };
})();
