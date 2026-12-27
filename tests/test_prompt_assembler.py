"""PromptAssembler contract tests."""
from __future__ import annotations

from entelechy.core.prompt_assembler import PromptAssembler, PromptSection


def test_sections_sort_by_order_then_name_and_skip_empty():
    assembler = PromptAssembler()
    assembler.section("late", 30, "third")
    assembler.section("empty", 20, lambda ctx: "")
    assembler.section("b", 10, lambda ctx: ctx["value"])
    assembler.section("a", 10, "first")

    assert assembler.names() == ["a", "b", "empty", "late"]
    assert assembler.render({"value": "second"}) == "first\n\nsecond\n\nthird"


def test_prompt_assembler_can_register_callable_section():
    assembler = PromptAssembler()
    assembler.register(PromptSection(
        "runtime", 200, lambda ctx: f"mode={ctx.get('mode')}",
    ))

    assert assembler.render({"mode": "auto_edit"}) == "mode=auto_edit"


def test_sections_can_be_scoped_to_an_agent():
    assembler = PromptAssembler()
    assembler.section("global", 10, "shared")
    assembler.section("researcher", 20, "research-only", scope="researcher")
    assembler.section("writer", 30, "writer-only", scope="writer")

    assert assembler.render(scope="researcher") == "shared\n\nresearch-only"
    assert assembler.render() == "shared\n\nresearch-only\n\nwriter-only"
    assert assembler.names(scope="writer") == ["global", "writer"]
