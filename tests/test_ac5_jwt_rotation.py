"""AC5：JWT 签名密钥轮换演练——旧令牌失效（401）、新令牌可用（200）。"""
import subprocess
import sys
import time

import jwt
from fastapi.testclient import TestClient

from app.keys import KeyRing
from app.main import create_app


def login(client: TestClient, subject: str = "u-analyst-01") -> dict:
    response = client.post("/auth/token", json={"subject": subject})
    assert response.status_code == 200
    return response.json()


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_ac5_rotation_retires_old_token_and_new_token_works(tmp_path):
    keyring_path = tmp_path / "keyring.json"
    KeyRing.bootstrap(keyring_path, kid="k-old-2026-11")
    app = create_app(keyring_path)
    ring = app.state.keyring
    client = TestClient(app)

    old_login = login(client)
    assert old_login["kid"] == "k-old-2026-11"
    old_token = old_login["access_token"]
    assert client.get("/api/members", headers=auth(old_token)).status_code == 200

    new_key = ring.rotate(grace_seconds=60)
    assert ring.keys["k-old-2026-11"].status == "verify_only"
    in_grace = client.get("/api/members", headers=auth(old_token))
    assert in_grace.status_code == 200, "grace period keeps existing sessions alive"

    new_login = login(client)
    new_token = new_login["access_token"]
    assert new_login["kid"] == new_key.kid
    assert jwt.get_unverified_header(new_token)["kid"] == new_key.kid
    assert jwt.get_unverified_header(old_token)["kid"] == "k-old-2026-11"
    assert client.get("/api/members", headers=auth(new_token)).status_code == 200

    retired = ring.retire_verify_only()
    assert retired == ["k-old-2026-11"]

    old_after = client.get("/api/members", headers=auth(old_token))
    assert old_after.status_code == 401
    assert old_after.json()["detail"] == "token_signing_key_retired"
    new_after = client.get("/api/members", headers=auth(new_token))
    assert new_after.status_code == 200
    assert new_after.json()["count"] == 2  # 分析员只看到本企业会员


def test_ac5_forged_and_unknown_key_tokens_are_rejected(tmp_path):
    keyring_path = tmp_path / "keyring.json"
    KeyRing.bootstrap(keyring_path, kid="k-old-2026-11")
    app = create_app(keyring_path)
    client = TestClient(app)
    now = int(time.time())
    claims = {"sub": "u-admin-01", "iat": now, "exp": now + 600, "role": "admin"}

    forged = jwt.encode(claims, "not-the-real-secret", algorithm="HS256",
                        headers={"kid": "k-old-2026-11"})
    response = client.get("/api/members", headers=auth(forged))
    assert response.status_code == 401
    assert response.json()["detail"] == "token_invalid"

    unknown_kid = jwt.encode(claims, "whatever", algorithm="HS256", headers={"kid": "k-does-not-exist"})
    response = client.get("/api/members", headers=auth(unknown_kid))
    assert response.status_code == 401
    assert response.json()["detail"] == "token_invalid"

    assert client.get("/api/members").status_code == 401


def test_ac5_offline_drill_uses_stdlib_only():
    """离线示例：不装 FastAPI、不连数据库也能复现 401/200 两条结论。"""
    from tests.helpers import ROOT

    script = ROOT / "scripts" / "jwt_rotation_offline.py"
    proc = subprocess.run([sys.executable, str(script)], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert lines[-1] == "RESULT: PASS checks=7"
    assert any("status=401 code=token_signing_key_retired" in line for line in lines)
    assert any("status=200 sub=u-manager-01" in line for line in lines)


def test_ac5_compromised_mode_retires_immediately(tmp_path):
    """P0 密钥泄露：轮换后立即 retire（grace=0），旧令牌下一次请求即 401。"""
    keyring_path = tmp_path / "keyring.json"
    KeyRing.bootstrap(keyring_path, kid="k-old-2026-11")
    app = create_app(keyring_path)
    ring = app.state.keyring
    client = TestClient(app)

    old_token = login(client)["access_token"]
    assert client.get("/api/members", headers=auth(old_token)).status_code == 200

    ring.rotate(grace_seconds=0)
    ring.retire_verify_only()

    old_after = client.get("/api/members", headers=auth(old_token))
    assert old_after.status_code == 401
    assert old_after.json()["detail"] == "token_signing_key_retired"
    new_token = login(client)["access_token"]
    assert client.get("/api/members", headers=auth(new_token)).status_code == 200


def test_ac5_offline_compromised_mode_reports_zero_grace():
    from tests.helpers import ROOT

    script = ROOT / "scripts" / "jwt_rotation_offline.py"
    proc = subprocess.run([sys.executable, str(script), "--mode", "compromised"], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert lines[-1] == "RESULT: PASS checks=6"
    assert any("mode=compromised grace=0 old_token_status=401" in line for line in lines)
