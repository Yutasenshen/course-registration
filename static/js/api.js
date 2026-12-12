// api.js — every page talks to the backend through api().
//
// USE_MOCK = true  → no backend needed: requests are answered by mock.js
//                    (fake data kept in this browser tab's sessionStorage).
// USE_MOCK = false → real requests to the FastAPI backend (same origin).
// Automatic: opening index.html by double-click (file://) uses the mock;
// opening http://localhost:8000/ (served by FastAPI) uses the real backend.
// 直接雙擊開啟 HTML 時用假資料，經由 FastAPI 開啟時連到真正的後端
const USE_MOCK = location.protocol === 'file:';

// API 錯誤：保存 HTTP 狀態碼與後端回傳的錯誤內容
class ApiError extends Error {
  constructor(status, data) {
    super('HTTP ' + status);
    this.status = status;
    // FastAPI's HTTPException wraps the body in {"detail": ...}
    this.data = (data && typeof data.detail === 'object') ? data.detail : (data || {});
  }
}

/**
 * Call the REST API.
 * @param {string} method  'GET' | 'POST' | 'PUT' | 'DELETE'
 * @param {string} path    e.g. '/api/enrollments'
 * @param {object} [body]  JSON body
 * @param {object} [opts]  { noRedirect: true } → don't jump to the login page on 401
 */
// 所有頁面共用的 API 呼叫函式
async function api(method, path, body, opts = {}) {
  let status, data;

  if (USE_MOCK) {
    ({ status, data } = await MockServer.handle(method, path, body));
  } else {
    let res;
    try {
      // 送出 JSON 請求；credentials: 'same-origin' 讓瀏覽器自動帶上 session cookie
      res = await fetch(path, {
        method,
        credentials: 'same-origin',
        headers: body ? { 'Content-Type': 'application/json' } : {},
        body: body ? JSON.stringify(body) : undefined,
      });
    } catch {
      throw new ApiError(0, null); // server not running / network down
    }
    status = res.status;
    data = status === 204 ? null : await res.json().catch(() => null);
  }

  // 未登入（401）時跳回登入頁
  if (status === 401 && !opts.noRedirect) {
    location.href = 'index.html';
  }
  if (status >= 400) throw new ApiError(status, data);
  return data;
}

/** Turn an ApiError (or any error) into a message a user can read. */
// 把後端的錯誤代碼轉成使用者看得懂的訊息
function errorMessage(err) {
  const d = (err && err.data) || {};
  switch (d.code) {
    case 'CREDIT_LIMIT':
      return `Credit limit: ${d.current_credits} + ${d.section_credits} would exceed 18 credits.`;
    case 'SCHEDULE_CONFLICT':
      return `Time conflict with ${d.conflict_with}${d.conflict_title ? ' (' + d.conflict_title + ')' : ''}`
        + (d.conflict_slot ? `: both meet in ${d.conflict_slot}.` : '.');
    case 'GRADUATE_ONLY':
      return d.open_year
        ? `Graduate course: open only to year ${d.open_year}+ undergraduates${d.open_own_dept ? ' of ' + d.department : ''}.`
        : 'Graduate course: not open to undergraduate students.';
    case 'UNDERGRADUATE_ONLY': return 'Master students can only take graduate courses.';
    case 'DEPARTMENT_RESTRICTED':
      return (d.only_depts && d.only_depts.length)
        ? `Only students of ${d.only_depts.join(', ')} may take this section.`
        : `Students of ${(d.excluded_depts || []).join(', ')} may not take this section.`;
    case 'ID_PARITY': return `Only for students whose student ID ends in an ${d.id_parity} number.`;
    case 'ALREADY_ENROLLED':  return 'You are already enrolled in this section.';
    case 'SAME_COURSE':       return `You already take another section of this course (${d.existing_section}).`;
    case 'SECTION_FULL':      return 'This section is full.';
    case 'SECTION_NOT_FOUND': return 'Section not found.';
    case 'NOT_ENROLLED':      return 'That student is not enrolled in this section.';
    case 'GRADED':            return 'This course already has a grade and cannot be dropped.';
    case 'FORBIDDEN':         return 'You do not have permission to do this.';
    case 'BAD_LOGIN':         return 'Wrong username or password.';
    case 'REGISTRATION_CLOSED':
      return d.state === 'not_open'
        ? `Add / drop opens on ${formatDateTime(d.opens_at)} (Taipei time).`
        : `Add / drop closed on ${formatDateTime(d.closes_at)} (Taipei time).`;
    case 'SECTION_CANCELLED': return 'This section has been cancelled.';
    case 'REASON_REQUIRED':   return 'Please give a reason.';
    case 'ROOM_CONFLICT':
      return 'Room already in use: ' + (d.conflicts || []).map(c => `${c.room} ${c.slot} by ${c.section_id}`).join(', ') + '.';
    case 'INSTRUCTOR_CONFLICT':
      return 'Instructor already teaching then: ' + (d.conflicts || []).map(c => `${c.instructor} ${c.slot} (${c.section_id})`).join(', ') + '.';
    case 'CAPACITY_BELOW_ENROLLED': return `Capacity cannot be lower than the ${d.enrolled} students already enrolled.`;
    case 'HAS_GRADES':        return 'Some students already have a grade in this section; it cannot be cancelled.';
    case 'ALREADY_CANCELLED': return 'This section is already cancelled.';
    case 'NOT_CANCELLED':     return 'This section is not cancelled.';
    case 'SECTION_EXISTS':    return `Section ${d.section_id} already exists.`;
    case 'COURSE_EXISTS':     return 'This course code already exists.';
    case 'COURSE_DEPT_MISMATCH': return 'The first two letters of the course code must be the department code.';
    case 'BAD_COURSE_ID':     return 'Course code format: 2 letters + 4 characters, e.g. ET4999.';
    case 'BAD_SECTION_ID':    return 'Section code format: course code + 3 digits starting with 0, 3, 5 or 7.';
    case 'PERIOD_ORDER':      return 'The closing time must be after the opening time.';
    case 'BAD_TIME':          return 'Please enter a valid date and time.';
    case 'STUDENT_NOT_FOUND': return 'Student not found.';
    case 'CANNOT_CHANGE_SELF': return 'You cannot disable your own account.';
    case 'BAD_PASSWORD':      return 'Password must be 4 to 72 characters.';
    case 'BAD_CAPACITY':      return 'Capacity must be between 1 and 999.';
    case 'UNKNOWN_INSTRUCTOR': return 'Unknown instructor: ' + (d.instructors || []).join(', ');
  }
  if (err && err.status === 0) return 'Cannot reach the server. Is uvicorn running?';
  if (err && err.status >= 500 && !d.message) return `Server error (${err.status}). Check the uvicorn window for details.`;
  return d.message || (err && err.message) || 'Something went wrong.';
}
