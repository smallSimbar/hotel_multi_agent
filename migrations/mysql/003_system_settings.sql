-- 管理员可调整的运行策略，例如脱敏对话保留天数。
CREATE TABLE IF NOT EXISTS system_settings (
  `key` VARCHAR(100) PRIMARY KEY,
  value VARCHAR(500) NOT NULL,
  updated_by VARCHAR(128) NOT NULL,
  updated_at VARCHAR(40) NOT NULL
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
