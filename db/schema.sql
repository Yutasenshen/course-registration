-- schema.sql - University Course Registration System (spec section 5)
-- Course data: the real NTUST timetable of term 1151 (academic year 115, fall) for five departments.
-- Run:  psql -d course_reg -f db/schema.sql   then   psql -d course_reg -f db/seed.sql
-- Re-running drops and recreates everything (all data is lost).
SET client_encoding = 'UTF8';  -- the comments below are UTF-8 (Traditional Chinese); a Big5/cp950 console would reject them
-- 【重建】先刪掉舊的 view 與資料表，CASCADE 連同依賴它們的物件一起刪除
DROP VIEW  IF EXISTS course_catalog;
DROP TABLE IF EXISTS admin_log, registration_periods, email_outbox, enrollments, section_dept_rules, section_slots, section_instructors,
                     schedules, sections, course_topics, courses, users, instructors, students,
                     periods, ge_areas, departments CASCADE;

-- Departments and other course-offering units. dept_code is the prefix of course codes (ET1003301),
-- id_code is digits 5-6 of a student ID (B112 02 0 12); NULL for units without students here
-- (e.g. TC, the Center for General Education).
-- 【departments】系所代碼表：dept_code 是課號前兩碼，id_code 是學號第 5–6 碼
CREATE TABLE departments (
  dept_code CHAR(2) PRIMARY KEY,
  id_code   CHAR(2) UNIQUE,  -- 學號中的系所碼；UNIQUE 讓 students.id_dept 可以參照它
  name      TEXT NOT NULL
);

-- General education areas A-F (A = Humanities and Thinking ... F = Nature Science and Life Science).
-- 【ge_areas】通識向度 A–F；CHECK 限制只能是 A 到 F
CREATE TABLE ge_areas (
  area CHAR(1) PRIMARY KEY CHECK (area BETWEEN 'A' AND 'F'),
  name TEXT NOT NULL
);

-- NTUST class periods: a time slot is written as weekday letter + period, e.g. M3 = Monday 10:20-11:10.
-- Weekdays: M T W R F S U (Mon ... Sun).
-- 【periods】節次表：每一節的開始與結束時間，sort_order 用來排序節次
CREATE TABLE periods (
  period     VARCHAR(2) PRIMARY KEY,
  sort_order SMALLINT NOT NULL UNIQUE,
  start_time TIME NOT NULL,
  end_time   TIME NOT NULL,
  -- 確保開始時間早於結束時間
  CHECK (start_time < end_time)
);

-- Student ID: B = bachelor, M = master; 3 digits entry year; 2 digits department; 1 digit class; 2 digits seat.
-- Example B11202012 = bachelor, entered in 112, Electronic Engineering (02), class 0, seat 12.
-- The parts are generated from the ID, so they can never disagree with it.
-- 【students】學生；學號格式由 CHECK 正規表示式限制
CREATE TABLE students (
  student_id VARCHAR(10) PRIMARY KEY CHECK (student_id ~ '^[BM][0-9]{8}$'),  -- 學號必須是 B 或 M 開頭加 8 位數字
  name       TEXT NOT NULL,
  email      TEXT NOT NULL UNIQUE,
  -- 以下欄位是 generated columns：由學號自動算出並存起來，不能手動修改
  degree     CHAR(1)  GENERATED ALWAYS AS (substr(student_id, 1, 1)) STORED,  -- 學制：B 大學部、M 碩士班
  entry_year SMALLINT GENERATED ALWAYS AS (substr(student_id, 2, 3)::smallint) STORED,  -- 入學年度，例如 112
  id_dept    CHAR(2)  GENERATED ALWAYS AS (substr(student_id, 5, 2)) STORED REFERENCES departments (id_code),  -- 系所碼，並以外鍵確認系所存在
  class_no   SMALLINT GENERATED ALWAYS AS (substr(student_id, 7, 1)::smallint) STORED,
  seat_no    SMALLINT GENERATED ALWAYS AS (substr(student_id, 8, 2)::smallint) STORED
);

-- 【instructors】教師
CREATE TABLE instructors (
  instructor_id VARCHAR(10) PRIMARY KEY,
  name          TEXT NOT NULL,
  email         TEXT NOT NULL UNIQUE
);

