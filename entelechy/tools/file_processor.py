"""
Unified file processor for Entelechy.

Supports various file formats:
- Documents: PDF, DOCX, DOC
- Spreadsheets: XLSX, XLS, CSV
- Presentations: PPTX, PPT
- Images: JPG, PNG, GIF, BMP, WebP
- Archives: ZIP, RAR, 7Z, TAR, GZ
- Code: PY, JS, TS, JAVA, CPP, etc.
- Data: JSON, XML, YAML, TOML
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import stat
import tarfile
import tempfile
import zipfile
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiofiles
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


@dataclass
class FileContent:
    """Unified file content representation."""
    
    file_path: str
    file_name: str
    file_type: str
    text: str = ""
    tables: list[list[list[str]]] = field(default_factory=list)
    images: list[str] = field(default_factory=list)  # Image paths or base64
    metadata: dict[str, Any] = field(default_factory=dict)
    raw_data: Any = None  # Raw data (e.g., DataFrame for spreadsheets)


def _read_csv_with_fallback(pd, file_path: str):
    """Read a CSV trying common encodings (UTF-8 BOM, UTF-8, GB18030, Latin-1)."""
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin1"):
        try:
            return pd.read_csv(file_path, encoding=encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
    if last_error is not None:
        raise last_error
    return pd.read_csv(file_path)


def _json_safe(value: Any) -> Any:
    """Convert pandas/numpy scalars into JSON-serialisable primitives."""
    if value is None:
        return None
    if isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if value != value:  # NaN
            return None
        return round(float(value), 4)
    try:
        import numpy as np

        if isinstance(value, np.integer):
            return int(value)
        if isinstance(value, np.floating):
            f = float(value)
            return None if f != f else round(f, 4)
        if isinstance(value, np.bool_):
            return bool(value)
    except Exception:
        pass
    return str(value)


def build_spreadsheet_profile(file_path: str, max_preview_rows: int = 8) -> dict[str, Any]:
    """Read every sheet of a CSV/XLSX/XLS file and build a compact data profile.

    Returns a dict with:
      - markdown: LLM-friendly profile (shape, columns/dtypes, missing values,
        numeric describe, categorical top values, strong correlations, preview)
      - profile: structured metadata (all JSON-safe)
      - tables: [headers] + preview rows for the first sheet
      - sheet_names, encoding
    """
    import pandas as pd

    path = Path(file_path)
    ext = path.suffix.lower()
    encoding = ""
    if ext == ".csv":
        last_error: Exception | None = None
        df = None
        for enc in ("utf-8-sig", "utf-8", "gb18030", "latin1"):
            try:
                df = pd.read_csv(file_path, encoding=enc)
                encoding = enc
                break
            except UnicodeDecodeError as exc:
                last_error = exc
                continue
        if df is None:
            raise last_error or ValueError("无法读取 CSV 文件")
        sheets: dict[str, Any] = {path.stem or "CSV": df}
    elif ext in (".xlsx", ".xls"):
        try:
            book = pd.read_excel(file_path, sheet_name=None)
        except ImportError as exc:
            raise ImportError(
                f"读取 {ext} 需要额外依赖（如 xlrd/openpyxl）：{exc}"
            ) from exc
        sheets = {str(k): v for k, v in (book or {}).items()}
        if not sheets:
            raise ValueError("Excel 文件不包含任何工作表")
    else:
        raise ValueError(f"Unsupported spreadsheet format: {ext}")

    sheet_profiles: list[dict[str, Any]] = []
    sections: list[str] = []
    first_tables: list[list[Any]] = []

    for sheet_name, df in sheets.items():
        rows, cols = int(df.shape[0]), int(df.shape[1])
        col_info: list[dict[str, Any]] = []
        for col in df.columns:
            series = df[col]
            missing = int(series.isna().sum())
            col_info.append(
                {
                    "name": str(col),
                    "dtype": str(series.dtype),
                    "missing": missing,
                    "missing_pct": round(missing / rows * 100, 2) if rows else 0.0,
                    "unique": int(series.nunique(dropna=True)),
                }
            )
        try:
            duplicates = int(df.duplicated().sum())
        except Exception:
            duplicates = 0

        numeric = df.select_dtypes(include=["number"])
        numeric_summary: dict[str, dict[str, Any]] = {}
        if numeric.shape[1] > 0 and rows > 0:
            desc = numeric.describe().to_dict()
            for col, stats in desc.items():
                numeric_summary[str(col)] = {
                    key: _json_safe(val)
                    for key, val in stats.items()
                    if key in ("count", "mean", "std", "min", "25%", "50%", "75%", "max")
                }

        top_values: dict[str, list[list[Any]]] = {}
        for col in df.columns:
            if col in numeric.columns:
                continue
            series = df[col]
            if str(series.dtype).startswith("datetime"):
                continue
            try:
                counts = series.astype(str).value_counts(dropna=True).head(5)
                top_values[str(col)] = [
                    [str(idx), int(cnt)] for idx, cnt in counts.items()
                ]
            except Exception:
                continue

        correlations: list[dict[str, Any]] = []
        if numeric.shape[1] >= 2 and rows >= 3:
            try:
                corr = numeric.corr(numeric_only=True)
                pairs: list[tuple[float, str, str]] = []
                columns = list(corr.columns)
                for i, a in enumerate(columns):
                    for b in columns[i + 1:]:
                        val = corr.loc[a, b]
                        if val is None or val != val:
                            continue
                        if abs(float(val)) >= 0.6:
                            pairs.append((float(val), str(a), str(b)))
                pairs.sort(key=lambda item: abs(item[0]), reverse=True)
                correlations = [
                    {"a": a, "b": b, "corr": round(val, 4)}
                    for val, a, b in pairs[:5]
                ]
            except Exception:
                correlations = []

        preview_df = df.head(max_preview_rows)
        preview_list = [
            [str(v) for v in row] for row in preview_df.itertuples(index=False, name=None)
        ]
        headers = [str(c) for c in df.columns]

        sec = [f"## 工作表：{sheet_name}", f"- 规模：{rows} 行 × {cols} 列；重复行：{duplicates}"]
        if col_info:
            sec.append("### 列信息")
            sec.append("| 列名 | 类型 | 缺失 | 缺失率 | 唯一值 |")
            sec.append("| --- | --- | --- | --- | --- |")
            for ci in col_info:
                sec.append(
                    f"| {ci['name']} | {ci['dtype']} | {ci['missing']} | {ci['missing_pct']}% | {ci['unique']} |"
                )
        if numeric_summary:
            sec.append("### 数值统计")
            sec.append("| 列 | count | mean | std | min | 25% | 50% | 75% | max |")
            sec.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
            for col, st in numeric_summary.items():
                sec.append(
                    "| "
                    + " | ".join(
                        [col]
                        + [
                            str(st.get(k) if st.get(k) is not None else "")
                            for k in ("count", "mean", "std", "min", "25%", "50%", "75%", "max")
                        ]
                    )
                    + " |"
                )
        if top_values:
            sec.append("### 分类列高频值")
            for col, items in top_values.items():
                pretty = ", ".join(f"{val}({cnt})" for val, cnt in items)
                sec.append(f"- {col}: {pretty}")
        if correlations:
            sec.append("### 强相关（|r| ≥ 0.6）")
            for item in correlations:
                sec.append(f"- {item['a']} ~ {item['b']}: r={item['corr']}")
        if preview_list and rows > 0:
            sec.append(f"### 数据预览（前 {min(max_preview_rows, rows)} 行）")
            preview_text = preview_df.to_string(index=False)
            sec.append(preview_text[:3500])
        sections.append("\n".join(sec))

        sheet_profiles.append(
            {
                "name": sheet_name,
                "rows": rows,
                "columns": cols,
                "duplicates": duplicates,
                "column_info": col_info,
                "numeric_summary": numeric_summary,
                "top_values": top_values,
                "strong_correlations": correlations,
                "preview": preview_list,
            }
        )
        if not first_tables:
            first_tables = [headers] + preview_list

    markdown = f"# 数据画像：{path.name}\n\n- 工作表数量：{len(sheet_profiles)}"
    if encoding:
        markdown += f"（CSV 编码：{encoding}）"
    markdown += "\n\n" + "\n\n".join(sections)

    first = sheet_profiles[0]
    metadata: dict[str, Any] = {
        "sheet_count": len(sheet_profiles),
        "row_count": first["rows"],
        "column_count": first["columns"],
        "columns": [ci["name"] for ci in first["column_info"]],
        "sheet_names": [sp["name"] for sp in sheet_profiles],
        "encoding": encoding or None,
        "sheets": [
            {
                "name": sp["name"],
                "rows": sp["rows"],
                "columns": sp["columns"],
                "duplicates": sp["duplicates"],
                "column_names": [ci["name"] for ci in sp["column_info"]],
            }
            for sp in sheet_profiles
        ],
    }
    return {
        "markdown": markdown,
        "profile": {"file_name": path.name, "sheets": sheet_profiles},
        "tables": first_tables,
        "metadata": metadata,
        "sheet_names": metadata["sheet_names"],
        "encoding": encoding or None,
    }


def _parse_with_markitdown(file_path: str) -> str | None:
    """C4: optional MarkItDown conversion (pdf/docx/pptx/xlsx/html -> markdown)."""
    try:
        from markitdown import MarkItDown  # type: ignore

        result = MarkItDown().convert(file_path)
        text = getattr(result, "text_content", None) or getattr(result, "markdown", None)
        if not text and isinstance(result, str):
            text = result
        text = str(text or "").strip()
        return text or None
    except Exception:  # noqa: BLE001
        return None


def _parse_with_docling(file_path: str) -> str | None:
    """C4: optional Docling conversion with layout/table/structure recovery."""
    try:
        from docling.document_converter import DocumentConverter  # type: ignore

        converted = DocumentConverter().convert(file_path)
        doc = getattr(converted, "document", converted)
        if hasattr(doc, "export_to_markdown"):
            text = str(doc.export_to_markdown() or "").strip()
            return text or None
        return None
    except Exception:  # noqa: BLE001
        return None


class FileProcessor:
    """Unified file processor for various formats."""
    
    # Supported file extensions
    DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".doc"}
    SPREADSHEET_EXTENSIONS = {".xlsx", ".xls", ".csv"}
    PRESENTATION_EXTENSIONS = {".pptx", ".ppt"}
    IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"}
    ARCHIVE_EXTENSIONS = {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz"}
    CODE_EXTENSIONS = {
        ".py", ".js", ".ts", ".java", ".cpp", ".c", ".go", ".rs",
        ".html", ".css", ".scss", ".jsx", ".tsx", ".vue", ".svelte",
    }
    DATA_EXTENSIONS = {".json", ".xml", ".yaml", ".yml", ".toml", ".ini", ".cfg"}
    MAX_ARCHIVE_FILES = 1000
    MAX_ARCHIVE_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
    
    def __init__(self, uploads_dir: str = "uploads"):
        """Initialize file processor.
        
        Args:
            uploads_dir: Directory for uploaded files
        """
        self.uploads_dir = Path(uploads_dir)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
    
    def detect_file_type(self, file_path: str) -> str:
        """Detect file type from extension.
        
        Args:
            file_path: Path to file
            
        Returns:
            File type: "document", "spreadsheet", "presentation", "image",
                      "archive", "code", "data", or "unknown"
        """
        ext = Path(file_path).suffix.lower()
        
        if ext in self.DOCUMENT_EXTENSIONS:
            return "document"
        elif ext in self.SPREADSHEET_EXTENSIONS:
            return "spreadsheet"
        elif ext in self.PRESENTATION_EXTENSIONS:
            return "presentation"
        elif ext in self.IMAGE_EXTENSIONS:
            return "image"
        elif ext in self.ARCHIVE_EXTENSIONS:
            return "archive"
        elif ext in self.CODE_EXTENSIONS:
            return "code"
        elif ext in self.DATA_EXTENSIONS:
            return "data"
        else:
            return "unknown"
    
    async def process(self, file_path: str) -> FileContent:
        """Process file and return content.
        
        Args:
            file_path: Path to file
            
        Returns:
            FileContent object
        """
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")
        
        file_type = self.detect_file_type(file_path)
        file_name = Path(file_path).name
        
        logger.info(f"Processing {file_type} file: {file_name}")
        
        if file_type == "document":
            return await self.process_document(file_path)
        elif file_type == "spreadsheet":
            return await self.process_spreadsheet(file_path)
        elif file_type == "presentation":
            return await self.process_presentation(file_path)
        elif file_type == "image":
            return await self.process_image(file_path)
        elif file_type == "archive":
            return await self.process_archive(file_path)
        elif file_type == "code":
            return await self.process_code(file_path)
        elif file_type == "data":
            return await self.process_data(file_path)
        else:
            # Try to read as plain text
            return await self.process_text(file_path)
    
    def _advanced_parse(self, file_path: str) -> FileContent | None:
        """C4: try MarkItDown / Docling before the built-in parsers.

        ``ENTELECHY_DOC_PARSER`` selects auto|markitdown|docling|builtin
        (default auto = try markitdown, then docling, then built-in).
        """
        mode = (os.environ.get("ENTELECHY_DOC_PARSER", "auto") or "auto").strip().lower()
        if mode in {"builtin", "off", "0", "false", "none"}:
            return None
        attempts: list[tuple[str, object]] = []
        if mode in {"auto", "markitdown"}:
            attempts.append(("markitdown", _parse_with_markitdown))
        if mode in {"auto", "docling"}:
            attempts.append(("docling", _parse_with_docling))
        ext = Path(file_path).suffix.lower()
        for parser_name, fn in attempts:
            text = fn(file_path)
            if text:
                return FileContent(
                    file_path=file_path,
                    file_name=Path(file_path).name,
                    file_type="document",
                    text=text,
                    metadata={"parser": parser_name, "markdown": True, "ext": ext},
                )
        return None

    async def process_document(self, file_path: str) -> FileContent:
        """Process document file (PDF, DOCX).

        Tries the optional MarkItDown / Docling providers first (C4) and falls
        back to the built-in parsers when they are unavailable.

        Args:
            file_path: Path to document

        Returns:
            FileContent object
        """
        advanced = await asyncio.to_thread(self._advanced_parse, file_path)
        if advanced is not None:
            return advanced
        ext = Path(file_path).suffix.lower()
        
        if ext == ".pdf":
            return await self.process_pdf(file_path)
        elif ext in (".docx", ".doc"):
            return await self.process_docx(file_path)
        else:
            raise ValueError(f"Unsupported document format: {ext}")
    
    async def process_pdf(self, file_path: str) -> FileContent:
        """Extract text and tables from PDF.
        
        Args:
            file_path: Path to PDF file
            
        Returns:
            FileContent object
        """
        try:
            import PyPDF2
        except ImportError:
            raise ImportError("PyPDF2 not installed. Install with: pip install PyPDF2")
        
        content = FileContent(
            file_path=file_path,
            file_name=Path(file_path).name,
            file_type="document",
        )
        
        try:
            with open(file_path, "rb") as f:
                reader = PyPDF2.PdfReader(f)
                
                # Extract text from all pages
                text_parts = []
                for page_num, page in enumerate(reader.pages):
                    text = page.extract_text()
                    if text:
                        text_parts.append(f"--- Page {page_num + 1} ---\n{text}")
                
                content.text = "\n\n".join(text_parts)
                content.metadata["page_count"] = len(reader.pages)
        
        except Exception as e:
            logger.error(f"Error processing PDF {file_path}: {e}")
            raise
        
        return content
    
    async def process_docx(self, file_path: str) -> FileContent:
        """Extract text, tables, and images from DOCX.
        
        Args:
            file_path: Path to DOCX file
            
        Returns:
            FileContent object
        """
        try:
            from docx import Document
        except ImportError:
            raise ImportError("python-docx not installed. Install with: pip install python-docx")
        
        content = FileContent(
            file_path=file_path,
            file_name=Path(file_path).name,
            file_type="document",
        )
        
        try:
            doc = Document(file_path)
            
            # Extract paragraphs
            text_parts = []
            for para in doc.paragraphs:
                if para.text.strip():
                    text_parts.append(para.text)
            
            content.text = "\n".join(text_parts)
            
            # Extract tables
            for table_idx, table in enumerate(doc.tables):
                table_data = []
                for row in table.rows:
                    row_data = [cell.text.strip() for cell in row.cells]
                    table_data.append(row_data)
                
                content.tables.append(table_data)
                content.metadata[f"table_{table_idx}_rows"] = len(table_data)
                content.metadata[f"table_{table_idx}_cols"] = len(table_data[0]) if table_data else 0
            
            content.metadata["paragraph_count"] = len(doc.paragraphs)
            content.metadata["table_count"] = len(doc.tables)
        
        except Exception as e:
            logger.error(f"Error processing DOCX {file_path}: {e}")
            raise
        
        return content
    
    async def process_spreadsheet(self, file_path: str) -> FileContent:
        """Process spreadsheet file (XLSX, XLS, CSV).
        
        Args:
            file_path: Path to spreadsheet
            
        Returns:
            FileContent object
        """
        try:
            import pandas as pd
        except ImportError:
            raise ImportError("pandas not installed. Install with: pip install pandas")
        
        content = FileContent(
            file_path=file_path,
            file_name=Path(file_path).name,
            file_type="spreadsheet",
        )
        
        try:
            ext = Path(file_path).suffix.lower()
            
            # Read file (CSV: tolerate UTF-8 BOM / GB18030 Chinese exports)
            if ext == ".csv":
                df = _read_csv_with_fallback(pd, file_path)
            elif ext in (".xlsx", ".xls"):
                df = pd.read_excel(file_path)
            else:
                raise ValueError(f"Unsupported spreadsheet format: {ext}")
            
            # Convert to text representation (capped preview; full profiling is
            # done by build_spreadsheet_profile / analyze_spreadsheet).
            content.text = df.head(200).to_string()
            content.raw_data = df
            content.metadata["row_count"] = len(df)
            content.metadata["column_count"] = len(df.columns)
            content.metadata["columns"] = list(df.columns)
            
            # Convert to table format
            content.tables = [df.columns.tolist()] + df.values.tolist()
        
        except Exception as e:
            logger.error(f"Error processing spreadsheet {file_path}: {e}")
            raise
        
        return content
    
    async def process_image(self, file_path: str) -> FileContent:
        """Process image file.
        
        Args:
            file_path: Path to image
            
        Returns:
            FileContent object
        """
        content = FileContent(
            file_path=file_path,
            file_name=Path(file_path).name,
            file_type="image",
        )
        
        try:
            # Get image info
            try:
                from PIL import Image
                with Image.open(file_path) as img:
                    content.metadata["size"] = img.size
                    content.metadata["mode"] = img.mode
                    content.metadata["format"] = img.format
            except ImportError:
                logger.warning("Pillow not installed. Cannot get image info.")
            
            # OCR is optional: desktop installations without Tesseract still
            # receive useful metadata instead of failing the whole upload.
            ocr_text = ""
            try:
                import pytesseract
                ocr_text = await asyncio.to_thread(pytesseract.image_to_string, file_path)
                content.metadata["ocr_available"] = True
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                content.metadata["ocr_available"] = False
                content.metadata["ocr_error"] = str(exc)[:200]

            # Small, dependency-free color summary helps downstream agents
            # reason about screenshots and brand assets even without vision OCR.
            try:
                from PIL import Image, ImageStat
                with Image.open(file_path) as img:
                    sample = img.convert("RGB").resize((1, 1))
                    avg = tuple(round(v) for v in ImageStat.Stat(sample).mean)
                    content.metadata["average_rgb"] = avg
            except (ImportError, OSError, ValueError):
                pass

            content.metadata["ocr_text"] = ocr_text.strip()[:12000]
            content.text = ocr_text.strip() or (
                f"[Image: {Path(file_path).name}]\n"
                f"Size: {content.metadata.get('size', 'unknown')}"
            )
        
        except Exception as e:
            logger.error(f"Error processing image {file_path}: {e}")
            raise
        
        return content
    
    async def process_archive(self, file_path: str) -> FileContent:
        """Process archive file (ZIP, RAR, 7Z).
        
        Args:
            file_path: Path to archive
            
        Returns:
            FileContent object
        """
        content = FileContent(
            file_path=file_path,
            file_name=Path(file_path).name,
            file_type="archive",
        )
        
        extract_dir = Path(tempfile.mkdtemp(prefix="extracted_", dir=str(self.uploads_dir.resolve())))
        
        try:
            ext = Path(file_path).suffix.lower()
            
            # Extract archive
            if ext == ".zip":
                with zipfile.ZipFile(file_path) as archive:
                    infos = archive.infolist()
                    self._validate_archive_entries(
                        [(i.filename, i.file_size, stat.S_ISLNK(i.external_attr >> 16)) for i in infos],
                        extract_dir,
                    )
                    # entries validated by _validate_archive_entries above
                    archive.extractall(extract_dir)  # nosec B202
            elif ext == ".tar" or file_path.endswith(".tar.gz") or file_path.endswith(".tgz"):
                with tarfile.open(file_path) as archive:
                    members = archive.getmembers()
                    self._validate_archive_entries(
                        [(m.name, m.size, m.issym() or m.islnk() or m.isdev()) for m in members],
                        extract_dir,
                    )
                    try:
                        archive.extractall(extract_dir, members=members, filter="data")
                    except TypeError:  # Python without tarfile filter backport; entries pre-validated
                        archive.extractall(extract_dir, members=members)  # nosec B202
            elif ext == ".7z":
                try:
                    import py7zr
                    with py7zr.SevenZipFile(file_path, mode="r") as z:
                        entries = []
                        for info in z.list():
                            entries.append((info.filename, int(getattr(info, "uncompressed", 0) or 0), bool(getattr(info, "is_symlink", False))))
                        self._validate_archive_entries(entries, extract_dir)
                        # entries validated by _validate_archive_entries above
                        z.extractall(extract_dir)  # nosec B202
                except ImportError:
                    raise ImportError("py7zr not installed. Install with: pip install py7zr")
            elif ext == ".rar":
                try:
                    import rarfile
                    with rarfile.RarFile(file_path) as z:
                        infos = z.infolist()
                        self._validate_archive_entries(
                            [(i.filename, i.file_size, bool(i.is_symlink())) for i in infos],
                            extract_dir,
                        )
                        # entries validated by _validate_archive_entries above
                        z.extractall(extract_dir)  # nosec B202
                except ImportError:
                    raise ImportError("rarfile not installed. Install with: pip install rarfile")
            else:
                raise ValueError(f"Unsupported archive format: {ext}")
            
            # Process extracted files
            content.metadata["extract_dir"] = str(extract_dir)
            content.metadata["extracted_files"] = []
            
            # Process each file
            text_parts = []
            for root, dirs, files in os.walk(extract_dir):
                for file in files:
                    file_path = os.path.join(root, file)
                    content.metadata["extracted_files"].append(file)
                    
                    # Try to process each file
                    try:
                        file_content = await self.process(file_path)
                        text_parts.append(f"=== {file} ===\n{file_content.text}")
                    except Exception as e:
                        logger.warning(f"Could not process {file}: {e}")
            
            content.text = "\n\n".join(text_parts)
            content.metadata["extracted_count"] = len(content.metadata["extracted_files"])
        
        except Exception as e:
            logger.error(f"Error processing archive {file_path}: {e}")
            raise
        
        return content

    def _validate_archive_entries(
        self,
        entries: list[tuple[str, int, bool]],
        extract_dir: Path,
    ) -> None:
        """Reject traversal, link, and decompression-bomb archive entries."""
        if len(entries) > self.MAX_ARCHIVE_FILES:
            raise ValueError(f"Archive contains too many entries ({len(entries)})")
        total_size = 0
        root = extract_dir.resolve()
        for name, size, is_link in entries:
            if is_link:
                raise ValueError(f"Archive links are not allowed: {name}")
            normalized = name.replace("\\", "/")
            if not normalized or normalized.startswith("/"):
                raise ValueError(f"Unsafe archive path: {name}")
            target = (root / normalized).resolve()
            if target != root and root not in target.parents:
                raise ValueError(f"Archive path escapes extraction directory: {name}")
            total_size += max(0, int(size))
            if total_size > self.MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ValueError("Archive exceeds 200 MiB uncompressed limit")
    
    async def process_presentation(self, file_path: str) -> FileContent:
        """Process presentation file (PPTX, PPT).
        
        Args:
            file_path: Path to presentation
            
        Returns:
            FileContent object
        """
        try:
            from pptx import Presentation
        except ImportError:
            raise ImportError("python-pptx not installed. Install with: pip install python-pptx")
        
        content = FileContent(
            file_path=file_path,
            file_name=Path(file_path).name,
            file_type="presentation",
        )
        
        try:
            prs = Presentation(file_path)
            
            # Extract text from slides
            text_parts = []
            for slide_idx, slide in enumerate(prs.slides):
                slide_text = []
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text:
                        slide_text.append(shape.text)
                
                if slide_text:
                    text_parts.append(f"--- Slide {slide_idx + 1} ---\n" + "\n".join(slide_text))
            
            content.text = "\n\n".join(text_parts)
            content.metadata["slide_count"] = len(prs.slides)
        
        except Exception as e:
            logger.error(f"Error processing presentation {file_path}: {e}")
            raise
        
        return content
    
    async def process_code(self, file_path: str) -> FileContent:
        """Process code file.
        
        Args:
            file_path: Path to code file
            
        Returns:
            FileContent object
        """
        content = FileContent(
            file_path=file_path,
            file_name=Path(file_path).name,
            file_type="code",
        )
        
        try:
            async with aiofiles.open(file_path, "r", encoding="utf-8") as f:
                content.text = await f.read()
            
            content.metadata["line_count"] = len(content.text.splitlines())
            content.metadata["language"] = Path(file_path).suffix[1:]  # Remove dot
        
        except Exception as e:
            logger.error(f"Error processing code file {file_path}: {e}")
            raise
        
        return content
    
    async def process_data(self, file_path: str) -> FileContent:
        """Process data file (JSON, XML, YAML, TOML).
        
        Args:
            file_path: Path to data file
            
        Returns:
            FileContent object
        """
        content = FileContent(
            file_path=file_path,
            file_name=Path(file_path).name,
            file_type="data",
        )
        
        try:
            ext = Path(file_path).suffix.lower()
            
            if ext == ".json":
                async with aiofiles.open(file_path, "r", encoding="utf-8") as f:
                    data = json.loads(await f.read())
                    content.text = json.dumps(data, indent=2, ensure_ascii=False)
                    content.raw_data = data
            
            elif ext in (".yaml", ".yml"):
                try:
                    import yaml
                    async with aiofiles.open(file_path, "r", encoding="utf-8") as f:
                        data = yaml.safe_load(await f.read())
                        content.text = yaml.dump(data, default_flow_style=False, allow_unicode=True)
                        content.raw_data = data
                except ImportError:
                    raise ImportError("PyYAML not installed. Install with: pip install pyyaml")
            
            elif ext == ".toml":
                try:
                    import toml
                    async with aiofiles.open(file_path, "r", encoding="utf-8") as f:
                        data = toml.loads(await f.read())
                        content.text = toml.dumps(data)
                        content.raw_data = data
                except ImportError:
                    raise ImportError("toml not installed. Install with: pip install toml")
            
            elif ext == ".xml":
                async with aiofiles.open(file_path, "r", encoding="utf-8") as f:
                    raw_xml = await f.read()
                try:
                    import xml.dom.minidom as minidom
                    content.text = minidom.parseString(raw_xml).toprettyxml(indent="  ").strip()
                except Exception:
                    # Preserve malformed XML for diagnostics rather than
                    # dropping the original input.
                    content.text = raw_xml
        
        except Exception as e:
            logger.error(f"Error processing data file {file_path}: {e}")
            raise
        
        return content
    
    async def process_text(self, file_path: str) -> FileContent:
        """Process plain text file.
        
        Args:
            file_path: Path to text file
            
        Returns:
            FileContent object
        """
        content = FileContent(
            file_path=file_path,
            file_name=Path(file_path).name,
            file_type="text",
        )
        
        try:
            async with aiofiles.open(file_path, "r", encoding="utf-8") as f:
                content.text = await f.read()
        except UnicodeDecodeError:
            # Try with different encoding
            async with aiofiles.open(file_path, "r", encoding="gbk") as f:
                content.text = await f.read()
        
        return content
    
    async def save_upload(self, content: bytes, filename: str) -> str:
        """Save uploaded file.
        
        Args:
            content: File content bytes
            filename: Original filename
            
        Returns:
            Saved file path
        """
        file_id = os.urandom(8).hex()
        safe_filename = f"{file_id}_{filename}"
        file_path = self.uploads_dir / safe_filename
        
        async with aiofiles.open(file_path, "wb") as f:
            await f.write(content)
        
        logger.info(f"Saved uploaded file: {file_path}")
        return str(file_path)
