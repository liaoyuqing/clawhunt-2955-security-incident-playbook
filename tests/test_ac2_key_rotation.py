"""AC2：密钥轮换清单覆盖 4 类密钥，每类有轮换步骤与验证方法。"""
from tests.helpers import DOCS, read, sections

KEY_TYPES = {
    1: "数据库密码",
    2: "JWT 签名密钥",
    3: "对象存储密钥",
    4: "第三方接口密钥",
}

VERIFICATION_HINTS = ("psql", "pytest", "sha256", "s3api", "curl", "Get-FileHash", "验收")


def test_ac2_four_key_types_have_steps_and_verification():
    text = read(DOCS / "key-rotation-checklist.md")
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert len(headings) >= 5, "key rotation doc must contain the four key types"
    found = sections(text)
    for number, name in KEY_TYPES.items():
        body = found[number]
        assert f"## {number}. {name}" in text, f"section {number} does not describe {name}"
        assert "轮换步骤" in body, f"{name} misses rotation steps"
        assert "验证方法" in body, f"{name} misses verification method"
        assert "回滚" in body, f"{name} misses rollback"


def test_ac2_verification_is_executable_and_scoped():
    text = read(DOCS / "key-rotation-checklist.md")
    found = sections(text)
    for number, name in KEY_TYPES.items():
        verification = found[number].split("验证方法", 1)[1]
        assert any(hint in verification for hint in VERIFICATION_HINTS), \
            f"{name} verification has no runnable command"
        assert "退出码" in verification or "返回" in verification or "PASS" in verification, \
            f"{name} verification has no expected result"
    assert "双人复核" in found[0], "rotation preconditions must require dual review"
    assert "旧凭据失效" in found[6] or "旧密钥" in found[6], "drill requirements must verify old credential failure"