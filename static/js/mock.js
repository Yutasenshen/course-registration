// mock.js — a fake backend so the frontend can be developed before FastAPI exists.
// It answers the same URLs, with the same JSON shapes and error codes, as the
// REST API in the spec (section 9), and applies the same registration rules
// (section 6). Data lives in sessionStorage, so it resets when the tab closes.
// Once the real backend works, set USE_MOCK = false in api.js; this file can stay.

const MockServer = (() => {
  const TERM = '1151';
  const DB_KEY = 'mock_db_v2';
  const SESSION_KEY = 'mock_session_v2';

  /* NTUST periods -> clock times, and 'W6,W7' + room -> meeting objects (same shape as the API). */
  const PERIODS = { 0: ['07:10', '08:00'], 1: ['08:10', '09:00'], 2: ['09:10', '10:00'], 3: ['10:20', '11:10'],
    4: ['11:20', '12:10'], 5: ['12:20', '13:10'], 6: ['13:20', '14:10'], 7: ['14:20', '15:10'], 8: ['15:30', '16:20'],
    9: ['16:30', '17:20'], 10: ['17:30', '18:20'], A: ['18:25', '19:15'], B: ['19:20', '20:10'], C: ['20:15', '21:05'],
    D: ['21:10', '22:00'] };
  const slots = (codes, room) => codes.split(',').map(code => ({
    code, day: 'MTWRFSU'.indexOf(code[0]) + 1, period: code.slice(1),
    start: PERIODS[code.slice(1)][0], end: PERIODS[code.slice(1)][1], room }));

  /* ---------- seed data (a small part of db/seed.sql; eligibility rules are not simulated) ---------- */
  const SEED = {
    users: [
      { username: 'B11202012', password: 'demo', role: 'student', id: 'B11202012' },
      { username: 'B11315027', password: 'demo', role: 'student', id: 'B11315027' },
      { username: 'T0192', password: 'demo', role: 'instructor', id: 'T0192' },
      { username: 'T0141', password: 'demo', role: 'instructor', id: 'T0141' },
    ],
    students: {
      B11202012: { name: 'Amy Wang', email: 'b11202012@example.edu' },
      B11315027: { name: 'Ben Lee', email: 'b11315027@example.edu' },
    },
    instructors: {
      T0192: { name: 'Yu-Chi Lai', email: 't0192@example.edu' },
      T0141: { name: 'Shin-Ming Cheng', email: 't0141@example.edu' },
      T0079: { name: 'Jen-Wei Hsieh', email: 't0079@example.edu' },
      T0154: { name: 'Tien-Ruey Hsiang', email: 't0154@example.edu' },
      T0072: { name: 'Huei-Wen Ferng', email: 't0072@example.edu' },
      T0127: { name: 'Peter S. Wang', email: 't0127@example.edu' },
      T0066: { name: 'Hsing-Kuo Pao', email: 't0066@example.edu' },
      T0160: { name: 'TU, YA-LUN', email: 't0160@example.edu' },
      T0063: { name: 'HSIEH, LI-JEN', email: 't0063@example.edu' },
    },
    courses: {
      CS3003: { title: 'Discrete Mathematics', credits: 3 },
      CS3004: { title: 'Introduction to Computer Networks', credits: 3 },
      CS3009: { title: 'Operating Systems', credits: 3 },
      CS3025: { title: 'Software Engineering', credits: 3 },
      CS3026: { title: 'Introduction to Computer Graphics', credits: 3 },
      CS3901: { title: 'Laboratory of Introduction to Computer Graphics', credits: 1 },
      CS3008: { title: 'Introduction to Artificial Intelligence', credits: 3 },
      DTG008: { title: 'Animation Appreciation Analysis and Script Design', credits: 2, ge_area: 'C' },
      ET4209: { title: 'Semiconductor Devices', credits: 3 },
    },
    sections: {
      CS3003301: { course: 'CS3003', instructor: 'T0154', capacity: 80, meetings: slots('W9,R3,R4', 'TR-309') },
      CS3004301: { course: 'CS3004', instructor: 'T0072', capacity: 51, meetings: [...slots('M1,M2', 'TR-410'), ...slots('W3', 'TR-212')] },
      CS3009301: { course: 'CS3009', instructor: 'T0141', capacity: 55, meetings: [...slots('M6,M7', 'TR-313'), ...slots('T8', 'TR-409-2')] },
      CS3009302: { course: 'CS3009', instructor: 'T0079', capacity: 53, meetings: slots('M6,M7,T8', 'TR-409-1') },
      CS3025301: { course: 'CS3025', instructor: 'T0127', capacity: 55, meetings: slots('R6,R7,R8', 'TR-411') },
      CS3026701: { course: 'CS3026', instructor: 'T0192', capacity: 53, meetings: slots('W6,W7,W8', 'LB-001') },
      CS3901701: { course: 'CS3901', instructor: 'T0192', capacity: 55, meetings: slots('M9,M10', 'LB-001') },
      CS3008701: { course: 'CS3008', instructor: 'T0066', capacity: 55, meetings: [...slots('T2', 'TR-211'), ...slots('R6,R7', 'T4-403')] },
      DTG008301: { course: 'DTG008', instructor: 'T0160', capacity: 50, meetings: slots('T6,T7', 'TR-616') },
      ET4209701: { course: 'ET4209', instructor: 'T0063', capacity: 55, meetings: [...slots('T8', 'IB-308'), ...slots('W3,W4', 'IB-308')] },
    },
    // Ben (B11315027) starts with 16 credits -> good for testing the 18-credit limit.
    enrollments: ['CS3003301', 'CS3004301', 'CS3009301', 'CS3025301', 'CS3026701', 'CS3901701']
      .map(section => ({ student: 'B11315027', section, grade: null })),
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
      level: c.ge_area ? 'general' : 'undergraduate', ge_area: c.ge_area || null,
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
  function search(db, q, dept, area) {
    const k = (q || '').trim().toLowerCase();
    return Object.keys(db.sections)
      .map(id => sectionView(db, id))
      .filter(v => !k || v.title.toLowerCase().includes(k) || v.section_id.toLowerCase().includes(k)
        || v.course_id.toLowerCase().includes(k) || v.instructor.toLowerCase().includes(k))
      .filter(v => !dept || (dept === 'GEN' ? v.level === 'general' : v.course_id.startsWith(dept)))
      .filter(v => !area || v.ge_area === area);
  }
  const FILTERS = {
    departments: [
      { code: 'CS', name: 'Computer Science and Information Engineering', sections: 8 },
      { code: 'ET', name: 'Electronic and Computer Engineering', sections: 1 },
    ],
    general: { code: 'GEN', name: 'General Education', sections: 1 },
    areas: [['A', 'Humanities and Thinking'], ['B', 'Contemporary Civilization'], ['C', 'Aesthetics and Life Wisdom'],
      ['D', 'Social Cultures and History'], ['E', 'Community and Relationship'], ['F', 'Nature Science and Life Science']]
      .map(([area, name]) => ({ area, name, sections: area === 'C' ? 1 : 0 })),
  };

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
        // overlap: both use the same class period (same weekday letter and period, e.g. W6)
        if (a.code === b.code) {
          return fail(409, 'SCHEDULE_CONFLICT', {
            conflict_with: e.section, conflict_title: db.courses[other.course].title, conflict_slot: a.code,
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
  const SECTION_RE = /\b([A-Z]{2}[0-9G]\d{2}[0-9A-Z])([0357]\d{2})?\b/i;   // CS3009 or CS3009301

  function findSections(db, text) {
    const m = text.match(SECTION_RE);
    if (m) {
      const course = m[1].toUpperCase();
      if (m[2]) return [course + m[2]].filter(id => db.sections[id]);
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
      if (!ids.length) return "I couldn't find that course. Try a course code like CS3009301 or ask me to search.";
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
    return 'I can help you add or drop courses. Try "Add Operating Systems", "Drop CS3009301", "Find courses about networks" or "Show my schedule".';
  }

  function chatInstructor(db, me, text) {
    const t = text.toLowerCase();
    const m = text.match(SECTION_RE);
    const sectionId = m && m[2] ? `${m[1]}${m[2]}`.toUpperCase() : null;
    const studentM = text.match(/\b[BM]\d{8}\b/i);
    const gradeM = text.match(/(?:^|\s)(A\+|A-|A|B\+|B-|B|C\+|C-|C|D|F)(?=\s|$|[.,!])/);

    if (/\b(grade|give|set|assign|update)\b/.test(t) && studentM && gradeM && sectionId) {
      const r = setGrade(db, me, sectionId, studentM[0].toUpperCase(), gradeM[1]);
      if (r.data.ok) return `Saved: ${r.data.student_id} got ${r.data.grade} in ${sectionId}.`;
      return `Could not save the grade: ${errorMessage({ data: r.data, status: r.status })}`;
    }
    if (/\b(roster|students|who|enrolled|list)\b/.test(t)) {
      if (!sectionId) return 'Which section? For example: "Show the roster of CS3026701".';
      const r = roster(db, me, sectionId);
      if (!r.data.students) return errorMessage({ data: r.data, status: r.status });
      if (!r.data.students.length) return `No students in ${sectionId} yet.`;
      return `${sectionId} has ${r.data.students.length} student(s):\n` +
        r.data.students.map(s => `• ${s.student_id} ${s.name} — ${s.grade || 'no grade'}`).join('\n');
    }
    return 'Try "Show the roster of CS3026701" or "Give B11315027 an A in CS3026701".';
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
      const u = db.users.find(x => x.username.toUpperCase() === String(body.username).toUpperCase()
        && x.password === body.password);
      if (!u) return fail(401, 'BAD_LOGIN');
      const name = u.role === 'student' ? db.students[u.id].name : db.instructors[u.id].name;
      sessionStorage.setItem(SESSION_KEY, JSON.stringify({ id: u.id, role: u.role, name }));
      return ok({ ok: true, role: u.role, name });
    }
    if (!me) return fail(401, 'NOT_LOGGED_IN');

    if (method === 'POST' && path === '/api/logout') { sessionStorage.removeItem(SESSION_KEY); return ok({ ok: true }); }
    if (method === 'GET' && path === '/api/me') return ok({ user_id: me.id, name: me.name, role: me.role });
    if (method === 'GET' && path === '/api/courses') return ok(search(db, params.get('q'), params.get('dept'), params.get('area')));
    if (method === 'GET' && path === '/api/course-filters') return ok(FILTERS);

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
