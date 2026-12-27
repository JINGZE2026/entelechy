"""AST-based code indexing for repository understanding.

Provides deep code awareness without requiring an LLM:
- Symbol extraction (functions, classes, methods, imports)
- File-level dependency graph
- Cross-file reference tracking
- Incremental re-indexing on file changes
- Semantic search over code symbols

This enables the agent to "understand" the codebase structure
without reading every file on every turn.
"""
from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class SymbolKind(Enum):
    """Type of code symbol."""
    FUNCTION = "function"
    ASYNC_FUNCTION = "async_function"
    CLASS = "class"
    METHOD = "method"
    VARIABLE = "variable"
    IMPORT = "import"
    CONSTANT = "constant"
    MODULE = "module"


@dataclass
class CodeSymbol:
    """A symbol extracted from source code."""
    name: str
    kind: SymbolKind
    file_path: str
    line_start: int
    line_end: int
    docstring: str | None = None
    signature: str | None = None
    decorators: list[str] = field(default_factory=list)
    parent: str | None = None  # Parent class name for methods
    is_exported: bool = False
    is_private: bool = False

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "kind": self.kind.value,
            "file_path": self.file_path,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "docstring": self.docstring,
            "signature": self.signature,
            "parent": self.parent,
            "is_exported": self.is_exported,
        }


@dataclass
class FileIndex:
    """Index of a single file."""
    path: str
    symbols: list[CodeSymbol] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    exports: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)  # Local file deps
    file_hash: str = ""
    last_indexed: float = 0.0
    line_count: int = 0
    language: str = "python"

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "symbols": [s.to_dict() for s in self.symbols],
            "imports": self.imports,
            "exports": self.exports,
            "dependencies": self.dependencies,
            "line_count": self.line_count,
            "language": self.language,
        }


@dataclass
class CodeSearchResult:
    """Result from a code search."""
    symbol: CodeSymbol
    score: float
    match_type: str  # "exact", "fuzzy", "semantic"


