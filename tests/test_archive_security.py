"""Archive extraction must not escape its controlled temporary directory."""

from __future__ import annotations

import io
import tarfile
import zipfile

import pytest

from entelechy.tools.file_processor import FileProcessor


@pytest.mark.asyncio
async def test_zip_path_traversal_is_rejected(tmp_path):
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../../escaped.txt", "owned")

    processor = FileProcessor(str(tmp_path / "uploads"))
    with pytest.raises(ValueError, match="escapes extraction directory"):
        await processor.process_archive(str(archive))
    assert not (tmp_path / "escaped.txt").exists()


@pytest.mark.asyncio
async def test_tar_symlink_is_rejected(tmp_path):
    archive = tmp_path / "evil.tar"
    with tarfile.open(archive, "w") as tf:
        info = tarfile.TarInfo("link")
        info.type = tarfile.SYMTYPE
        info.linkname = "../../outside"
        tf.addfile(info)

    processor = FileProcessor(str(tmp_path / "uploads"))
    with pytest.raises(ValueError, match="links are not allowed"):
        await processor.process_archive(str(archive))


@pytest.mark.asyncio
async def test_safe_zip_still_extracts(tmp_path):
    archive = tmp_path / "safe.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("docs/readme.txt", "hello")

    processor = FileProcessor(str(tmp_path / "uploads"))
    content = await processor.process_archive(str(archive))
    assert "hello" in content.text
    assert content.metadata["extracted_count"] == 1
