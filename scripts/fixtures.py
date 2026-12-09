"""虚构测试数据定义：5 家虚拟会员企业，事件窗口内的异常导出。

所有数值都是常量，seed 脚本与测试共用同一份定义；企业名、人名、工单号均为虚构。
导出任务与被导出记录拆成 export_job / export_record 两张表：任务只记元数据，
引用关系落在明细表，影响面由明细表 JOIN 业务表得到。
"""
from __future__ import annotations

import uuid

SCHEMA = "ir2955"
INCIDENT_START = "2026-12-01T00:00:00+00:00"
INCIDENT_END = "2026-12-02T00:00:00+00:00"

# 事件窗口内被异常导出任务引用的有效记录数（已软删除记录不计入影响面）
EXPECTED_PER_TABLE = {"member_profile": 60, "member_contact": 54, "lead": 21, "resource_demand": 0}
EXPECTED_TOTAL = 135
EXPECTED_ENTERPRISES = 4
EXPECTED_DELETED_IN_SCOPE = 6
EXPECTED_REFERENCED = 161

ORG_KEYS = ["qingwu", "lanchuan", "xingyu", "hexu", "songjian"]
ORG_NAMES = {
    "qingwu": "青梧智造（虚构）",
    "lanchuan": "澜川供应链（虚构）",
    "xingyu": "星屿文旅（虚构）",
    "hexu": "禾序生物（虚构）",
    "songjian": "松间资本（虚构）",
}
ORG_PLANS = {"qingwu": "gold", "lanchuan": "gold", "xingyu": "silver", "hexu": "silver", "songjian": "bronze"}


def uid(tag: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "ir2955:" + tag))


def org_id(key: str) -> str:
    return uid("org:" + key)


