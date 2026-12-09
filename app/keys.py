"""JWT 签名密钥环：支持分阶段轮换（active -> verify_only -> retired）。

密钥只从环境变量指向的密钥环文件读取，代码中没有默认密钥字面量。
密钥环文件权限 0600，保存在仓库之外；轮换只改状态，不删除历史 kid，
以便审计追溯每一次签名的归属。
"""
from __future__ import annotations

import json
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jwt

ALGORITHM = "HS256"
DEFAULT_TTL_SECONDS = 900


class TokenError(Exception):
    """令牌不可用的统一异常，code 会原样返回给调用方。"""

    code = "token_invalid"


class TokenExpired(TokenError):
    code = "token_expired"


class TokenRetired(TokenError):
    code = "token_signing_key_retired"


@dataclass
class SigningKey:
    kid: str
    secret: str
    status: str = "active"          # active | verify_only | retired
    created_at: float = field(default_factory=time.time)
    retire_after: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "secret": self.secret,
            "status": self.status,
            "created_at": self.created_at,
            "retire_after": self.retire_after,
        }


class KeyRing:
    """一个进程内共享的密钥环；rotate/retire 会立即落盘。"""

    def __init__(self, keys: dict[str, SigningKey], active_kid: str, path: Path | None = None):
        if active_kid not in keys:
            raise ValueError("active_kid is not present in the key ring")
        self.keys = keys
        self.active_kid = active_kid
        self.path = path

    # ---------- 持久化 ----------
    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "KeyRing":
        p = Path(path)
        data = json.loads(p.read_text(encoding="utf-8"))
        keys = {
            kid: SigningKey(
                kid=kid,
                secret=item["secret"],
                status=item.get("status", "active"),
                created_at=item.get("created_at", 0.0),
                retire_after=item.get("retire_after"),
            )
            for kid, item in data["keys"].items()
        }
        return cls(keys=keys, active_kid=data["active_kid"], path=p)

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "active_kid": self.active_kid,
            "keys": {kid: key.as_dict() for kid, key in self.keys.items()},
        }
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass  # Windows 上 chmod 语义有限，ACL 由部署侧保证

    @classmethod
    def bootstrap(cls, path: str | os.PathLike[str], kid: str | None = None) -> "KeyRing":
        kid = kid or cls.new_kid()
        ring = cls(keys={kid: SigningKey(kid=kid, secret=secrets.token_urlsafe(32))}, active_kid=kid, path=Path(path))
        ring.save()
        return ring

    # ---------- 轮换 ----------
    @staticmethod
    def new_kid() -> str:
        return "k-" + time.strftime("%Y%m%d%H%M%S", time.gmtime()) + "-" + secrets.token_hex(2)

    @property
    def active(self) -> SigningKey:
        return self.keys[self.active_kid]

    def rotate(self, grace_seconds: int = 600, kid: str | None = None) -> SigningKey:
        """生成新密钥并置为 active，旧 active 降级为 verify_only（宽限期内仍可验签）。"""
        kid = kid or self.new_kid()
        if kid in self.keys:
            raise ValueError("kid already exists")
        old = self.active
        old.status = "verify_only"
        old.retire_after = time.time() + grace_seconds
        self.keys[kid] = SigningKey(kid=kid, secret=secrets.token_urlsafe(32))
        self.active_kid = kid
        self.save()
        return self.keys[kid]

    def retire_verify_only(self) -> list[str]:
        """宽限期结束（或事件处置要求立即止损）时停用所有 verify_only 密钥。"""
        retired = []
        for key in self.keys.values():
            if key.status == "verify_only":
                key.status = "retired"
                key.retire_after = None
                retired.append(key.kid)
        self.save()
        return retired

    # ---------- 签发与校验 ----------
    def sign(self, claims: dict[str, Any], ttl_seconds: int = DEFAULT_TTL_SECONDS,
             kid: str | None = None) -> str:
        key = self.keys[kid] if kid else self.active
        if key.status != "active":
            raise TokenError("signing key is not active")
        now = int(time.time())
        payload = dict(claims)
        payload.setdefault("iat", now)
        payload.setdefault("exp", now + ttl_seconds)
        return jwt.encode(payload, key.secret, algorithm=ALGORITHM, headers={"kid": key.kid})

    def verify(self, token: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError as exc:
            raise TokenError("malformed token header") from exc
        kid = header.get("kid")
        key = self.keys.get(kid) if kid else None
        if key is None:
            raise TokenError("unknown signing key")
        if key.status == "retired":
            raise TokenRetired("signing key retired")
        if key.status == "verify_only" and key.retire_after is not None and time.time() >= key.retire_after:
            raise TokenRetired("signing key grace period ended")
        try:
            return jwt.decode(token, key.secret, algorithms=[ALGORITHM], options={"require": ["exp", "iat", "sub"]})
        except jwt.ExpiredSignatureError as exc:
            raise TokenExpired("token expired") from exc
        except jwt.InvalidTokenError as exc:
            raise TokenError("signature verification failed") from exc
