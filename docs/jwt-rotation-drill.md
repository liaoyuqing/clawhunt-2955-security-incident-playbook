# JWT 签名密钥轮换演练记录

## 1. 目标

验证「旧令牌失效、新令牌可用」：轮换签名密钥后，旧密钥签发的令牌在停用后返回 401，新密钥签发的令牌返回 200。
演练同时验证宽限期行为，避免把「全量用户被踢下线」当成正常轮换结果。

## 2. 策略选择

| 策略 | 适用 | 行为 |
| --- | --- | --- |
| 宽限期（默认 600 秒） | 常规轮换、计划内变更 | 新密钥签发；旧密钥 `verify_only`，宽限期内旧令牌仍可验签；到期后停用 |
| 立即停用 | 确认密钥泄露、需要强制全量重新登录 | 跳过宽限期，旧密钥直接 `retired`，旧令牌立即 401 |

本演练两种状态都覆盖：先演示宽限期内旧令牌 200，再停用旧密钥并断言旧令牌 401。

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

完整原文：`evidence/jwt-drill.log`，末行 `RESULT: PASS`。
离线复现（不装 FastAPI、不连数据库、无网络）见 `scripts/jwt_rotation_offline.py`：
旧 key 签发 → 轮换（新 kid active / 旧 kid verify_only / 宽限 600 秒）→ 宽限内 200 →
停用旧 kid → 旧令牌 401 `token_signing_key_retired` → 新令牌 200 → 篡改令牌 401。
原文：`evidence/jwt-rotation-offline.log`，末行 `RESULT: PASS checks=7`。

## 4. 复现方法

```bash
python scripts/jwt_rotation_drill.py --log-out evidence/jwt-drill.log
echo $?    # 期望 0
python scripts/jwt_rotation_offline.py   # 纯标准库版，同上两条结论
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
