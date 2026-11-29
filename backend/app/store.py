"""Owner-scoped transactions for books, annotations, and topics."""

import hashlib
import json
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import PurePosixPath
from uuid import uuid4

from sqlalchemy import create_engine, delete, event, insert, select, update
from sqlalchemy import text as sql
from sqlalchemy.pool import StaticPool

from .data_schema import (
    annotation_revisions,
    annotations,
    books,
    editions,
    metadata,
    passages,
    receipts,
    source_books,
    tombstones,
    topic_annotations,
    topics,
)
from .ingestion import PARSER_VERSION, locate, parse_book
from .retrieval import Retrieval


class DataError(ValueError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


def _id() -> str:
    return str(uuid4())


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _request_hash(value) -> str:
    return _digest(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    )


def _owned(table, owner_id: str, row_id: str):
    return (table.c.owner_id == owner_id) & (table.c.id == row_id)


def _require(conn, table, owner_id: str, row_id: str, label: str):
    row = (
        conn.execute(select(table).where(_owned(table, owner_id, row_id)))
        .mappings()
        .first()
    )
    if row is None:
        raise DataError(404, f"{label} not found")
    return dict(row)


def _bounded_text(
    value: str | None, maximum: int, label: str, *, optional: bool = False
):
    if value is None and optional:
        return value
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
        or "\x00" in value
    ):
        raise DataError(422, f"{label} must contain 1 to {maximum} characters")
    return value


def _annotation(row):
    return {
        key: value
        for key, value in row.items()
        if key not in {"owner_id", "source_hash"}
    }


