"""离线核对 AC3 影响评估计数（不依赖数据库）。

读取 evidence/impact-counts.json，校验总数、分表、企业聚合、软删除排除与
重复导出任务去重口径。只用标准库，可在没有数据库的机器上复现 AC3 数字。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COUNTS = ROOT / "evidence" / "impact-counts.json"
EXPECTED_PER_TABLE = {
    "member_profile": 60,
    "member_contact": 54,
    "lead": 21,
    "resource_demand": 0,
}


def main() -> int:
    data = json.loads(COUNTS.read_text(encoding="utf-8"))
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str) -> None:
        checks.append((name, bool(condition), detail))

    per_table = data["per_table"]
    total = data["total_affected_records"]
    check(
        "total_equals_per_table",
        total == sum(per_table.values()) == 135,
        f"total={total} sum_per_table={sum(per_table.values())}",
    )
    check("per_table_counts", per_table == EXPECTED_PER_TABLE, f"per_table={per_table}")
    orgs = data["orgs"]
    orgs_sum = sum(org["affected_records"] for org in orgs)
    check(
        "orgs_rollup",
        data["affected_enterprises"] == 4 and len(orgs) == 4 and orgs_sum == total,
        f"enterprises={data['affected_enterprises']} orgs={len(orgs)} orgs_sum={orgs_sum}",
    )
    check(
        "soft_deleted_excluded",
        data["deleted_rows_in_scope"] == 6 and per_table["member_profile"] == 60,
        "6 soft-deleted rows excluded (one per table, plus 2 extra profiles)",
    )
    sources = data["sources"]
    referenced = sum(src["referenced_records"] for src in sources)
    check(
        "duplicate_exports_deduped",
        len(sources) == 5 and referenced == 161 and referenced > total,
        f"sources={len(sources)} referenced={referenced} counted={total}",
    )
    check(
        "incident_window",
        data["window"]["start"].startswith("2026-12-01")
        and data["window"]["end"].startswith("2026-12-02"),
        f"window={data['window']['start']}..{data['window']['end']}",
    )
    check("schema_name", data["schema"] == "ir2955", f"schema={data['schema']}")
    log = (ROOT / "evidence" / "impact-sql-output.log").read_text(encoding="utf-8")
    deleted_lines = [ln for ln in log.splitlines() if ln.startswith("deleted_rows_in_scope")]
    check(
        "soft_delete_documented",
        bool(deleted_lines) and deleted_lines[0].split()[-1] == "6" and "total_affected_records" in log,
        "evidence log records deleted_rows_in_scope=6 and the summary totals",
    )

    for name, ok, detail in checks:
        print(("PASS " if ok else "FAIL ") + name + " " + detail)
    failed = [item for item in checks if not item[1]]
    print(f"cases={len(checks)} passed={len(checks) - len(failed)}")
    if failed:
        print("RESULT: FAIL")
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
