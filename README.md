# 会员空间平台 · 安全事件应急预案与演练包

本仓库是「安全事件应急预案」交付物：5 类安全事件的处置预案、密钥轮换清单、影响评估 SQL 模板、
取证记录表与事件通报模板，以及一套可执行的证据——在 PostgreSQL 16 上用虚构数据真跑的影响评估，
和一次真实的 JWT 签名密钥轮换演练（旧令牌失效 401、新令牌可用 200）。

## 1. 仓库结构

| 路径 | 内容 |
| --- | --- |
| `docs/00-overview.md` | 适用范围、角色与联络、定级标准、通用响应时间线 |
| `docs/scenarios/S1..S5-*.md` | 5 个场景的完整预案（发现、定级、遏制、取证、影响评估、通知、恢复、复盘） |
| `docs/key-rotation-checklist.md` | 4 类密钥的轮换步骤与验证方法 |
| `docs/impact-assessment.md` | 影响评估 SQL 模板的参数、口径与运行方法 |
| `docs/evidence-record-template.md` | 取证要求与取证记录表字段说明 |
| `docs/jwt-rotation-drill.md` | JWT 轮换演练方案与结果 |
| `templates/evidence-record.csv` | 取证记录表模板（哈希列只放 `<sha256>` 占位符） |
| `templates/incident-notification.md` | 事件通报模板（内部首报 / 对外口径） |
| `sql/schema.sql` | 8 张表的完整 DDL，可独立在 PG16 空库执行（org、四张既有业务表统一 `deleted_at` 软删除、`export_job` + `export_record`、`audit_log`） |
| `sql/impact_assessment.sql` | 影响评估 SQL 模板（参数化，6 条查询：范围、分表、汇总、企业、来源、软删除） |
| `app/` | 演练用 FastAPI 服务：JWT 签发与校验、密钥环轮换 |
| `scripts/seed_incident_fixtures.py` | 造虚构数据（5 家虚拟会员企业） |
| `scripts/export_fixtures.py` | 把虚构数据导出为冻结夹具 `fixtures/incident_fixtures.json` |
| `scripts/reference_impact.py` | 纯标准库参考实现：从冻结夹具重算 135/4/6/161，不连数据库 |
| `scripts/run_impact_assessment.py` | 执行 SQL 模板并输出受影响记录数与企业数（psycopg3 pyformat，逐段字典参数） |
| `scripts/check_impact_offline.py` | 离线复核计数（不需要数据库） |
| `scripts/check_sql_reproducible.py` | SQL 可复现性自检：离线 15 项 / 连库 18 项，含参数绑定负例、离线参考对拍、DDL 完整性、模板无真实哈希、schema 白名单 |
| `fixtures/incident_fixtures.json` | 冻结夹具（由 `scripts/fixtures.py` 生成，可重复生成，测试校验无漂移） |
| `scripts/jwt_rotation_drill.py` | JWT 轮换演练，`--mode planned`（宽限 600 秒）/ `--mode compromised`（宽限 0 秒） |
| `scripts/jwt_rotation_offline.py` | 同上的纯标准库离线版（hmac + base64url，无 FastAPI / 无数据库 / 无网络），同样支持两种模式 |
| `tests/` | pytest：每条验收标准至少一条断言，用例名带 AC 编号 |
| `evidence/` | 真实运行输出（测试日志、SQL 输出、哈希示例、演练日志） |

## 2. 依赖与环境

- Python 3.11+；依赖见 `requirements.txt`（FastAPI、PyJWT、psycopg 3、pytest、httpx）。
- PostgreSQL 16（影响评估 SQL 用到窗口 CTE、`UNION ALL`、`string_agg` 与 `timestamptz` 比较；PG 15 亦可运行，实测在 16.16 上）。
- 所有连接串只从环境变量读取，仓库内没有账号口令字面量：

```bash
python -m pip install -r requirements.txt
export PG16_URL='postgresql://<user>:<password>@<db-host>:<port>/<database>'
export JWT_KEYRING_PATH='/var/lib/member-space/keyring.json'   # 演练时可用任意临时路径
```

## 3. 运行方法

### 3.1 造虚构数据并跑影响评估

```bash
python scripts/seed_incident_fixtures.py            # 建 schema ir2955 并写入虚构数据
python scripts/run_impact_assessment.py \
  --start 2026-12-01T00:00:00Z --end 2026-12-02T00:00:00Z \
  --log-out evidence/impact-sql-output.log --json-out evidence/impact-counts.json
```

期望：`total_affected_records=135`、`affected_enterprises=4`（虚构企业 5 家，其中 1 家未被波及），
分表 60 / 54 / 21 / 0，另有 6 条软删除记录被引用但不计入影响面。

### 3.2 跑测试（三种跑法）

