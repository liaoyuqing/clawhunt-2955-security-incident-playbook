"""纯标准库参考实现：从冻结夹具直接算影响面，不连数据库、不跑 SQL。

输入 fixtures/incident_fixtures.json（由 scripts/export_fixtures.py 从 scripts/fixtures.py 生成），
输出与 sql/impact_assessment.sql 相同的口径：
  - 只看窗口内 detected_suspicious 的导出任务；
  - 记录按 (table_name, record_id) 去重；
  - deleted_at 非空的记录不计入，但单独统计 deleted_rows_in_scope；
  - 按 org 汇总受影响记录数。

末行 RESULT: PASS total=135 enterprises=4（或 FAIL），EXIT 0/1。
用法：python scripts/reference_impact.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures" / "incident_fixtures.json"
COUNTS = ROOT / "evidence" / "impact-counts.json"
BUSINESS = ["member_profile", "member_contact", "lead", "resource_demand"]


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def load(path: str | Path = FIXTURES) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def compute(payload: dict) -> dict:
    rows = {table: {row["id"]: row for row in payload[table]} for table in BUSINESS}
    org_names = {org["id"]: org["name"] for org in payload["org"]}
    start = parse_ts(payload["window"]["start"])
    end = parse_ts(payload["window"]["end"])

    jobs = [
        job for job in payload["export_job"]
        if job["detected_suspicious"] and start <= parse_ts(job["exported_at"]) < end
    ]
    job_ids = {job["id"] for job in jobs}
    records_by_job: dict[str, list[tuple[str, str]]] = {job_id: [] for job_id in job_ids}
    for record in payload["export_record"]:
        if record["job_id"] in job_ids:
            records_by_job[record["job_id"]].append((record["table_name"], record["record_id"]))

    scope: set[tuple[str, str]] = set()
    for items in records_by_job.values():
        scope.update(items)

    per_table = {table: 0 for table in BUSINESS}
    org_counts: dict[str, int] = {}
    org_tables: dict[str, set[str]] = {}
    deleted_in_scope = 0
    for table, record_id in sorted(scope):
        row = rows.get(table, {}).get(record_id)
        if row is None:
            continue
        if row["deleted_at"]:
            deleted_in_scope += 1
            continue
        per_table[table] += 1
        org_id = row["org_id"]
        org_counts[org_id] = org_counts.get(org_id, 0) + 1
        org_tables.setdefault(org_id, set()).add(table)

    orgs = [
        {
            "org_id": org_id,
            "org_name": org_names.get(org_id, ""),
            "affected_records": count,
            "tables": ",".join(sorted(org_tables[org_id])),
        }
        for org_id, count in sorted(org_counts.items(), key=lambda item: (-item[1], org_names.get(item[0], "")))
    ]
    sources = [
        {"job_id": job["id"], "referenced_records": len(records_by_job[job["id"]])}
        for job in sorted(jobs, key=lambda job: job["exported_at"])
    ]
    return {
        "schema": payload.get("schema"),
        "window": payload["window"],
        "per_table": per_table,
        "total_affected_records": sum(per_table.values()),
        "affected_enterprises": len(org_counts),
        "orgs": orgs,
        "sources": sources,
        "deleted_rows_in_scope": deleted_in_scope,
    }


def compare(computed: dict, expected: dict) -> list[str]:
    problems: list[str] = []
    for key in ("schema", "per_table", "total_affected_records", "affected_enterprises",
                "deleted_rows_in_scope"):
        if computed.get(key) != expected.get(key):
            problems.append(f"{key}: reference={computed.get(key)!r} expected={expected.get(key)!r}")
    ref_orgs = [(o["org_id"], o["affected_records"], o["tables"]) for o in computed["orgs"]]
    exp_orgs = [(o["org_id"], o["affected_records"], o["tables"]) for o in expected["orgs"]]
    if ref_orgs != exp_orgs:
        problems.append(f"orgs: reference={ref_orgs} expected={exp_orgs}")
    ref_sources = sorted(
        [{"job_id": s["job_id"], "referenced_records": int(s["referenced_records"])} for s in computed["sources"]],
        key=lambda item: item["job_id"],
    )
    exp_sources = sorted(
        [{"job_id": s["job_id"], "referenced_records": int(s["referenced_records"])} for s in expected["sources"]],
        key=lambda item: item["job_id"],
    )
    if ref_sources != exp_sources:
        problems.append("sources: referenced per job mismatch")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures", default=str(FIXTURES))
    parser.add_argument("--counts", default=str(COUNTS))
    args = parser.parse_args(argv)

    computed = compute(load(args.fixtures))
    expected = json.loads(Path(args.counts).read_text(encoding="utf-8"))
    per_table = computed["per_table"]
    referenced = sum(item["referenced_records"] for item in computed["sources"])
    print("per_table " + " ".join(f"{table}={per_table[table]}" for table in BUSINESS))
    print(
        f"total_affected_records={computed['total_affected_records']} "
        f"affected_enterprises={computed['affected_enterprises']} "
        f"deleted_rows_in_scope={computed['deleted_rows_in_scope']} "
        f"referenced_records={referenced} sources={len(computed['sources'])}"
    )
    problems = compare(computed, expected)
    for problem in problems:
        print("MISMATCH " + problem)
    if problems:
        print("RESULT: FAIL")
        return 1
    print(
        f"RESULT: PASS total={computed['total_affected_records']} "
        f"enterprises={computed['affected_enterprises']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
