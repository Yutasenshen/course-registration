-- seed.sql - demo data (same as static/js/mock.js).
-- Run after schema.sql:  psql -d course_reg -f db/seed.sql
-- Every account's password is "demo" (bcrypt hash below).
-- Change the student emails to your own test inbox before testing Gmail.

INSERT INTO students (student_id, name, email) VALUES
  ('S001', 'Amy Wang',   'amy@example.edu'),
  ('S002', 'Ben Lee',    'ben@example.edu'),
  ('S003', 'Cathy Chen', 'cathy@example.edu');

INSERT INTO instructors (instructor_id, name, email) VALUES
  ('T001', 'Dr. Lin',  'lin@example.edu'),
  ('T002', 'Dr. Chen', 'chen@example.edu');

INSERT INTO users (username, password_hash, role, student_id, instructor_id) VALUES
  ('student1', '$2b$10$aA75ibejNBAE16RumrXsQePgvL8TTs198Xyom.mq4cUV6LpbRW8.i', 'student',    'S001', NULL),
  ('student2', '$2b$10$aA75ibejNBAE16RumrXsQePgvL8TTs198Xyom.mq4cUV6LpbRW8.i', 'student',    'S002', NULL),
  ('teacher1', '$2b$10$aA75ibejNBAE16RumrXsQePgvL8TTs198Xyom.mq4cUV6LpbRW8.i', 'instructor', NULL,   'T001'),
  ('teacher2', '$2b$10$aA75ibejNBAE16RumrXsQePgvL8TTs198Xyom.mq4cUV6LpbRW8.i', 'instructor', NULL,   'T002');

INSERT INTO courses (course_id, title, credits) VALUES
  ('DB101',  'Database Systems',            3),
  ('AI201',  'Artificial Intelligence',     3),
  ('WEB110', 'Web Programming',             3),
  ('CS102',  'Data Structures',             3),
  ('CS210',  'Operating Systems',           3),
  ('MA101',  'Linear Algebra',              3),
  ('CN220',  'Computer Networks',           3),
  ('NLP301', 'Natural Language Processing', 3),
  ('SE230',  'Software Engineering',        2),
  ('ST150',  'Statistics',                  2);

-- Topics used by the chatbot's auto-select (plan_courses) to match a student's interests.
INSERT INTO course_topics (course_id, topic) VALUES
  ('DB101', 'data'),
  ('DB101', 'databases'),
  ('DB101', 'sql'),
  ('DB101', 'systems'),
  ('DB101', 'backend'),
  ('AI201', 'ai'),
  ('AI201', 'machine-learning'),
  ('AI201', 'algorithms'),
  ('AI201', 'math'),
  ('WEB110', 'web'),
  ('WEB110', 'frontend'),
  ('WEB110', 'backend'),
  ('WEB110', 'programming'),
  ('CS102', 'algorithms'),
  ('CS102', 'programming'),
  ('CS102', 'data'),
  ('CS210', 'systems'),
  ('CS210', 'hardware'),
  ('CS210', 'concurrency'),
  ('CS210', 'low-level'),
  ('MA101', 'math'),
  ('MA101', 'ai'),
  ('CN220', 'networking'),
  ('CN220', 'systems'),
  ('CN220', 'hardware'),
  ('CN220', 'internet'),
  ('NLP301', 'ai'),
  ('NLP301', 'machine-learning'),
  ('NLP301', 'language'),
  ('SE230', 'software'),
  ('SE230', 'teamwork'),
  ('SE230', 'programming'),
  ('ST150', 'math'),
  ('ST150', 'data'),
  ('ST150', 'ai');

INSERT INTO sections (section_id, course_id, instructor_id, term, capacity) VALUES
  ('DB101-A',  'DB101',  'T001', '2026-Fall', 40),
  ('DB101-B',  'DB101',  'T001', '2026-Fall', 40),
  ('AI201-A',  'AI201',  'T002', '2026-Fall', 35),
  ('WEB110-A', 'WEB110', 'T001', '2026-Fall', 30),
  ('CS102-A',  'CS102',  'T002', '2026-Fall', 50),
  ('CS210-A',  'CS210',  'T001', '2026-Fall', 50),
  ('MA101-A',  'MA101',  'T002', '2026-Fall', 60),
  ('CN220-A',  'CN220',  'T001', '2026-Fall', 40),
  ('NLP301-A', 'NLP301', 'T002', '2026-Fall', 2),    -- full after seed: tests SECTION_FULL
  ('SE230-A',  'SE230',  'T001', '2026-Fall', 45),
  ('ST150-A',  'ST150',  'T002', '2026-Fall', 60);

-- day_of_week: 1 = Monday ... 5 = Friday
INSERT INTO schedules (section_id, day_of_week, start_time, end_time, room) VALUES
  ('DB101-A',  1, '09:00', '12:00', 'R301'),
  ('DB101-B',  3, '13:00', '16:00', 'R301'),
  ('AI201-A',  1, '10:00', '12:00', 'R402'),   -- overlaps DB101-A: tests SCHEDULE_CONFLICT
  ('AI201-A',  4, '10:00', '11:00', 'R402'),
  ('WEB110-A', 1, '12:00', '15:00', 'Lab1'),   -- starts when DB101-A ends: NOT a conflict
  ('CS102-A',  2, '09:00', '12:00', 'R201'),
  ('CS210-A',  4, '13:00', '16:00', 'R205'),
  ('MA101-A',  2, '13:00', '16:00', 'R101'),
  ('CN220-A',  5, '09:00', '12:00', 'R303'),
  ('NLP301-A', 3, '09:00', '12:00', 'R404'),
  ('SE230-A',  5, '13:00', '15:00', 'R206'),
  ('ST150-A',  3, '16:00', '18:00', 'R102');

-- S002 starts with 16 credits: adding any 3-credit course hits the 18-credit limit.
INSERT INTO enrollments (student_id, section_id, grade) VALUES
  ('S002', 'CS102-A',  NULL),
  ('S002', 'MA101-A',  NULL),
  ('S002', 'CS210-A',  NULL),
  ('S002', 'CN220-A',  NULL),
  ('S002', 'SE230-A',  NULL),
  ('S002', 'ST150-A',  NULL),
  ('S003', 'DB101-A',  'A-'),
  ('S003', 'NLP301-A', NULL),
  ('S001', 'NLP301-A', NULL);
