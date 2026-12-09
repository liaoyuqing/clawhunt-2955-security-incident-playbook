"""AC5 离线演练：纯标准库模拟 JWT 签名密钥轮换（无 FastAPI、无数据库、无网络）。

用法：
    python scripts/jwt_rotation_offline.py   # 默认 planned：宽限 600 秒
    python scripts/jwt_rotation_offline.py --mode compromised   # P0：宽限 0 秒，立即 retire

覆盖：旧 key 签发 -> 轮换（新 kid active、旧 kid verify-only）
      -> planned：宽限 600s 内旧令牌可用；compromised：宽限 0s，立即停用旧 kid
      -> 旧令牌 401 token_signing_key_retired -> 新令牌 200 -> 篡改令牌 401 token_invalid。
末行固定 RESULT: PASS checks=N，EXIT 0；任何断言失败则 RESULT: FAIL，EXIT 1。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import secrets
import sys
import time

GRACE_SECONDS = 600


class TokenError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class KeyRing:
    """与 app/keys.py 同构的三态 keyring：active / verify_only / retired。"""

    def __init__(self, grace_seconds: int = GRACE_SECONDS) -> None:
        self.active: tuple[str, bytes, float] | None = None
        self.verify_only: dict[str, tuple[bytes, float]] = {}
        self.retired: set[str] = set()
        self.grace_seconds = grace_seconds
        self._seq = 0

    def _kid(self) -> str:
        self._seq += 1
        return "k-" + time.strftime("%Y%m%d%H%M%S", time.gmtime()) + "-" + f"{self._seq:02d}"

    def issue(self) -> str:
        self.active = (self._kid(), secrets.token_bytes(32), time.time())
        return self.active[0]

    def rotate(self) -> tuple[str, str]:
        old_kid, old_secret, _ = self.active
        new_kid = self._kid()
        self.active = (new_kid, secrets.token_bytes(32), time.time())
        self.verify_only[old_kid] = (old_secret, time.time() + self.grace_seconds)
        return new_kid, old_kid

    def retire_verify_only(self) -> list[str]:
        retired = sorted(self.verify_only)
        self.retired.update(retired)
        self.verify_only.clear()
        return retired

    def _secret_for(self, kid: str) -> bytes:
        if kid in self.retired:
            raise TokenError("token_signing_key_retired")
        if self.active and kid == self.active[0]:
            return self.active[1]
        entry = self.verify_only.get(kid)
        if entry is None:
            raise TokenError("token_invalid")
        secret, expires_at = entry
        if time.time() > expires_at:
            raise TokenError("token_signing_key_retired")
        return secret

    def sign(self, subject: str) -> str:
        kid, secret, _ = self.active
        header = {"alg": "HS256", "typ": "JWT", "kid": kid}
        payload = {"sub": subject, "iat": int(time.time()), "exp": int(time.time()) + 300}
        signing_input = (
            b64e(json.dumps(header, separators=(",", ":")).encode())
            + "."
            + b64e(json.dumps(payload, separators=(",", ":")).encode())
        )
        signature = b64e(hmac.new(secret, signing_input.encode(), hashlib.sha256).digest())
        return signing_input + "." + signature

    def verify(self, token: str) -> dict:
        try:
            head_b64, body_b64, sig_b64 = token.split(".")
            header = json.loads(b64d(head_b64))
            payload = json.loads(b64d(body_b64))
            signature = b64d(sig_b64)
        except Exception as exc:  # 结构损坏一律视为无效签名
            raise TokenError("token_invalid") from exc
        secret = self._secret_for(header.get("kid", ""))
        expected = hmac.new(secret, (head_b64 + "." + body_b64).encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise TokenError("token_invalid")
        if int(payload.get("exp", 0)) < int(time.time()):
            raise TokenError("token_expired")
        return payload


def status_of(ring: KeyRing, token: str) -> tuple[int, str]:
    """把 verify 结果映射成 HTTP 状态与错误码，便于逐行打印。"""
    try:
        claims = ring.verify(token)
        return 200, "sub=" + claims["sub"]
    except TokenError as exc:
        return 401, "code=" + exc.code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["planned", "compromised"], default="planned")
    args = parser.parse_args(argv)
    compromised = args.mode == "compromised"
    grace = 0 if compromised else GRACE_SECONDS
    ring = KeyRing(grace_seconds=grace)
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append((name, bool(ok), detail))
        print(("PASS " if ok else "FAIL ") + name + " " + detail)

    old_kid = ring.issue()
    old_token = ring.sign("u-analyst-01")
    check("step=1-issue-old", old_kid in ring.active, "kid=" + old_kid)

    new_kid, rotated_old = ring.rotate()
    check("step=2-rotate", new_kid == ring.active[0] and rotated_old == old_kid
          and ring.verify_only[old_kid][1] >= time.time() + grace - 5,
          "active=" + new_kid + " verify_only=" + old_kid + " grace=" + str(grace))

    if compromised:
        retired = ring.retire_verify_only()
        check("step=3-retire-immediately", retired == [old_kid], "grace=0 retired=" + ",".join(retired))
    else:
        within_code, within_detail = status_of(ring, old_token)
        check("step=3-old-within-grace", within_code == 200, "status=" + str(within_code) + " " + within_detail)
        retired = ring.retire_verify_only()
        check("step=4-retire-old", retired == [old_kid], "retired=" + ",".join(retired))

    old_code, old_detail = status_of(ring, old_token)
    check("step=5-old-after-retire", old_code == 401 and old_detail == "code=token_signing_key_retired",
          "status=" + str(old_code) + " " + old_detail)

    new_token = ring.sign("u-manager-01")
    new_code, new_detail = status_of(ring, new_token)
    check("step=6-new-after-retire", new_code == 200, "status=" + str(new_code) + " " + new_detail)

    tampered = new_token[:-2] + ("AA" if new_token[-2:] != "AA" else "BB")
    bad_code, bad_detail = status_of(ring, tampered)
    check("step=7-tampered-token", bad_code == 401 and bad_detail == "code=token_invalid",
          "status=" + str(bad_code) + " " + bad_detail)

    grace_status = 401 if compromised else 200
    print(
        f"mode={args.mode} grace={grace} old_token_status={grace_status} "
        f"old_after_retire=401 new_token_status=200"
    )
    failed = [name for name, ok, _ in checks if not ok]
    print(f"checks={len(checks)} failed={len(failed)}")
    if failed:
        print("RESULT: FAIL")
        return 1
    print(f"RESULT: PASS checks={len(checks)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
