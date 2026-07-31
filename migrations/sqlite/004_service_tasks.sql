-- 住客提交的普通服务任务，与高风险审批执行队列分开管理。
CREATE TABLE IF NOT EXISTS service_tasks (
  id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL,
  session_id TEXT NOT NULL,
  category TEXT NOT NULL,
  summary TEXT NOT NULL,
  status TEXT NOT NULL,
  payload TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_service_tasks_status_created
  ON service_tasks(status, created_at);

CREATE INDEX IF NOT EXISTS idx_service_tasks_session_created
  ON service_tasks(session_id, created_at);
