-- 记录经理发布到 PMS 的状态与回执。
ALTER TABLE price_recommendations ADD COLUMN published_at VARCHAR(40);
ALTER TABLE price_recommendations ADD COLUMN published_by VARCHAR(80);
ALTER TABLE price_recommendations ADD COLUMN publish_result LONGTEXT;
