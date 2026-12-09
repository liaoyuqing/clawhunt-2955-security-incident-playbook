"""在 PostgreSQL 16 上重建虚构测试 schema 并写入数据。

用法：
    python scripts/seed_incident_fixtures.py
连接串只从 PG16_URL 读取，脚本内不含账号口令。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import fixtures  # noqa: E402

SCHEMA_FILE = ROOT / "sql" / "schema.sql"


def load_ddl(schema: str = fixtures.SCHEMA) -> str:
    if not schema.isidentifier():
        raise ValueError("invalid schema name")
    body = SCHEMA_FILE.read_text(encoding="utf-8").replace("{s}", schema)
    return "DROP SCHEMA IF EXISTS " + schema + " CASCADE;\nCREATE SCHEMA " + schema + ";\n" + body


def seed(conn: psycopg.Connection, schema: str = fixtures.SCHEMA) -> dict[str, int]:
    data = fixtures.build_rows()
    with conn.transaction(), conn.cursor() as cur:
        conn.execute(load_ddl(schema))
        cur.executemany(
            f"INSERT INTO {schema}.org (id, name, plan) VALUES (%s, %s, %s)", data["org"]
        )
        cur.executemany(
            f"INSERT INTO {schema}.member_profile "
            "(id, org_id, full_name, email, created_at, updated_at, deleted_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            data["member_profile"],
        )
        cur.executemany(
            f"INSERT INTO {schema}.member_contact (id, org_id, full_name, email, deleted_at) "
            "VALUES (%s, %s, %s, %s, %s)",
            data["member_contact"],
        )
        cur.executemany(
            f"INSERT INTO {schema}.lead (id, org_id, title, amount_cents, stage, deleted_at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            data["lead"],
        )
        cur.executemany(
            f"INSERT INTO {schema}.resource_demand (id, org_id, title, deleted_at) "
            "VALUES (%s, %s, %s, %s)",
            data["resource_demand"],
        )
        cur.executemany(
            f"INSERT INTO {schema}.export_job "
            "(id, table_name, exported_at, actor, source_tag, detected_suspicious, reason) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            data["export_job"],
        )
        cur.executemany(
            f"INSERT INTO {schema}.export_record (job_id, table_name, record_id) "
            "VALUES (%s, %s, %s)",
            data["export_record"],
        )
        cur.executemany(
            f"INSERT INTO {schema}.audit_log (occurred_at, actor, action, object, source_tag, detail) "
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb)",
            data["audit_log"],
        )
    return {name: len(rows) for name, rows in data.items()}


def main() -> int:
    url = os.environ.get("PG16_URL")
    if not url:
        print("PG16_URL is required (postgresql://<user>:<password>@<host>:<port>/<db>)", file=sys.stderr)
        return 2
    with psycopg.connect(url) as conn:
        counts = seed(conn)
    print("schema=" + fixtures.SCHEMA)
    for name, count in counts.items():
        print(f"{name}={count}")
    print("RESULT: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
