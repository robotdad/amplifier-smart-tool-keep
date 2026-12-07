"""Polite direct HTTP acquisition and offline image localization."""

from dataclasses import dataclass, field
import hashlib
from io import BytesIO
import mimetypes
from pathlib import Path, PurePosixPath
import re
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit
import warnings

from bs4 import BeautifulSoup
import httpx
from PIL import Image, UnidentifiedImageError

from keep.schemas import AssetRecord, KeepError, SourceType, TransportKind

IMAGE_PATTERN = re.compile(r"!\[([^\]]*)\]\(\s*(<[^>]*>|[^\s)]+)(?:\s+[\"'][^)]*[\"'])?\s*\)")
FENCED_BLOCK = re.compile(r"^(`{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*(?:\n|$)", re.MULTILINE | re.DOTALL)


@dataclass
class AcquiredContent:
    body: str
    title: str
    source: str
    transport: TransportKind
    source_type: SourceType = "article"
    author: str | list[str] | None = None
    published: str | None = None
    assets: dict[str, bytes] = field(default_factory=dict)
    asset_records: list[AssetRecord] = field(default_factory=list)


def detect_access_wall(html: str, status_code: int, final_url: str) -> str | None:
    if status_code in (401, 403, 429):
        return f"HTTP {status_code}: access denied or rate limited"
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True).casefold()
    lower = html.casefold()
    if any(
        marker in lower
        for marker in (
            "cf-chl-",
            "challenges.cloudflare.com",
            "cf-turnstile",
            "checking your browser",
            "verify you are human",
            "just a moment...",
        )
    ):
        return "Bot challenge interstitial"
    if re.search(r"/(login|log-in|signin|sign-in)(/|$)", urlsplit(final_url).path, re.IGNORECASE):
        return "Redirected to a sign-in page"
    if soup.select_one('input[type="password"]') and not soup.find("article"):
        return "Login required"
    if any(
        marker in text
        for marker in (
            "subscribe to continue reading",
            "members-only story",
            "sign in to read",
            "subscribe to read the full",
            "purchase a subscription to continue",
        )
    ):
        return "Paywall or member-only content"
    if len(text.split()) < 150 and any(
        marker in lower
        for marker in (
            'class="paywall',
            "class='paywall",
            'id="paywall',
            "id='paywall",
            "data-paywall",
            '"isaccessibleforfree":false',
            '"isaccessibleforfree": false',
            "subscription required",
        )
    ):
        return "Truncated body with paywall markers"
    return None


def require_access(html: str, status_code: int, final_url: str) -> None:
    if reason := detect_access_wall(html, status_code, final_url):
        site = urlsplit(final_url).hostname or "<site>"
        raise KeepError(
            "access-blocked",
            f"Refusing to save incomplete content: {reason}.",
            f"Sign in with keep auth {site}, use the live browser bridge, or supply a complete "
            "caller-supplied capture with keep save --from-file <file> --source <url>.",
        )


def fallback_title(source: str) -> str:
    parts = urlsplit(source)
    return (
        unquote(PurePosixPath(parts.path).stem).replace("-", " ").replace("_", " ").strip()
        or parts.hostname
        or "Capture"
    )


def extract_html(html: str, source: str, title: str | None = None, author: str | None = None) -> AcquiredContent:
    require_access(html, 200, source)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="SOCKS support in urllib3.*")
        import trafilatura

    soup = BeautifulSoup(html, "html.parser")
    metadata = trafilatura.extract_metadata(html, default_url=source)
    og_title = soup.find("meta", property="og:title")
    heading = soup.find("h1")
    document_title = soup.find("title")
    candidates = [
        title,
        str(og_title.get("content", "")) if og_title else None,
        heading.get_text(" ", strip=True) if heading else None,
        metadata.title,
        document_title.get_text(" ", strip=True) if document_title else None,
        fallback_title(source),
    ]
    chosen_title = next(
        (value.strip() for value in candidates if value and value.strip() and value.strip().casefold() != "untitled"),
        "Capture",
    )
    author_meta = soup.find("meta", attrs={"name": "author"})
    chosen_author = author or (
        str(author_meta.get("content")) if author_meta and author_meta.get("content") else metadata.author
    )
    date_meta = soup.find("meta", property="article:published_time")
    date = str(date_meta.get("content")) if date_meta and date_meta.get("content") else metadata.date
    base_tag = soup.find("base", href=True)
    base = urljoin(source, str(base_tag["href"])) if base_tag else source
    for element in soup.find_all(["a", "img"]):
        attribute = "href" if element.name == "a" else "src"
        value = element.get(attribute) or element.get("data-src")
        if value:
            element[attribute] = urljoin(base, str(value))
    # Preserve content images (including those inside <figure> blocks or with non-HTTP
    # schemes like cid:/file:) across extraction via plain tokens restored afterward.
    image_tokens: dict[str, str] = {}
    for index, image in enumerate(soup.find_all("img", src=True)):
        original = str(image["src"]).strip()
        if not original:
            continue
        width_attr = str(image.get("width", "")).strip()
        height_attr = str(image.get("height", "")).strip()
        if width_attr == "1" and height_attr == "1":
            image.decompose()
            continue
        alt = " ".join(str(image.get("alt", "")).split()).replace("]", "\\]")
        token = f"KEEPIMAGEBLOCK{index}END"
        image_tokens[token] = f"![{alt}]({original})"
        replacement = soup.new_tag("p")
        replacement.string = token
        image.replace_with(replacement)
    # Extraction libraries often flatten preformatted text. Substitute plain tokens
    # before extraction and restore exact fenced code after boilerplate removal.
    code_blocks: dict[str, str] = {}
    for index, pre in enumerate(soup.find_all("pre")):
        token = f"KEEPCODEBLOCK{index}END"
        code = pre.get_text()
        fence = "`" * max(3, max((len(run) + 1 for run in re.findall(r"`+", code)), default=3))
        code_blocks[token] = f"{fence}\n{code.rstrip()}\n{fence}"
        replacement = soup.new_tag("p")
        replacement.string = token
        pre.replace_with(replacement)
    body = trafilatura.extract(
        str(soup),
        url=source,
        output_format="markdown",
        include_comments=False,
        include_tables=True,
        include_images=True,
        include_links=True,
        include_formatting=True,
        favor_recall=True,
    )
    if not body or not body.strip():
        raise KeepError(
            "content-empty",
            "No readable article content was found.",
            "Supply a complete HTML, MHTML, PDF or Markdown capture.",
        )
    for token, block in code_blocks.items():
        body = body.replace(token, block)
    for token, markdown_image in image_tokens.items():
        body = body.replace(token, markdown_image)
    return AcquiredContent(body, chosen_title, source, "html", author=chosen_author, published=date)