def build_rows() -> dict[str, list[tuple]]:
    """返回各表的待插入行；顺序即 id 顺序，便于复现。

    export_job 行：id, table_name, exported_at, actor, source_tag, detected_suspicious, reason。
    export_record 行：job_id, table_name, record_id。
    软删除样本：四张业务表各至少 1 条被窗口内可疑任务引用，且都不计入影响面。
    """
    orgs = [(org_id(k), ORG_NAMES[k], ORG_PLANS[k]) for k in ORG_KEYS]

    profiles: list[tuple] = []
    profile_scope: list[str] = []
    profile_deleted: list[str] = []
    for i in range(1, 41):                       # 青梧 40 条，全部被导出
        rid = uid(f"member_profile:{i:03d}")
        profiles.append((rid, org_id("qingwu"), f"会员{i:03d}", f"member{i:03d}@example.test",
                         "2026-11-20T10:00:00+00:00", "2026-12-01T00:05:00+00:00", None))
        profile_scope.append(rid)
    for i in range(41, 61):                      # 澜川 20 条，全部被导出
        rid = uid(f"member_profile:{i:03d}")
        profiles.append((rid, org_id("lanchuan"), f"会员{i:03d}", f"member{i:03d}@example.test",
                         "2026-11-21T10:00:00+00:00", "2026-12-01T00:06:00+00:00", None))
        profile_scope.append(rid)
    for i in range(61, 64):                      # 澜川 3 条已软删除，被导出任务引用但不计影响面
        rid = uid(f"member_profile:{i:03d}")
        profiles.append((rid, org_id("lanchuan"), f"会员{i:03d}", f"member{i:03d}@example.test",
                         "2026-11-22T10:00:00+00:00", "2026-12-01T00:07:00+00:00", "2026-11-30T09:00:00+00:00"))
        profile_scope.append(rid)
        profile_deleted.append(rid)
    for i in range(64, 72):                      # 松间资本 8 条，未被任何异常导出引用
        rid = uid(f"member_profile:{i:03d}")
        profiles.append((rid, org_id("songjian"), f"会员{i:03d}", f"member{i:03d}@example.test",
                         "2026-11-23T10:00:00+00:00", "2026-12-01T00:08:00+00:00", None))

    contacts: list[tuple] = []
    contact_scope: list[str] = []
    contact_deleted: list[str] = []
    plan = [("qingwu", 30), ("lanchuan", 10), ("xingyu", 15)]
    n = 0
    for key, amount in plan:
        for _ in range(amount):
            n += 1
            rid = uid(f"member_contact:{n:03d}")
            deleted = ("2026-11-29T08:00:00+00:00" if (key, n) == ("xingyu", 55) else None)
            contacts.append((rid, org_id(key), f"联系人{n:03d}", f"contact{n:03d}@example.test", deleted))
            contact_scope.append(rid)
            if deleted:
                contact_deleted.append(rid)

    leads: list[tuple] = []
    lead_scope: list[str] = []
    lead_deleted: list[str] = []
    plan = [("lanchuan", 10), ("hexu", 12)]
    n = 0
    for key, amount in plan:
        for _ in range(amount):
            n += 1
            rid = uid(f"lead:{n:03d}")
            deleted = ("2026-11-28T12:00:00+00:00" if (key, n) == ("lanchuan", 10) else None)
            leads.append((rid, org_id(key), f"商机-{n:03d}", 120000 + n * 1000, "negotiation", deleted))
            lead_scope.append(rid)
            if deleted:
                lead_deleted.append(rid)

    demands: list[tuple] = []
    demand_scope: list[str] = []
    demand_deleted: list[str] = []
    for i in range(1, 6):                        # 星屿 5 条资源需求，只出现在正常导出任务里
        rid = uid(f"resource_demand:{i:03d}")
        demands.append((rid, org_id("xingyu"), f"资源需求-{i:03d}", None))
        demand_scope.append(rid)
    rid = uid("resource_demand:006")             # 星屿 1 条已软删除，被可疑任务引用
    demands.append((rid, org_id("xingyu"), "资源需求-006", "2026-11-27T10:00:00+00:00"))
    demand_deleted.append(rid)
    suspicious_demand_scope = [rid]

    job_rows = [
        # job_id, table_name, exported_at, actor, source_tag, suspicious, reason
        (uid("export:profile"), "member_profile", "2026-12-01T00:15:00+00:00",
         "u-analyst-01", "gw-edge-3", True, "单次导出超过 30 天阈值 6 倍"),
        (uid("export:contact"), "member_contact", "2026-12-01T00:40:00+00:00",
         "u-analyst-01", "gw-edge-3", True, "非工作时间连续导出联系方式"),
        (uid("export:lead"), "lead", "2026-12-01T01:10:00+00:00",
         "u-analyst-01", "gw-edge-4", True, "导出商机全文，含客户决策人字段"),
        (uid("export:bulk"), "member_profile", "2026-12-01T00:20:00+00:00",
         "u-analyst-01", "gw-edge-3", True, "与上一任务重叠的重复导出"),
        (uid("export:outside"), "member_profile", "2026-11-29T00:20:00+00:00",
         "u-analyst-02", "gw-edge-5", True, "窗口外的历史可疑导出，不计入本次影响面"),
        (uid("export:benign"), "resource_demand", "2026-12-01T00:30:00+00:00",
         "u-manager-01", "gw-edge-2", False, "已审批的招商资源清单导出"),
        (uid("export:demand"), "resource_demand", "2026-12-01T02:10:00+00:00",
         "u-analyst-01", "gw-edge-4", True, "导出已删除的招商资源草稿"),
    ]

    job_scope = {
        uid("export:profile"): profile_scope,
        uid("export:contact"): contact_scope,
        uid("export:lead"): lead_scope,
        uid("export:bulk"): profile_scope[:20],
        uid("export:outside"): profile_scope[:40],
        uid("export:benign"): demand_scope,
        uid("export:demand"): suspicious_demand_scope,
    }
    records = []
    for job_id, table_name, *_rest in job_rows:
        for record_id in job_scope[job_id]:
            records.append((job_id, table_name, record_id))

    audits = [
        ("2026-12-01T00:14:58+00:00", "u-analyst-01", "export.create", "export_job", "gw-edge-3", '{"rows": 63}'),
        ("2026-12-01T00:39:57+00:00", "u-analyst-01", "export.create", "export_job", "gw-edge-3", '{"rows": 55}'),
        ("2026-12-01T01:09:59+00:00", "u-analyst-01", "export.download", "export_job", "gw-edge-4", '{"bytes": 9134}'),
        ("2026-12-01T02:00:00+00:00", "u-analyst-01", "session.login", "session", "gw-edge-3", '{"mfa": false}'),
        ("2026-12-01T02:05:00+00:00", "u-manager-01", "export.approve", "export_job", "gw-edge-2", '{"rows": 5}'),
        ("2026-12-01T02:10:00+00:00", "u-analyst-01", "export.create", "export_job", "gw-edge-4", '{"rows": 1, "deleted": true}'),
    ]

    return {
        "org": orgs,
        "member_profile": profiles,
        "member_contact": contacts,
        "lead": leads,
        "resource_demand": demands,
        "export_job": job_rows,
        "export_record": records,
        "audit_log": audits,
    }
