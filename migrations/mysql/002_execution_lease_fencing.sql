-- Worker 每次认领生成新的租约令牌，迟到的旧 Worker 无权覆盖新租约结果。
ALTER TABLE execution_jobs ADD COLUMN lease_token VARCHAR(64) NULL;
