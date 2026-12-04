// api.js — every page talks to the backend through api().
//
// USE_MOCK = true  → no backend needed: requests are answered by mock.js
//                    (fake data kept in this browser tab's sessionStorage).
// USE_MOCK = false → real requests to the FastAPI backend (same origin).
// Automatic: opening index.html by double-click (file://) uses the mock;
// opening http://localhost:8000/ (served by FastAPI) uses the real backend.
const USE_MOCK = location.protocol === 'file:';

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
async function api(method, path, body, opts = {}) {
  let status, data;

  if (USE_MOCK) {
    ({ status, data } = await MockServer.handle(method, path, body));
  } else {
    let res;
    try {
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

  if (status === 401 && !opts.noRedirect) {
    location.href = 'index.html';
  }
  if (status >= 400) throw new ApiError(status, data);
  return data;
}

/** Turn an ApiError (or any error) into a message a user can read. */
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
  }
  if (err && err.status === 0) return 'Cannot reach the server. Is uvicorn running?';
  if (err && err.status >= 500 && !d.message) return `Server error (${err.status}). Check the uvicorn window for details.`;
  return d.message || (err && err.message) || 'Something went wrong.';
}
