"""Normalize caller-supplied HTML, MHTML, PDF, Markdown and text."""

from email import policy
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path
import re
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup
import httpx
from PIL import UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from keep.acquisition.web import AcquiredContent, extract_html, fallback_title, image_asset, localize_images
from keep.schemas import AssetRecord, KeepError


async def ingest_capture(
    capture: Path | bytes | str,
    source: str | None = None,
    title: str | None = None,
    author: str | None = None,
    format: str | None = None,
) -> AcquiredContent:
    """A string is raw content; use Path for a filesystem input."""
    try:
        data = (
            capture.read_bytes()
            if isinstance(capture, Path)
            else capture.encode("utf-8")
            if isinstance(capture, str)
            else capture
        )
    except OSError:
        raise KeepError(
            "capture-unreadable", "Cannot read the supplied capture.", "Check the file path and permissions."
        ) from None
    kind = (format or (capture.suffix if isinstance(capture, Path) else "md")).lower().lstrip(".")
    infer_source = source is None
    source = source or (capture.resolve().as_uri() if isinstance(capture, Path) else "capture:content")
    embedded: list[tuple[list[str], bytes, str]] = []
    if kind in ("mhtml", "mht"):
        message = BytesParser(policy=policy.default).parsebytes(data)
        html = None
        for part in message.walk():
            part_type = part.get_content_type()
            payload = part.get_payload(decode=True)
            if not isinstance(payload, bytes):
                continue
            location = str(part.get("Content-Location", ""))
            if part_type == "text/html" and html is None:
                html = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
                if infer_source and location:
                    source = location
            elif part_type.startswith("image/"):
                aliases = [location] if location else []
                if cid := part.get("Content-ID"):
                    aliases.append(f"cid:{str(cid).strip('<>')}")
                embedded.append((aliases, payload, part_type))
        if html is None:
            raise KeepError("capture-invalid", "MHTML contains no HTML part.", "Supply a complete MHTML capture.")
        content = extract_html(html, source, title, author)
    elif kind in ("html", "htm"):
        soup = BeautifulSoup(data.decode("utf-8", errors="replace"), "html.parser")
        if isinstance(capture, Path):
            for image in soup.find_all("img", src=True):
                original = str(image["src"])
                relative = capture.resolve().parent / unquote(original)
                if not urlsplit(original).scheme and relative.is_file():
                    image["src"] = relative.as_uri()
        content = extract_html(str(soup), source, title, author)
    elif kind == "pdf":
        try:
            reader = PdfReader(BytesIO(data))
            body = "\n\n".join(page.extract_text() or "" for page in reader.pages)
            pdf_title = reader.metadata.title if reader.metadata else None
            pdf_author = reader.metadata.author if reader.metadata else None
        except (PyPdfError, ValueError, OSError):
            raise KeepError("capture-invalid", "The PDF could not be read.", "Supply a valid unlocked PDF.") from None
        if not body.strip():
            raise KeepError(
                "capture-empty", "The PDF contains no extractable text.", "Supply an OCR text or Markdown capture."
            )
        content = AcquiredContent(
            body, title or pdf_title or fallback_title(source), source, "capture", "pdf", author or pdf_author
        )
    elif kind in ("md", "markdown", "txt"):
        body = data.decode("utf-8", errors="replace")
        heading = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        content = AcquiredContent(
            body, title or (heading[1] if heading else fallback_title(source)), source, "capture", "note", author
        )
    else:
        raise KeepError(
            "capture-format-unsupported",
            f"Unsupported capture format '{kind}'.",
            "Use HTML, MHTML, PDF, Markdown or text.",
        )
    if not content.body.strip():
        raise KeepError("capture-empty", "The capture is empty.", "Supply a complete capture.")
    for index, (aliases, payload, content_type) in enumerate(embedded, start=1):
        urls = [urljoin(source, alias) for alias in aliases]
        url = urls[0] if urls else f"capture:embedded-{index}"
        try:
            asset = image_asset(payload, url, index, content_type)
            if asset is None:
                for alias in urls:
                    content.body = re.sub(r"!\[[^\]]*\]\(" + re.escape(alias) + r"\)", "", content.body)
                continue
            record, image = asset
            content.assets[record.local_path] = image
            if record.local_path not in {each.local_path for each in content.asset_records}:
                content.asset_records.append(record)
            for alias in urls:
                content.body = content.body.replace(f"]({alias})", f"]({record.local_path})")
        except (UnidentifiedImageError, ValueError, OSError):
            content.asset_records.append(
                AssetRecord(
                    local_path="", original_url=url, status="failed", error="Embedded image could not be decoded."
                )
            )
    content.transport = "capture"
    async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
        return await localize_images(content, client, capture.resolve().parent if isinstance(capture, Path) else None)
