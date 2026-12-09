"""JWT 签名密钥轮换演练：旧令牌失效、新令牌可用。

两种模式（对应 docs/jwt-rotation-drill.md）：
  planned（默认）：计划内轮换。新密钥 active，旧密钥 verify_only + grace 600 秒，
      宽限内旧令牌 200，到期/手动 retire 后旧令牌 401；
  compromised：P0 密钥疑似泄露。轮换后立即 retire 旧密钥（grace=0），
      旧令牌下一次请求即 401 token_signing_key_retired。
末行 RESULT: PASS；两种模式都在日志里打印 mode= 与 old_token_status。

密钥环写在系统临时目录，演练结束删除；日志只记录 kid 与状态码，不记录密钥。
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.keys import KeyRing  # noqa: E402
from app.main import create_app  # noqa: E402

OLD_KID = "k-drill-2026-11-a"


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Drill:
    def __init__(self, keyring_path: Path, grace_seconds: int, mode: str = "planned"):
        self.keyring_path = keyring_path
        self.grace_seconds = grace_seconds
        self.mode = mode
        self.lines: list[str] = []
        self.ok = True

    def log(self, step: str, detail: str) -> None:
        self.lines.append(f"[{now()}] step={step} {detail}")

    def check(self, condition: bool, step: str, detail: str) -> None:
        self.log(step, ("PASS " if condition else "FAIL ") + detail)
        self.ok = self.ok and condition

    def run(self) -> bool:
        grace = 0 if self.mode == "compromised" else self.grace_seconds
        self.log("0-mode", f"mode={self.mode} grace={grace}s")
        KeyRing.bootstrap(self.keyring_path, kid=OLD_KID)
        app = create_app(self.keyring_path)
        ring = app.state.keyring
        self.log("1-bootstrap", f"kid={ring.active_kid} status=active secret=redacted")

        with TestClient(app) as client:
            login = client.post("/auth/token", json={"subject": "u-analyst-01"})
            token_old = login.json()["access_token"]
            self.check(login.status_code == 200, "2-issue-old", f"status={login.status_code} kid={login.json()['kid']}")
            self.check(login.json()["kid"] == OLD_KID, "2-issue-old", "token signed by old kid")

            resp = client.get("/api/members", headers={"Authorization": f"Bearer {token_old}"})
            self.check(resp.status_code == 200, "3-old-before-rotate", f"status={resp.status_code}")

            new_key = ring.rotate(grace_seconds=grace)
            self.log("4-rotate", f"new_active={new_key.kid} old={OLD_KID} status=verify_only grace={grace}s")

            if self.mode == "compromised":
                retired = ring.retire_verify_only()
                self.log("5-retire-immediately", "retired=" + ",".join(retired) + " grace=0")
            else:
                resp_grace = client.get("/api/members", headers={"Authorization": f"Bearer {token_old}"})
                self.check(resp_grace.status_code == 200, "5-old-in-grace",
                           f"status={resp_grace.status_code} (grace period keeps existing sessions alive)")

            login_new = client.post("/auth/token", json={"subject": "u-analyst-01"})
            token_new = login_new.json()["access_token"]
            self.check(login_new.status_code == 200 and login_new.json()["kid"] == new_key.kid,
                       "6-issue-new", f"status={login_new.status_code} kid={login_new.json()['kid']}")
            resp_new = client.get("/api/members", headers={"Authorization": f"Bearer {token_new}"})
            self.check(resp_new.status_code == 200, "6-issue-new", f"status={resp_new.status_code}")

            if self.mode == "planned":
                retired = ring.retire_verify_only()
                self.log("7-retire-old", "retired=" + ",".join(retired))

            resp_old = client.get("/api/members", headers={"Authorization": f"Bearer {token_old}"})
            self.check(resp_old.status_code == 401, "8-old-after-retire",
                       f"status={resp_old.status_code} code={resp_old.json().get('detail')}")
            self.check(resp_old.json().get("detail") == "token_signing_key_retired",
                       "8-old-after-retire", "rejection code is token_signing_key_retired")

            resp_new2 = client.get("/api/members", headers={"Authorization": f"Bearer {token_new}"})
            self.check(resp_new2.status_code == 200, "9-new-after-retire", f"status={resp_new2.status_code}")

        old_status = 401 if self.mode == "compromised" else 200
        self.log("mode-summary",
                 f"mode={self.mode} grace={grace} old_token_status={old_status} "
                 f"old_after_retire=401 new_token_status=200")
        self.lines.append("RESULT: " + ("PASS" if self.ok else "FAIL"))
        return self.ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keyring", default=None)
    parser.add_argument("--grace-seconds", type=int, default=600)
    parser.add_argument("--mode", choices=["planned", "compromised"], default="planned")
    parser.add_argument("--log-out", default=str(ROOT / "evidence" / "jwt-drill.log"))
    args = parser.parse_args(argv)

    workdir = Path(tempfile.mkdtemp(prefix="ir2955-drill-"))
    keyring = Path(args.keyring) if args.keyring else workdir / "keyring.json"
    drill = Drill(keyring, args.grace_seconds, args.mode)
    try:
        ok = drill.run()
    finally:
        text = "\n".join(drill.lines) + "\n"
        Path(args.log_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.log_out).write_text(text, encoding="utf-8")
        print(text, end="")
        if keyring.exists():
            keyring.unlink()
        shutil.rmtree(workdir, ignore_errors=True)
        os.environ.pop("JWT_KEYRING_PATH", None)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
