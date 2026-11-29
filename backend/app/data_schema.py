"""Relational schema shared by the local and PostgreSQL deployments."""

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
)

metadata = MetaData()


def identifier(name="id", **kwargs):
    return Column(name, String(36), **kwargs)


def owner():
    return Column("owner_id", String(128), nullable=False, index=True)


def relation(name, table, nullable=False, ondelete=None):
    return Column(
        name,
        String(36),
        ForeignKey(f"{table}.id", ondelete=ondelete),
        nullable=nullable,
        index=True,
    )


books = Table(
    "books",
    metadata,
    identifier(primary_key=True),
    owner(),
    Column("title", String(500), nullable=False),
    Column("author", String(500)),
    Column("identity_key", String(64), nullable=False),
    UniqueConstraint("owner_id", "identity_key", name="book_owner_identity"),
)

source_books = Table(
    "source_books",
    metadata,
    owner(),
    Column("provider", String(64), nullable=False),
    Column("source_id", String(512), nullable=False),
    relation("book_id", "books"),
    UniqueConstraint("owner_id", "provider", "source_id", name="book_source_identity"),
)

editions = Table(
    "editions",
    metadata,
    identifier(primary_key=True),
    owner(),
    relation("book_id", "books"),
    Column("filename", String(255), nullable=False),
    Column("format", String(12), nullable=False),
    Column("hash", String(64), nullable=False),
    Column("parser_version", String(16), nullable=False),
    Column("source_blob", LargeBinary, nullable=False),
    UniqueConstraint("owner_id", "hash", "parser_version", name="edition_file_version"),
)

passages = Table(
    "passages",
    metadata,
    identifier(primary_key=True),
    owner(),
    relation("book_id", "books"),
    relation("edition_id", "editions"),
    Column("chapter", Text, nullable=False),
    Column("ordinal", Integer, nullable=False),
    Column("text", Text, nullable=False),
    UniqueConstraint("edition_id", "ordinal", name="passage_edition_ordinal"),
)

topics = Table(
    "topics",
    metadata,
    identifier(primary_key=True),
    owner(),
    Column("title", String(500), nullable=False),
    Column("created_at", String(40), nullable=False),
)

annotations = Table(
    "annotations",
    metadata,
    identifier(primary_key=True),
    owner(),
    Column("kind", String(16), nullable=False),
    Column("text", Text, nullable=False),
    Column("source_text", Text),
    Column("source_note", Text),
    Column("local_edit", Text),
    relation("book_id", "books", nullable=True),
    relation("edition_id", "editions", nullable=True),
    relation("passage_id", "passages", nullable=True),
    Column("start", Integer),
    Column("end", Integer),
    Column("segments", JSON, nullable=False),
    Column("alignment_status", String(32), nullable=False),
    Column("provider", String(64), nullable=False),
    Column("source_id", String(512)),
    Column("source_metadata", JSON),
    Column("source_hash", String(64)),
    Column("excluded", Boolean, nullable=False),
    Column("deleted", Boolean, nullable=False),
    Column("version", Integer, nullable=False),
    relation("topic_id", "topics", nullable=True),
    Column("created_at", String(40), nullable=False),
    Column("updated_at", String(40), nullable=False),
    UniqueConstraint(
        "owner_id", "provider", "kind", "source_id", name="annotation_source_identity"
    ),
)

annotation_revisions = Table(
    "annotation_revisions",
    metadata,
    owner(),
    relation("annotation_id", "annotations", ondelete="CASCADE"),
    Column("version", Integer, nullable=False),
    Column("source_text", Text, nullable=False),
    Column("source_note", Text),
    Column("source_metadata", JSON),
    UniqueConstraint("annotation_id", "version", name="annotation_revision_identity"),
)

topic_annotations = Table(
    "topic_annotations",
    metadata,
    owner(),
    relation("topic_id", "topics", ondelete="CASCADE"),
    relation("annotation_id", "annotations", ondelete="CASCADE"),
    UniqueConstraint("topic_id", "annotation_id", name="topic_annotation_identity"),
)

tombstones = Table(
    "source_tombstones",
    metadata,
    owner(),
    Column("provider", String(64), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("source_id", String(512), nullable=False),
    UniqueConstraint(
        "owner_id", "provider", "kind", "source_id", name="tombstone_source_identity"
    ),
)

receipts = Table(
    "action_receipts",
    metadata,
    owner(),
    Column("operation_id", String(160), nullable=False),
    identifier("annotation_id", nullable=False),
    Column("request_hash", String(64), nullable=False),
    UniqueConstraint("owner_id", "operation_id", name="receipt_operation_identity"),
)

search_terms = Table(
    "search_terms",
    metadata,
    owner(),
    Column("kind", String(16), nullable=False),
    identifier("document_id", nullable=False),
    Column("term", String(128), nullable=False),
    Column("frequency", Integer, nullable=False),
    UniqueConstraint(
        "owner_id", "kind", "document_id", "term", name="search_term_identity"
    ),
    Index("ix_search_terms_owner_term", "owner_id", "term"),
    Index("ix_search_terms_document", "document_id"),
)

search_embeddings = Table(
    "search_embeddings",
    metadata,
    owner(),
    Column("kind", String(16), nullable=False),
    identifier("document_id", nullable=False),
    Column("embedding_version", String(100), nullable=False),
    Column("source_version", String(100), nullable=False),
    Column("embedding", JSON().with_variant(Vector(), "postgresql"), nullable=False),
    UniqueConstraint(
        "owner_id",
        "kind",
        "document_id",
        "embedding_version",
        name="search_embedding_identity",
    ),
    Index("ix_search_embeddings_document", "document_id"),
)