-- 【users】登入帳號；密碼只存雜湊值，role 決定是學生或教師
CREATE TABLE users (
  user_id       SERIAL PRIMARY KEY,
  username      TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('student', 'instructor', 'admin')),
  student_id    VARCHAR(10) REFERENCES students,
  instructor_id VARCHAR(10) REFERENCES instructors,
  display_name  TEXT,                          -- 管理者的顯示名稱（學生與教師的名字在各自的表）
  active        BOOLEAN NOT NULL DEFAULT true, -- false 表示帳號已停用，不能登入
  -- 學生帳號對應一位學生、教師帳號對應一位教師，管理者兩者都不對應
  CHECK ((role = 'student'    AND student_id IS NOT NULL AND instructor_id IS NULL) OR
         (role = 'instructor' AND instructor_id IS NOT NULL AND student_id IS NULL) OR
         (role = 'admin'      AND student_id IS NULL AND instructor_id IS NULL))
);

-- course_id = the first 6 characters of the NTUST course code (CS1003 for section CS1003301).
-- level: undergraduate (number 1xxx-4xxx), graduate (5xxx and up), general (general education).
-- ge_area: the general education area of a general course, NULL otherwise.
-- 【courses】課程（不分班）；課號格式、學分與層級都用 CHECK 防呆
CREATE TABLE courses (
  course_id   VARCHAR(6) PRIMARY KEY CHECK (course_id ~ '^[A-Z]{2}[0-9G][0-9]{2}[0-9A-Z]$'),
  dept_code   CHAR(2) NOT NULL REFERENCES departments,
  title       TEXT NOT NULL,
  credits     SMALLINT NOT NULL CHECK (credits > 0),
  level       TEXT NOT NULL CHECK (level IN ('undergraduate', 'graduate', 'general')),
  ge_area     CHAR(1) REFERENCES ge_areas,
  description TEXT,
  -- 只有通識課可以有通識向度
  CHECK (ge_area IS NULL OR level = 'general')
);

-- Topics of a course (multivalued attribute: one row per course and topic), used to pick courses
-- that match a student's interests ("I want to get better at hardware" -> topic 'hardware').
-- 【course_topics】課程的興趣主題（多值屬性），自動選課依此挑課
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
-- 【sections】開班；一門課可以有多個班，班號是完整 9 碼課號
CREATE TABLE sections (
  section_id    VARCHAR(9) PRIMARY KEY CHECK (section_id ~ '^[A-Z]{2}[0-9G][0-9]{2}[0-9A-Z][0357][0-9]{2}$'),
  course_id     VARCHAR(6) NOT NULL REFERENCES courses,
  term          VARCHAR(4) NOT NULL,
  required      BOOLEAN NOT NULL,
  capacity      SMALLINT NOT NULL CHECK (capacity > 0),  -- 修課人數上限
  open_year     SMALLINT CHECK (open_year BETWEEN 1 AND 4),  -- 研究所課開放給幾年級以上的大學部學生；NULL 表示不開放
  open_own_dept BOOLEAN NOT NULL DEFAULT true,  -- true 表示只開放本系大學部
  id_parity     TEXT CHECK (id_parity IN ('odd', 'even')),  -- 學號單號或雙號限定；NULL 表示不限
  notes         TEXT,  -- 英文版課表的備註（Notes）
  notes_zh      TEXT,  -- 中文版課表的原始備註，例如 甲班／限29人／不接受旁聽
  status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'cancelled')),  -- 管理者取消開課後為 cancelled
  -- 班號前 6 碼必須等於課號
  CHECK (substr(section_id, 1, 6) = course_id)
);

-- Several instructors may teach one section (many-to-many).
-- 【section_instructors】開班與教師的多對多關係
CREATE TABLE section_instructors (
  section_id    VARCHAR(9)  NOT NULL REFERENCES sections ON DELETE CASCADE,
  instructor_id VARCHAR(10) NOT NULL REFERENCES instructors,
  PRIMARY KEY (section_id, instructor_id)
);
CREATE INDEX section_instructors_instructor_idx ON section_instructors (instructor_id);

-- One row per class period of a section: W6 in TR-512 is (W, 6, TR-512).
-- Two sections overlap exactly when they share a (day, period).
-- 【section_slots】上課時段：每班每一節存一列，衝堂判斷就是比對 (day, period)
CREATE TABLE section_slots (
  section_id VARCHAR(9) NOT NULL REFERENCES sections ON DELETE CASCADE,
  day        CHAR(1) NOT NULL CHECK (day IN ('M', 'T', 'W', 'R', 'F', 'S', 'U')),
  period     VARCHAR(2) NOT NULL REFERENCES periods,
  room       TEXT,
  -- 同一班同一節只能出現一次
  PRIMARY KEY (section_id, day, period)
);
-- 依 (day, period) 建索引，加快衝堂查詢
CREATE INDEX section_slots_time_idx ON section_slots (day, period);

