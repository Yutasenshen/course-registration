-- schema.sql - University Course Registration System (spec section 5)
-- Course data: the real NTUST timetable of term 1151 (academic year 115, fall) for five departments.
-- Run:  psql -d course_reg -f db/schema.sql   then   psql -d course_reg -f db/seed.sql
-- Re-running drops and recreates everything (all data is lost).

DROP VIEW  IF EXISTS course_catalog;
DROP TABLE IF EXISTS email_outbox, enrollments, section_dept_rules, section_slots, section_instructors,
                     schedules, sections, course_topics, courses, users, instructors, students,
                     periods, ge_areas, departments CASCADE;

-- Departments and other course-offering units. dept_code is the prefix of course codes (ET1003301),
-- id_code is digits 5-6 of a student ID (B112 02 0 12); NULL for units without students here
-- (e.g. TC, the Center for General Education).
CREATE TABLE departments (
  dept_code CHAR(2) PRIMARY KEY,
  id_code   CHAR(2) UNIQUE,
  name      TEXT NOT NULL
);

-- General education areas A-F (A = Humanities and Thinking ... F = Nature Science and Life Science).
CREATE TABLE ge_areas (
  area CHAR(1) PRIMARY KEY CHECK (area BETWEEN 'A' AND 'F'),
  name TEXT NOT NULL
);

-- NTUST class periods: a time slot is written as weekday letter + period, e.g. M3 = Monday 10:20-11:10.
-- Weekdays: M T W R F S U (Mon ... Sun).
CREATE TABLE periods (
  period     VARCHAR(2) PRIMARY KEY,
  sort_order SMALLINT NOT NULL UNIQUE,
  start_time TIME NOT NULL,
  end_time   TIME NOT NULL,
  CHECK (start_time < end_time)
);

-- Student ID: B = bachelor, M = master; 3 digits entry year; 2 digits department; 1 digit class; 2 digits seat.
-- Example B11202012 = bachelor, entered in 112, Electronic Engineering (02), class 0, seat 12.
-- The parts are generated from the ID, so they can never disagree with it.
CREATE TABLE students (
  student_id VARCHAR(10) PRIMARY KEY CHECK (student_id ~ '^[BM][0-9]{8}$'),
  name       TEXT NOT NULL,
  email      TEXT NOT NULL UNIQUE,
  degree     CHAR(1)  GENERATED ALWAYS AS (substr(student_id, 1, 1)) STORED,
  entry_year SMALLINT GENERATED ALWAYS AS (substr(student_id, 2, 3)::smallint) STORED,
  id_dept    CHAR(2)  GENERATED ALWAYS AS (substr(student_id, 5, 2)) STORED REFERENCES departments (id_code),
  class_no   SMALLINT GENERATED ALWAYS AS (substr(student_id, 7, 1)::smallint) STORED,
  seat_no    SMALLINT GENERATED ALWAYS AS (substr(student_id, 8, 2)::smallint) STORED
);

CREATE TABLE instructors (
  instructor_id VARCHAR(10) PRIMARY KEY,
  name          TEXT NOT NULL,
  email         TEXT NOT NULL UNIQUE
);

CREATE TABLE users (
  user_id       SERIAL PRIMARY KEY,
  username      TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('student', 'instructor')),
  student_id    VARCHAR(10) REFERENCES students,
  instructor_id VARCHAR(10) REFERENCES instructors,
  CHECK ((role = 'student'    AND student_id IS NOT NULL AND instructor_id IS NULL) OR
         (role = 'instructor' AND instructor_id IS NOT NULL AND student_id IS NULL))
);

-- course_id = the first 6 characters of the NTUST course code (CS1003 for section CS1003301).
-- level: undergraduate (number 1xxx-4xxx), graduate (5xxx and up), general (general education).
-- ge_area: the general education area of a general course, NULL otherwise.
CREATE TABLE courses (
  course_id   VARCHAR(6) PRIMARY KEY CHECK (course_id ~ '^[A-Z]{2}[0-9G][0-9]{2}[0-9A-Z]$'),
  dept_code   CHAR(2) NOT NULL REFERENCES departments,
  title       TEXT NOT NULL,
  credits     SMALLINT NOT NULL CHECK (credits > 0),
  level       TEXT NOT NULL CHECK (level IN ('undergraduate', 'graduate', 'general')),
  ge_area     CHAR(1) REFERENCES ge_areas,
  description TEXT,
  CHECK (ge_area IS NULL OR level = 'general')
);

-- Topics of a course (multivalued attribute: one row per course and topic), used to pick courses
-- that match a student's interests ("I want to get better at hardware" -> topic 'hardware').
CREATE TABLE course_topics (
  course_id VARCHAR(6) NOT NULL REFERENCES courses ON DELETE CASCADE,
  topic     VARCHAR(30) NOT NULL CHECK (topic = lower(topic)),
  PRIMARY KEY (course_id, topic)
);
CREATE INDEX course_topics_topic_idx ON course_topics (topic);

