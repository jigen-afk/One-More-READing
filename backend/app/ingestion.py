"""Parse local books and map normalized excerpts to source character ranges."""

import posixpath
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from io import BytesIO
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from bs4 import BeautifulSoup

MAX_UPLOAD_BYTES = 12 * 1024 * 1024
MAX_EXPANDED_BYTES = 48 * 1024 * 1024
MAX_TEXT_BYTES = 12 * 1024 * 1024
MAX_PASSAGES = 60_000
PARSER_VERSION = "1"
HEADING = re.compile(
    r"^\s*(?:第[零〇一二三四五六七八九十百千万\d]+[章节卷部回]|chapter\s+\d+\b|#{1,3}\s+)\s*.*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedPassage:
    chapter: str
    text: str


@dataclass(frozen=True)
class ParsedBook:
    format: str
    title: str
    author: str | None
    passages: list[ParsedPassage]


def _split_passages(text: str):
    """Keep long selections usable without removing source characters."""
    while len(text) > 4000:
        end = max(text.rfind(mark, 1000, 4000) + 1 for mark in "。！？\n ")
        if not end:
            end = 4000
        yield text[:end]
        text = text[end:]
    if text:
        yield text


def _parse_txt(data: bytes, filename: str) -> ParsedBook:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030")
    if "\x00" in text:
        raise ValueError("TXT contains binary data")
    chapter = "正文"
    passages = []
    for block in re.split(r"(?:\r?\n[\t ]*){2,}", text.replace("\r\n", "\n")):
        block = block.strip()
        if not block:
            continue
        heading, divider, rest = block.partition("\n")
        if HEADING.fullmatch(heading):
            chapter = heading.strip().lstrip("#").strip()
            block = rest.strip() if divider else ""
        passages.extend(ParsedPassage(chapter, part) for part in _split_passages(block))
    return ParsedBook("txt", PurePosixPath(filename).stem, None, passages)


def _archive_path(name: str) -> str:
    parts = PurePosixPath(name).parts
    if (
        not parts
        or name.startswith("/")
        or "\\" in name
        or ":" in name
        or ".." in parts
    ):
        raise ValueError("Unsupported path in EPUB")
    return posixpath.normpath(name)


def _resolve_href(package_path: str, href: str) -> str:
    url = urlsplit(href)
    if url.scheme or url.netloc or not url.path:
        raise ValueError("EPUB spine must reference an internal resource")
    pathname = unquote(url.path)
    if pathname.startswith("/") or "\\" in pathname or ":" in pathname:
        raise ValueError("Unsupported EPUB spine path")
    return _archive_path(
        posixpath.normpath(posixpath.join(posixpath.dirname(package_path), pathname))
    )


def _xml(data: bytes):
    if re.search(
        rb"<!\s*(?:DOCTYPE|ENTITY)\b", data.replace(b"\x00", b""), re.IGNORECASE
    ):
        raise ValueError("XML declarations that define entities are unsupported")
    return ElementTree.fromstring(data)


def _parse_epub(data: bytes, filename: str) -> ParsedBook:
    with ZipFile(BytesIO(data)) as archive:
        files = {}
        total_bytes = 0
        for info in archive.infolist():
            name = _archive_path(info.filename)
            if info.is_dir():
                continue
            total_bytes += info.file_size
            if len(files) >= 4000 or total_bytes > MAX_EXPANDED_BYTES:
                raise ValueError("EPUB exceeds decompression limits")
            if name in files or info.flag_bits & 1:
                raise ValueError("EPUB has duplicate paths or encrypted resources")
            files[name] = info

        def read(path: str, max_bytes: int) -> bytes:
            info = files[path]
            if info.file_size > max_bytes:
                raise ValueError("EPUB resource exceeds size limit")
            with archive.open(info) as item:
                content = item.read(max_bytes + 1)
            if len(content) > max_bytes:
                raise ValueError("EPUB resource exceeds size limit")
            return content

        container = _xml(read("META-INF/container.xml", 256 * 1024))
        package_path = _archive_path(
            container.find(".//{*}rootfile").attrib["full-path"]
        )
        package = _xml(read(package_path, 2 * 1024 * 1024))
        title = (
            package.findtext(".//{*}metadata/{*}title") or PurePosixPath(filename).stem
        )
        author = package.findtext(".//{*}metadata/{*}creator")
        items = {
            node.attrib["id"]: node.attrib["href"]
            for node in package.findall(".//{*}manifest/{*}item")
            if node.attrib.get("media-type") in {"application/xhtml+xml", "text/html"}
        }
        passages = []
        consumed_paths = set()
        parsed_bytes = 0
        for index, ref in enumerate(package.findall(".//{*}spine/{*}itemref"), start=1):
            href = items.get(ref.attrib["idref"])
            if not href:
                continue
            path = _resolve_href(package_path, href)
            if path in consumed_paths:
                continue
            consumed_paths.add(path)
            document = read(path, 3 * 1024 * 1024)
            parsed_bytes += len(document)
            if parsed_bytes > MAX_TEXT_BYTES:
                raise ValueError("EPUB text exceeds size limit")
            soup = BeautifulSoup(document, "html.parser")
            for element in soup(
                ["script", "style", "head", "svg", "template", "noscript"]
            ):
                element.decompose()
            body = soup.body or soup
            heading = body.find(["h1", "h2", "h3"])
            chapter = heading.get_text(" ", strip=True) if heading else f"第 {index} 章"
            blocks = body.find_all(
                [
                    "p",
                    "li",
                    "blockquote",
                    "pre",
                    "h1",
                    "h2",
                    "h3",
                    "h4",
                    "div",
                    "section",
                ]
            )
            blocks = [
                block
                for block in blocks
                if not block.find(
                    [
                        "p",
                        "li",
                        "blockquote",
                        "pre",
                        "h1",
                        "h2",
                        "h3",
                        "h4",
                        "div",
                        "section",
                    ]
                )
            ]
            for block in blocks or [body]:
                text = block.get_text("", strip=False).strip()
                passages.extend(
                    ParsedPassage(chapter, part) for part in _split_passages(text)
                )
    return ParsedBook("epub", title, author, passages)


def parse_book(data: bytes, filename: str) -> ParsedBook:
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Book upload is empty or exceeds the upload limit")
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    suffix = PurePosixPath(filename).suffix.lower()
    try:
        if suffix == ".txt":
            parsed = _parse_txt(data, filename)
        elif suffix == ".epub":
            parsed = _parse_epub(data, filename)
        else:
            raise ValueError("Supported formats are EPUB and TXT")
    except (
        BadZipFile,
        KeyError,
        AttributeError,
        ElementTree.ParseError,
        UnicodeDecodeError,
        RuntimeError,
        NotImplementedError,
    ) as exc:
        raise ValueError("Cannot parse this ebook") from exc
    if not parsed.passages or len(parsed.passages) > MAX_PASSAGES:
        raise ValueError("Book is empty or has too many passages")
    return parsed


def normalize(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Return a search key and the original half-open span for every normalized character."""
    letters = []
    spans = []
    start = 0
    while start < len(text):
        end = start + 1
        while end < len(text) and unicodedata.category(text[end]).startswith("M"):
            end += 1
        normalized = unicodedata.normalize("NFKC", text[start:end]).casefold()
        for char in normalized:
            if not (char.isspace() or unicodedata.category(char).startswith("P")):
                letters.append(char)
                spans.append((start, end))
        start = end
    return "".join(letters), spans


def locate(
    text: str, passages: list[dict], chapter: str | None = None
) -> tuple[str, list[dict]]:
    if chapter:
        chapter_key, _ = normalize(chapter)
        passages = [p for p in passages if normalize(p["chapter"])[0] == chapter_key]
    if not passages:
        return "unlocated", []

    def matches(needle: str, normalized: bool) -> list[list[dict]]:
        found = []
        for index, passage in enumerate(passages):
            rows = [passage]
            for following in passages[index + 1 : index + 4]:
                if (
                    following["chapter"] != passage["chapter"]
                    or following["ordinal"] != rows[-1]["ordinal"] + 1
                ):
                    break
                rows.append(following)
            mapped_rows = [
                normalize(row["text"])
                if normalized
                else (row["text"], [(i, i + 1) for i in range(len(row["text"]))])
                for row in rows
            ]
            joined = "".join(key for key, _ in mapped_rows)
            offset = joined.find(needle)
            first = len(mapped_rows[0][0])
            while 0 <= offset < first:
                cursor = 0
                anchor = []
                for row, (key, spans) in zip(rows, mapped_rows, strict=True):
                    start = max(0, offset - cursor)
                    end = min(len(key), offset + len(needle) - cursor)
                    if start < end:
                        anchor.append(
                            {
                                "passage_id": row["id"],
                                "start": spans[start][0],
                                "end": spans[end - 1][1],
                            }
                        )
                    cursor += len(key)
                if anchor not in found:
                    found.append(anchor)
                if len(found) > 1:
                    return found
                offset = joined.find(needle, offset + 1)
        return found

    original = text.strip()
    if not original:
        return "unlocated", []
    key, _ = normalize(original)
    # Search normalized forms even if an exact match exists to catch repeated phrases
    # with differences in whitespace, case, or punctuation.
    candidates = matches(key, True) if key else matches(original, False)
    if len(candidates) > 1:
        return "ambiguous", []
    if len(candidates) == 1:
        if key and len(key) < 3:
            raw_candidates = matches(original, False)
            return (
                ("exact", raw_candidates[0])
                if len(raw_candidates) == 1
                else ("unlocated", [])
            )
        raw_candidates = matches(original, False)
        if len(raw_candidates) == 1:
            return "exact", raw_candidates[0]
        return "normalized", candidates[0]
    if len(key) < 16:
        return "unlocated", []

    # Fuzzy matching is deliberately limited to clauses of similar length. It never
    # supplies a verified citation or silently chooses between similar candidates.
    fuzzy = []
    for passage in passages:
        for fragment in re.finditer(r"[^。！？!?\n；;]+", passage["text"]):
            candidate, _ = normalize(fragment.group())
            if not 0.9 * len(key) <= len(candidate) <= 1.1 * len(key):
                continue
            score = SequenceMatcher(a=key, b=candidate, autojunk=False).ratio()
            if score >= 0.90:
                fuzzy.append((score, passage, fragment))
    fuzzy.sort(key=lambda item: item[0], reverse=True)
    if not fuzzy or fuzzy[0][0] < 0.96:
        return "unlocated", []
    if len(fuzzy) > 1 and fuzzy[0][0] - fuzzy[1][0] < 0.06:
        return "ambiguous", []
    _, passage, fragment = fuzzy[0]
    return "fuzzy", [
        {"passage_id": passage["id"], "start": fragment.start(), "end": fragment.end()}
    ]
