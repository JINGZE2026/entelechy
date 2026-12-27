"""C2: 工具结果的 token 预算截断。

超大工具输出（整页 HTML、整个文件内容、长命令 stdout）原样回放会迅速吃满
上下文窗口。这里在结果写入模型回放 transcript 之前按 token 预算截断：

* 结构化 dict 结果保留关键字段（路径、审计、成功标志等），只截大文本字段；
* 纯文本按 head 60% + tail 30% 截断并插入省略标记；
* 完整原始结果仍保存在 ``tool_invocations.result_preview``，不受影响。
"""
from __future__ import annotations

import json
from typing import Any

from entelechy.models.llm_adapter import LLMAdapter

DEFAULT_RESULT_TOKEN_BUDGET = 8000

# 这些键承载模型决策所需的事实（真实路径、验收/审计结论、错误信息），
# 一律原样保留，绝不截断。
_PRESERVE_KEYS = frozenset({
    "path", "paths", "file", "files", "url", "urls",
    "verified_success", "warnings", "design_audit", "render_audit",
    "success", "error", "artifact_id", "artifact_ids",
    "duplicate_suppressed", "note", "kind", "name", "title",
    "exit_code", "returncode", "status",
})

# 单个字符串字段超过该 token 数才参与截断（小字段保留原样）。
_FIELD_MIN_TOKENS = 400


def _truncate_text(text: str, budget_tokens: int) -> str:
    """head 60% + tail 30% 截断，中间插入带字数与读取提示的省略标记。"""
    total_tokens = LLMAdapter.estimate_tokens(text)
    if total_tokens <= budget_tokens or budget_tokens <= 0:
        return text
    chars = len(text)
    chars_per_token = chars / max(1, total_tokens)
    head_chars = max(1, int(budget_tokens * 0.6 * chars_per_token))
    tail_chars = max(1, int(budget_tokens * 0.3 * chars_per_token))
    if head_chars + tail_chars >= chars:
        return text
    omitted = chars - head_chars - tail_chars
    marker = (
        f"\n…[内容过长，已省略中间约 {omitted} 字符（约 "
        f"{max(0, total_tokens - budget_tokens)} tokens）；"
        f"如需完整内容请用 file_read 分段读取原文件]…\n"
    )
    return text[:head_chars] + marker + text[chars - tail_chars:]


def _shrink_value(value: Any, cap_tokens: int, *, depth: int = 0) -> Any:
    """Recursively shrink nested containers while keeping valid JSON values."""
    if depth > 8:
        return _truncate_text(str(value), max(20, cap_tokens))
    if isinstance(value, str):
        return _truncate_text(value, cap_tokens)
    if isinstance(value, list):
        max_items = 20
        items = value[:max_items]
        child_cap = max(20, cap_tokens // max(1, len(items)))
        shrunk = [_shrink_value(item, child_cap, depth=depth + 1) for item in items]
        if len(value) > max_items:
            shrunk.append(f"…[省略其余 {len(value) - max_items} 项]")
        return shrunk
    if isinstance(value, dict):
        total = max(1, len(value))
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in _PRESERVE_KEYS:
                # Preserve key presence, but still bound huge nested payloads.
                out[key] = _shrink_value(item, max(cap_tokens, 200), depth=depth + 1)
            else:
                out[key] = _shrink_value(item, max(20, cap_tokens // total), depth=depth + 1)
        return out
    return value


def _shrink_dict(data: dict[str, Any], budget: int) -> dict[str, Any]:
    shrunk = _shrink_value(data, budget)
    out = dict(shrunk) if isinstance(shrunk, dict) else {"value": shrunk}
    out["_truncated"] = True
    return out


def _valid_json_fallback(text: str, budget: int) -> str:
    """Return a valid JSON object whose estimated token count fits budget."""
    preview = _truncate_text(text, max(1, budget // 2))
    for _ in range(16):
        candidate = json.dumps({"_truncated": True, "preview": preview}, ensure_ascii=False)
        if LLMAdapter.estimate_tokens(candidate) <= budget:
            return candidate
        if not preview:
            break
        preview = preview[: max(0, len(preview) // 2)]
    empty = '{"_truncated":true}'
    if LLMAdapter.estimate_tokens(empty) <= budget:
        return empty
    return "{}"


def budget_tool_result(result: Any, budget: int | None) -> str | None:
    """返回按预算截断后的工具消息文本；预算内或关闭时返回 None（走原路径）。

    ``budget<=0`` 表示关闭截断。返回 None 时调用方不传 ``tool_content``，
    RunStore 按原有逻辑序列化完整结果。
    """
    if budget is None or budget <= 0:
        return None
    if isinstance(result, str):
        text = result
    else:
        try:
            text = json.dumps(result, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(result)
    if LLMAdapter.estimate_tokens(text) <= budget:
        return None
    if isinstance(result, dict):
        shrunk = _shrink_dict(result, budget)
        serialized = json.dumps(shrunk, ensure_ascii=False, default=str)
        if LLMAdapter.estimate_tokens(serialized) <= budget:
            return serialized
        # Still over budget: keep the payload valid JSON instead of slicing it.
        return _valid_json_fallback(serialized, budget)
    return _truncate_text(text, budget)
