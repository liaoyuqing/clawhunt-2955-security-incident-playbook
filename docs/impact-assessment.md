# 影响评估 SQL 模板说明

模板文件：`sql/impact_assessment.sql`；执行脚本：`scripts/run_impact_assessment.py`；虚构库表结构：`sql/schema.sql`。

## 1. 口径

- 统计对象：被标记为「可疑」的导出任务（`export_job.detected_suspicious = true`）在事件窗口内引用到的记录。
- 引用关系：落在 `export_record(job_id, table_name, record_id)` 明细表，一个任务可跨表引用多条记录；不再使用数组列，便于按表 JOIN 与建索引。
- 窗口：`[start, end)`，UTC；窗口由事件时间线给出，通常从首次异常动作前 1 小时到遏制完成。
- 软删除：四张业务表（`member_profile`、`member_contact`、`lead`、`resource_demand`）统一使用 `deleted_at`；非空的记录不计入影响面，但会在「被引用但已删除」计数中体现，便于解释差额。
- 去重：同一记录被多个导出任务重复引用只计一次（`ir_scope` 内的 `SELECT DISTINCT`）。
- 企业数：按 `org_id` 去重，输出企业清单、每家企业受影响记录数与涉及的表。

## 2. 参数与执行

| 参数 | 含义 | 示例 |
| --- | --- | --- |
| `%(start)s` | 事件窗口起点（timestamptz） | 2026-12-01T00:00:00Z |
| `%(end)s` | 事件窗口终点（timestamptz，不含） | 2026-12-02T00:00:00Z |
| schema | 业务 schema，执行前 `SET LOCAL search_path` | ir2955 |

占位符是 psycopg3 的 pyformat 风格，执行脚本**逐段**传字典参数（`QUERY_PARAMS` 声明每段用到哪些键，
执行时 `cur.execute(queries[name], params[name])`；只有 scope 与 sources 拿到 start/end，其余段传空字典），
**不是 f-string 或字符串拼接**；这样同一份模板可以直接换库执行，也不会引入注入面。
schema 名先过白名单 `^[a-z_][a-z0-9_]{0,62}$`（不匹配直接退出码 2，且不连库），
再用 `sql.Identifier(schema)` 生成标识符；`sql/schema.sql` 自带完整 DDL，可独立在 PG16 空库执行。
其中 `member_profile` / `member_contact` / `lead` / `resource_demand` 在真实系统中是既有表，
`schema.sql` 给出可执行的等价 DDL（字段与模板引用一致），便于演练环境复现口径。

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
其中 4 家被异常导出波及、1 家未被波及；被引用记录中含 6 条已软删除记录（四张表各至少 1 条）与 1 个重复导出任务。实测输出：

```text
[per_table]
member_profile                                      60
member_contact                                      54
lead                                                21
resource_demand                                      0
[summary]
total_affected_records                             135
affected_enterprises                                 4
[deleted_in_scope]
deleted_rows_in_scope                                6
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

## 5. 回归测试与自检

- `tests/test_ac3_impact_sql.py`：在测试库上重建数据、执行模板，并与独立重算（按 `export_record` 明细 + 软删除过滤）交叉核对；另有一条结构一致性用例，断言模板不再出现 `record_ids`、四张表都参与软删除过滤。
- `scripts/check_impact_offline.py`：不连数据库，读取 `evidence/impact-counts.json` 复核总数、分表、企业回卷、软删除与重复导出口径。
- `scripts/reference_impact.py`：纯标准库参考实现，读冻结夹具 `fixtures/incident_fixtures.json`（由
  `scripts/export_fixtures.py` 从 `scripts/fixtures.py` 生成，测试断言可重复生成），用 Python 重算
  135/4/6/161 并与 `evidence/impact-counts.json` 逐字段比对，末行 `RESULT: PASS total=135 enterprises=4`。
- `scripts/check_sql_reproducible.py`（离线 15 项 / 连库 18 项）：逐段比对占位符与 `QUERY_PARAMS` 声明（含「多传一个键必须失败」负例）、软删除过滤、
  DDL 完整性（模板引用的表都在 `schema.sql` 里有建表语句）、模板无真实 SHA-256、schema 白名单 + `Identifier`；
  无 `PG16_URL` 时用参考实现与 evidence 对拍，输出 `RESULT: PASS checks=15 mode=offline`；
  有 `PG16_URL` 时再连真库三方对拍，输出 `RESULT: PASS checks=18 mode=pg`，其中 `PASS param_binding query=6`。

## 6. 三种复现档位（谁需要什么）

| 档位 | 前置条件 | 命令 | 能复现什么 |
| --- | --- | --- | --- |
| ① 纯离线 | 无 PG、无网络，只装 Python | `python scripts/check_impact_offline.py` 与 `python scripts/reference_impact.py` | 135 条 / 4 家、分表 60/54/21/0、软删 6、161 引用去重；两套独立离线实现互证 |
| ② 有 PG16 | 可连 PostgreSQL 16 | `PG16_URL=... python -m pytest -q` 与 `PG16_URL=... python scripts/check_sql_reproducible.py` | 模板在真库执行、DDL 可建、参数绑定与软删除口径、SQL 结果与离线参考三方一致 |
| ③ 文档级 | 不跑命令 | 读 `evidence/impact-sql-output.log`、`evidence/reference-impact.log` 与本文表格 | 核对数字与口径出处 |

离线能证明「计数口径与 evidence 一致」，不能证明「SQL 在 PostgreSQL 上可执行」；后者只有档位 ② 能证明。

数字变化说明要么虚构数据变了、要么模板口径被改动，两者都需要在交付说明里写清。
