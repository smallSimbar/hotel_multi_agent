-- 本地事件情报与房价建议；建议不等同于已发布价格。
CREATE TABLE IF NOT EXISTS market_events (
  event_id VARCHAR(32) PRIMARY KEY,
  title VARCHAR(200) NOT NULL,
  event_type VARCHAR(32) NOT NULL,
  start_date DATE NOT NULL,
  end_date DATE,
  venue VARCHAR(160) NOT NULL,
  address VARCHAR(300) NOT NULL,
  proximity_band VARCHAR(16) NOT NULL,
  distance_note VARCHAR(300) NOT NULL,
  impact_score DOUBLE NOT NULL,
  source_confidence DOUBLE NOT NULL,
  popularity_score INTEGER NOT NULL,
  evidence LONGTEXT NOT NULL,
  warnings LONGTEXT NOT NULL,
  first_seen_at VARCHAR(40) NOT NULL,
  last_seen_at VARCHAR(40) NOT NULL,
  INDEX idx_market_events_start (start_date, impact_score)
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS price_recommendations (
  id VARCHAR(64) PRIMARY KEY,
  event_id VARCHAR(32) NOT NULL,
  event_title VARCHAR(200) NOT NULL,
  stay_date DATE NOT NULL,
  room_type_code VARCHAR(80) NOT NULL,
  room_type_name VARCHAR(160) NOT NULL,
  standard_rate DOUBLE NOT NULL,
  suggested_rate DOUBLE NOT NULL,
  currency VARCHAR(16) NOT NULL,
  occupancy_rate DOUBLE NOT NULL,
  adjustment_percent DOUBLE NOT NULL,
  confidence DOUBLE NOT NULL,
  reason VARCHAR(1000) NOT NULL,
  warnings LONGTEXT NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'proposed',
  created_at VARCHAR(40) NOT NULL,
  updated_at VARCHAR(40) NOT NULL,
  UNIQUE KEY uq_recommendation_event_stay_room
    (event_id, stay_date, room_type_code),
  INDEX idx_price_recommendations_stay (stay_date, status),
  CONSTRAINT fk_recommendation_event
    FOREIGN KEY (event_id) REFERENCES market_events(event_id)
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
