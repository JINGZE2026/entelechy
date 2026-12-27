"""W96 / 1.15.0 步骤行不再显示预览字数（对齐豆包「搜索 1 个关键词，参考 N 篇资料」式语义摘要）。

事件流里的 result_preview 被截到 500 字（run_store / run_events），前端若直接显示
`content.length` 会把所有 >=500 字的结果一律标成「500 字」，既误导又不像豆包。
读取 / 抓取类步骤改为语义结果「已读取」，搜索步骤保留「参考 N 篇资料」。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_activity_meta_has_no_char_count_badge():
    activity = _read(SRC / "lib" / "activity.ts")
    strings = _read(SRC / "i18n" / "strings.ts")
    # 不再用预览长度生成 meta，i18n 里也移除「{count} 字」键
    assert "act.meta.chars" not in activity
    assert "act.meta.chars" not in strings
    assert 'act.meta.read' in activity
    assert '"act.meta.read": "已读取",' in strings
    assert '"act.meta.read": "Read",' in strings
    # 读取 / 抓取类步骤：语义结果「已读取」；搜索仍走「参考 N 篇资料」
    assert 'if (typeof obj.content === "string") return /fetch|read|http|url|web|browser/.test(name) ? t("act.meta.read") : t("act.meta.done");' in activity
    assert 'if (/fetch|read/.test(name)) return t("act.meta.read");' in activity
    assert '"act.meta.sources": "参考 {count} 篇资料",' in strings


def test_activity_test_covers_long_preview_no_char_badge():
    test = _read(SRC / "lib" / "activity.test.ts")
    assert "never shows preview char counts" in test
    assert 'not.toContain("500 字")' in test
    assert 'expect(labels[0]).toEqual(["读取文件 a.md", "已读取"]);' in test
