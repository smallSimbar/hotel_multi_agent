-- 住客提交的普通服务任务，与高风险审批执行队列分开管理。
CREATE TABLE IF NOT EXISTS service_tasks (
  id VARCHAR(40) PRIMARY KEY,
  request_id VARCHAR(80) NOT NULL,
  session_id VARCHAR(80) NOT NULL,
  category VARCHAR(50) NOT NULL,
  summary VARCHAR(1000) NOT NULL,
  status VARCHAR(20) NOT NULL,
  payload JSON NOT NULL,
  created_at VARCHAR(40) NOT NULL,
  updated_at VARCHAR(40) NOT NULL,
  INDEX idx_service_tasks_status_created (status, created_at),
  INDEX idx_service_tasks_session_created (session_id, created_at)
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
