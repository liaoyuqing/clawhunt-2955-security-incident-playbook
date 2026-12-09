-- 虚构测试库表结构（PostgreSQL 16）
-- {s} 为 schema 占位，由 scripts/seed_incident_fixtures.py 在执行前替换为实际 schema 名。
-- 本文件可独立在 PG16 空库执行：org、四张业务表、export_job / export_record、audit_log 的 DDL 全部在此定义，无外部依赖。
-- 真实平台表结构以 S2-IAM / 数据中台的迁移为准，本文件只用于影响评估模板的演练与回归。
-- 以下四张业务表（member_profile / member_contact / lead / resource_demand）在真实系统中是既有表，
-- 本文件给出可执行的等价 DDL，供演练环境复现影响评估口径；字段名与模板引用保持一致。
-- 四张业务表统一使用 deleted_at 软删除列：NULL=有效，非 NULL=已删除；影响评估一律排除已删除行。

CREATE TABLE {s}.org (
    id          uuid PRIMARY KEY,
    name        text NOT NULL,
    plan        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE {s}.member_profile (
    id          uuid PRIMARY KEY,
    org_id      uuid NOT NULL REFERENCES {s}.org(id),
    full_name   text NOT NULL,
    email       text NOT NULL,
    created_at  timestamptz NOT NULL,
    updated_at  timestamptz NOT NULL,
    deleted_at  timestamptz
);

CREATE TABLE {s}.member_contact (
    id          uuid PRIMARY KEY,
    org_id      uuid NOT NULL REFERENCES {s}.org(id),
    full_name   text NOT NULL,
    email       text NOT NULL,
    deleted_at  timestamptz
);

CREATE TABLE {s}.lead (
    id          uuid PRIMARY KEY,
    org_id      uuid NOT NULL REFERENCES {s}.org(id),
    title       text NOT NULL,
    amount_cents bigint NOT NULL,
    stage       text NOT NULL,
    deleted_at  timestamptz
);

CREATE TABLE {s}.resource_demand (
    id          uuid PRIMARY KEY,
    org_id      uuid NOT NULL REFERENCES {s}.org(id),
    title       text NOT NULL,
    deleted_at  timestamptz
);

CREATE TABLE {s}.export_job (
    id                   uuid PRIMARY KEY,
    table_name           text NOT NULL,
    exported_at          timestamptz NOT NULL,
    actor                text NOT NULL,
    source_tag           text NOT NULL,
    detected_suspicious  boolean NOT NULL,
    reason               text
);

-- 导出任务与被导出记录的多对多明细：一个任务可跨表引用多条记录，
-- 同一记录被多个任务重复导出时由 ir_scope 的 DISTINCT 去重。
CREATE TABLE {s}.export_record (
    job_id      uuid NOT NULL REFERENCES {s}.export_job(id) ON DELETE CASCADE,
    table_name  text NOT NULL,
    record_id   uuid NOT NULL,
    PRIMARY KEY (job_id, table_name, record_id)
);

CREATE TABLE {s}.audit_log (
    id          bigserial PRIMARY KEY,
    occurred_at timestamptz NOT NULL,
    actor       text NOT NULL,
    action      text NOT NULL,
    object      text NOT NULL,
    source_tag  text NOT NULL,
    detail      jsonb NOT NULL
);

CREATE INDEX idx_export_job_exported_at ON {s}.export_job (exported_at);
CREATE INDEX idx_export_record_record ON {s}.export_record (table_name, record_id);
CREATE INDEX idx_audit_log_occurred_at ON {s}.audit_log (occurred_at);