def image_asset(
    data: bytes, original_url: str, index: int, content_type: str | None = None
) -> tuple[AssetRecord, bytes] | None:
    with Image.open(BytesIO(data)) as image:
        width, height = image.size
        image_format = image.format or ""
    if width <= 1 and height <= 1:
        return None
    digest = hashlib.sha256(data).hexdigest()
    extension = {"JPEG": ".jpg", "PNG": ".png", "GIF": ".gif", "WEBP": ".webp", "AVIF": ".avif"}.get(image_format)
    extension = extension or mimetypes.guess_extension((content_type or "").split(";")[0]) or ".img"
    path = f"assets/img-{index:02d}-{digest[:12]}{extension}"
    return AssetRecord(
        local_path=path,
        original_url=original_url,
        sha256=digest,
        content_type=content_type or Image.MIME.get(image_format),
        byte_size=len(data),
        width=width,
        height=height,
    ), data


async def localize_images(
    content: AcquiredContent, client: httpx.AsyncClient, local_directory: Path | None = None
) -> AcquiredContent:
    """Localize each distinct image, preserving failed references and provenance."""
    replacements: dict[str, str | None] = {}
    fenced_ranges = [(match.start(), match.end()) for match in FENCED_BLOCK.finditer(content.body)]

    def in_code(position: int) -> bool:
        return any(start <= position < end for start, end in fenced_ranges)

    matches = [match for match in IMAGE_PATTERN.finditer(content.body) if not in_code(match.start())]
    for index, match in enumerate(matches, start=1):
        original = match[2].strip("<>")
        if original in replacements or original in content.assets:
            continue
        url = urljoin(content.source, original)
        try:
            parsed = urlsplit(url)
            relative_file = (
                local_directory / unquote(original) if local_directory and not urlsplit(original).scheme else None
            )
            if relative_file is not None and relative_file.is_file():
                data = relative_file.read_bytes()
                content_type = mimetypes.guess_type(relative_file.name)[0]
            elif parsed.scheme == "file" and local_directory is not None:
                local_file = Path(unquote(parsed.path))
                data = local_file.read_bytes()
                content_type = mimetypes.guess_type(local_file.name)[0]
            else:
                response = await client.get(url)
                response.raise_for_status()
                data = response.content
                content_type = response.headers.get("content-type")
            asset = image_asset(data, url, index, content_type)
            if asset is None:
                replacements[original] = None
                continue
            record, data = asset
            content.assets[record.local_path] = data
            content.asset_records.append(record)
            replacements[original] = record.local_path
        except (httpx.HTTPError, UnidentifiedImageError, OSError, ValueError):
            content.asset_records.append(
                AssetRecord(
                    local_path="", original_url=url, status="failed", error="Image could not be downloaded or decoded."
                )
            )
            replacements[original] = url

    def replace(match: re.Match[str]) -> str:
        if in_code(match.start()):
            return match[0]
        original = match[2].strip("<>")
        path = replacements.get(original, original)
        return f"![{match[1]}]({path})" if path is not None else ""

    content.body = IMAGE_PATTERN.sub(replace, content.body)
    return content


async def fetch_web(url: str) -> AcquiredContent:
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
            parsed = urlsplit(url)
            if not PurePosixPath(parsed.path.rstrip("/")).suffix:
                twin = urlunsplit(parsed._replace(path=parsed.path.rstrip("/") + ".md"))
                try:
                    response = await client.get(twin)
                    content_type = response.headers.get("content-type", "").casefold()
                    if (
                        response.is_success
                        and any(
                            kind in content_type for kind in ("text/markdown", "text/plain", "application/markdown")
                        )
                        and not re.search(
                            r"<(?:!doctype|html|body|head|article|main|div|p|script|meta)\b",
                            response.text,
                            re.IGNORECASE,
                        )
                        and response.text.strip()
                    ):
                        require_access(response.text, response.status_code, str(response.url))
                        heading = re.search(r"^#\s+(.+)$", response.text, re.MULTILINE)
                        content = AcquiredContent(
                            response.text, heading[1] if heading else fallback_title(url), url, "md-suffix"
                        )
                        return await localize_images(content, client)
                except httpx.HTTPError:
                    pass
            response = await client.get(url)
            require_access(response.text, response.status_code, str(response.url))
            response.raise_for_status()
            content = extract_html(response.text, str(response.url))
            content.source = url
            return await localize_images(content, client)
    except httpx.HTTPError:
        raise KeepError(
            "fetch-failed", "The source could not be fetched.", "Check the URL and network, or supply a local capture."
        ) from None
