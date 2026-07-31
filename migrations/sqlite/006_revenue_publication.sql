-- 记录经理发布到 PMS 的状态与回执。
ALTER TABLE price_recommendations ADD COLUMN published_at TEXT;
ALTER TABLE price_recommendations ADD COLUMN published_by TEXT;
ALTER TABLE price_recommendations ADD COLUMN publish_result TEXT;
