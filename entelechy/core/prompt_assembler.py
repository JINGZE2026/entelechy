"""Composable prompt sections for the native runner.

Prompt text is no longer assembled by ad-hoc string concatenation.  Sections
have a stable name, an ordering key, and may be a callable evaluated against
the current runtime context (permission mode, sandbox state, task brief, ...).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class PromptSection:
    name: str
    order: int
    text: str | Callable[[dict[str, Any]], str]
    scope: str | None = None

    def render(self, context: dict[str, Any] | None = None) -> str:
        value = self.text(context or {}) if callable(self.text) else self.text
        return str(value or "").strip()


class PromptAssembler:
    def __init__(self) -> None:
        self._sections: list[PromptSection] = []

    def register(self, section: PromptSection) -> PromptAssembler:
        self._sections.append(section)
        return self

    def section(
        self,
        name: str,
        order: int,
        text: str | Callable[[dict[str, Any]], str],
        *,
        scope: str | None = None,
    ) -> PromptAssembler:
        return self.register(PromptSection(name, order, text, scope))

    def _visible(self, section: PromptSection, scope: str | None) -> bool:
        return scope is None or section.scope is None or section.scope == scope

    def names(self, *, scope: str | None = None) -> list[str]:
        return [
            section.name
            for section in sorted(self._sections, key=lambda s: (s.order, s.name))
            if self._visible(section, scope)
        ]

    def render(
        self, context: dict[str, Any] | None = None, *, scope: str | None = None
    ) -> str:
        parts: list[str] = []
        for section in sorted(self._sections, key=lambda s: (s.order, s.name)):
            if not self._visible(section, scope):
                continue
            text = section.render(context)
            if text:
                parts.append(text)
        return "\n\n".join(parts)
