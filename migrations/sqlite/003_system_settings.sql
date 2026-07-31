-- 管理员可调整的运行策略，例如脱敏对话保留天数。
CREATE TABLE IF NOT EXISTS system_settings (
  `key` TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_by TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
