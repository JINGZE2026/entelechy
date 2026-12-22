"""Incremental (diff-based) editor for large files.

Avoids rewriting entire files by computing minimal patches:
1. Line-level diff (Myers-like) to identify changed regions
2. Patch application with conflict detection
3. Rolling checksum for fast block matching
4. Undo stack for safe rollback

Use cases:
- Agent edits large code files without rewriting the whole file
- Collaborative editing where only deltas are transmitted
- Version-controlled artifact storage with minimal diff storage

Usage:
    from entelechy.core.incremental_editor import IncrementalEditor

    editor = IncrementalEditor()
    patches = editor.diff(old_text, new_text)
    result = editor.apply(old_text, patches)
    assert result == new_text
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

class PatchOp(str, Enum):
    """Patch operation types."""
    EQUAL = "equal"
    INSERT = "insert"
    DELETE = "delete"
    REPLACE = "replace"


@dataclass
class Patch:
    """A single patch operation."""
    op: PatchOp
    old_start: int        # 0-based line number in old text
    old_end: int          # exclusive
    new_start: int        # 0-based line number in new text
    new_end: int          # exclusive
    old_lines: list[str]  # lines from old text
    new_lines: list[str]  # lines from new text (for INSERT/REPLACE)

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": self.op.value,
            "old_start": self.old_start,
            "old_end": self.old_end,
            "new_start": self.new_start,
            "new_end": self.new_end,
            "old_lines": self.old_lines,
            "new_lines": self.new_lines,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Patch:
        return cls(
            op=PatchOp(d["op"]),
            old_start=d["old_start"],
            old_end=d["old_end"],
            new_start=d["new_start"],
            new_end=d["new_end"],
            old_lines=d["old_lines"],
            new_lines=d["new_lines"],
        )


@dataclass
class DiffResult:
    """Result of a diff operation."""
    patches: list[Patch]
    old_line_count: int
    new_line_count: int
    added_lines: int
    deleted_lines: int
    changed_regions: int

    def summary(self) -> str:
        return (
            f"Diff: {self.old_line_count}→{self.new_line_count} lines, "
            f"+{self.added_lines}/-{self.deleted_lines}, "
            f"{self.changed_regions} regions changed"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "patches": [p.to_dict() for p in self.patches],
            "old_line_count": self.old_line_count,
            "new_line_count": self.new_line_count,
            "added_lines": self.added_lines,
            "deleted_lines": self.deleted_lines,
            "changed_regions": self.changed_regions,
        }


@dataclass
class ApplyResult:
    """Result of applying patches."""
    text: str
    applied: int
    conflicts: int
    success: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "applied": self.applied,
            "conflicts": self.conflicts,
            "success": self.success,
        }


@dataclass
class UndoEntry:
    """An undo entry for rollback."""
    timestamp: float
    patches: list[Patch]
    text_before: str
    text_after: str
    description: str = ""


# ---------------------------------------------------------------------------
# Rolling checksum for fast block matching
# ---------------------------------------------------------------------------

class RollingChecksum:
    """Adler32-style rolling checksum for fast block matching.

    Used to find moved or duplicated blocks across old/new text.
    """

    def __init__(self, window_size: int = 4) -> None:
        self.window_size = window_size
        self._checksums: dict[int, list[int]] = {}  # checksum → list of line indices

    def compute(self, lines: list[str]) -> dict[int, list[int]]:
        """Compute rolling checksums for all windows in lines.

        Returns mapping of checksum → list of start positions.
        """
        self._checksums.clear()
        if len(lines) < self.window_size:
            return self._checksums

        for i in range(len(lines) - self.window_size + 1):
            window = "\n".join(lines[i:i + self.window_size])
            chk = self._hash(window)
            self._checksums.setdefault(chk, []).append(i)

        return self._checksums

    def find_matches(self, other: RollingChecksum) -> list[tuple[int, int]]:
        """Find matching block positions between two checksum maps.

        Returns list of (self_pos, other_pos) tuples.
        """
        matches = []
        for chk, self_positions in self._checksums.items():
            other_positions = other._checksums.get(chk, [])
            for sp in self_positions:
                for op in other_positions:
                    matches.append((sp, op))
        return sorted(matches)

    @staticmethod
    def _hash(s: str) -> int:
        return hash(s) & 0xFFFFFFFF


# ---------------------------------------------------------------------------
# IncrementalEditor
# ---------------------------------------------------------------------------

class IncrementalEditor:
    """Incremental (diff-based) editor for large files.

    Features:
    - Line-level diff with minimal patch generation
    - Patch application with conflict detection
    - Rolling checksum for fast block matching
    - Undo stack for safe rollback
    - Context-aware patch generation (3-line context)
    """

    def __init__(self, max_undo: int = 50, context_lines: int = 3) -> None:
        self.max_undo = max_undo
        self.context_lines = context_lines
        self._undo_stack: list[UndoEntry] = []

    # ------------------------------------------------------------------
    # Diff
    # ------------------------------------------------------------------

    def diff(self, old_text: str, new_text: str) -> DiffResult:
        """Compute minimal diff between old and new text.

        Uses a patience-diff-inspired algorithm:
        1. Find common unique lines (anchors)
        2. Recursively diff between anchors
        3. Generate Patch objects for non-equal regions
        """
        old_lines = old_text.splitlines(keepends=True)
        new_lines = new_text.splitlines(keepends=True)

        # Handle empty texts
        if not old_lines and not new_text:
            old_lines = []
        if not new_lines and not new_text:
            new_lines = []
        if not old_lines and old_text:
            old_lines = [old_text]
        if not new_lines and new_text:
            new_lines = [new_text]

        patches = self._compute_patches(old_lines, new_lines)

        added = sum(len(p.new_lines) for p in patches if p.op in (PatchOp.INSERT, PatchOp.REPLACE))
        deleted = sum(len(p.old_lines) for p in patches if p.op in (PatchOp.DELETE, PatchOp.REPLACE))
        changed = sum(1 for p in patches if p.op != PatchOp.EQUAL)

        return DiffResult(
            patches=patches,
            old_line_count=len(old_lines),
            new_line_count=len(new_lines),
            added_lines=added,
            deleted_lines=deleted,
            changed_regions=changed,
        )

    def _compute_patches(self, old_lines: list[str], new_lines: list[str]) -> list[Patch]:
        """Compute patches using LCS-based diff."""
        lcs = self._lcs(old_lines, new_lines)
        patches = []

        oi, ni = 0, 0
        lcs_idx = 0

        while oi < len(old_lines) or ni < len(new_lines):
            # Find next LCS match
            if lcs_idx < len(lcs):
                next_old, next_new = lcs[lcs_idx]
            else:
                next_old, next_new = len(old_lines), len(new_lines)

            # Emit changes before this LCS point
            if oi < next_old or ni < next_new:
                old_chunk = old_lines[oi:next_old]
                new_chunk = new_lines[ni:next_new]

                if not old_chunk and new_chunk:
                    patches.append(Patch(
                        op=PatchOp.INSERT,
                        old_start=oi, old_end=oi,
                        new_start=ni, new_end=ni + len(new_chunk),
                        old_lines=[], new_lines=new_chunk,
                    ))
                elif old_chunk and not new_chunk:
                    patches.append(Patch(
                        op=PatchOp.DELETE,
                        old_start=oi, old_end=oi + len(old_chunk),
                        new_start=ni, new_end=ni,
                        old_lines=old_chunk, new_lines=[],
                    ))
                else:
                    patches.append(Patch(
                        op=PatchOp.REPLACE,
                        old_start=oi, old_end=oi + len(old_chunk),
                        new_start=ni, new_end=ni + len(new_chunk),
                        old_lines=old_chunk, new_lines=new_chunk,
                    ))

            # Move past LCS match
            if lcs_idx < len(lcs):
                oi = next_old + 1
                ni = next_new + 1
                lcs_idx += 1
            else:
                break

        # Insert EQUAL patches for context
        return self._add_equal_context(patches, old_lines, new_lines, lcs)

    def _add_equal_context(
        self,
        patches: list[Patch],
        old_lines: list[str],
        new_lines: list[str],
        lcs: list[tuple[int, int]],
    ) -> list[Patch]:
        """Add EQUAL patches between change patches for context."""
        if not patches:
            if old_lines and old_lines == new_lines:
                return [Patch(
                    op=PatchOp.EQUAL,
                    old_start=0, old_end=len(old_lines),
                    new_start=0, new_end=len(new_lines),
                    old_lines=old_lines, new_lines=new_lines,
                )]
            return patches

        result = []
        prev_old_end = 0
        prev_new_end = 0

        for p in patches:
            # Add equal context between previous and current patch
            if p.old_start > prev_old_end or p.new_start > prev_new_end:
                eq_old = old_lines[prev_old_end:p.old_start]
                eq_new = new_lines[prev_new_end:p.new_start]
                if eq_old or eq_new:
                    result.append(Patch(
                        op=PatchOp.EQUAL,
                        old_start=prev_old_end, old_end=p.old_start,
                        new_start=prev_new_end, new_end=p.new_start,
                        old_lines=eq_old, new_lines=eq_new,
                    ))

            result.append(p)
            prev_old_end = p.old_end
            prev_new_end = p.new_end

        # Trailing equal context
        if prev_old_end < len(old_lines) or prev_new_end < len(new_lines):
            eq_old = old_lines[prev_old_end:]
            eq_new = new_lines[prev_new_end:]
            if eq_old or eq_new:
                result.append(Patch(
                    op=PatchOp.EQUAL,
                    old_start=prev_old_end, old_end=len(old_lines),
                    new_start=prev_new_end, new_end=len(new_lines),
                    old_lines=eq_old, new_lines=eq_new,
                ))

        return result

    def _lcs(self, a: list[str], b: list[str]) -> list[tuple[int, int]]:
        """Compute the Longest Common Subsequence indices.

        Returns list of (a_idx, b_idx) pairs.
        """
        m, n = len(a), len(b)
        if m == 0 or n == 0:
            return []

        # For very large files, use patience diff approach (hash unique lines)
        if m > 5000 or n > 5000:
            return self._patience_lcs(a, b)

        # Standard DP LCS for smaller files
        dp = [[0] * (n + 1) for _ in range(m + 1)]
        for i in range(1, m + 1):
            for j in range(1, n + 1):
                if a[i - 1] == b[j - 1]:
                    dp[i][j] = dp[i - 1][j - 1] + 1
                else:
                    dp[i][j] = max(dp[i - 1][j], dp[i][j - 1])

        # Backtrack
        result = []
        i, j = m, n
        while i > 0 and j > 0:
            if a[i - 1] == b[j - 1]:
                result.append((i - 1, j - 1))
                i -= 1
                j -= 1
            elif dp[i - 1][j] >= dp[i][j - 1]:
                i -= 1
            else:
                j -= 1

        result.reverse()
        return result

    def _patience_lcs(self, a: list[str], b: list[str]) -> list[tuple[int, int]]:
        """Patience diff LCS for large files.

        1. Find lines unique to both sides
        2. Match them by content
        3. Find LIS of the matches
        """
        # Count occurrences
        a_counts: dict[str, list[int]] = {}
        for i, line in enumerate(a):
            a_counts.setdefault(line, []).append(i)
        b_counts: dict[str, list[int]] = {}
        for j, line in enumerate(b):
            b_counts.setdefault(line, []).append(j)

        # Find unique common lines
        unique_pairs = []
        for line, a_indices in a_counts.items():
            b_indices = b_counts.get(line, [])
            if len(a_indices) == 1 and len(b_indices) == 1:
                unique_pairs.append((a_indices[0], b_indices[0]))

        if not unique_pairs:
            # Fallback: just compare first and last lines
            result = []
            if a and b and a[0] == b[0]:
                result.append((0, 0))
            if len(a) > 1 and len(b) > 1 and a[-1] == b[-1] and a[-1] != a[0]:
                result.append((len(a) - 1, len(b) - 1))
            return result

        # Sort by a index and find LIS by b index
        unique_pairs.sort(key=lambda x: x[0])
        b_indices = [p[1] for p in unique_pairs]

        # Patience sorting LIS
        lis = self._lis(b_indices)

        return [unique_pairs[i] for i in lis]

    @staticmethod
    def _lis(seq: list[int]) -> list[int]:
        """Find the Longest Increasing Subsequence indices."""
        if not seq:
            return []

        tails = [0] * len(seq)
        prev = [-1] * len(seq)
        size = 0

        for i, val in enumerate(seq):
            lo, hi = 0, size
            while lo < hi:
                mid = (lo + hi) // 2
                if seq[tails[mid]] < val:
                    lo = mid + 1
                else:
                    hi = mid
            if lo == size:
                size += 1
            tails[lo] = i
            if lo > 0:
                prev[i] = tails[lo - 1]

        # Reconstruct
        result = []
        k = tails[size - 1]
        for _ in range(size):
            result.append(k)
            k = prev[k]
            if k == -1:
                break

        result.reverse()
        return result

    # ------------------------------------------------------------------
    # Apply
    # ------------------------------------------------------------------

    def apply(self, text: str, patches: list[Patch], check_conflicts: bool = True) -> ApplyResult:
        """Apply patches to text.

        Args:
            text: Original text.
            patches: List of patches to apply.
            check_conflicts: Whether to verify old lines match before applying.

        Returns:
            ApplyResult with the new text and status.
        """
        lines = text.splitlines(keepends=True)
        if not lines and text:
            lines = [text]

        result_lines: list[str] = []
        conflicts = 0
        applied = 0
        old_offset = 0

        for p in sorted(patches, key=lambda x: x.old_start):
            if p.op == PatchOp.EQUAL:
                # Copy equal lines as-is
                result_lines.extend(p.old_lines)
                applied += 1
                continue

            # Check for conflicts
            if check_conflicts:
                actual_lines = lines[p.old_start:p.old_end]
                expected_text = "".join(p.old_lines)
                actual_text = "".join(actual_lines)
                if expected_text != actual_text:
                    conflicts += 1
                    logger.warning(
                        "Conflict at lines %d-%d: expected %r, got %r",
                        p.old_start, p.old_end, expected_text[:50], actual_text[:50],
                    )
                    # Skip conflicting patch
                    continue

            if p.op == PatchOp.INSERT:
                result_lines.extend(p.new_lines)
                applied += 1
            elif p.op == PatchOp.DELETE:
                # Skip old lines (don't copy them)
                applied += 1
            elif p.op == PatchOp.REPLACE:
                result_lines.extend(p.new_lines)
                applied += 1

        new_text = "".join(result_lines)
        return ApplyResult(
            text=new_text,
            applied=applied,
            conflicts=conflicts,
            success=conflicts == 0,
        )

    # ------------------------------------------------------------------
    # Edit operations
    # ------------------------------------------------------------------

    def edit_file(
        self,
        old_text: str,
        new_text: str,
        description: str = "",
    ) -> DiffResult:
        """Edit a file and record undo entry.

        Returns the DiffResult for inspection.
        """
        result = self.diff(old_text, new_text)

        # Record undo entry
        entry = UndoEntry(
            timestamp=__import__("time").time(),
            patches=result.patches,
            text_before=old_text,
            text_after=new_text,
            description=description,
        )
        self._undo_stack.append(entry)
        if len(self._undo_stack) > self.max_undo:
            self._undo_stack = self._undo_stack[-self.max_undo:]

        return result

    def undo(self, steps: int = 1) -> str | None:
        """Undo the last N edits.

        Returns the text before the undone edit, or None if stack is empty.
        """
        if not self._undo_stack:
            return None

        text = None
        for _ in range(min(steps, len(self._undo_stack))):
            entry = self._undo_stack.pop()
            text = entry.text_before

        return text

    @property
    def undo_count(self) -> int:
        return len(self._undo_stack)

    # ------------------------------------------------------------------
    # Rolling checksum helpers
    # ------------------------------------------------------------------

    def find_moved_blocks(self, old_text: str, new_text: str, window_size: int = 4) -> list[tuple[int, int]]:
        """Find blocks that moved between old and new text.

        Returns list of (old_pos, new_pos) tuples.
        """
        old_lines = old_text.splitlines()
        new_lines = new_text.splitlines()

        old_chk = RollingChecksum(window_size)
        new_chk = RollingChecksum(window_size)
        old_chk.compute(old_lines)
        new_chk.compute(new_lines)

        return old_chk.find_matches(new_chk)

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------

    def patches_to_json(self, patches: list[Patch]) -> str:
        """Serialize patches to JSON."""
        return json.dumps([p.to_dict() for p in patches], ensure_ascii=False)

    def patches_from_json(self, json_str: str) -> list[Patch]:
        """Deserialize patches from JSON."""
        data = json.loads(json_str)
        return [Patch.from_dict(d) for d in data]

    def text_checksum(self, text: str) -> str:
        """Compute SHA256 checksum of text for integrity verification."""
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
