# 影响评估 SQL 模板说明

模板文件：`sql/impact_assessment.sql`；执行脚本：`scripts/run_impact_assessment.py`；虚构库表结构：`sql/schema.sql`。

## 1. 口径

- 统计对象：被标记为「可疑」的导出任务（`export_job.detected_suspicious = true`）在事件窗口内引用到的记录。
- 窗口：`[start, end)`，UTC；窗口由事件时间线给出，通常从首次异常动作前 1 小时到遏制完成。
- 软删除：`deleted_at` 非空的记录不计入影响面，但会在「被引用但已删除」计数中体现，便于解释差额。
- 去重：同一记录被多个导出任务重复引用只计一次（模板内 `SELECT DISTINCT`）。
- 企业数：按 `org_id` 去重，输出企业清单、每家企业受影响记录数与涉及的表。

## 2. 参数与执行

| 参数 | 含义 | 示例 |
| --- | --- | --- |
| `%(start)s` | 事件窗口起点（timestamptz） | 2026-12-01T00:00:00Z |
| `%(end)s` | 事件窗口终点（timestamptz，不含） | 2026-12-02T00:00:00Z |
| schema | 业务 schema，执行前 `SET LOCAL search_path` | ir2955 |

```bash
export PG16_URL='postgresql://<user>:<password>@<db-host>:<port>/<database>'
python scripts/seed_incident_fixtures.py
python scripts/run_impact_assessment.py \
  --start 2026-12-01T00:00:00Z --end 2026-12-02T00:00:00Z \
  --log-out evidence/impact-sql-output.log --json-out evidence/impact-counts.json
```

输出包含 `[per_table]`、`[summary]`、`[orgs]`、`[sources]`、`[deleted_in_scope]` 五段，
核心两个数字是 `total_affected_records` 与 `affected_enterprises`。

## 3. 虚构库实测结果

在 PostgreSQL 16.16 上以 5 家虚构会员企业造数（青梧智造、澜川供应链、星屿文旅、禾序生物、松间资本），
其中 4 家被异常导出波及、1 家未被波及；被引用记录中含 3 条已软删除记录与 1 个重复导出任务。实测输出：

```text
[per_table]
member_profile                                      60
member_contact                                      55
lead                                                22
resource_demand                                      0
[summary]
total_affected_records                             137
affected_enterprises                                 4
[deleted_in_scope]
deleted_rows_in_scope                                3
RESULT: OK
```

原文见 `evidence/impact-sql-output.log`，机读结果见 `evidence/impact-counts.json`。
换到客户真实库时只改表名与字段名，谓词、去重与软删除口径保持不变；先在只读副本上执行，避免影响生产。

## 4. 结果如何使用

| 结果 | 处置含义 |
| --- | --- |
| 企业数 ≥ 1 且含联系方式/证件类字段 | 交由 DPO 做个人信息保护影响评估，决定是否告知 |
| 记录数 ≥ 1000 或涉及 3 家以上企业 | 按较大影响处理，进入 72 小时监管报告评估 |
| 仅涉及已删除记录 | 影响面按 0 计，但仍需在报告中说明引用关系 |
| 与日志统计差异 > 10% | 回到导出任务与网关日志核对，先解释差异再发布数字 |

## 5. 回归测试

`tests/test_ac3_impact_sql.py` 会在测试库上重建数据、执行模板并与独立计数交叉核对：
总数 137、企业数 4、软删除 3 条不计入、重复导出不重复计数。数字变化说明要么数据变了、要么模板口径被改动。
