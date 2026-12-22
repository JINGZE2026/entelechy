"""Data conversion tools for Entelechy.

Provides common data format conversion capabilities.
"""

from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)


async def json_query(
    json_data: str | dict,
    query: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Query JSON data using JMESPath-like syntax.

    Args:
        json_data: JSON string or dict to query.
        query: Query string (supports dot notation, e.g., "users[0].name").
        context: Execution context.

    Returns:
        Dict with query result.
    """
    try:
        # Parse JSON if string
        if isinstance(json_data, str):
            data = json.loads(json_data)
        else:
            data = json_data

        # Simple dot-notation query (can be enhanced with jmespath library)
        result = data
        for key in query.split("."):
            if "[" in key:
                # Handle array access (e.g., "users[0]")
                key_name = key[:key.index("[")]
                index = int(key[key.index("[") + 1:key.index("]")])
                result = result[key_name][index]
            else:
                result = result.get(key) if isinstance(result, dict) else None
            if result is None:
                break

        return {
            "success": True,
            "result": result,
            "query": query,
        }

    except Exception as exc:
        logger.error("json_query failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def csv_to_json(
    csv_data: str | Path,
    delimiter: str = ",",
    has_header: bool = True,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert CSV data to JSON format.

    Args:
        csv_data: CSV string or file path.
        delimiter: CSV delimiter character.
        has_header: Whether CSV has header row.
        context: Execution context.

    Returns:
        Dict with JSON result.
    """
    try:
        # Read CSV data
        if isinstance(csv_data, Path) or (isinstance(csv_data, str) and "\n" not in csv_data):
            file_path = Path(csv_data) if isinstance(csv_data, str) else csv_data
            csv_text = file_path.read_text()
        else:
            csv_text = csv_data

        # Parse CSV
        reader = csv.reader(csv_text.splitlines(), delimiter=delimiter)
        rows = list(reader)

        if has_header and rows:
            headers = rows[0]
            data = [dict(zip(headers, row)) for row in rows[1:]]
        else:
            data = rows

        return {
            "success": True,
            "data": data,
            "row_count": len(data),
        }

    except Exception as exc:
        logger.error("csv_to_json failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def json_to_csv(
    json_data: str | list[dict],
    output_path: str | Path | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert JSON data to CSV format.

    Args:
        json_data: JSON string or list of dicts.
        output_path: Optional output file path.
        context: Execution context.

    Returns:
        Dict with CSV result.
    """
    try:
        # Parse JSON if string
        if isinstance(json_data, str):
            data = json.loads(json_data)
        else:
            data = json_data

        if not data:
            return {"success": False, "error": "Empty data"}

        # Write CSV
        output = []
        if isinstance(data, list) and data:
            headers = data[0].keys()
            output.append(",".join(headers))

            for row in data:
                output.append(",".join(str(row.get(h, "")) for h in headers))

        csv_text = "\n".join(output)

        # Save to file if output_path provided
        if output_path:
            Path(output_path).write_text(csv_text)

        return {
            "success": True,
            "csv": csv_text,
            "row_count": len(data),
        }

    except Exception as exc:
        logger.error("json_to_csv failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def yaml_to_json(
    yaml_data: str | Path,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert YAML data to JSON format.

    Args:
        yaml_data: YAML string or file path.
        context: Execution context.

    Returns:
        Dict with JSON result.
    """
    try:
        # Read YAML data
        if isinstance(yaml_data, Path) or (isinstance(yaml_data, str) and "\n" not in yaml_data):
            file_path = Path(yaml_data) if isinstance(yaml_data, str) else yaml_data
            yaml_text = file_path.read_text()
        else:
            yaml_text = yaml_data

        # Parse YAML
        try:
            import yaml
        except ImportError:
            return {
                "success": False,
                "error": "PyYAML not installed. Install with: pip install pyyaml",
            }

        data = yaml.safe_load(yaml_text)
        json_text = json.dumps(data, indent=2, ensure_ascii=False)

        return {
            "success": True,
            "data": data,
            "json": json_text,
        }

    except Exception as exc:
        logger.error("yaml_to_json failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def xml_to_json(
    xml_data: str | Path,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert XML data to JSON format.

    Args:
        xml_data: XML string or file path.
        context: Execution context.

    Returns:
        Dict with JSON result.
    """

    def _element_to_dict(element: ET.Element) -> dict[str, Any]:
        """Convert XML element to dict."""
        result = {}
        if element.attrib:
            result["@attributes"] = element.attrib
        if element.text and element.text.strip():
            result["#text"] = element.text.strip()
        for child in element:
            child_data = _element_to_dict(child)
            if child.tag in result:
                if not isinstance(result[child.tag], list):
                    result[child.tag] = [result[child.tag]]
                result[child.tag].append(child_data)
            else:
                result[child.tag] = child_data
        return result

    try:
        # Read XML data
        if isinstance(xml_data, Path) or (isinstance(xml_data, str) and "\n" not in xml_data):
            file_path = Path(xml_data) if isinstance(xml_data, str) else xml_data
            xml_text = file_path.read_text()
        else:
            xml_text = xml_data

        # Parse XML
        root = ET.fromstring(xml_text)
        data = {root.tag: _element_to_dict(root)}
        json_text = json.dumps(data, indent=2, ensure_ascii=False)

        return {
            "success": True,
            "data": data,
            "json": json_text,
        }

    except Exception as exc:
        logger.error("xml_to_json failed: %s", exc)
        return {"success": False, "error": str(exc)}