def _recorded_at(row):
    timestamp = (row["source_metadata"] or {}).get("createTime")
    try:
        if isinstance(timestamp, str) and timestamp.isdecimal():
            timestamp = int(timestamp)
        if type(timestamp) in (int, float) and timestamp > 0:
            if timestamp >= 100_000_000_000:
                timestamp /= 1000
            return datetime.fromtimestamp(timestamp, UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        pass
    return row["created_at"]


def _public_topic(row):
    return {key: value for key, value in row.items() if key != "owner_id"}


class DataStore(Retrieval):
    def __init__(
        self,
        database_url: str,
        *,
        embedding: Callable | None = None,
        embedding_version: str | None = None,
    ):
        if database_url.startswith("postgresql://"):
            database_url = database_url.replace(
                "postgresql://", "postgresql+psycopg://", 1
            )
        options = {"pool_pre_ping": True}
        if database_url in {"sqlite://", "sqlite:///:memory:"}:
            options["poolclass"] = StaticPool
            options["connect_args"] = {"check_same_thread": False}
        self.engine = create_engine(database_url, **options)
        self.embedding = embedding
        self.embedding_version = embedding_version
        self.on_annotation_change: Callable | None = None
        self.on_topic_delete: Callable | None = None
        if self.engine.dialect.name == "sqlite":

            @event.listens_for(self.engine, "connect")
            def sqlite_pragmas(dbapi_connection, _record):
                dbapi_connection.execute("PRAGMA foreign_keys = ON")
                dbapi_connection.execute("PRAGMA busy_timeout = 10000")
                dbapi_connection.execute("PRAGMA secure_delete = ON")

    def initialize(self):
        with self.engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                conn.execute(sql("SELECT pg_advisory_xact_lock(849527194211)"))
                conn.execute(sql("CREATE EXTENSION IF NOT EXISTS vector"))
            metadata.create_all(conn)

    def close(self):
        self.engine.dispose()

    @contextmanager
    def _write(self, owner_id: str):
        with self.engine.begin() as conn:
            if conn.dialect.name == "sqlite":
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            if conn.dialect.name == "postgresql":
                lock = int.from_bytes(
                    hashlib.sha256(owner_id.encode()).digest()[:8], "big", signed=True
                )
                conn.execute(sql("SELECT pg_advisory_xact_lock(:lock)"), {"lock": lock})
            yield conn

    @staticmethod
    def _book_views(conn, owner_id, rows):
        rows = list(rows)
        if not rows:
            return []
        edition_rows = conn.execute(
            select(
                editions.c.id,
                editions.c.book_id,
                editions.c.format,
                editions.c.filename,
                editions.c.hash,
                editions.c.parser_version,
            )
            .where(
                editions.c.owner_id == owner_id,
                editions.c.book_id.in_([r["id"] for r in rows]),
            )
            .order_by(editions.c.filename, editions.c.id)
        ).mappings()
        per_book = {}
        for row in edition_rows:
            per_book.setdefault(row["book_id"], []).append(
                {k: v for k, v in row.items() if k != "book_id"}
            )
        return [
            {
                "id": row["id"],
                "title": row["title"],
                "author": row["author"],
                "editions": per_book.get(row["id"], []),
            }
            for row in rows
        ]

    def list_books(self, owner_id: str):
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(books)
                .where(books.c.owner_id == owner_id)
                .order_by(books.c.title, books.c.id)
            ).mappings()
            return self._book_views(conn, owner_id, rows)

    @staticmethod
    def _book_by_name(conn, owner_id, title, author):
        identity_key = _request_hash(
            [title.strip().casefold(), (author or "").strip().casefold()]
        )
        book = (
            conn.execute(
                select(books).where(
                    books.c.owner_id == owner_id, books.c.identity_key == identity_key
                )
            )
            .mappings()
            .first()
        )
        if book:
            return dict(book)
        book = {
            "id": _id(),
            "owner_id": owner_id,
            "title": title,
            "author": author,
            "identity_key": identity_key,
        }
        conn.execute(insert(books), book)
        return book

    def ensure_source_book(self, owner_id, provider, source_id, title, author=None):
        _bounded_text(provider, 64, "Provider")
        source_id = _bounded_text(str(source_id), 512, "Source ID")
        title = _bounded_text(title, 500, "Title")
        author = _bounded_text(author or None, 500, "Author", optional=True)
        with self._write(owner_id) as conn:
            existing = conn.execute(
                select(source_books.c.book_id).where(
                    source_books.c.owner_id == owner_id,
                    source_books.c.provider == provider,
                    source_books.c.source_id == source_id,
                )
            ).scalar()
            if existing:
                book = _require(conn, books, owner_id, existing, "Book")
            else:
                book = self._book_by_name(conn, owner_id, title, author)
                conn.execute(
                    insert(source_books).values(
                        owner_id=owner_id,
                        provider=provider,
                        source_id=source_id,
                        book_id=book["id"],
                    )
                )
            return self._book_views(conn, owner_id, [book])[0]

    def import_book(
        self,
        owner_id: str,
        filename: str,
        data: bytes,
        title: str | None = None,
        author: str | None = None,
    ):
        filename = _bounded_text(
            PurePosixPath(filename.replace("\\", "/")).name, 255, "Filename"
        )
        digest = _digest(data)
        try:
            parsed = parse_book(data, filename)
        except ValueError as exc:
            raise DataError(422, str(exc)) from exc
        title = _bounded_text(title or parsed.title, 500, "Title")
        author = _bounded_text(author or parsed.author, 500, "Author", optional=True)
        with self._write(owner_id) as conn:
            existing = conn.execute(
                select(editions.c.book_id).where(
                    editions.c.owner_id == owner_id,
                    editions.c.hash == digest,
                    editions.c.parser_version == PARSER_VERSION,
                )
            ).scalar()
            if existing:
                book = _require(conn, books, owner_id, existing, "Book")
                return self._book_views(conn, owner_id, [book])[0]
            book = self._book_by_name(conn, owner_id, title, author)
            edition_id = _id()
            conn.execute(
                insert(editions).values(
                    id=edition_id,
                    owner_id=owner_id,
                    book_id=book["id"],
                    filename=filename,
                    format=parsed.format,
                    hash=digest,
                    parser_version=PARSER_VERSION,
                    source_blob=data,
                )
            )
            rows = [
                {
                    "id": _id(),
                    "owner_id": owner_id,
                    "book_id": book["id"],
                    "edition_id": edition_id,
                    "chapter": passage.chapter,
                    "ordinal": ordinal,
                    "text": passage.text,
                }
                for ordinal, passage in enumerate(parsed.passages)
            ]
            conn.execute(insert(passages), rows)
            for row in rows:
                self._reindex(conn, owner_id, "passage", row["id"], row["text"])
            return self._book_views(conn, owner_id, [book])[0]

    def list_passages(self, owner_id: str, book_id: str, edition_id: str | None = None):
        with self.engine.connect() as conn:
            _require(conn, books, owner_id, book_id, "Book")
            where = [passages.c.owner_id == owner_id, passages.c.book_id == book_id]
            if edition_id:
                edition = _require(conn, editions, owner_id, edition_id, "Edition")
                if edition["book_id"] != book_id:
                    raise DataError(404, "Edition not found")
                where.append(passages.c.edition_id == edition_id)
            rows = conn.execute(
                select(passages)
                .where(*where)
                .order_by(passages.c.edition_id, passages.c.ordinal)
            ).mappings()
            return [
                {key: value for key, value in row.items() if key != "owner_id"}
                for row in rows
            ]

    @staticmethod
    def _anchor(conn, owner_id, provider, record):
        book_id, edition_id = record.get("book_id"), record.get("edition_id")
        if book_id:
            _require(conn, books, owner_id, book_id, "Book")
        if edition_id:
            edition = _require(conn, editions, owner_id, edition_id, "Edition")
            if book_id and edition["book_id"] != book_id:
                raise DataError(422, "Edition does not belong to the book")
            book_id = edition["book_id"]
        if not edition_id and book_id and provider in {"fixture", "manual"}:
            edition_ids = list(
                conn.execute(
                    select(editions.c.id).where(
                        editions.c.owner_id == owner_id,
                        editions.c.book_id == book_id,
                    )
                ).scalars()
            )
            if len(edition_ids) == 1:
                edition_id = edition_ids[0]
            elif len(edition_ids) > 1:
                return book_id, None, "ambiguous", []
        if not edition_id or record["kind"] != "highlight":
            return book_id, edition_id, "unlocated", []
        rows = list(
            conn.execute(
                select(passages)
                .where(
                    passages.c.owner_id == owner_id,
                    passages.c.edition_id == edition_id,
                )
                .order_by(passages.c.ordinal)
            ).mappings()
        )
        status, segments = locate(record["text"], rows, record.get("chapter"))
        return book_id, edition_id, status, segments

    def import_annotations(self, owner_id: str, provider: str, records: list[dict]):
        _bounded_text(provider, 64, "Provider")
        if provider == "local":
            raise DataError(
                422, "The local provider is reserved for user-created content"
            )
        result = {
            "created": 0,
            "updated": 0,
            "unchanged": 0,
            "skipped": 0,
            "records": [],
        }
        with self._write(owner_id) as conn:
            for record in records:
                source_id = _bounded_text(record.get("source_id"), 512, "Source ID")
                source_text = _bounded_text(
                    record.get("text"), 12000, "Annotation text"
                )
                kind = record.get("kind", "highlight")
                if kind not in {"highlight", "note"}:
                    raise DataError(422, "Invalid annotation kind")
                source_note = _bounded_text(
                    record.get("note") or None, 12000, "Source note", optional=True
                )
                source_metadata = record.get("source_metadata")
                if (
                    source_metadata is not None
                    and len(json.dumps(source_metadata, ensure_ascii=False)) > 10000
                ):
                    raise DataError(422, "Source metadata exceeds size limit")
                source_key = [
                    tombstones.c.owner_id == owner_id,
                    tombstones.c.provider == provider,
                    tombstones.c.kind == kind,
                    tombstones.c.source_id == source_id,
                ]
                if conn.execute(
                    select(tombstones.c.source_id).where(*source_key)
                ).first():
                    result["skipped"] += 1
                    continue
                existing = (
                    conn.execute(
                        select(annotations).where(
                            annotations.c.owner_id == owner_id,
                            annotations.c.provider == provider,
                            annotations.c.kind == kind,
                            annotations.c.source_id == source_id,
                        )
                    )
                    .mappings()
                    .first()
                )
                source_hash = _request_hash(
                    [
                        source_text,
                        source_note,
                        source_metadata,
                        record.get("book_id"),
                        record.get("edition_id"),
                        record.get("chapter"),
                    ]
                )
                book_id, edition_id, status, segments = self._anchor(
                    conn, owner_id, provider, {**record, "kind": kind}
                )
                first = segments[0] if segments else {}
                if (
                    existing
                    and existing["source_hash"] == source_hash
                    and existing["segments"] == segments
                    and existing["edition_id"] == edition_id
                    and existing["alignment_status"] == status
                ):
                    result["unchanged"] += 1
                    result["records"].append(_annotation(existing))
                    continue
                now = _now()
                values = {
                    "owner_id": owner_id,
                    "kind": kind,
                    "source_text": source_text,
                    "source_note": source_note,
                    "provider": provider,
                    "source_id": source_id,
                    "source_metadata": source_metadata,
                    "source_hash": source_hash,
                    "book_id": book_id,
                    "edition_id": edition_id,
                    "passage_id": first.get("passage_id"),
                    "start": first.get("start"),
                    "end": first.get("end"),
                    "segments": segments,
                    "alignment_status": status,
                    "updated_at": now,
                }
                if existing:
                    row = dict(existing)
                    row.update(
                        values,
                        text=existing["local_edit"] or source_text,
                        version=existing["version"] + 1,
                    )
                    conn.execute(
                        update(annotations)
                        .where(_owned(annotations, owner_id, row["id"]))
                        .values(**row)
                    )
                    self._notify(conn, owner_id, row["id"])
                    result["updated"] += 1
                else:
                    row = dict(
                        values,
                        id=_id(),
                        text=source_text,
                        version=1,
                        excluded=False,
                        deleted=False,
                        topic_id=None,
                        local_edit=None,
                        created_at=now,
                    )
                    conn.execute(insert(annotations), row)
                    result["created"] += 1
                conn.execute(
                    insert(annotation_revisions).values(
                        owner_id=owner_id,
                        annotation_id=row["id"],
                        version=row["version"],
                        source_text=source_text,
                        source_note=source_note,
                        source_metadata=source_metadata,
                    )
                )
                self._index_annotation(conn, owner_id, row)
                result["records"].append(_annotation(row))
        return result

    def list_annotations(
        self,
        owner_id,
        q: str | None = None,
        book_id: str | None = None,
        trash: bool = False,
        order: str = "desc",
    ):
        with self.engine.connect() as conn:
            where = [
                annotations.c.owner_id == owner_id,
                annotations.c.deleted.is_(trash),
            ]
            if book_id:
                where.append(annotations.c.book_id == book_id)
            if q and q.strip():
                where.append(
                    annotations.c.text.icontains(q.strip(), autoescape=True)
                    | annotations.c.source_note.icontains(q.strip(), autoescape=True)
                )
            source = annotations.outerjoin(passages, (passages.c.id == annotations.c.passage_id)
                                           & (passages.c.owner_id == annotations.c.owner_id))
            rows = conn.execute(
                select(annotations, passages.c.text.label("passage_text")).select_from(source).where(*where)
            ).mappings()
            result = []
            for row in rows:
                item = _annotation({key: value for key, value in row.items() if key != "passage_text"})
                item["recorded_at"] = _recorded_at(row)
                if row["kind"] == "note":
                    abstract = (row["source_metadata"] or {}).get("abstract")
                    quote = abstract if isinstance(abstract, str) and abstract.strip() else None
                    if quote is None and row["passage_text"]:
                        quote = row["passage_text"][row["start"]:row["end"]]
                    item["original_text"] = quote or None
                result.append(item)
            return sorted(result, key=lambda item: (item["recorded_at"], item["id"]), reverse=order == "desc")

    def create_annotation(
        self,
        owner_id,
        *,
        kind,
        operation_id,
        text=None,
        passage_id=None,
        start=None,
        end=None,
        topic_id=None,
    ):
        if kind not in {"highlight", "note"}:
            raise DataError(422, "Invalid annotation kind")
        _bounded_text(operation_id, 160, "Operation ID")
        request_hash = _request_hash([kind, text, passage_id, start, end, topic_id])
        with self._write(owner_id) as conn:
            existing = (
                conn.execute(
                    select(receipts).where(
                        receipts.c.owner_id == owner_id,
                        receipts.c.operation_id == operation_id,
                    )
                )
                .mappings()
                .first()
            )
            if existing:
                if existing["request_hash"] != request_hash:
                    raise DataError(409, "Operation ID already has a different payload")
                old = _require(
                    conn,
                    annotations,
                    owner_id,
                    existing["annotation_id"],
                    "Saved annotation",
                )
                return {
                    **_annotation(old),
                    "operation_id": operation_id,
                    "replayed": True,
                }
            if topic_id:
                _require(conn, topics, owner_id, topic_id, "Topic")
            source = (
                _require(conn, passages, owner_id, passage_id, "Passage")
                if passage_id
                else None
            )
            segments = []
            if kind == "highlight":
                if (
                    source is None
                    or not isinstance(start, int)
                    or not isinstance(end, int)
                    or not 0 <= start < end <= len(source["text"])
                ):
                    raise DataError(
                        422, "Select a valid excerpt from the source passage"
                    )
                text = source["text"][start:end]
                segments = [{"passage_id": passage_id, "start": start, "end": end}]
            elif start is not None or end is not None:
                raise DataError(422, "Offsets apply only to highlights")
            _bounded_text(text, 12000, "Annotation text")
            now = _now()
            row = {
                "id": _id(),
                "owner_id": owner_id,
                "kind": kind,
                "text": text,
                "provider": "local",
                "segments": segments,
                "book_id": source["book_id"] if source else None,
                "edition_id": source["edition_id"] if source else None,
                "passage_id": passage_id,
                "start": start,
                "end": end,
                "alignment_status": "exact" if segments else "unlocated",
                "excluded": False,
                "deleted": False,
                "version": 1,
                "topic_id": topic_id,
                "created_at": now,
                "updated_at": now,
            }
            conn.execute(insert(annotations), row)
            if topic_id:
                conn.execute(
                    insert(topic_annotations).values(
                        owner_id=owner_id, topic_id=topic_id, annotation_id=row["id"]
                    )
                )
            conn.execute(
                insert(receipts).values(
                    owner_id=owner_id,
                    operation_id=operation_id,
                    annotation_id=row["id"],
                    request_hash=request_hash,
                )
            )
            self._index_annotation(conn, owner_id, row)
            saved = _require(conn, annotations, owner_id, row["id"], "Annotation")
            return {
                **_annotation(saved),
                "operation_id": operation_id,
                "replayed": False,
            }

    def save_note(self, owner_id, text, topic_id, operation_id):
        return self.create_annotation(
            owner_id,
            kind="note",
            text=text,
            topic_id=topic_id,
            operation_id=operation_id,
        )

    def _notify(self, conn, owner_id, annotation_id):
        if self.on_annotation_change:
            self.on_annotation_change(conn, owner_id, annotation_id)

    def change_annotation(
        self,
        owner_id,
        annotation_id,
        *,
        excluded=None,
        text=None,
        expected_version=None,
        deleted=None,
    ):
        with self._write(owner_id) as conn:
            row = _require(conn, annotations, owner_id, annotation_id, "Annotation")
            if expected_version is not None and row["version"] != expected_version:
                raise DataError(409, "Annotation has changed")
            values = {}
            if text is not None and text != row["text"]:
                values.update(
                    text=_bounded_text(text, 12000, "Annotation text"), local_edit=text
                )
            if excluded is not None and excluded != row["excluded"]:
                values["excluded"] = excluded
            if deleted is not None and deleted != row["deleted"]:
                values["deleted"] = deleted
            if values:
                values.update(version=row["version"] + 1, updated_at=_now())
                conn.execute(
                    update(annotations)
                    .where(_owned(annotations, owner_id, annotation_id))
                    .values(**values)
                )
                row.update(values)
                self._notify(conn, owner_id, annotation_id)
                self._index_annotation(conn, owner_id, row)
            return _annotation(row)

    def delete_annotation(self, owner_id, annotation_id, permanent=False):
        if not permanent:
            return self.change_annotation(owner_id, annotation_id, deleted=True)
        with self._write(owner_id) as conn:
            row = _require(conn, annotations, owner_id, annotation_id, "Annotation")
            self._remember_deletion(conn, owner_id, row["provider"], row["kind"], row["source_id"] or annotation_id)
            self._purge_annotation(conn, owner_id, annotation_id)
            return {"id": annotation_id, "deleted": True, "permanent": True}

    @staticmethod
    def _remember_deletion(conn, owner_id, provider, kind, source_id):
        key = [tombstones.c.owner_id == owner_id, tombstones.c.provider == provider,
               tombstones.c.kind == kind, tombstones.c.source_id == source_id]
        if not conn.execute(select(tombstones.c.source_id).where(*key)).first():
            conn.execute(insert(tombstones).values(owner_id=owner_id, provider=provider, kind=kind, source_id=source_id))

    def _purge_annotation(self, conn, owner_id, annotation_id):
        self._notify(conn, owner_id, annotation_id)
        self._reindex(conn, owner_id, "annotation", annotation_id, None)
        conn.execute(delete(annotations).where(_owned(annotations, owner_id, annotation_id)))

    def apply_tombstones(self, owner_id, markers):
        """Apply the current deletion markers before serving a restored snapshot."""
        with self._write(owner_id) as conn:
            for provider, kind, source_id in markers:
                self._remember_deletion(conn, owner_id, provider, kind, source_id)
                if provider == "local" and kind == "topic":
                    self._delete_topic(conn, owner_id, source_id)
                    continue
                match = annotations.c.id if provider == "local" else annotations.c.source_id
                matching_ids = list(conn.execute(select(annotations.c.id).where(
                    annotations.c.owner_id == owner_id, annotations.c.provider == provider,
                    annotations.c.kind == kind, match == source_id,
                )).scalars())
                for annotation_id in matching_ids:
                    self._purge_annotation(conn, owner_id, annotation_id)

    def create_topic(self, owner_id, title):
        title = _bounded_text(title, 500, "Topic title").strip()
        row = {"id": _id(), "owner_id": owner_id, "title": title, "created_at": _now()}
        with self._write(owner_id) as conn:
            conn.execute(insert(topics), row)
        return _public_topic(row)

    def delete_topic(self, owner_id, topic_id):
        with self._write(owner_id) as conn:
            self.require_topic(conn, owner_id, topic_id)
            self._remember_deletion(conn, owner_id, "local", "topic", topic_id)
            self._delete_topic(conn, owner_id, topic_id)

    @staticmethod
    def require_topic(conn, owner_id, topic_id):
        _require(conn, topics, owner_id, topic_id, "Topic")

    def _delete_topic(self, conn, owner_id, topic_id):
        if self.on_topic_delete:
            self.on_topic_delete(conn, owner_id, topic_id)
        local = conn.execute(select(annotations).where(
            annotations.c.owner_id == owner_id, annotations.c.topic_id == topic_id,
            annotations.c.provider == "local",
        )).mappings().all()
        for row in local:
            shared = conn.execute(select(topic_annotations.c.topic_id).where(
                topic_annotations.c.owner_id == owner_id,
                topic_annotations.c.annotation_id == row["id"],
                topic_annotations.c.topic_id != topic_id,
            )).first()
            if not shared:
                self._remember_deletion(conn, owner_id, "local", row["kind"], row["id"])
                self._purge_annotation(conn, owner_id, row["id"])
        conn.execute(update(annotations).where(
            annotations.c.owner_id == owner_id, annotations.c.topic_id == topic_id,
        ).values(topic_id=None))
        conn.execute(delete(topics).where(_owned(topics, owner_id, topic_id)))

    def list_topics(self, owner_id):
        with self.engine.connect() as conn:
            return [
                _public_topic(row)
                for row in conn.execute(
                    select(topics)
                    .where(topics.c.owner_id == owner_id)
                    .order_by(topics.c.created_at.desc(), topics.c.id)
                ).mappings()
            ]

    def get_topic(self, owner_id, topic_id):
        with self.engine.connect() as conn:
            row = _public_topic(_require(conn, topics, owner_id, topic_id, "Topic"))
            linked = annotations.join(
                topic_annotations, topic_annotations.c.annotation_id == annotations.c.id
            )
            rows = conn.execute(
                select(annotations)
                .select_from(linked)
                .where(
                    topic_annotations.c.owner_id == owner_id,
                    topic_annotations.c.topic_id == topic_id,
                    annotations.c.owner_id == owner_id,
                    annotations.c.deleted.is_(False),
                    annotations.c.excluded.is_(False),
                )
                .order_by(annotations.c.created_at, annotations.c.id)
                .limit(50)
            ).mappings()
            row["annotations"] = [_annotation(item) for item in rows]
            return row

    def link_to_topic(self, owner_id, annotation_id, topic_id):
        with self._write(owner_id) as conn:
            _require(conn, topics, owner_id, topic_id, "Topic")
            row = _require(conn, annotations, owner_id, annotation_id, "Annotation")
            if row["deleted"]:
                raise DataError(404, "Annotation not found")
            found = conn.execute(
                select(topic_annotations.c.topic_id).where(
                    topic_annotations.c.owner_id == owner_id,
                    topic_annotations.c.topic_id == topic_id,
                    topic_annotations.c.annotation_id == annotation_id,
                )
            ).first()
            if found is None:
                conn.execute(
                    insert(topic_annotations).values(
                        owner_id=owner_id,
                        annotation_id=annotation_id,
                        topic_id=topic_id,
                    )
                )
            return {"annotation_id": annotation_id, "topic_id": topic_id}

    def export(self, owner_id):
        with self.engine.connect() as conn:

            def read(table):
                return [
                    {k: v for k, v in row.items() if k != "owner_id"}
                    for row in conn.execute(
                        select(table).where(table.c.owner_id == owner_id)
                    ).mappings()
                ]

            book_rows = conn.execute(
                select(books).where(books.c.owner_id == owner_id)
            ).mappings()
            return {
                "format_version": 1,
                "books": self._book_views(conn, owner_id, book_rows),
                "passages": read(passages),
                "annotations": [_annotation(a) for a in read(annotations)],
                "annotation_revisions": read(annotation_revisions),
                "topics": read(topics),
                "topic_annotations": read(topic_annotations),
                "source_tombstones": read(tombstones),
            }
