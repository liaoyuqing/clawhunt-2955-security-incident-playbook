"""演练用 FastAPI 服务：仅保留令牌校验与密钥轮换，身份认证委托 S2-IAM。

对接点（真实平台）：
1. POST /auth/token 由 S2-IAM 的登录接口替换，令牌声明沿用 sub/role/org_id。
2. KeyRing 的加载与 rotate/retire 由运维脚本调用，不经 HTTP 暴露；
   本文件不提供任何裸奔的轮换管理接口，避免把运维面变成新的攻击面。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.keys import KeyRing, TokenError, TokenExpired, TokenRetired

# 虚构账号：subject -> (role, org_id)。真实环境由 S2-IAM 提供。
DEMO_SUBJECTS: dict[str, dict[str, str]] = {
    "u-analyst-01": {"role": "analyst", "org_id": "org-qingwu"},
    "u-manager-01": {"role": "manager", "org_id": "org-qingwu"},
    "u-admin-01": {"role": "admin", "org_id": "org-platform"},
}

DEMO_MEMBERS: list[dict[str, Any]] = [
    {"id": "m-0001", "org_id": "org-qingwu", "name": "会员甲", "level": "gold", "phone": "13800000001"},
    {"id": "m-0002", "org_id": "org-qingwu", "name": "会员乙", "level": "silver", "phone": "13800000002"},
    {"id": "m-0003", "org_id": "org-lanchuan", "name": "会员丙", "level": "gold", "phone": "13800000003"},
    {"id": "m-0004", "org_id": "org-xingyu", "name": "会员丁", "level": "bronze", "phone": "13800000004"},
]

bearer = HTTPBearer(auto_error=False)


class TokenRequest(BaseModel):
    subject: str = Field(min_length=3, max_length=64)
    role: str | None = None


def load_keyring(path: str | None = None) -> KeyRing:
    resolved = path or os.environ.get("JWT_KEYRING_PATH")
    if not resolved:
        raise RuntimeError("JWT_KEYRING_PATH is not set")
    return KeyRing.load(resolved)


def create_app(keyring_path: str | Path | None = None) -> FastAPI:
    ring = load_keyring(str(keyring_path) if keyring_path else None)
    app = FastAPI(title="Member Space Security Drill", version="1.0.0")
    app.state.keyring = ring

    def current_claims(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict[str, Any]:
        if credentials is None:
            raise HTTPException(status_code=401, detail="token_missing")
        try:
            return ring.verify(credentials.credentials)
        except TokenRetired as exc:
            raise HTTPException(status_code=401, detail=exc.code) from exc
        except TokenExpired as exc:
            raise HTTPException(status_code=401, detail=exc.code) from exc
        except TokenError as exc:
            raise HTTPException(status_code=401, detail=exc.code) from exc

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "active_kid": ring.active_kid}

    @app.post("/auth/token")
    def issue_token(body: TokenRequest) -> dict[str, str]:
        subject = DEMO_SUBJECTS.get(body.subject)
        if subject is None:
            raise HTTPException(status_code=401, detail="unknown_subject")
        claims = {"sub": body.subject, "role": subject["role"], "org_id": subject["org_id"]}
        token = ring.sign(claims)
        return {"access_token": token, "token_type": "bearer", "kid": ring.active_kid}

    @app.get("/api/members")
    def list_members(claims: dict[str, Any] = Depends(current_claims)) -> dict[str, Any]:
        role = claims.get("role")
        org_id = claims.get("org_id")
        if role == "admin":
            rows = DEMO_MEMBERS
        else:
            rows = [m for m in DEMO_MEMBERS if m["org_id"] == org_id]
        return {"subject": claims["sub"], "role": role, "count": len(rows), "items": rows}

    return app


app = None  # 由 uvicorn 的工厂模式加载：uvicorn app.main:create_app --factory
