"""Built-in DOCX / PPTX templates (W11) + user brand templates."""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_TEMPLATE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def _parse_hex(value: Any) -> tuple[int, int, int] | None:
    m = _HEX_RE.match(str(value or "").strip())
    if not m:
        return None
    h = m.group(1)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)

DOCX_TEMPLATES: dict[str, dict[str, Any]] = {
    "report": {
        "id": "report",
        "kind": "docx",
        "name": "研究报告",
        "description": "标题、分节正文、表格与参考资料，适合调研/分析报告",
        "accent": "2659BD",
        "footer": "Entelechy · 研究报告",
    },
    "memo": {
        "id": "memo",
        "kind": "docx",
        "name": "备忘录",
        "description": "简洁的要点式备忘录结构，适合内部同步与决策记录",
        "accent": "2D3C4E",
        "footer": "Entelechy · 备忘录",
    },
    "brief": {
        "id": "brief",
        "kind": "docx",
        "name": "工作简报",
        "description": "面向汇报的精简结构，突出结论与行动项",
        "accent": "187952",
        "footer": "Entelechy · 工作简报",
    },
    "paper": {
        "id": "paper",
        "kind": "docx",
        "name": "学术论文",
        "description": "严谨学术版式：标题/摘要/分节/表格/参考文献，适合论文与文献综述",
        "accent": "1F4E79",
        "footer": "Entelechy · 学术论文",
    },
    "proposal": {
        "id": "proposal",
        "kind": "docx",
        "name": "项目方案",
        "description": "方案建议书结构：背景/目标/方案/里程碑/预算与风险",
        "accent": "6B4EFF",
        "footer": "Entelechy · 项目方案",
    },
}

PPTX_TEMPLATES: dict[str, dict[str, Any]] = {
    "briefing": {
        "id": "briefing",
        "kind": "pptx",
        "name": "汇报简报（蓝）",
        "description": "蓝色商务主题，标题页 + 要点/表格/引用页 + 参考资料页",
        "theme": "blue",
    },
    "executive": {
        "id": "executive",
        "kind": "pptx",
        "name": "高管汇报（石板灰）",
        "description": "沉稳石板灰主题，适合管理层摘要与决策汇报",
        "theme": "slate",
    },
    "review": {
        "id": "review",
        "kind": "pptx",
        "name": "项目复盘（绿）",
        "description": "绿色主题，适合项目复盘、进展同步与经验沉淀",
        "theme": "green",
    },
    "academic": {
        "id": "academic",
        "kind": "pptx",
        "name": "学术答辩（紫）",
        "description": "紫色学术主题，适合论文答辩、研究报告与课堂汇报",
        "theme": "purple",
    },
    "product": {
        "id": "product",
        "kind": "pptx",
        "name": "产品发布（青）",
        "description": "青色现代主题，适合产品发布、方案路演与客户提案",
        "theme": "teal",
    },
    "minimal": {
        "id": "minimal",
        "kind": "pptx",
        "name": "极简汇报（墨）",
        "description": "低饱和墨色主题，克制留白，适合正式评审与内部汇报",
        "theme": "ink",
    },
    "pitch": {
        "id": "pitch",
        "kind": "pptx",
        "name": "创业路演（金）",
        "description": "金色温暖主题，适合融资路演、商业计划与增长复盘",
        "theme": "gold",
    },
    "forest": {
        "id": "forest",
        "kind": "pptx",
        "name": "可持续报告（森林绿）",
        "description": "森林绿主题，适合 ESG、可持续发展与生态议题汇报",
        "theme": "forest",
    },
    "coral": {
        "id": "coral",
        "kind": "pptx",
        "name": "营销提案（珊瑚橙）",
        "description": "珊瑚橙活力主题，适合品牌提案、营销策划与创意评审",
        "theme": "coral",
    },
}

