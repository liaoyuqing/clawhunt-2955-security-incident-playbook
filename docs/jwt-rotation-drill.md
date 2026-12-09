# JWT 签名密钥轮换演练记录

## 1. 目标

验证「旧令牌失效、新令牌可用」：轮换签名密钥后，旧密钥签发的令牌在停用后返回 401，新密钥签发的令牌返回 200。
演练同时验证宽限期行为，避免把「全量用户被踢下线」当成正常轮换结果。

## 2. 两种模式与选择判据

| 模式 | 适用 | 行为 | 谁决定 |
| --- | --- | --- | --- |
| `planned`（计划内轮换） | 周期性轮换、无泄露迹象的变更 | 新密钥 active；旧密钥 `verify_only` + 600 秒宽限，宽限内旧令牌仍 200 | OPS 发起，SEC-IC 知会 |
| `compromised`（P0 密钥疑似泄露） | 密钥出现在仓库/群聊、异常签名、管理员凭据泄露（S3） | 轮换后**立即 retire 旧密钥，宽限 0 秒**，旧令牌下一次请求即 401 | SEC-IC 决定，OPS 执行，DPO 记录 |

选择判据：只要存在「旧密钥可能已落入他人之手」的证据，或事件定级为 P0（S3 场景），一律用 `compromised`，
不能以「避免用户掉线」为由保留宽限；`planned` 只用于确认无泄露的计划内轮换。

本演练两种模式都覆盖：`planned` 演示宽限内旧令牌 200、停用后 401；`compromised` 演示轮换即停用、旧令牌立即 401。

## 3. 演练步骤与实测

| 步骤 | 动作 | 期望 | 实测 |
| --- | --- | --- | --- |
| 1 | 初始化密钥环，kid=`k-drill-2026-11-a` | active | PASS kid=k-drill-2026-11-a |
| 2 | 用旧密钥签发令牌 | 200，kid 为旧值 | PASS status=200 |
| 3 | 旧令牌访问 `GET /api/members` | 200 | PASS status=200 |
| 4 | 轮换：新密钥 active，旧密钥 verify_only，宽限 600 秒 | 密钥环状态更新 | PASS new_active=k-20261209142656-44c7 |
| 5 | 宽限期内旧令牌访问 | 200（既有会话不被强制中断） | PASS status=200 |
| 6 | 新令牌访问 | 200，kid 为新值 | PASS status=200 kid=k-20261209142656-44c7 |
| 7 | 停用旧密钥 | 旧密钥 retired | PASS retired=k-drill-2026-11-a |
| 8 | 旧令牌再次访问 | 401，错误码 `token_signing_key_retired` | PASS status=401 |
| 9 | 新令牌再次访问 | 200 | PASS status=200 |

完整原文：`evidence/jwt-drill.log`，末行 `RESULT: PASS`，并打印
`mode=planned grace=600 old_token_status=200 old_after_retire=401 new_token_status=200`。
`compromised` 模式原文：`evidence/jwt-drill-compromised.log`，打印
`mode=compromised grace=0 old_token_status=401 old_after_retire=401 new_token_status=200`。
离线复现（不装 FastAPI、不连数据库、无网络）见 `scripts/jwt_rotation_offline.py`：
旧 key 签发 → 轮换（新 kid active / 旧 kid verify_only）→
`planned`：宽限 600 秒内 200；`compromised`：宽限 0 秒立即停用 →
旧令牌 401 `token_signing_key_retired` → 新令牌 200 → 篡改令牌 401。
原文：`evidence/jwt-rotation-offline.log`（planned，checks=7）与
`evidence/jwt-rotation-offline-compromised.log`（checks=6）。

## 4. 复现方法

```bash
python scripts/jwt_rotation_drill.py --log-out evidence/jwt-drill.log
echo $?    # 期望 0
python scripts/jwt_rotation_drill.py --mode compromised --log-out evidence/jwt-drill-compromised.log
python scripts/jwt_rotation_offline.py   # 纯标准库版 planned，checks=7
python scripts/jwt_rotation_offline.py --mode compromised   # checks=6，旧令牌立即 401
python -m pytest -q tests/test_ac5_jwt_rotation.py
```

脚本在系统临时目录生成密钥环（权限 0600），演练结束删除；日志只记录 kid 与状态码，不记录密钥。
密钥环路径由 `JWT_KEYRING_PATH` 或 `--keyring` 指定，仓库内没有默认密钥。

## 5. 关键实现

- `app/keys.py`：`rotate()` 把旧密钥降为 `verify_only` 并写入 `retire_after`；`retire_verify_only()` 把宽限期内的密钥置为 `retired`；
  `verify()` 对 `retired` 或宽限期已过的密钥抛 `TokenRetired`，接口层映射为 401 与错误码。
- `app/main.py`：`/auth/token` 是 S2-IAM 的登录桩；`/api/members` 校验 Bearer 令牌并按角色返回数据范围。
- 生产注意：密钥环文件放在仓库之外，由密钥管理服务下发；轮换与停用只经运维脚本执行，不暴露 HTTP 管理接口。

## 6. 失败长相

- 旧令牌在停用后仍返回 200：说明验签仍在用旧密钥，或应用进程缓存了旧密钥环，需滚动重启并复核 `active_kid`。
- 新令牌返回 401：新密钥未写入密钥环或 kid 不匹配，检查 `rotate()` 是否落盘、进程是否重载。
- 返回 `token_invalid` 而非 `token_signing_key_retired`：密钥已被删除而不是标记停用，丢失了审计线索，应恢复密钥记录并重新停用。
