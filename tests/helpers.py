"""测试共用的小工具：读文档、按二级标题切段。"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SCENARIO_DIR = DOCS / "scenarios"

SECTION_RE = re.compile(r"^## (\d+)\. (.+?)\s*$", re.MULTILINE)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def sections(text: str) -> dict[int, str]:
    """返回 {序号: 段落正文}；正文取到下一个二级标题为止。"""
    matches = list(SECTION_RE.finditer(text))
    result: dict[int, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        result[int(match.group(1))] = text[match.end():end].strip()
    return result


def scenario_paths() -> list[Path]:
    return sorted(SCENARIO_DIR.glob("S[1-5]-*.md"))
