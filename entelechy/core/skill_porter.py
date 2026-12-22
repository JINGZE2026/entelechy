"""P3-D1: Cross-framework skill portability.

Enables Entelechy skills to be exported to and imported from other
agent frameworks (LangChain, AutoGen, CrewAI) via a universal
intermediate representation.

Design:
- SkillPorter: Main portability engine with format adapters
- UniversalSkillSpec: Framework-agnostic skill representation
- Adapters: LangChain / AutoGen / CrewAI / OpenAI Function format
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Universal skill specification
# ---------------------------------------------------------------------------

class SkillFramework(str, Enum):
    """Supported target frameworks."""
    ENTELECHY = "entelechy"
    LANGCHAIN = "langchain"
    AUTOGEN = "autogen"
    CREWAI = "crewai"
    OPENAI_FUNCTION = "openai_function"


@dataclass
class ParameterSpec:
    """A single parameter specification."""
    name: str
    type_: str = "string"
    description: str = ""
    required: bool = True
    default: Any = None
    enum: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name,
            "type": self.type_,
            "description": self.description,
            "required": self.required,
        }
        if self.default is not None:
            d["default"] = self.default
        if self.enum:
            d["enum"] = self.enum
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ParameterSpec:
        return cls(
            name=d["name"],
            type_=d.get("type", "string"),
            description=d.get("description", ""),
            required=d.get("required", True),
            default=d.get("default"),
            enum=d.get("enum"),
        )


@dataclass
class UniversalSkillSpec:
    """Framework-agnostic skill representation.

    This is the canonical intermediate format that all adapters
    convert to/from.
    """
    name: str
    description: str
    version: str = "1.0.0"
    parameters: list[ParameterSpec] = field(default_factory=list)
    return_type: str = "string"
    return_description: str = ""
    tags: list[str] = field(default_factory=list)
    author: str = ""
    source_framework: str = SkillFramework.ENTELECHY.value
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "parameters": [p.to_dict() for p in self.parameters],
            "return_type": self.return_type,
            "return_description": self.return_description,
            "tags": self.tags,
            "author": self.author,
            "source_framework": self.source_framework,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> UniversalSkillSpec:
        params = [ParameterSpec.from_dict(p) for p in d.get("parameters", [])]
        return cls(
            name=d["name"],
            description=d["description"],
            version=d.get("version", "1.0.0"),
            parameters=params,
            return_type=d.get("return_type", "string"),
            return_description=d.get("return_description", ""),
            tags=d.get("tags", []),
            author=d.get("author", ""),
            source_framework=d.get("source_framework", SkillFramework.ENTELECHY.value),
            metadata=d.get("metadata", {}),
        )


# ---------------------------------------------------------------------------
# Format adapters
# ---------------------------------------------------------------------------

class LangChainAdapter:
    """Adapter for LangChain tool format."""

    def export(self, spec: UniversalSkillSpec) -> dict[str, Any]:
        """Export to LangChain StructuredTool format."""
        properties: dict[str, Any] = {}
        required: list[str] = []
        for p in spec.parameters:
            prop: dict[str, Any] = {
                "type": p.type_,
                "description": p.description,
            }
            if p.enum:
                prop["enum"] = p.enum
            properties[p.name] = prop
            if p.required:
                required.append(p.name)

        return {
            "name": spec.name,
            "description": spec.description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
            "return_direct": spec.metadata.get("return_direct", False),
        }

    def import_(self, data: dict[str, Any]) -> UniversalSkillSpec:
        """Import from LangChain tool format."""
        params = []
        schema = data.get("parameters", {})
        properties = schema.get("properties", {})
        required = set(schema.get("required", []))

        for pname, pdef in properties.items():
            params.append(ParameterSpec(
                name=pname,
                type_=pdef.get("type", "string"),
                description=pdef.get("description", ""),
                required=pname in required,
                enum=pdef.get("enum"),
            ))

        return UniversalSkillSpec(
            name=data["name"],
            description=data.get("description", ""),
            parameters=params,
            return_type="string",
            source_framework=SkillFramework.LANGCHAIN.value,
            metadata={"return_direct": data.get("return_direct", False)},
        )


class AutoGenAdapter:
    """Adapter for AutoGen function format."""

    def export(self, spec: UniversalSkillSpec) -> dict[str, Any]:
        """Export to AutoGen function description format."""
        properties: dict[str, Any] = {}
        required: list[str] = []
        for p in spec.parameters:
            prop: dict[str, Any] = {
                "type": p.type_,
                "description": p.description,
            }
            if p.enum:
                prop["enum"] = p.enum
            properties[p.name] = prop
            if p.required:
                required.append(p.name)

        return {
            "name": spec.name,
            "description": spec.description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        }

    def import_(self, data: dict[str, Any]) -> UniversalSkillSpec:
        """Import from AutoGen function format."""
        params = []
        schema = data.get("parameters", {})
        properties = schema.get("properties", {})
        required = set(schema.get("required", []))

        for pname, pdef in properties.items():
            params.append(ParameterSpec(
                name=pname,
                type_=pdef.get("type", "string"),
                description=pdef.get("description", ""),
                required=pname in required,
                enum=pdef.get("enum"),
            ))

        return UniversalSkillSpec(
            name=data["name"],
            description=data.get("description", ""),
            parameters=params,
            source_framework=SkillFramework.AUTOGEN.value,
        )


class CrewAIAdapter:
    """Adapter for CrewAI tool format."""

    def export(self, spec: UniversalSkillSpec) -> dict[str, Any]:
        """Export to CrewAI tool format."""
        args_schema: dict[str, Any] = {
            "type": "object",
            "properties": {},
            "required": [],
        }
        for p in spec.parameters:
            prop: dict[str, Any] = {"type": p.type_, "description": p.description}
            if p.enum:
                prop["enum"] = p.enum
            args_schema["properties"][p.name] = prop
            if p.required:
                args_schema["required"].append(p.name)

        return {
            "name": spec.name,
            "description": spec.description,
            "args_schema": args_schema,
        }

    def import_(self, data: dict[str, Any]) -> UniversalSkillSpec:
        """Import from CrewAI tool format."""
        params = []
        schema = data.get("args_schema", {})
        properties = schema.get("properties", {})
        required = set(schema.get("required", []))

        for pname, pdef in properties.items():
            params.append(ParameterSpec(
                name=pname,
                type_=pdef.get("type", "string"),
                description=pdef.get("description", ""),
                required=pname in required,
                enum=pdef.get("enum"),
            ))

        return UniversalSkillSpec(
            name=data["name"],
            description=data.get("description", ""),
            parameters=params,
            source_framework=SkillFramework.CREWAI.value,
        )


class OpenAIFunctionAdapter:
    """Adapter for OpenAI Function Calling format."""

    def export(self, spec: UniversalSkillSpec) -> dict[str, Any]:
        """Export to OpenAI function calling format."""
        properties: dict[str, Any] = {}
        required: list[str] = []
        for p in spec.parameters:
            prop: dict[str, Any] = {
                "type": p.type_,
                "description": p.description,
            }
            if p.enum:
                prop["enum"] = p.enum
            properties[p.name] = prop
            if p.required:
                required.append(p.name)

        return {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            },
        }

    def import_(self, data: dict[str, Any]) -> UniversalSkillSpec:
        """Import from OpenAI function format."""
        func = data.get("function", data)
        params = []
        schema = func.get("parameters", {})
        properties = schema.get("properties", {})
        required = set(schema.get("required", []))

        for pname, pdef in properties.items():
            params.append(ParameterSpec(
                name=pname,
                type_=pdef.get("type", "string"),
                description=pdef.get("description", ""),
                required=pname in required,
                enum=pdef.get("enum"),
            ))

        return UniversalSkillSpec(
            name=func.get("name", ""),
            description=func.get("description", ""),
            parameters=params,
            source_framework=SkillFramework.OPENAI_FUNCTION.value,
        )


# ---------------------------------------------------------------------------
# SkillPorter: Main portability engine
# ---------------------------------------------------------------------------

_ADAPTERS: dict[str, type] = {
    SkillFramework.LANGCHAIN.value: LangChainAdapter,
    SkillFramework.AUTOGEN.value: AutoGenAdapter,
    SkillFramework.CREWAI.value: CrewAIAdapter,
    SkillFramework.OPENAI_FUNCTION.value: OpenAIFunctionAdapter,
}


class SkillPorter:
    """Cross-framework skill portability engine.

    Converts skills between Entelechy's UniversalSkillSpec and
    other agent framework formats (LangChain, AutoGen, CrewAI,
    OpenAI Function Calling).

    Usage:
        porter = SkillPorter()
        spec = UniversalSkillSpec(name="search", description="Search web", ...)
        lc_tool = porter.export(spec, "langchain")
        spec_back = porter.import_(lc_tool, "langchain")
    """

    def __init__(self) -> None:
        self._adapters: dict[str, Any] = {}

    def _get_adapter(self, framework: str) -> Any:
        if framework not in _ADAPTERS:
            raise ValueError(f"Unsupported framework: {framework}. "
                             f"Supported: {list(_ADAPTERS.keys())}")
        if framework not in self._adapters:
            self._adapters[framework] = _ADAPTERS[framework]()
        return self._adapters[framework]

    def export(self, spec: UniversalSkillSpec, target_framework: str) -> dict[str, Any]:
        """Export a UniversalSkillSpec to a target framework format."""
        adapter = self._get_adapter(target_framework)
        return adapter.export(spec)

    def import_(self, data: dict[str, Any], source_framework: str) -> UniversalSkillSpec:
        """Import a skill from a source framework format."""
        adapter = self._get_adapter(source_framework)
        return adapter.import_(data)

    def export_all(self, spec: UniversalSkillSpec) -> dict[str, dict[str, Any]]:
        """Export to all supported frameworks."""
        return {fw: self.export(spec, fw) for fw in _ADAPTERS}

    @staticmethod
    def supported_frameworks() -> list[str]:
        """Return list of supported framework names."""
        return list(_ADAPTERS.keys())

    @staticmethod
    def spec_to_json(spec: UniversalSkillSpec) -> str:
        """Serialize a UniversalSkillSpec to JSON."""
        return json.dumps(spec.to_dict(), ensure_ascii=False, indent=2)

    @staticmethod
    def spec_from_json(json_str: str) -> UniversalSkillSpec:
        """Deserialize a UniversalSkillSpec from JSON."""
        return UniversalSkillSpec.from_dict(json.loads(json_str))

    @staticmethod
    def detect_framework(data: dict[str, Any]) -> str:
        """Auto-detect the framework from data format.

        Heuristics:
        - OpenAI: has "type"="function" or nested "function" key
        - CrewAI: has "args_schema" key
        - LangChain: has "parameters" + "return_direct"
        - AutoGen: has "parameters" but no "return_direct" or "args_schema"
        """
        if data.get("type") == "function" and "function" in data:
            return SkillFramework.OPENAI_FUNCTION.value
        if "args_schema" in data:
            return SkillFramework.CREWAI.value
        if "return_direct" in data:
            return SkillFramework.LANGCHAIN.value
        if "parameters" in data and "name" in data:
            return SkillFramework.AUTOGEN.value
        return SkillFramework.ENTELECHY.value
