CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_type TEXT NOT NULL DEFAULT 'manual',
  title TEXT NOT NULL,
  content TEXT NOT NULL,
  path_or_url TEXT,
  knowledge_domain TEXT DEFAULT '其他',
  summary TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS interview_targets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  company_name TEXT NOT NULL,
  role_title TEXT NOT NULL,
  website_url TEXT,
  company_intro TEXT,
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS questions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  question_text TEXT NOT NULL,
  knowledge_domain TEXT NOT NULL,
  question_type TEXT NOT NULL DEFAULT 'technical',
  source_ids TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS answers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  question_id INTEGER NOT NULL,
  user_answer TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(question_id) REFERENCES questions(id)
);

CREATE TABLE IF NOT EXISTS reference_answers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  question_id INTEGER NOT NULL,
  answer_text TEXT NOT NULL,
  provider_ok INTEGER NOT NULL DEFAULT 0,
  notice TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(question_id) REFERENCES questions(id)
);

CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  answer_id INTEGER NOT NULL,
  total_score INTEGER NOT NULL,
  accuracy_score INTEGER DEFAULT 0,
  structure_score INTEGER DEFAULT 0,
  product_thinking_score INTEGER DEFAULT 0,
  ai_understanding_score INTEGER DEFAULT 0,
  personal_experience_score INTEGER DEFAULT 0,
  expression_score INTEGER DEFAULT 0,
  strengths TEXT,
  weaknesses TEXT,
  missing_points TEXT,
  better_answer TEXT,
  follow_up_risks TEXT,
  raw_json TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(answer_id) REFERENCES answers(id)
);

CREATE TABLE IF NOT EXISTS mistakes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  question_id INTEGER NOT NULL,
  answer_id INTEGER NOT NULL,
  review_id INTEGER NOT NULL,
  knowledge_domain TEXT NOT NULL,
  next_review_at TEXT NOT NULL,
  mastery_status TEXT NOT NULL DEFAULT '待复习',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(question_id) REFERENCES questions(id),
  FOREIGN KEY(answer_id) REFERENCES answers(id),
  FOREIGN KEY(review_id) REFERENCES reviews(id)
);

CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_type TEXT NOT NULL,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  overall_score INTEGER,
  summary TEXT
);

CREATE TABLE IF NOT EXISTS session_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL,
  question_id INTEGER,
  answer_id INTEGER,
  review_id INTEGER,
  order_index INTEGER NOT NULL,
  FOREIGN KEY(session_id) REFERENCES sessions(id)
);