class CodeIndexer:
    """AST-based code indexer for repository understanding.

    Builds and maintains a structured index of:
    - All symbols (functions, classes, methods, imports)
    - File-level dependency graph
    - Cross-file reference tracking

    Usage:
        indexer = CodeIndexer("/path/to/project")
        indexer.index_repository()

        # Search for symbols
        results = indexer.search_symbols("process_data")

        # Find all callers of a function
        callers = indexer.find_callers("process_data")

        # Get file dependencies
        deps = indexer.get_dependencies("core/agent.py")
    """

    # File extensions to index
    INDEXABLE_EXTENSIONS = {
        ".py": "python",
        ".js": "javascript",
        ".ts": "typescript",
        ".jsx": "javascript",
        ".tsx": "typescript",
    }

    # Directories to skip
    SKIP_DIRS = {
        "__pycache__", ".git", "node_modules", ".venv", "venv",
        "dist", "build", ".tox", ".mypy_cache", ".pytest_cache",
        ".eggs", ".skills", "site-packages",
    }

    def __init__(self, workspace: str) -> None:
        self.workspace = Path(workspace).resolve()
        self._file_index: dict[str, FileIndex] = {}
        self._symbol_index: dict[str, list[CodeSymbol]] = {}  # name -> symbols
        self._dependency_graph: dict[str, set[str]] = {}  # file -> deps
        self._last_full_index: float = 0.0

    def index_repository(self, force: bool = False) -> dict[str, Any]:
        """Index the entire repository.

        Returns:
            Summary statistics of the index.
        """
        start = time.time()
        file_count = 0
        symbol_count = 0

        for root, dirs, files in os.walk(self.workspace):
            # Skip unwanted directories
            dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS and not d.startswith(".")]

            for filename in files:
                ext = Path(filename).suffix
                if ext not in self.INDEXABLE_EXTENSIONS:
                    continue

                file_path = os.path.join(root, filename)
                rel_path = os.path.relpath(file_path, self.workspace)

                if not force and self._is_index_fresh(rel_path):
                    continue

                file_index = self._index_file(file_path, rel_path)
                if file_index:
                    self._file_index[rel_path] = file_index
                    file_count += 1
                    symbol_count += len(file_index.symbols)

        # Build cross-reference index
        self._build_symbol_index()
        self._build_dependency_graph()
        self._last_full_index = time.time()

        elapsed = time.time() - start
        stats = {
            "files_indexed": file_count,
            "total_files": len(self._file_index),
            "total_symbols": symbol_count,
            "index_time_ms": elapsed * 1000,
        }
        logger.info("Repository indexed: %s", stats)
        return stats

    def _is_index_fresh(self, rel_path: str) -> bool:
        """Check if existing index is still valid for a file."""
        if rel_path not in self._file_index:
            return False
        full_path = self.workspace / rel_path
        if not full_path.exists():
            return False
        current_hash = self._file_hash(full_path)
        return self._file_index[rel_path].file_hash == current_hash

    def _file_hash(self, path: str | Path) -> str:
        """Compute hash of file contents for change detection."""
        try:
            content = Path(path).read_bytes()
            return hashlib.md5(content, usedforsecurity=False).hexdigest()
        except OSError:
            return ""

    def _index_file(self, file_path: str, rel_path: str) -> FileIndex | None:
        """Index a single file using AST parsing."""
        ext = Path(file_path).suffix
        language = self.INDEXABLE_EXTENSIONS.get(ext, "unknown")

        if language == "python":
            return self._index_python_file(file_path, rel_path)
        elif language in ("javascript", "typescript"):
            return self._index_js_file(file_path, rel_path, language)
        return None

    def _index_python_file(self, file_path: str, rel_path: str) -> FileIndex | None:
        """Index a Python file using the ast module."""
        try:
            content = Path(file_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

        try:
            tree = ast.parse(content, filename=rel_path)
        except SyntaxError as exc:
            logger.debug("Syntax error in %s: %s", rel_path, exc)
            # Fall back to regex-based indexing
            return self._index_file_regex(content, rel_path, "python")

        symbols = []
        imports = []

        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                symbols.append(self._parse_function(node, rel_path))
            elif isinstance(node, ast.AsyncFunctionDef):
                symbols.append(self._parse_async_function(node, rel_path))
            elif isinstance(node, ast.ClassDef):
                symbols.append(self._parse_class(node, rel_path))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                imp = self._parse_import(node)
                if imp:
                    imports.append(imp)

        # Determine exports (names without leading underscore)
        exports = [s.name for s in symbols if not s.name.startswith("_")]

        return FileIndex(
            path=rel_path,
            symbols=symbols,
            imports=imports,
            exports=exports,
            file_hash=self._file_hash(file_path),
            last_indexed=time.time(),
            line_count=len(content.splitlines()),
            language="python",
        )

    def _parse_function(self, node: ast.FunctionDef, rel_path: str) -> CodeSymbol:
        """Parse a function definition from AST."""
        is_private = node.name.startswith("_")
        is_exported = not is_private
        signature = self._get_signature(node)

        # Determine if it's a method (has parent class)
        parent = None
        # Check if function is inside a class by looking at parent chain
        # This is handled in _parse_class instead

        return CodeSymbol(
            name=node.name,
            kind=SymbolKind.FUNCTION,
            file_path=rel_path,
            line_start=node.lineno,
            line_end=getattr(node, "end_lineno", node.lineno),
            docstring=ast.get_docstring(node),
            signature=signature,
            decorators=[d.attr if isinstance(d, ast.Attribute) else
                        (d.id if isinstance(d, ast.Name) else str(d))
                        for d in node.decorator_list],
            is_exported=is_exported,
            is_private=is_private,
        )

    def _parse_async_function(self, node: ast.AsyncFunctionDef, rel_path: str) -> CodeSymbol:
        """Parse an async function definition from AST."""
        sym = self._parse_function(node, rel_path)  # type: ignore[arg-type]
        sym.kind = SymbolKind.ASYNC_FUNCTION
        return sym

    def _parse_class(self, node: ast.ClassDef, rel_path: str) -> CodeSymbol:
        """Parse a class definition and its methods."""
        is_private = node.name.startswith("_")
        methods = []

        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                method_sym = CodeSymbol(
                    name=item.name,
                    kind=SymbolKind.METHOD,
                    file_path=rel_path,
                    line_start=item.lineno,
                    line_end=getattr(item, "end_lineno", item.lineno),
                    docstring=ast.get_docstring(item),
                    signature=self._get_signature(item),
                    decorators=[d.attr if isinstance(d, ast.Attribute) else
                                (d.id if isinstance(d, ast.Name) else str(d))
                                for d in item.decorator_list],
                    parent=node.name,
                    is_private=item.name.startswith("_"),
                    is_exported=not item.name.startswith("_"),
                )
                methods.append(method_sym)

        # Return the class symbol (methods are separate entries)
        class_sym = CodeSymbol(
            name=node.name,
            kind=SymbolKind.CLASS,
            file_path=rel_path,
            line_start=node.lineno,
            line_end=getattr(node, "end_lineno", node.lineno),
            docstring=ast.get_docstring(node),
            decorators=[d.attr if isinstance(d, ast.Attribute) else
                        (d.id if isinstance(d, ast.Name) else str(d))
                        for d in node.decorator_list],
            is_exported=not is_private,
            is_private=is_private,
        )

        # Store methods in the index too
        # We'll add them via the parent class
        self._pending_methods = getattr(self, "_pending_methods", [])
        self._pending_methods.extend(methods)

        return class_sym

    def _get_signature(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
        """Extract function signature as string."""
        args = []
        for arg in node.args.args:
            arg_str = arg.arg
            if arg.annotation:
                try:
                    annotation = ast.unparse(arg.annotation)  # type: ignore[attr-defined]
                    arg_str += f": {annotation}"
                except Exception:
                    pass
            args.append(arg_str)

        # Add defaults
        defaults = node.args.defaults
        num_defaults = len(defaults)
        num_args = len(args)
        for i, default in enumerate(defaults):
            idx = num_args - num_defaults + i
            if idx < num_args:
                try:
                    default_str = ast.unparse(default)  # type: ignore[attr-defined]
                    args[idx] += f"={default_str}"
                except Exception:
                    pass

        return f"{node.name}({', '.join(args)})"

    def _parse_import(self, node: ast.Import | ast.ImportFrom) -> str | None:
        """Parse an import statement."""
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
            return f"import {', '.join(names)}"
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names = [alias.name for alias in node.names]
            return f"from {module} import {', '.join(names)}"
        return None

    def _index_js_file(self, file_path: str, rel_path: str, language: str) -> FileIndex | None:
        """Index a JavaScript/TypeScript file using regex."""
        try:
            content = Path(file_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        return self._index_file_regex(content, rel_path, language)

    def _index_file_regex(self, content: str, rel_path: str, language: str) -> FileIndex:
        """Index a file using regex patterns (fallback for syntax errors)."""
        symbols = []
        imports = []

        # Python patterns
        if language == "python":
            # Functions
            for m in re.finditer(r'^(?:async\s+)?def\s+(\w+)\s*\(([^)]*)\)', content, re.MULTILINE):
                name = m.group(1)
                signature = f"{name}({m.group(2)})"
                symbols.append(CodeSymbol(
                    name=name,
                    kind=SymbolKind.ASYNC_FUNCTION if "async" in m.group(0) else SymbolKind.FUNCTION,
                    file_path=rel_path,
                    line_start=content[:m.start()].count("\n") + 1,
                    line_end=content[:m.start()].count("\n") + 1,
                    signature=signature,
                ))

            # Classes
            for m in re.finditer(r'^class\s+(\w+)', content, re.MULTILINE):
                symbols.append(CodeSymbol(
                    name=m.group(1),
                    kind=SymbolKind.CLASS,
                    file_path=rel_path,
                    line_start=content[:m.start()].count("\n") + 1,
                    line_end=content[:m.start()].count("\n") + 1,
                ))

            # Imports
            for m in re.finditer(r'^(?:from\s+[\w.]+\s+)?import\s+([^\n]+)', content, re.MULTILINE):
                imports.append(m.group(0).strip())

        # JS/TS patterns
        elif language in ("javascript", "typescript"):
            # Functions
            for m in re.finditer(r'(?:async\s+)?function\s+(\w+)\s*\(([^)]*)\)', content):
                symbols.append(CodeSymbol(
                    name=m.group(1),
                    kind=SymbolKind.FUNCTION,
                    file_path=rel_path,
                    line_start=content[:m.start()].count("\n") + 1,
                    line_end=content[:m.start()].count("\n") + 1,
                    signature=f"{m.group(1)}({m.group(2)})",
                ))

            # Arrow functions (const/let/var name = ...)
            for m in re.finditer(r'(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s+)?\(', content):
                symbols.append(CodeSymbol(
                    name=m.group(1),
                    kind=SymbolKind.FUNCTION,
                    file_path=rel_path,
                    line_start=content[:m.start()].count("\n") + 1,
                    line_end=content[:m.start()].count("\n") + 1,
                ))

            # Classes
            for m in re.finditer(r'class\s+(\w+)', content):
                symbols.append(CodeSymbol(
                    name=m.group(1),
                    kind=SymbolKind.CLASS,
                    file_path=rel_path,
                    line_start=content[:m.start()].count("\n") + 1,
                    line_end=content[:m.start()].count("\n") + 1,
                ))

            # Imports
            for m in re.finditer(r'import\s+.*?from\s+[\'"]([^\'"]+)[\'"]', content):
                imports.append(m.group(0).strip())

        exports = [s.name for s in symbols if not s.name.startswith("_")]

        return FileIndex(
            path=rel_path,
            symbols=symbols,
            imports=imports,
            exports=exports,
            file_hash=hashlib.md5(content.encode(), usedforsecurity=False).hexdigest(),
            last_indexed=time.time(),
            line_count=len(content.splitlines()),
            language=language,
        )

    def _build_symbol_index(self) -> None:
        """Build name -> symbols lookup from file indices."""
        self._symbol_index.clear()

        # Add pending methods from class parsing
        pending = getattr(self, "_pending_methods", [])
        for method in pending:
            rel_path = method.file_path
            if rel_path in self._file_index:
                self._file_index[rel_path].symbols.append(method)
        self._pending_methods = []

        for file_idx in self._file_index.values():
            for sym in file_idx.symbols:
                if sym.name not in self._symbol_index:
                    self._symbol_index[sym.name] = []
                self._symbol_index[sym.name].append(sym)

    def _build_dependency_graph(self) -> None:
        """Build file -> dependencies graph from imports."""
        self._dependency_graph.clear()

        for rel_path, file_idx in self._file_index.items():
            deps = set()
            for imp in file_idx.imports:
                # Resolve local imports
                dep_path = self._resolve_import(imp, rel_path)
                if dep_path:
                    deps.add(dep_path)
            self._dependency_graph[rel_path] = deps
            file_idx.dependencies = list(deps)

    def _resolve_import(self, import_str: str, from_file: str) -> str | None:
        """Try to resolve an import to a local file path."""
        # Extract module name from import statement
        module = None
        if import_str.startswith("from "):
            m = re.match(r'from\s+([\w.]+)', import_str)
            if m:
                module = m.group(1)
        elif import_str.startswith("import "):
            m = re.match(r'import\s+([\w.]+)', import_str)
            if m:
                module = m.group(1)

        if not module:
            return None

        # Try to resolve to a file in the project
        parts = module.split(".")
        for i in range(len(parts), 0, -1):
            candidate = os.path.join(*parts[:i])
            # Try as package
            pkg_init = candidate + "/__init__.py"
            if pkg_init in self._file_index:
                return pkg_init
            # Try as module
            mod_file = candidate + ".py"
            if mod_file in self._file_index:
                return mod_file

        return None

    # ---- Public Search API ----

    def search_symbols(
        self, query: str, limit: int = 10, kind: SymbolKind | None = None
    ) -> list[CodeSearchResult]:
        """Search for symbols by name.

        Args:
            query: Search query (exact or fuzzy match).
            limit: Maximum results to return.
            kind: Filter by symbol kind.
        """
        results = []
        query_lower = query.lower()

        # Exact match
        if query in self._symbol_index:
            for sym in self._symbol_index[query]:
                if kind and sym.kind != kind:
                    continue
                results.append(CodeSearchResult(
                    symbol=sym, score=1.0, match_type="exact"
                ))

        # Prefix match
        for name, symbols in self._symbol_index.items():
            if name.lower().startswith(query_lower) and name != query:
                for sym in symbols:
                    if kind and sym.kind != kind:
                        continue
                    results.append(CodeSearchResult(
                        symbol=sym, score=0.8, match_type="fuzzy"
                    ))

        # Substring match
        for name, symbols in self._symbol_index.items():
            if query_lower in name.lower() and not name.lower().startswith(query_lower):
                for sym in symbols:
                    if kind and sym.kind != kind:
                        continue
                    results.append(CodeSearchResult(
                        symbol=sym, score=0.5, match_type="fuzzy"
                    ))

        # Sort by score and limit
        results.sort(key=lambda r: r.score, reverse=True)
        return results[:limit]

    def find_callers(self, symbol_name: str) -> list[CodeSymbol]:
        """Find all functions that call the given symbol.

        Uses text-based search across all indexed files.
        """
        callers = []
        for file_idx in self._file_index.values():
            for sym in file_idx.symbols:
                if sym.kind not in (SymbolKind.FUNCTION, SymbolKind.ASYNC_FUNCTION, SymbolKind.METHOD):
                    continue
                # Check if this symbol's signature or docstring mentions the target
                if sym.signature and symbol_name in sym.signature:
                    callers.append(sym)
                    continue
                # For more accuracy, we'd need to read the source code
                # and check for the symbol name in the function body
        return callers

    def get_dependencies(self, file_path: str) -> list[str]:
        """Get all dependencies of a file."""
        return list(self._dependency_graph.get(file_path, set()))

    def get_dependents(self, file_path: str) -> list[str]:
        """Get all files that depend on this file."""
        dependents = []
        for other_file, deps in self._dependency_graph.items():
            if file_path in deps:
                dependents.append(other_file)
        return dependents

    def get_file_overview(self, file_path: str) -> dict[str, Any] | None:
        """Get a structured overview of a file."""
        idx = self._file_index.get(file_path)
        if not idx:
            return None

        return {
            "path": idx.path,
            "language": idx.language,
            "line_count": idx.line_count,
            "symbols": [
                {"name": s.name, "kind": s.kind.value, "line": s.line_start,
                 "signature": s.signature, "docstring": s.docstring[:100] if s.docstring else None}
                for s in sorted(idx.symbols, key=lambda s: s.line_start)
            ],
            "imports": idx.imports[:20],
            "exports": idx.exports,
            "dependencies": idx.dependencies,
        }

    def get_repository_overview(self) -> dict[str, Any]:
        """Get a high-level overview of the repository structure."""
        by_language: dict[str, int] = {}
        by_kind: dict[str, int] = {}
        total_lines = 0

        for idx in self._file_index.values():
            by_language[idx.language] = by_language.get(idx.language, 0) + 1
            total_lines += idx.line_count
            for sym in idx.symbols:
                by_kind[sym.kind.value] = by_kind.get(sym.kind.value, 0) + 1

        return {
            "total_files": len(self._file_index),
            "total_symbols": sum(len(idx.symbols) for idx in self._file_index.values()),
            "total_lines": total_lines,
            "by_language": by_language,
            "by_symbol_kind": by_kind,
            "last_indexed": self._last_full_index,
        }

    def get_context_for_query(self, query: str, max_files: int = 5) -> list[dict]:
        """Get relevant file contexts for a natural-language query.

        W13a: tokenize the query instead of treating it as one exact symbol name,
        so tasks like "change answer in app.py" still retrieve files.
        """
        import re as _re

        tokens = _re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[\u4e00-\u9fff]+", query or "")
        # Drop very common stop words to keep scoring focused.
        stop = {"the", "a", "an", "in", "on", "to", "for", "of", "and", "or", "is", "be", "make", "fix", "change", "update"}
        tokens = [t for t in tokens if len(t) >= 2 and t.lower() not in stop][:24]
        scored: dict[str, float] = {}
        if query.strip():
            for result in self.search_symbols(query.strip(), limit=max_files * 3):
                fp = result.symbol.file_path
                scored[fp] = scored.get(fp, 0.0) + result.score
        for token in tokens:
            for result in self.search_symbols(token, limit=max_files * 5):
                fp = result.symbol.file_path
                scored[fp] = scored.get(fp, 0.0) + result.score
            token_lower = token.lower()
            for rel_path in self._file_index:
                if token_lower in rel_path.lower():
                    scored[rel_path] = scored.get(rel_path, 0.0) + 0.3
        # Fallback: scan indexed source text for tokens when no symbol matched.
        if not scored and tokens:
            for rel_path, idx in self._file_index.items():
                try:
                    text = (self.workspace / rel_path).read_text(encoding="utf-8", errors="ignore").lower()
                except OSError:
                    continue
                hits = sum(1 for t in tokens if t.lower() in text)
                if hits:
                    scored[rel_path] = float(hits)

        contexts: list[dict] = []
        for rel_path, _score in sorted(scored.items(), key=lambda kv: (-kv[1], kv[0])):
            overview = self.get_file_overview(rel_path)
            if overview:
                contexts.append(overview)
            if len(contexts) >= max_files:
                break
        return contexts

    @property
    def stats(self) -> dict[str, int]:
        """Quick stats about the index."""
        return {
            "files": len(self._file_index),
            "symbols": sum(len(idx.symbols) for idx in self._file_index.values()),
        }
