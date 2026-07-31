-- 本地事件情报与房价建议；建议不等同于已发布价格。
CREATE TABLE IF NOT EXISTS market_events (
  event_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  event_type TEXT NOT NULL,
  start_date TEXT NOT NULL,
  end_date TEXT,
  venue TEXT NOT NULL,
  address TEXT NOT NULL,
  proximity_band TEXT NOT NULL,
  distance_note TEXT NOT NULL,
  impact_score REAL NOT NULL,
  source_confidence REAL NOT NULL,
  popularity_score INTEGER NOT NULL,
  evidence TEXT NOT NULL,
  warnings TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_market_events_start
  ON market_events(start_date, impact_score);

CREATE TABLE IF NOT EXISTS price_recommendations (
  id TEXT PRIMARY KEY,
  event_id TEXT NOT NULL,
  event_title TEXT NOT NULL,
  stay_date TEXT NOT NULL,
  room_type_code TEXT NOT NULL,
  room_type_name TEXT NOT NULL,
  standard_rate REAL NOT NULL,
  suggested_rate REAL NOT NULL,
  currency TEXT NOT NULL,
  occupancy_rate REAL NOT NULL,
  adjustment_percent REAL NOT NULL,
  confidence REAL NOT NULL,
  reason TEXT NOT NULL,
  warnings TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'proposed',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(event_id, stay_date, room_type_code),
  FOREIGN KEY (event_id) REFERENCES market_events(event_id)
);

CREATE INDEX IF NOT EXISTS idx_price_recommendations_stay
  ON price_recommendations(stay_date, status);
