"""SQL 模板可复现性自检（默认纯标准库，不连数据库）。

检查项：
1. sql/impact_assessment.sql 的 -- @query: 段齐全（scope/per_table/summary/orgs/sources/deleted_in_scope）；
2. 每段查询的 %(name)s 占位符与 executor 的 QUERY_PARAMS 声明逐段精确相等（多传/少传都 fail），并有负例证明检查有效；
3. 汇总类查询每个分支都带 deleted_at 过滤（IS NULL 计数、IS NOT NULL 统计软删除）；
4. 引用关系走 export_record 明细表，不再使用 record_ids 数组；
5. orgs 查询含 string_agg 聚合；
6. DDL 完整性：模板 FROM/JOIN 引用的每张表都在 sql/schema.sql 里有 CREATE TABLE；
7. templates/ 下不出现真实 SHA-256（64 位十六进制），模板只放 <sha256> 占位符；
8. 执行器用 schema 白名单 + psycopg sql.Identifier，不用字符串拼 search_path。

9. 离线对拍：用 scripts/reference_impact.py 从冻结夹具纯 Python 重算 135/4/6/161，逐字段比对 evidence/impact-counts.json。

两种模式：
  - 无 PG16_URL：只做静态检查 + 离线对拍，末行 RESULT: PASS checks=N mode=offline；
  - 有 PG16_URL：再连真库执行模板，与离线结果三方对拍，末行 RESULT: PASS checks=N mode=pg。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.run_impact_assessment import QUERY_PARAMS, validate_param_binding  # noqa: E402
from scripts.reference_impact import compare, compute, load as load_fixtures  # noqa: E402

TEMPLATE = ROOT / "sql" / "impact_assessment.sql"
EXECUTOR = ROOT / "scripts" / "run_impact_assessment.py"
SCHEMA_FILE = ROOT / "sql" / "schema.sql"
TEMPLATES = ROOT / "templates"
REQUIRED = ["scope", "per_table", "summary", "orgs", "sources", "deleted_in_scope"]
COUNTS = ROOT / "evidence" / "impact-counts.json"
FIXTURES = ROOT / "fixtures" / "incident_fixtures.json"


def load_sections(text: str) -> dict[str, str]:
    parts = re.split(r"^-- @query:\s*([A-Za-z0-9_]+)\s*$", text, flags=re.MULTILINE)
    sections: dict[str, str] = {}
    for i in range(1, len(parts), 2):
        sections[parts[i]] = parts[i + 1].strip()
    return sections


def main() -> int:
    sql = TEMPLATE.read_text(encoding="utf-8")
    executor = EXECUTOR.read_text(encoding="utf-8")
    sections = load_sections(sql)
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append((name, bool(ok), detail))

    check("sections_present", all(name in sections for name in REQUIRED),
          "sections=" + ",".join(sorted(sections)))

    problems = validate_param_binding(sections)
    check("param_binding", not problems and set(sections) == set(QUERY_PARAMS),
          f"query={len(QUERY_PARAMS)} problems={problems}")
    negative = validate_param_binding(sections, {**QUERY_PARAMS, "per_table": ("unused_key",)})
    check("param_binding_negative", bool(negative),
          "extra key rejected: " + (negative[0] if negative else "NO_PROBLEM"))

    dict_call = re.search(r'cur\.execute\(queries\["summary"\], params\["summary"\]\)', executor)
    check("executor_passes_dict", bool(dict_call), "per-query dict passed to psycopg3 pyformat")

    for name in ("per_table", "summary", "orgs"):
        body = sections.get(name, "")
        null_filters = body.count("deleted_at IS NULL")
        check(f"{name}_filters_deleted", null_filters == 4, f"deleted_at IS NULL branches={null_filters}")
    check("deleted_in_scope_uses_is_not_null",
          sections.get("deleted_in_scope", "").count("deleted_at IS NOT NULL") == 4,
          "four tables counted as soft deleted")

    check("scope_uses_export_record", "JOIN export_record r ON r.job_id = j.id" in sections.get("scope", ""),
          "scope expands export_record detail rows")
    check("no_record_ids_array", "record_ids" not in sql, "array column removed from template")
    check("orgs_string_agg", "string_agg(DISTINCT c.table_name" in sections.get("orgs", ""),
          "orgs rolls table names up with string_agg")

    schema_sql = SCHEMA_FILE.read_text(encoding="utf-8")
    created = set(re.findall(r"CREATE TABLE \{s\}\.([a-z_][a-z0-9_]*)", schema_sql))
    referenced = set(re.findall(r"\b(?:FROM|JOIN)\s+([a-z_][a-z0-9_]*)", sql)) - {"ir_scope", "counted"}
    missing = sorted(referenced - created)
    check("ddl_completeness", not missing and created, f"tables={len(created)} refs={len(referenced)} missing={missing}")

    hash_files = [path for path in TEMPLATES.rglob("*") if path.is_file()]
    hardcoded = [path.name for path in hash_files if re.search(r"\b[0-9a-f]{64}\b", path.read_text(encoding="utf-8"))]
    check("no_hardcoded_hash", not hardcoded, f"files={len(hash_files)} hits={hardcoded}")

    check("schema_identifier_guard",
          "validate_schema(schema)" in executor and "sql.Identifier(schema)" in executor
          and 'search_path TO "{schema}"' not in executor,
          "whitelist + Identifier, no f-string search_path")

    reference = compute(load_fixtures(FIXTURES))
    counts = json.loads(COUNTS.read_text(encoding="utf-8"))
    offline_problems = compare(reference, counts)
    check("offline_reference_matches_evidence", not offline_problems,
          f"total={reference['total_affected_records']} enterprises={reference['affected_enterprises']} "
          f"problems={offline_problems}")

    use_pg = bool(os.environ.get("PG16_URL"))
    if use_pg:
        try:
            import psycopg  # noqa: PLC0415
            from scripts import fixtures  # noqa: PLC0415
            from scripts.run_impact_assessment import evaluate  # noqa: PLC0415
            from scripts.seed_incident_fixtures import seed  # noqa: PLC0415

            with psycopg.connect(os.environ["PG16_URL"]) as conn:
                seed(conn)
                result = evaluate(conn, fixtures.INCIDENT_START, fixtures.INCIDENT_END)
            check("live_total", result["total_affected_records"] == fixtures.EXPECTED_TOTAL,
                  f"total={result['total_affected_records']}")
            check("live_enterprises", result["affected_enterprises"] == fixtures.EXPECTED_ENTERPRISES,
                  f"enterprises={result['affected_enterprises']}")
            live_problems = compare(result, reference)
            check("live_matches_offline_reference", not live_problems,
                  f"live_total={result['total_affected_records']} problems={live_problems}")
        except Exception as exc:  # 数据库不可用不阻断静态校验
            check("live_query", False, "PG16_URL set but query failed: " + repr(exc)[:120])
            use_pg = False

    for name, ok, detail in checks:
        print(("PASS " if ok else "FAIL ") + name + " " + detail)
    failed = [item for item in checks if not item[1]]
    print(f"checks={len(checks)} failed={len(failed)}")
    if failed:
        print("RESULT: FAIL")
        return 1
    print(f"RESULT: PASS checks={len(checks)} mode={'pg' if use_pg else 'offline'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