_THEMES: dict[str, dict[str, tuple[int, int, int]]] = {
    "blue": {"accent": (38, 89, 189), "bg": (245, 248, 255), "heading": (20, 40, 80), "muted": (96, 108, 128)},
    "green": {"accent": (24, 121, 82), "bg": (244, 250, 247), "heading": (16, 60, 42), "muted": (92, 112, 104)},
    "slate": {"accent": (45, 60, 78), "bg": (244, 246, 248), "heading": (26, 34, 44), "muted": (104, 114, 126)},
    "gold": {"accent": (176, 126, 32), "bg": (253, 250, 242), "heading": (70, 50, 16), "muted": (120, 106, 80)},
    "purple": {"accent": (101, 63, 180), "bg": (248, 245, 255), "heading": (48, 28, 88), "muted": (104, 98, 128)},
    "teal": {"accent": (14, 116, 144), "bg": (243, 250, 252), "heading": (12, 52, 66), "muted": (90, 112, 120)},
    "ink": {"accent": (30, 41, 59), "bg": (250, 250, 250), "heading": (17, 24, 39), "muted": (107, 114, 128)},
    "forest": {"accent": (22, 101, 52), "bg": (244, 251, 246), "heading": (14, 58, 32), "muted": (88, 110, 96)},
    "coral": {"accent": (204, 78, 58), "bg": (255, 247, 244), "heading": (92, 32, 22), "muted": (128, 96, 88)},
}


def theme_colors(theme: str) -> dict[str, tuple[int, int, int]]:
    return _THEMES.get(theme, _THEMES["blue"])


def template_colors(tmpl: dict[str, Any]) -> dict[str, tuple[int, int, int]]:
    """Resolve palette from built-in theme id or custom brand hex colors."""
    colors = tmpl.get("colors") if isinstance(tmpl.get("colors"), dict) else {}
    if colors:
        base = dict(_THEMES.get(str(tmpl.get("theme") or "blue"), _THEMES["blue"]))
        for key in ("accent", "bg", "heading", "muted"):
            parsed = _parse_hex(colors.get(key))
            if parsed is not None:
                base[key] = parsed
        return base
    return theme_colors(str(tmpl.get("theme") or "blue"))


def _templates_dir() -> Path:
    env = os.getenv("ENTELECHY_TEMPLATES_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    try:
        from entelechy.config import get_config_dir

        return get_config_dir() / "templates"
    except Exception:
        return Path.home() / ".config" / "entelechy" / "templates"


def _custom_templates() -> list[dict[str, Any]]:
    """Load user brand templates from ``<config>/templates/*.json``.

    Schema (pptx): {"id":"brand_x","kind":"pptx","name":"...","description":"...",
    "theme":"blue","colors":{"accent":"#2659BD","bg":"#F5F8FF","heading":"#142850","muted":"#606C80"}}
    Schema (docx): {"id":"brand_doc","kind":"docx","name":"...","accent":"#2659BD","footer":"..."}
    """
    directory = _templates_dir()
    if not directory.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            kind = str(data.get("kind") or "pptx").strip().lower()
            if kind not in ("pptx", "docx"):
                continue
            tid = str(data.get("id") or path.stem).strip().lower()
            if not _TEMPLATE_ID_RE.match(tid):
                continue
            item: dict[str, Any] = {
                "id": tid,
                "kind": kind,
                "name": str(data.get("name") or tid)[:80],
                "description": str(data.get("description") or "自定义品牌模板")[:200],
                "custom": True,
            }
            if kind == "pptx":
                item["theme"] = str(data.get("theme") or "blue")
                raw_colors = data.get("colors")
                if isinstance(raw_colors, dict):
                    clean: dict[str, str] = {}
                    for key in ("accent", "bg", "heading", "muted"):
                        parsed = _parse_hex(raw_colors.get(key))
                        if parsed is not None:
                            clean[key] = "#%02X%02X%02X" % parsed
                    if clean:
                        item["colors"] = clean
            else:
                accent = _parse_hex(data.get("accent"))
                item["accent"] = "%02X%02X%02X" % accent if accent else "2659BD"
                item["footer"] = str(data.get("footer") or "Entelechy · 品牌模板")
            out.append(item)
        except Exception as exc:  # noqa: BLE001
            logger.debug("custom template ignored %s: %s", path, exc)
    return out


def _template_table(kind: str) -> dict[str, dict[str, Any]]:
    table = dict(DOCX_TEMPLATES if kind == "docx" else PPTX_TEMPLATES)
    for item in _custom_templates():
        if item.get("kind") == kind:
            table[item["id"]] = item
    return table


def list_templates(kind: str | None = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if kind in (None, "", "docx"):
        items.extend(dict(v) for v in _template_table("docx").values())
    if kind in (None, "", "pptx"):
        items.extend(dict(v) for v in _template_table("pptx").values())
    return items


def get_template(kind: str, template_id: str | None) -> dict[str, Any]:
    table = _template_table(kind)
    if template_id and template_id in table:
        return dict(table[template_id])
    return dict(next(iter(table.values())))
