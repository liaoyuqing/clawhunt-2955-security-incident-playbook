"""执行影响评估 SQL 模板，输出受影响记录数与企业数。

用法：
    python scripts/run_impact_assessment.py --start 2026-12-01T00:00:00Z \
        --end 2026-12-02T00:00:00Z --log-out evidence/impact-sql-output.log
连接串只从 PG16_URL 读取。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import fixtures  # noqa: E402

TEMPLATE = ROOT / "sql" / "impact_assessment.sql"
QUERY_RE = re.compile(r"^-- @query:\s*([A-Za-z0-9_]+)\s*$", re.MULTILINE)
SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def load_queries(path: str | Path = TEMPLATE) -> dict[str, str]:
    text = Path(path).read_text(encoding="utf-8")
    parts = QUERY_RE.split(text)
    queries: dict[str, str] = {}
    for i in range(1, len(parts), 2):
        name = parts[i]
        body = parts[i + 1].strip()
        if body.endswith(";"):
            body = body[:-1]
        queries[name] = body
    required = {"scope", "per_table", "summary", "orgs", "sources", "deleted_in_scope"}
    missing = required - set(queries)
    if missing:
        raise ValueError("template missing queries: " + ", ".join(sorted(missing)))
    return queries

QUERY_PARAMS: dict[str, tuple[str, ...]] = {
    "scope": ("start", "end"),
    "per_table": (),
    "summary": (),
    "orgs": (),
    "sources": ("start", "end"),
    "deleted_in_scope": (),
}


def evaluate(conn: psycopg.Connection, start: str, end: str, schema: str = fixtures.SCHEMA,
             template: str | Path = TEMPLATE) -> dict:
    validate_schema(schema)
    queries = load_queries(template)
    problems = validate_param_binding(queries)
    if problems:
        raise ValueError("parameter binding mismatch: " + "; ".join(problems))
    values = {"start": start, "end": end}
    params = {name: {key: values[key] for key in keys} for name, keys in QUERY_PARAMS.items()}
    with conn.transaction():
        conn.execute(sql.SQL("SET LOCAL search_path TO {}, public").format(sql.Identifier(schema)))
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(queries["scope"], params["scope"])
            per_table = cur.execute(queries["per_table"], params["per_table"]).fetchall()
            summary = cur.execute(queries["summary"], params["summary"]).fetchone()
            orgs = cur.execute(queries["orgs"], params["orgs"]).fetchall()
            sources = cur.execute(queries["sources"], params["sources"]).fetchall()
            deleted = cur.execute(queries["deleted_in_scope"], params["deleted_in_scope"]).fetchone()
    return {
        "schema": schema,
        "window": {"start": start, "end": end},
        "per_table": {row["table_name"]: int(row["affected_records"]) for row in per_table},
        "total_affected_records": int(summary["total_affected_records"]),
        "affected_enterprises": int(summary["affected_enterprises"]),
        "orgs": [
            {
                "org_id": str(row["org_id"]),
                "org_name": row["org_name"],
                "affected_records": int(row["affected_records"]),
                "tables": row["tables"],
            }
            for row in orgs
        ],
        "sources": [
            {
                "job_id": str(row["job_id"]),
                "actor": row["actor"],
                "source_tag": row["source_tag"],
                "table_name": row["table_name"],
                "referenced_records": int(row["referenced_records"]),
                "exported_at": row["exported_at"].isoformat(),
                "reason": row["reason"],
            }
            for row in sources
        ],
        "deleted_rows_in_scope": int(deleted["deleted_rows_in_scope"]),
    }


def validate_schema(schema: str) -> str:
    """schema 名只接受白名单字符；非法值直接退出，不触碰数据库。"""
    if not SCHEMA_RE.fullmatch(schema):
        print(
            "invalid schema name: must match ^[a-z_][a-z0-9_]{0,62}$ (got " + repr(schema) + ")",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return schema


def validate_param_binding(queries: dict[str, str],
                           binding: dict[str, tuple[str, ...]] = QUERY_PARAMS) -> list[str]:
    """逐段比对 SQL 占位符与 QUERY_PARAMS 声明；多传、少传、错配都返回问题清单。"""
    problems: list[str] = []
    if set(queries) != set(binding):
        problems.append("query set mismatch: " + str(sorted(set(queries) ^ set(binding))))
    for name, body in queries.items():
        declared = set(binding.get(name, ()))
        used = set(re.findall(r"%\(([a-z_][a-z0-9_]*)\)s", body))
        if declared != used:
            problems.append(name + ": declared=" + str(sorted(declared)) + " used=" + str(sorted(used)))
    return problems


def format_report(result: dict) -> str:
    lines = [
        "schema=" + result["schema"],
        "window_start=" + result["window"]["start"],
        "window_end=" + result["window"]["end"],
        "[per_table]",
    ]
    for name, count in result["per_table"].items():
        lines.append(f"{name:<48}{count:>6}")
    lines.append("[summary]")
    lines.append(f"{'total_affected_records':<48}{result['total_affected_records']:>6}")
    lines.append(f"{'affected_enterprises':<48}{result['affected_enterprises']:>6}")
    lines.append("[orgs]")
    for org in result["orgs"]:
        lines.append(f"{org['org_name']:<24}{org['affected_records']:>5}  {org['tables']}  {org['org_id']}")
    lines.append("[sources]")
    for src in result["sources"]:
        lines.append(f"{src['job_id']}  {src['actor']}  {src['table_name']}  {src['referenced_records']}")
    lines.append("[deleted_in_scope]")
    lines.append(f"{'deleted_rows_in_scope':<48}{result['deleted_rows_in_scope']:>6}")
    lines.append("RESULT: OK")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default=fixtures.INCIDENT_START)
    parser.add_argument("--end", default=fixtures.INCIDENT_END)
    parser.add_argument("--schema", default=fixtures.SCHEMA)
    parser.add_argument("--log-out", default=str(ROOT / "evidence" / "impact-sql-output.log"))
    parser.add_argument("--json-out", default=str(ROOT / "evidence" / "impact-counts.json"))
    args = parser.parse_args(argv)

    url = os.environ.get("PG16_URL")
    if not url:
        print("PG16_URL is required", file=sys.stderr)
        return 2
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with psycopg.connect(url, row_factory=dict_row) as conn:
        result = evaluate(conn, args.start, args.end, schema=args.schema)
    result["generated_at"] = started
    report = format_report(result)
    Path(args.log_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.log_out).write_text(report + "\n", encoding="utf-8")
    Path(args.json_out).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
