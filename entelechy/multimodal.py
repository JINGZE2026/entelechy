"""Multimodal input processing — images, PDFs, text files."""
from __future__ import annotations

import base64
import logging
import mimetypes
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class Attachment:
    """A processed file attachment."""

    filename: str
    mime_type: str
    text_content: str | None = None
    base64_image: str | None = None


class MultimodalProcessor:
    """Process uploaded files into LLM-compatible formats."""

    SUPPORTED_IMAGE_TYPES = {
        "image/png",
        "image/jpeg",
        "image/jpg",
        "image/webp",
        "image/gif",
    }

    SUPPORTED_TEXT_TYPES = {
        "text/plain",
        "text/markdown",
        "text/x-python",
        "application/json",
        "text/html",
        "text/css",
        "text/javascript",
    }

    def process(self, file_path: str) -> Attachment:
        """Process a file and return an Attachment."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        mime_type, _ = mimetypes.guess_type(str(path))
        mime_type = mime_type or "application/octet-stream"
        filename = path.name

        if mime_type in self.SUPPORTED_IMAGE_TYPES:
            return self._process_image(path, filename, mime_type)
        elif mime_type == "application/pdf":
            return self._process_pdf(path, filename, mime_type)
        elif mime_type in self.SUPPORTED_TEXT_TYPES or mime_type.startswith("text/"):
            return self._process_text(path, filename, mime_type)
        else:
            # Try to read as text anyway
            try:
                return self._process_text(path, filename, mime_type)
            except UnicodeDecodeError:
                logger.warning("Unsupported file type: %s", mime_type)
                return Attachment(
                    filename=filename,
                    mime_type=mime_type,
                    text_content="[Binary file — cannot display]",
                )

    def _process_image(self, path: Path, filename: str, mime_type: str) -> Attachment:
        """Encode image as base64 for vision models."""
        with open(path, "rb") as f:
            image_data = f.read()
        base64_data = base64.b64encode(image_data).decode("utf-8")
        return Attachment(
            filename=filename,
            mime_type=mime_type,
            base64_image=base64_data,
            text_content=f"[Image: {filename}]",
        )

    def _process_pdf(self, path: Path, filename: str, mime_type: str) -> Attachment:
        """Extract text from PDF."""
        try:
            # Try using PyPDF2 if available
            import PyPDF2
            with open(path, "rb") as f:
                reader = PyPDF2.PdfReader(f)
                text = "\n".join(page.extract_text() or "" for page in reader.pages)
            return Attachment(
                filename=filename,
                mime_type=mime_type,
                text_content=text or "[PDF: no text extracted]",
            )
        except ImportError:
            logger.warning("PyPDF2 not installed, cannot extract PDF text")
            return Attachment(
                filename=filename,
                mime_type=mime_type,
                text_content="[PDF: install PyPDF2 to extract text]",
            )
        except Exception as exc:
            logger.warning("PDF extraction failed: %s", exc)
            return Attachment(
                filename=filename,
                mime_type=mime_type,
                text_content=f"[PDF extraction error: {exc}]",
            )

    def _process_text(self, path: Path, filename: str, mime_type: str) -> Attachment:
        """Read text file."""
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        return Attachment(
            filename=filename,
            mime_type=mime_type,
            text_content=content,
        )

    def format_for_llm(self, attachment: Attachment) -> str:
        """Format attachment content for inclusion in LLM prompt."""
        if attachment.text_content:
            return (
                f"\n\n--- Attachment: {attachment.filename} ---\n"
                f"{attachment.text_content}\n"
                f"--- End of {attachment.filename} ---\n"
            )
        return f"\n\n[Attachment: {attachment.filename}]\n"

    def to_vision_message(self, attachment: Attachment) -> dict | None:
        """Convert image attachment to OpenAI vision message format."""
        if attachment.base64_image and attachment.mime_type.startswith("image/"):
            return {
                "type": "image_url",
                "image_url": {
                    "url": f"data:{attachment.mime_type};base64,{attachment.base64_image}",
                },
            }
        return None
