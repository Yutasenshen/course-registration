-- schema.sql - University Course Registration System (spec section 5)
-- Run:  psql -d course_reg -f db/schema.sql
-- Re-running drops and recreates everything (all data is lost).

DROP VIEW  IF EXISTS course_catalog;
DROP TABLE IF EXISTS email_outbox, enrollments, schedules, sections, course_topics, courses, users, instructors, students CASCADE;

CREATE TABLE students (
  student_id  VARCHAR(10) PRIMARY KEY,
  name        TEXT NOT NULL,
  email       TEXT NOT NULL UNIQUE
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

CREATE TABLE courses (
  course_id   VARCHAR(10) PRIMARY KEY,
  title       TEXT NOT NULL,
  credits     SMALLINT NOT NULL CHECK (credits > 0),
  description TEXT
);

-- Topics of a course (many-to-many style: one row per course and topic), used to pick courses
-- that match a student's interests ("I want to get better at hardware" -> topic 'hardware').
CREATE TABLE course_topics (
  course_id VARCHAR(10) NOT NULL REFERENCES courses ON DELETE CASCADE,
  topic     VARCHAR(30) NOT NULL CHECK (topic = lower(topic)),
  PRIMARY KEY (course_id, topic)
);
CREATE INDEX course_topics_topic_idx ON course_topics (topic);

CREATE TABLE sections (
  section_id    VARCHAR(16) PRIMARY KEY,
  course_id     VARCHAR(10) NOT NULL REFERENCES courses,
  instructor_id VARCHAR(10) NOT NULL REFERENCES instructors,
  term          VARCHAR(12) NOT NULL,
  capacity      SMALLINT NOT NULL DEFAULT 60 CHECK (capacity > 0)
);

CREATE TABLE schedules (
  schedule_id SERIAL PRIMARY KEY,
  section_id  VARCHAR(16) NOT NULL REFERENCES sections ON DELETE CASCADE,
  day_of_week SMALLINT NOT NULL CHECK (day_of_week BETWEEN 1 AND 7),  -- 1 = Monday
  start_time  TIME NOT NULL,
  end_time    TIME NOT NULL,
  room        TEXT,
  CHECK (start_time < end_time)
);

CREATE TABLE enrollments (
  student_id  VARCHAR(10) REFERENCES students,
  section_id  VARCHAR(16) REFERENCES sections,
  grade       VARCHAR(2) CHECK (grade IN ('A+','A','A-','B+','B','B-','C+','C','C-','D','F')),
  enrolled_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (student_id, section_id)          -- cannot enroll in the same section twice
);

-- Written in the same transaction as an enrollment; mail/notifier.py sends it after COMMIT.
CREATE TABLE email_outbox (
  event_id         BIGSERIAL PRIMARY KEY,
  student_id       VARCHAR(10) NOT NULL REFERENCES students,
  section_id       VARCHAR(16) NOT NULL,
  event_type       TEXT NOT NULL CHECK (event_type IN ('ENROLLED', 'DROPPED')),
  status           TEXT NOT NULL DEFAULT 'PENDING'
                   CHECK (status IN ('PENDING', 'SENDING', 'SENT', 'FAILED')),
  attempts         SMALLINT NOT NULL DEFAULT 0,
  gmail_message_id TEXT,
  error            TEXT,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Read-only view for the agent's Text-to-SQL tool: catalog only, no grades or students.
CREATE VIEW course_catalog AS
SELECT s.section_id, c.course_id, c.title, c.credits, s.term, s.capacity,
       i.name AS instructor, sc.day_of_week, sc.start_time, sc.end_time, sc.room
FROM sections s
JOIN courses c     ON c.course_id = s.course_id
JOIN instructors i ON i.instructor_id = s.instructor_id
JOIN schedules sc  ON sc.section_id = s.section_id;
