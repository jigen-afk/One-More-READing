from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.settings import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{(tmp_path / 'reading.db').as_posix()}", owner_id="local")


@pytest.fixture
def client(settings):
    from backend.app.main import create_app
    with TestClient(create_app(settings=settings)) as session:
        yield session


@pytest.fixture
def source_text():
    return (Path(__file__).parent / "fixtures" / "reading_sample.txt").read_text(encoding="utf-8")


@pytest.fixture
def epub_bytes():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        book.writestr("OEBPS/content.opf", '<?xml version="1.0"?><package version="3.0" unique-identifier="book-id" xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="book-id">fixture-reading</dc:identifier><dc:title>犹豫的故事</dc:title><dc:language>zh</dc:language></metadata><manifest><item id="ch1" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="ch1"/></spine></package>')
        book.writestr("OEBPS/chapter.xhtml", '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>第一章</title></head><body><h1>犹豫</h1><p>林舟站在门前。🙂他把信放回口袋。</p><p>他还没有想好怎样解释昨天的沉默。</p></body></html>')
    return output.getvalue()
