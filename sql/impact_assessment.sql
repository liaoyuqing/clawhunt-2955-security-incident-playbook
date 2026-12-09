-- 影响评估 SQL 模板（PostgreSQL 16）
-- 用法：由 scripts/run_impact_assessment.py 绑定参数执行；表名不带 schema，
--       执行前 SET LOCAL search_path TO <业务 schema>, public。
-- 参数：%(start)s / %(end)s —— 事件窗口的起止（timestamptz，UTC）；
--       psycopg3 pyformat 占位符，执行时传字典，不是字符串拼接。
-- 口径：只统计「被标记为可疑的导出任务」在窗口内引用到的记录（export_record 明细）；
--       软删除记录（deleted_at 非空）不计入影响面；同一记录被多个任务重复导出只算一次。
-- 换库时只改表名/字段名，谓词和聚合不要改。

-- @query: scope
CREATE TEMP TABLE ir_scope ON COMMIT DROP AS
SELECT DISTINCT r.table_name, r.record_id
FROM export_job j
JOIN export_record r ON r.job_id = j.id
WHERE j.detected_suspicious
  AND j.exported_at >= %(start)s::timestamptz
  AND j.exported_at <  %(end)s::timestamptz;

-- @query: summary
WITH counted AS (
    SELECT t.org_id
    FROM member_profile t
    JOIN ir_scope s ON s.table_name = 'member_profile' AND s.record_id = t.id
    WHERE t.deleted_at IS NULL
    UNION ALL
    SELECT t.org_id
    FROM member_contact t
    JOIN ir_scope s ON s.table_name = 'member_contact' AND s.record_id = t.id
    WHERE t.deleted_at IS NULL
    UNION ALL
    SELECT t.org_id
    FROM lead t
    JOIN ir_scope s ON s.table_name = 'lead' AND s.record_id = t.id
    WHERE t.deleted_at IS NULL
    UNION ALL
    SELECT t.org_id
    FROM resource_demand t
    JOIN ir_scope s ON s.table_name = 'resource_demand' AND s.record_id = t.id
    WHERE t.deleted_at IS NULL
)
SELECT count(*)::bigint AS total_affected_records,
       count(DISTINCT org_id)::bigint AS affected_enterprises
FROM counted;

-- @query: per_table
SELECT 'member_profile' AS table_name, count(*) AS affected_records
FROM member_profile t
JOIN ir_scope s ON s.table_name = 'member_profile' AND s.record_id = t.id
WHERE t.deleted_at IS NULL
UNION ALL
SELECT 'member_contact', count(*)
FROM member_contact t
JOIN ir_scope s ON s.table_name = 'member_contact' AND s.record_id = t.id
WHERE t.deleted_at IS NULL
UNION ALL
SELECT 'lead', count(*)
FROM lead t
JOIN ir_scope s ON s.table_name = 'lead' AND s.record_id = t.id
WHERE t.deleted_at IS NULL
UNION ALL
SELECT 'resource_demand', count(*)
FROM resource_demand t
JOIN ir_scope s ON s.table_name = 'resource_demand' AND s.record_id = t.id
WHERE t.deleted_at IS NULL
ORDER BY affected_records DESC, table_name;

-- @query: orgs
WITH counted AS (
    SELECT 'member_profile' AS table_name, t.org_id
    FROM member_profile t
    JOIN ir_scope s ON s.table_name = 'member_profile' AND s.record_id = t.id
    WHERE t.deleted_at IS NULL
    UNION ALL
    SELECT 'member_contact', t.org_id
    FROM member_contact t
    JOIN ir_scope s ON s.table_name = 'member_contact' AND s.record_id = t.id
    WHERE t.deleted_at IS NULL
    UNION ALL
    SELECT 'lead', t.org_id
    FROM lead t
    JOIN ir_scope s ON s.table_name = 'lead' AND s.record_id = t.id
    WHERE t.deleted_at IS NULL
    UNION ALL
    SELECT 'resource_demand', t.org_id
    FROM resource_demand t
    JOIN ir_scope s ON s.table_name = 'resource_demand' AND s.record_id = t.id
    WHERE t.deleted_at IS NULL
)
SELECT o.id AS org_id,
       o.name AS org_name,
       count(*)::bigint AS affected_records,
       string_agg(DISTINCT c.table_name, ',' ORDER BY c.table_name) AS tables
FROM counted c
JOIN org o ON o.id = c.org_id
GROUP BY o.id, o.name
ORDER BY affected_records DESC, o.name;

-- @query: sources
SELECT j.id AS job_id,
       j.actor,
       j.source_tag,
       j.table_name,
       count(r.record_id)::bigint AS referenced_records,
       j.exported_at,
       j.reason
FROM export_job j
JOIN export_record r ON r.job_id = j.id
WHERE j.detected_suspicious
  AND j.exported_at >= %(start)s::timestamptz
  AND j.exported_at <  %(end)s::timestamptz
GROUP BY j.id, j.actor, j.source_tag, j.table_name, j.exported_at, j.reason
ORDER BY j.exported_at;

-- @query: deleted_in_scope
SELECT count(*)::bigint AS deleted_rows_in_scope
FROM (
    SELECT t.id
    FROM member_profile t
    JOIN ir_scope s ON s.table_name = 'member_profile' AND s.record_id = t.id
    WHERE t.deleted_at IS NOT NULL
    UNION ALL
    SELECT t.id
    FROM member_contact t
    JOIN ir_scope s ON s.table_name = 'member_contact' AND s.record_id = t.id
    WHERE t.deleted_at IS NOT NULL
    UNION ALL
    SELECT t.id
    FROM lead t
    JOIN ir_scope s ON s.table_name = 'lead' AND s.record_id = t.id
    WHERE t.deleted_at IS NOT NULL
    UNION ALL
    SELECT t.id
    FROM resource_demand t
    JOIN ir_scope s ON s.table_name = 'resource_demand' AND s.record_id = t.id
    WHERE t.deleted_at IS NOT NULL
) d;