-- Department rules of a section: 'only' = only students of the listed departments may add it,
-- 'excluded' = students of the listed departments may not.
-- 【section_dept_rules】系所限制：only 只開放給列出的系所，excluded 排除列出的系所
CREATE TABLE section_dept_rules (
  section_id VARCHAR(9) NOT NULL REFERENCES sections ON DELETE CASCADE,
  dept_code  CHAR(2) NOT NULL REFERENCES departments,
  rule       TEXT NOT NULL CHECK (rule IN ('only', 'excluded')),
  PRIMARY KEY (section_id, dept_code)
);

-- 【enrollments】選課紀錄與成績；成績只能是固定等第
CREATE TABLE enrollments (
  student_id  VARCHAR(10) REFERENCES students,
  section_id  VARCHAR(9)  REFERENCES sections,
  grade       VARCHAR(2) CHECK (grade IN ('A+','A','A-','B+','B','B-','C+','C','C-','D','F')),
  enrolled_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (student_id, section_id)          -- cannot enroll in the same section twice
);

-- Written in the same transaction as an enrollment; mail/notifier.py sends it after COMMIT.
-- 【email_outbox】待寄的確認信（outbox）；選課交易 COMMIT 後由 notifier 寄出
CREATE TABLE email_outbox (
  event_id         BIGSERIAL PRIMARY KEY,
  student_id       VARCHAR(10) NOT NULL REFERENCES students,
  section_id       VARCHAR(9) NOT NULL,
  -- ENROLLED 加選、DROPPED 退選、CANCELLED 取消開課（已自動退選）、CHANGED 上課時間或教室異動
  event_type       TEXT NOT NULL CHECK (event_type IN ('ENROLLED', 'DROPPED', 'CANCELLED', 'CHANGED')),
  note             TEXT,  -- 異動說明，例如原本與新的上課時間
  -- 寄送狀態：PENDING 待寄、SENDING 寄送中、SENT 已寄出、FAILED 失敗
  status           TEXT NOT NULL DEFAULT 'PENDING'
                   CHECK (status IN ('PENDING', 'SENDING', 'SENT', 'FAILED')),
  attempts         SMALLINT NOT NULL DEFAULT 0,  -- 已嘗試寄送的次數
  gmail_message_id TEXT,
  error            TEXT,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Read-only view for the agent's Text-to-SQL tool: catalog only, no grades or students.
-- One row per class period (slot), e.g. ('CS1003301', ..., day 'W', period '6', slot 'W6').
-- 【course_catalog】把開班、課程、教師與上課時段合成一張表，每一節一列
-- 聊天機器人的 Text-to-SQL 只能查詢這個 view，看不到學生與成績
-- 【registration_periods】加退選開放時段：每學期一段，只有在這段時間內學生可以加選與退選
-- 沒有這學期的資料時視為一直開放
CREATE TABLE registration_periods (
  term      VARCHAR(4) PRIMARY KEY,
  opens_at  TIMESTAMPTZ NOT NULL,
  closes_at TIMESTAMPTZ NOT NULL,
  CHECK (opens_at < closes_at)
);

-- 【admin_log】管理者操作紀錄：誰、什麼時間、做了什麼、改了什麼（detail 存修改前後的內容）
CREATE TABLE admin_log (
  log_id  BIGSERIAL PRIMARY KEY,
  at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  user_id INT REFERENCES users,
  action  TEXT NOT NULL,
  target  TEXT,
  detail  JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX admin_log_at_idx ON admin_log (at DESC);

CREATE VIEW course_catalog AS
SELECT s.section_id, c.course_id, c.title, c.credits, c.dept_code AS department, c.level, c.ge_area, s.term,
       s.capacity,
       -- 把同一班的多位教師名字合併成一個字串
       (SELECT string_agg(i.name, ', ' ORDER BY i.name)
          FROM section_instructors si JOIN instructors i ON i.instructor_id = si.instructor_id
         WHERE si.section_id = s.section_id) AS instructor,
       -- slot 是台科大節次寫法，例如 W6
       sl.day, sl.period, sl.day || sl.period AS slot, p.start_time, p.end_time, sl.room
FROM sections s
JOIN courses c        ON c.course_id = s.course_id
JOIN section_slots sl ON sl.section_id = s.section_id
JOIN periods p        ON p.period = sl.period
WHERE s.status = 'open';   -- 取消開課的班不會出現在聊天機器人的查詢中
