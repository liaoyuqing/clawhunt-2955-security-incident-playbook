"""把 scripts/fixtures.py 的虚构数据导出为一份冻结 JSON。

reference_impact.py 只读这份 JSON（不 import fixtures），从而与数据库、PSQL 完全解耦；
tests 会断言重新生成的 JSON 与仓库内文件逐字节一致，防止夹具漂移。
用法：python scripts/export_fixtures.py [--out fixtures/incident_fixtures.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import fixtures  # noqa: E402

COLUMNS = {
    "org": ["id", "name", "plan"],
    "member_profile": ["id", "org_id", "full_name", "email", "created_at", "updated_at", "deleted_at"],
    "member_contact": ["id", "org_id", "full_name", "email", "deleted_at"],
    "lead": ["id", "org_id", "title", "amount_cents", "stage", "deleted_at"],
    "resource_demand": ["id", "org_id", "title", "deleted_at"],
    "export_job": ["id", "table_name", "exported_at", "actor", "source_tag", "detected_suspicious", "reason"],
    "export_record": ["job_id", "table_name", "record_id"],
    "audit_log": ["occurred_at", "actor", "action", "object", "source_tag", "detail"],
}


def build_payload() -> dict:
    rows = fixtures.build_rows()
    payload: dict = {
        "schema": fixtures.SCHEMA,
        "window": {"start": fixtures.INCIDENT_START, "end": fixtures.INCIDENT_END},
    }
    for table, columns in COLUMNS.items():
        payload[table] = [dict(zip(columns, row)) for row in rows[table]]
    return payload


def dump(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "fixtures" / "incident_fixtures.json"))
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = dump(build_payload())
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out} bytes={len(text.encode('utf-8'))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