```bash
python -m pytest -q                 # 裸跑：无任何环境变量，AC3 用例自动跳过
export PG16_URL='<PostgreSQL 连接串由环境注入>'
python -m pytest -q                 # 全量：AC3 在 PG16 虚构库上真跑
python scripts/check_impact_offline.py   # 离线复核 AC3 计数，不依赖数据库
python scripts/check_sql_reproducible.py # 静态校验 SQL 占位符与软删除过滤
```

实测：裸跑 `18 passed, 2 skipped`（EXIT=0）；带库 `20 passed`；离线复核 `RESULT: PASS`、
参考实现对拍 `RESULT: PASS total=135 enterprises=4`、SQL 自检 `checks=15 mode=offline`（带库 `checks=18 mode=pg`）。
原文见 `evidence/pytest.log`；AC3 的数据库用例只在 `PG16_URL` 存在时执行，注入串用例与结构用例裸跑也执行。

### 3.3 JWT 密钥轮换演练

```bash
python scripts/jwt_rotation_drill.py --log-out evidence/jwt-drill.log
python scripts/jwt_rotation_drill.py --mode compromised --log-out evidence/jwt-drill-compromised.log
python scripts/jwt_rotation_offline.py   # 纯标准库离线版，末行 RESULT: PASS checks=7
python scripts/jwt_rotation_offline.py --mode compromised   # 末行 RESULT: PASS checks=6
```

期望最后输出 `RESULT: PASS`；`planned` 日志含 `old_token_status=200`，`compromised` 含
`grace=0 old_token_status=401`，两者都含旧令牌停用后 401、新令牌 200 的断言；离线版无需安装依赖即可复跑。

### 3.4 启动演示服务

```bash
export JWT_KEYRING_PATH='./keyring.json'
python -c "from app.keys import KeyRing; KeyRing.bootstrap('$JWT_KEYRING_PATH')"
uvicorn app.main:app --port 8000
```

接口：`POST /auth/token`（演练用登录桩）、`GET /api/members`（携带 Bearer 令牌，按角色返回数据范围）、
`GET /healthz`。真实环境由 S2-IAM 签发令牌，本仓库只保留校验与轮换能力，见 `app/main.py` 的对接点注释。

## 4. 测试与验收标准对照

| AC | 断言内容 | 用例 |
| --- | --- | --- |
| AC1 | 5 个场景各有 8 个必备段落，定级只取 P0/P1，取证段禁止删改并要哈希 | `test_ac1_*`（3 条） |
| AC2 | 4 类密钥各有轮换步骤与验证方法，验证方法含可执行命令 | `test_ac2_*`（2 条） |
| AC3 | SQL 模板在 PG16 虚构库输出 135 条记录、4 家企业；离线参考实现与 evidence 逐字段一致；四表软删除 6 条被排除、重复导出不重复计数；每段参数绑定精确；非法 schema 在连库前被拒 | `test_ac3_*`（7 条） |
| AC4 | 文档禁止删除/改写日志、要求记录哈希；真实文件哈希可复算，篡改后哈希改变；模板只含占位符 | `test_ac4_*`（3 条） |
| AC5 | 旧密钥停用后旧令牌 401，新令牌 200；`compromised` 模式宽限 0 秒、旧令牌立即 401；伪造令牌与未知 kid 一律 401；离线脚本同结论 | `test_ac5_*`（5 条） |

## 5. 安全与数据说明

- 全部企业、会员、账号、工单均为虚构数据，不使用任何真实个人信息或企业信息。
- 仓库不含任何密钥、口令、令牌或平台凭据；密钥环文件保存在仓库之外，权限 0600。
- 演练用 `/auth/token` 是 S2-IAM 的接口桩，只用于本仓库的轮换演练，不含真实身份校验。
- 事件窗口、企业数等数字来自 `scripts/fixtures.py` 的虚构数据，仅用于演示模板可用性。

## 6. 交付证据

`evidence/pytest.log`（测试原文）、`evidence/impact-sql-output.log`（SQL 输出原文）、
`evidence/impact-counts.json`（机读计数）、`evidence/jwt-drill.log`（轮换演练）、
`evidence/pytest-bare.log`（无库裸跑）、`evidence/jwt-rotation-offline.log`（离线轮换）、
`evidence/reference-impact.log`（离线参考实现输出）、`evidence/sql-check.log`（SQL 自检 18 项，连库）、
`evidence/sql-check-offline.log`（SQL 自检 15 项，离线）、`evidence/jwt-drill-compromised.log`、
`evidence/jwt-rotation-offline-compromised.log`、`evidence/evidence-hash-example.log`（真实 SHA-256 输出）、
`evidence/samples/audit-access-sample.log`（被取证的虚构审计日志）。
