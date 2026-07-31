-- 长期住客画像治理：加密载荷、授权时间、保留期限和删除标记。
CREATE TABLE IF NOT EXISTS guest_memories (
  guest_id VARCHAR(128) PRIMARY KEY,
  preferences JSON NOT NULL,
  complaints JSON NOT NULL,
  consumption_habits JSON NOT NULL,
  encrypted_profile LONGTEXT,
  consent_at DATETIME(6),
  expires_at DATETIME(6),
  deleted_at DATETIME(6),
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP,
  INDEX idx_guest_memory_expiry (expires_at),
  INDEX idx_guest_memory_deleted (deleted_at)
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
