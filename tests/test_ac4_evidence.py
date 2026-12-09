"""AC4：取证要求禁止删除/改写日志，并要求记录 SHA-256；真实哈希可复算、可发现篡改。"""
import csv
import hashlib
import re
import shutil

from tests.helpers import DOCS, ROOT, read

SAMPLE = ROOT / "evidence" / "samples" / "audit-access-sample.log"
HASH_LOG = ROOT / "evidence" / "evidence-hash-example.log"
RECORD_TEMPLATE = ROOT / "templates" / "evidence-record.csv"


def sha256_of(path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def test_ac4_rules_forbid_deletion_and_require_hash():
    doc = read(DOCS / "evidence-record-template.md")
    assert "不得删除" in doc
    assert "不得改写" in doc
    assert "SHA-256" in doc
    assert "sha256sum" in doc
    assert "Get-FileHash" in doc
    assert "取证记录表" in doc
    assert "采集人与校验人角色分离" in doc
    header = RECORD_TEMPLATE.read_text(encoding="utf-8").splitlines()[0]
    for field in ("证据编号", "事件编号", "文件名", "哈希算法", "哈希值", "采集时间(UTC)", "完整性校验时间(UTC)"):
        assert field in header, f"evidence record template misses {field}"


def test_ac4_hash_verification_detects_tampering(tmp_path):
    digest = sha256_of(SAMPLE)
    assert len(digest) == 64

    log_text = read(HASH_LOG)
    assert digest in log_text, "committed sha256sum output does not match the sample log"
    assert "采集后复算" in log_text

    with RECORD_TEMPLATE.open(encoding="utf-8", newline="") as handle:
        rows = {row["证据编号"]: row for row in csv.DictReader(handle)}
    assert rows["EV-001"]["哈希值"] == "<sha256>", "template must ship with a placeholder, not a real digest"
    assert rows["EV-001"]["哈希算法"].strip().upper() == "SHA-256"
    assert digest not in RECORD_TEMPLATE.read_text(encoding="utf-8"), "real digest leaked into templates/"

    tampered = tmp_path / "audit-access-sample.log"
    shutil.copyfile(SAMPLE, tampered)
    with tampered.open("a", encoding="utf-8") as handle:
        handle.write('{"ts":"2026-12-01T03:00:00Z","actor":"x","action":"audit.purge"}\n')
    assert sha256_of(tampered) != digest, "tampering must change the hash"


def test_ac4_templates_ship_no_real_hash():
    templates = RECORD_TEMPLATE.parent
    files = [path for path in templates.rglob("*") if path.is_file()]
    assert files, "templates/ must not be empty"
    for path in files:
        hits = re.findall(r"\b[0-9a-f]{64}\b", path.read_text(encoding="utf-8"))
        assert hits == [], f"{path.name} hardcodes a SHA-256 digest"
