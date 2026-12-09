"""AC1：5 个场景都有发现、定级、遏制、取证、影响评估、通知与恢复步骤。"""
from pathlib import Path

import pytest

from tests.helpers import read, scenario_paths, sections

REQUIRED_SECTIONS = {
    1: "发现途径",
    2: "默认定级",
    3: "第一时间遏制动作",
    4: "取证要求",
    5: "影响评估",
    6: "通知与报告",
    7: "恢复与加固",
    8: "复盘",
}

CONTAINMENT_ACTIONS = ("冻结", "吊销", "轮换", "封禁", "关闭", "暂停", "隔离", "限流")


def test_ac1_five_scenarios_have_all_required_sections():
    paths = scenario_paths()
    assert len(paths) == 5, f"expected 5 scenarios, found {len(paths)}"
    for path in paths:
        text = read(path)
        found = sections(text)
        assert set(found) == set(REQUIRED_SECTIONS), f"{path.name} sections={sorted(found)}"
        for number, title in REQUIRED_SECTIONS.items():
            body = found[number]
            assert f"## {number}. {title}" in text, f"{path.name} section {number} heading missing"
            assert len(body) >= 80, f"{path.name} section {number} too thin ({len(body)} chars)"


def test_ac1_severity_and_containment_are_concrete():
    for path in scenario_paths():
        found = sections(read(path))
        severity = found[2]
        assert "**P0**" in severity or "**P1**" in severity, f"{path.name} has no P0/P1 severity"
        assert any(word in severity for word in ("升级", "降为", "降级")), \
            f"{path.name} does not state upgrade/downgrade conditions"
        containment = found[3]
        assert any(action in containment for action in CONTAINMENT_ACTIONS), \
            f"{path.name} containment has no concrete action"


def test_ac1_forensics_evidence_and_notification_rules_present():
    for path in scenario_paths():
        found = sections(read(path))
        forensics = found[4]
        assert "不得删除" in forensics, f"{path.name} does not forbid log deletion"
        assert "不得改写" in forensics, f"{path.name} does not forbid log alteration"
        assert "SHA-256" in forensics, f"{path.name} does not require a SHA-256 hash"
        assert "取证记录表" in forensics, f"{path.name} does not reference the evidence record table"
        impact = found[5]
        assert "org_id" in impact and "sql/impact_assessment.sql" in impact, \
            f"{path.name} impact section does not use the SQL template"
        notice = found[6]
        assert "客户项目负责人" in notice and "法务" in notice, f"{path.name} notification roles missing"
        assert "72 小时" in notice or "24 小时" in notice, f"{path.name} notification deadline missing"
        assert "加固" in found[7], f"{path.name} recovery section has no hardening"
        review = found[8]
        assert "责任" in review and ("时限" in review or "工作日" in review), \
            f"{path.name} review section lacks owner/deadline"