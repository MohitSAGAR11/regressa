CREATE TABLE IF NOT EXISTS runs (
  id         TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  config     TEXT NOT NULL,
  cases      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS versions (
  run_id   TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  side     TEXT NOT NULL CHECK (side IN ('base', 'candidate')),
  label    TEXT NOT NULL,
  "commit" TEXT,
  dirty    INTEGER NOT NULL,
  env      TEXT NOT NULL,
  PRIMARY KEY (run_id, side)
);

CREATE TABLE IF NOT EXISTS trials (
  id          INTEGER PRIMARY KEY,
  run_id      TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  side        TEXT NOT NULL,
  case_id     TEXT NOT NULL,
  trial       INTEGER NOT NULL,
  status      TEXT NOT NULL,
  output      TEXT NOT NULL,
  error       TEXT,
  duration_ms INTEGER NOT NULL,
  usage       TEXT NOT NULL,
  UNIQUE (run_id, side, case_id, trial)
);

CREATE TABLE IF NOT EXISTS events (
  trial_id INTEGER NOT NULL REFERENCES trials(id) ON DELETE CASCADE,
  seq      INTEGER NOT NULL,
  kind     TEXT NOT NULL,
  body     TEXT NOT NULL,
  PRIMARY KEY (trial_id, seq)
);

CREATE TABLE IF NOT EXISTS check_results (
  trial_id INTEGER NOT NULL REFERENCES trials(id) ON DELETE CASCADE,
  idx      INTEGER NOT NULL,
  step     TEXT NOT NULL,
  status   TEXT NOT NULL,
  body     TEXT NOT NULL,
  PRIMARY KEY (trial_id, idx)
);

-- A person's answer to a judge question, for calibration.
CREATE TABLE IF NOT EXISTS labels (
  run_id     TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  side       TEXT NOT NULL,
  case_id    TEXT NOT NULL,
  trial      INTEGER NOT NULL,
  idx        INTEGER NOT NULL,
  passed     INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (run_id, side, case_id, trial, idx)
);
