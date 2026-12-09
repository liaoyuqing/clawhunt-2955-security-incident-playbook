"""AC3：影响评估 SQL 模板在虚构数据测试库上输出记录数与企业数。"""
import os
import re
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest

from scripts import fixtures
from scripts.run_impact_assessment import evaluate, format_report
from scripts.seed_incident_fixtures import seed

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def pg():
    url = os.environ.get("PG16_URL")
    if not url:
        pytest.skip("PG16_URL not set: AC3 impact-SQL cases need a PostgreSQL 16 test database")
    with psycopg.connect(url) as conn:
        seed(conn)
        yield conn


def _recount(pg, table: str, start: str, end: str) -> int:
    """独立重算：不复用模板，按 export_record 明细 + 软删除过滤重新统计。"""
    query = f"""
        SELECT count(*)
        FROM {table} t
        JOIN (
            SELECT DISTINCT r.record_id AS rid
            FROM export_job j
            JOIN export_record r ON r.job_id = j.id
            WHERE j.detected_suspicious
              AND r.table_name = %s
              AND j.exported_at >= %s::timestamptz
              AND j.exported_at <  %s::timestamptz
        ) s ON s.rid = t.id
        WHERE t.deleted_at IS NULL
    """
    with pg.transaction(), pg.cursor() as cur:
        cur.execute(f'SET LOCAL search_path TO "{fixtures.SCHEMA}", public')
        cur.execute(query, (table, start, end))
        return int(cur.fetchone()[0])


def test_ac3_impact_sql_reports_records_and_enterprises(pg):
    result = evaluate(pg, fixtures.INCIDENT_START, fixtures.INCIDENT_END)
    assert result["total_affected_records"] == fixtures.EXPECTED_TOTAL
    assert result["affected_enterprises"] == fixtures.EXPECTED_ENTERPRISES
    for table, expected in fixtures.EXPECTED_PER_TABLE.items():
        assert result["per_table"][table] == expected, f"{table} mismatch"
        assert _recount(pg, table, fixtures.INCIDENT_START, fixtures.INCIDENT_END) == expected, \
            f"{table} independent recount mismatch"
    assert len(result["orgs"]) == fixtures.EXPECTED_ENTERPRISES
    assert sum(org["affected_records"] for org in result["orgs"]) == fixtures.EXPECTED_TOTAL
    assert all(org["org_name"].endswith("（虚构）") for org in result["orgs"])

    report = format_report(result)
    assert "total_affected_records" in report and "affected_enterprises" in report
    assert "RESULT: OK" in report

    evidence = ROOT / "evidence" / "impact-sql-output.log"
    assert evidence.exists(), "evidence log is part of the delivery"
    logged = evidence.read_text(encoding="utf-8")
    assert re.search(r"total_affected_records\s+135", logged), "evidence log total drifted"
    assert re.search(r"affected_enterprises\s+4", logged), "evidence log enterprise count drifted"


def test_ac3_soft_deleted_and_duplicate_exports_are_handled(pg):
    result = evaluate(pg, fixtures.INCIDENT_START, fixtures.INCIDENT_END)
    assert result["deleted_rows_in_scope"] == fixtures.EXPECTED_DELETED_IN_SCOPE
    # 四张表各至少 1 条软删除记录被窗口内可疑任务引用，且全部被排除
    assert result["per_table"] == fixtures.EXPECTED_PER_TABLE
    # 重复导出任务（bulk 任务与首个任务重叠 20 条）不得重复计数
    assert result["per_table"]["member_profile"] == _recount(
        pg, "member_profile", fixtures.INCIDENT_START, fixtures.INCIDENT_END)
    assert len(result["sources"]) == 5  # 窗口内可疑导出任务数
    assert sum(src["referenced_records"] for src in result["sources"]) == fixtures.EXPECTED_REFERENCED
    assert sum(src["referenced_records"] for src in result["sources"]) > result["total_affected_records"]


def test_ac3_sql_structure_matches_schema():
    """结构一致性：引用关系在 export_record 明细表，四表统一 deleted_at。"""
    schema = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    sql = (ROOT / "sql" / "impact_assessment.sql").read_text(encoding="utf-8")
    assert "record_ids" not in schema and "record_ids" not in sql
    assert "CREATE TABLE {s}.export_record" in schema
    assert "CREATE TABLE {s}.org (" in schema, "orgs 查询依赖的 org 表必须有 DDL"
    assert "created_at  timestamptz NOT NULL DEFAULT now()" in schema
    assert "本文件可独立在 PG16 空库执行" in schema
    for table in ("member_profile", "member_contact", "lead", "resource_demand"):
        assert table + " (" in schema
        assert (table + " t") in sql
    assert "JOIN export_record r ON r.job_id = j.id" in sql
    assert sql.count("deleted_at IS NULL") >= 12  # per_table/summary/orgs 各 4 个分支
    assert "string_agg(DISTINCT c.table_name" in sql


def test_ac3_rejects_unsafe_schema_before_any_sql():
    """schema 名走白名单；传注入串时 SystemExit(2)，且不会触碰连接对象。"""
    with pytest.raises(SystemExit) as exc:
        evaluate(None, fixtures.INCIDENT_START, fixtures.INCIDENT_END, schema="x; DROP TABLE y")
    assert exc.value.code == 2


def test_ac3_param_binding_is_exact_per_query():
    """每段只拿自己声明的键；多传一个键时校验必须报错。"""
    from scripts.run_impact_assessment import QUERY_PARAMS, load_queries, validate_param_binding

    queries = load_queries()
    assert validate_param_binding(queries) == []
    assert set(QUERY_PARAMS) == set(queries)
    over_bound = {**QUERY_PARAMS, "per_table": ("unused_key",)}
    problems = validate_param_binding(queries, over_bound)
    assert problems, "extra parameter key must fail the binding check"


def test_ac3_offline_reference_matches_evidence_without_database():
    """不连 PG 也能判对错：冻结夹具纯 Python 重算，与 evidence 计数逐字段一致。"""
    import json

    from scripts.reference_impact import compare, compute, load
    from scripts.export_fixtures import build_payload, dump

    reference = compute(load())
    frozen = (ROOT / "fixtures" / "incident_fixtures.json").read_text(encoding="utf-8")
    assert dump(build_payload()) == frozen, "frozen fixture drifted from scripts/fixtures.py"
    counts = json.loads((ROOT / "evidence" / "impact-counts.json").read_text(encoding="utf-8"))
    assert compare(reference, counts) == []
    assert reference["total_affected_records"] == fixtures.EXPECTED_TOTAL
    assert reference["affected_enterprises"] == fixtures.EXPECTED_ENTERPRISES
    assert reference["per_table"] == fixtures.EXPECTED_PER_TABLE
    assert reference["deleted_rows_in_scope"] == fixtures.EXPECTED_DELETED_IN_SCOPE

    env = {key: value for key, value in os.environ.items() if key != "PG16_URL"}
    proc = subprocess.run([sys.executable, "scripts/reference_impact.py"], cwd=str(ROOT),
                          env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[-1] == "RESULT: PASS total=135 enterprises=4"


def test_ac3_sql_checker_has_offline_mode():
    """无 PG16_URL 时自检必须走离线分支，不与数据库绑定。"""
    env = {key: value for key, value in os.environ.items() if key != "PG16_URL"}
    proc = subprocess.run([sys.executable, "scripts/check_sql_reproducible.py"], cwd=str(ROOT),
                          env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.splitlines()[-1] == "RESULT: PASS checks=15 mode=offline"
