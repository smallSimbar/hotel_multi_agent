-- MySQL 核心业务状态：审计、审批、执行、幂等与会话快照。
CREATE TABLE IF NOT EXISTS audit_events (
  id CHAR(32) PRIMARY KEY,
  request_id VARCHAR(80) NOT NULL,
  event_type VARCHAR(100) NOT NULL,
  detail JSON NOT NULL,
  created_at VARCHAR(40) NOT NULL,
  INDEX idx_audit_request_created (request_id, created_at)
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS approvals (
  id CHAR(32) PRIMARY KEY,
  request_id VARCHAR(80) NOT NULL,
  action VARCHAR(100) NOT NULL,
  payload JSON NOT NULL,
  status VARCHAR(20) NOT NULL,
  reason VARCHAR(500),
  operator VARCHAR(128),
  created_at VARCHAR(40) NOT NULL,
  updated_at VARCHAR(40) NOT NULL,
  decided_at VARCHAR(40),
  INDEX idx_approvals_status_created (status, created_at)
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS execution_jobs (
  id CHAR(32) PRIMARY KEY,
  approval_id CHAR(32) NOT NULL UNIQUE,
  request_id VARCHAR(80) NOT NULL,
  action VARCHAR(100) NOT NULL,
  payload JSON NOT NULL,
  status VARCHAR(20) NOT NULL,
  attempts INT NOT NULL DEFAULT 0,
  max_attempts INT NOT NULL,
  next_attempt_at VARCHAR(40),
  last_error TEXT,
  result JSON,
  created_at VARCHAR(40) NOT NULL,
  updated_at VARCHAR(40) NOT NULL,
  started_at VARCHAR(40),
  completed_at VARCHAR(40),
  CONSTRAINT fk_execution_approval FOREIGN KEY (approval_id) REFERENCES approvals(id),
  INDEX idx_execution_status_created (status, created_at)
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS idempotency (
  `key` VARCHAR(128) PRIMARY KEY,
  result JSON NOT NULL,
  created_at VARCHAR(40) NOT NULL
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS session_state (
  session_id VARCHAR(80) PRIMARY KEY,
  state JSON NOT NULL,
  updated_at VARCHAR(40) NOT NULL
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
