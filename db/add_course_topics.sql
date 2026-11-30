-- add_course_topics.sql - add the course_topics table to an EXISTING database, keeping all data.
-- New setups do not need this: schema.sql + seed.sql already contain it.
-- Run once:  psql -U postgres -d course_reg -f db/add_course_topics.sql
-- Safe to run again (IF NOT EXISTS / ON CONFLICT DO NOTHING).

CREATE TABLE IF NOT EXISTS course_topics (
  course_id VARCHAR(10) NOT NULL REFERENCES courses ON DELETE CASCADE,
  topic     VARCHAR(30) NOT NULL CHECK (topic = lower(topic)),
  PRIMARY KEY (course_id, topic)
);
CREATE INDEX IF NOT EXISTS course_topics_topic_idx ON course_topics (topic);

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
  ('ST150', 'ai')
ON CONFLICT DO NOTHING;