-- section_id = the full 9-character NTUST course code, e.g. CS1003301.
-- open_year: a graduate course that undergraduates in this year or above may add during add/drop
--            (open_own_dept = only those of the offering department). NULL = closed to undergraduates.
-- id_parity: only students whose seat number (last two digits of the ID) is odd / even.
CREATE TABLE sections (
  section_id    VARCHAR(9) PRIMARY KEY CHECK (section_id ~ '^[A-Z]{2}[0-9G][0-9]{2}[0-9A-Z][0357][0-9]{2}$'),
  course_id     VARCHAR(6) NOT NULL REFERENCES courses,
  term          VARCHAR(4) NOT NULL,
  required      BOOLEAN NOT NULL,
  capacity      SMALLINT NOT NULL CHECK (capacity > 0),
  open_year     SMALLINT CHECK (open_year BETWEEN 1 AND 4),
  open_own_dept BOOLEAN NOT NULL DEFAULT true,
  id_parity     TEXT CHECK (id_parity IN ('odd', 'even')),
  notes         TEXT,
  CHECK (substr(section_id, 1, 6) = course_id)
);

-- Several instructors may teach one section (many-to-many).
CREATE TABLE section_instructors (
  section_id    VARCHAR(9)  NOT NULL REFERENCES sections ON DELETE CASCADE,
  instructor_id VARCHAR(10) NOT NULL REFERENCES instructors,
  PRIMARY KEY (section_id, instructor_id)
);
CREATE INDEX section_instructors_instructor_idx ON section_instructors (instructor_id);

-- One row per class period of a section: W6 in TR-512 is (W, 6, TR-512).
-- Two sections overlap exactly when they share a (day, period).
CREATE TABLE section_slots (
  section_id VARCHAR(9) NOT NULL REFERENCES sections ON DELETE CASCADE,
  day        CHAR(1) NOT NULL CHECK (day IN ('M', 'T', 'W', 'R', 'F', 'S', 'U')),
  period     VARCHAR(2) NOT NULL REFERENCES periods,
  room       TEXT,
  PRIMARY KEY (section_id, day, period)
);
CREATE INDEX section_slots_time_idx ON section_slots (day, period);

-- Department rules of a section: 'only' = only students of the listed departments may add it,
-- 'excluded' = students of the listed departments may not.
CREATE TABLE section_dept_rules (
  section_id VARCHAR(9) NOT NULL REFERENCES sections ON DELETE CASCADE,
  dept_code  CHAR(2) NOT NULL REFERENCES departments,
  rule       TEXT NOT NULL CHECK (rule IN ('only', 'excluded')),
  PRIMARY KEY (section_id, dept_code)
);

CREATE TABLE enrollments (
  student_id  VARCHAR(10) REFERENCES students,
  section_id  VARCHAR(9)  REFERENCES sections,
  grade       VARCHAR(2) CHECK (grade IN ('A+','A','A-','B+','B','B-','C+','C','C-','D','F')),
  enrolled_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (student_id, section_id)          -- cannot enroll in the same section twice
);

-- Written in the same transaction as an enrollment; mail/notifier.py sends it after COMMIT.
CREATE TABLE email_outbox (
  event_id         BIGSERIAL PRIMARY KEY,
  student_id       VARCHAR(10) NOT NULL REFERENCES students,
  section_id       VARCHAR(9) NOT NULL,
  event_type       TEXT NOT NULL CHECK (event_type IN ('ENROLLED', 'DROPPED')),
  status           TEXT NOT NULL DEFAULT 'PENDING'
                   CHECK (status IN ('PENDING', 'SENDING', 'SENT', 'FAILED')),
  attempts         SMALLINT NOT NULL DEFAULT 0,
  gmail_message_id TEXT,
  error            TEXT,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Read-only view for the agent's Text-to-SQL tool: catalog only, no grades or students.
-- One row per class period (slot), e.g. ('CS1003301', ..., day 'W', period '6', slot 'W6').
CREATE VIEW course_catalog AS
SELECT s.section_id, c.course_id, c.title, c.credits, c.dept_code AS department, c.level, c.ge_area, s.term,
       s.capacity,
       (SELECT string_agg(i.name, ', ' ORDER BY i.name)
          FROM section_instructors si JOIN instructors i ON i.instructor_id = si.instructor_id
         WHERE si.section_id = s.section_id) AS instructor,
       sl.day, sl.period, sl.day || sl.period AS slot, p.start_time, p.end_time, sl.room
FROM sections s
JOIN courses c        ON c.course_id = s.course_id
JOIN section_slots sl ON sl.section_id = s.section_id
JOIN periods p        ON p.period = sl.period;
