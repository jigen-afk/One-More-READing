"""Initial reading workspace schema

Revision: 0001
Parent:
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    if op.get_context().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "action_receipts",
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("operation_id", sa.String(length=160), nullable=False),
        sa.Column("annotation_id", sa.String(length=36), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.UniqueConstraint(
            "owner_id", "operation_id", name="receipt_operation_identity"
        ),
    )
    op.create_index(
        op.f("ix_action_receipts_owner_id"),
        "action_receipts",
        ["owner_id"],
        unique=False,
    )
    op.create_table(
        "books",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("author", sa.String(length=500), nullable=True),
        sa.Column("identity_key", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_id", "identity_key", name="book_owner_identity"),
    )
    op.create_index(op.f("ix_books_owner_id"), "books", ["owner_id"], unique=False)
    op.create_table(
        "search_embeddings",
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("embedding_version", sa.String(length=100), nullable=False),
        sa.Column("source_version", sa.String(length=100), nullable=False),
        sa.Column(
            "embedding", sa.JSON().with_variant(Vector(), "postgresql"), nullable=False
        ),
        sa.UniqueConstraint(
            "owner_id",
            "kind",
            "document_id",
            "embedding_version",
            name="search_embedding_identity",
        ),
    )
    op.create_index(
        "ix_search_embeddings_document",
        "search_embeddings",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_search_embeddings_owner_id"),
        "search_embeddings",
        ["owner_id"],
        unique=False,
    )
    op.create_table(
        "search_terms",
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("term", sa.String(length=128), nullable=False),
        sa.Column("frequency", sa.Integer(), nullable=False),
        sa.UniqueConstraint(
            "owner_id", "kind", "document_id", "term", name="search_term_identity"
        ),
    )
    op.create_index(
        "ix_search_terms_document", "search_terms", ["document_id"], unique=False
    )
    op.create_index(
        op.f("ix_search_terms_owner_id"), "search_terms", ["owner_id"], unique=False
    )
    op.create_index(
        "ix_search_terms_owner_term", "search_terms", ["owner_id", "term"], unique=False
    )
    op.create_table(
        "source_tombstones",
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("source_id", sa.String(length=512), nullable=False),
        sa.UniqueConstraint(
            "owner_id",
            "provider",
            "kind",
            "source_id",
            name="tombstone_source_identity",
        ),
    )
    op.create_index(
        op.f("ix_source_tombstones_owner_id"),
        "source_tombstones",
        ["owner_id"],
        unique=False,
    )
    op.create_table(
        "topics",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("created_at", sa.String(length=40), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_topics_owner_id"), "topics", ["owner_id"], unique=False)
    op.create_table(
        "editions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("book_id", sa.String(length=36), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("format", sa.String(length=12), nullable=False),
        sa.Column("hash", sa.String(length=64), nullable=False),
        sa.Column("parser_version", sa.String(length=16), nullable=False),
        sa.Column("source_blob", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["book_id"],
            ["books.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "owner_id", "hash", "parser_version", name="edition_file_version"
        ),
    )
    op.create_index(op.f("ix_editions_book_id"), "editions", ["book_id"], unique=False)
    op.create_index(
        op.f("ix_editions_owner_id"), "editions", ["owner_id"], unique=False
    )
    op.create_table(
        "source_books",
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.String(length=512), nullable=False),
        sa.Column("book_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(
            ["book_id"],
            ["books.id"],
        ),
        sa.UniqueConstraint(
            "owner_id", "provider", "source_id", name="book_source_identity"
        ),
    )
    op.create_index(
        op.f("ix_source_books_book_id"), "source_books", ["book_id"], unique=False
    )
    op.create_index(
        op.f("ix_source_books_owner_id"), "source_books", ["owner_id"], unique=False
    )
    op.create_table(
        "passages",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("book_id", sa.String(length=36), nullable=False),
        sa.Column("edition_id", sa.String(length=36), nullable=False),
        sa.Column("chapter", sa.Text(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["book_id"],
            ["books.id"],
        ),
        sa.ForeignKeyConstraint(
            ["edition_id"],
            ["editions.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("edition_id", "ordinal", name="passage_edition_ordinal"),
    )
    op.create_index(op.f("ix_passages_book_id"), "passages", ["book_id"], unique=False)
    op.create_index(
        op.f("ix_passages_edition_id"), "passages", ["edition_id"], unique=False
    )
    op.create_index(
        op.f("ix_passages_owner_id"), "passages", ["owner_id"], unique=False
    )
    op.create_table(
        "annotations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=True),
        sa.Column("source_note", sa.Text(), nullable=True),
        sa.Column("local_edit", sa.Text(), nullable=True),
        sa.Column("book_id", sa.String(length=36), nullable=True),
        sa.Column("edition_id", sa.String(length=36), nullable=True),
        sa.Column("passage_id", sa.String(length=36), nullable=True),
        sa.Column("start", sa.Integer(), nullable=True),
        sa.Column("end", sa.Integer(), nullable=True),
        sa.Column("segments", sa.JSON(), nullable=False),
        sa.Column("alignment_status", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.String(length=512), nullable=True),
        sa.Column("source_metadata", sa.JSON(), nullable=True),
        sa.Column("source_hash", sa.String(length=64), nullable=True),
        sa.Column("excluded", sa.Boolean(), nullable=False),
        sa.Column("deleted", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("topic_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.String(length=40), nullable=False),
        sa.Column("updated_at", sa.String(length=40), nullable=False),
        sa.ForeignKeyConstraint(
            ["book_id"],
            ["books.id"],
        ),
        sa.ForeignKeyConstraint(
            ["edition_id"],
            ["editions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["passage_id"],
            ["passages.id"],
        ),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["topics.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "owner_id",
            "provider",
            "kind",
            "source_id",
            name="annotation_source_identity",
        ),
    )
    op.create_index(
        op.f("ix_annotations_book_id"), "annotations", ["book_id"], unique=False
    )
    op.create_index(
        op.f("ix_annotations_edition_id"), "annotations", ["edition_id"], unique=False
    )
    op.create_index(
        op.f("ix_annotations_owner_id"), "annotations", ["owner_id"], unique=False
    )
    op.create_index(
        op.f("ix_annotations_passage_id"), "annotations", ["passage_id"], unique=False
    )
    op.create_index(
        op.f("ix_annotations_topic_id"), "annotations", ["topic_id"], unique=False
    )
    op.create_table(
        "annotation_revisions",
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("annotation_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("source_note", sa.Text(), nullable=True),
        sa.Column("source_metadata", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(
            ["annotation_id"], ["annotations.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "annotation_id", "version", name="annotation_revision_identity"
        ),
    )
    op.create_index(
        op.f("ix_annotation_revisions_annotation_id"),
        "annotation_revisions",
        ["annotation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_annotation_revisions_owner_id"),
        "annotation_revisions",
        ["owner_id"],
        unique=False,
    )
    op.create_table(
        "topic_annotations",
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("topic_id", sa.String(length=36), nullable=False),
        sa.Column("annotation_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(
            ["annotation_id"], ["annotations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["topic_id"], ["topics.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "topic_id", "annotation_id", name="topic_annotation_identity"
        ),
    )
    op.create_index(
        op.f("ix_topic_annotations_annotation_id"),
        "topic_annotations",
        ["annotation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_topic_annotations_owner_id"),
        "topic_annotations",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_topic_annotations_topic_id"),
        "topic_annotations",
        ["topic_id"],
        unique=False,
    )
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("user_event_id", sa.String(length=128), nullable=False),
        sa.Column("active_key", sa.String(length=64), nullable=True),
        sa.Column("topic_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created", sa.String(length=40), nullable=False),
        sa.Column("lease_token", sa.String(length=32), nullable=True),
        sa.Column("lease_until", sa.Float(), nullable=True),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("continuation", sa.JSON(), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=True),
        sa.Column("clarification", sa.String(length=2000), nullable=True),
        sa.Column("trace", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("active_key"),
        sa.UniqueConstraint("owner_id", "user_event_id"),
    )
    # ### end Alembic commands ###


def downgrade():
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_table("agent_runs")
    op.drop_index(op.f("ix_topic_annotations_topic_id"), table_name="topic_annotations")
    op.drop_index(op.f("ix_topic_annotations_owner_id"), table_name="topic_annotations")
    op.drop_index(
        op.f("ix_topic_annotations_annotation_id"), table_name="topic_annotations"
    )
    op.drop_table("topic_annotations")
    op.drop_index(
        op.f("ix_annotation_revisions_owner_id"), table_name="annotation_revisions"
    )
    op.drop_index(
        op.f("ix_annotation_revisions_annotation_id"), table_name="annotation_revisions"
    )
    op.drop_table("annotation_revisions")
    op.drop_index(op.f("ix_annotations_topic_id"), table_name="annotations")
    op.drop_index(op.f("ix_annotations_passage_id"), table_name="annotations")
    op.drop_index(op.f("ix_annotations_owner_id"), table_name="annotations")
    op.drop_index(op.f("ix_annotations_edition_id"), table_name="annotations")
    op.drop_index(op.f("ix_annotations_book_id"), table_name="annotations")
    op.drop_table("annotations")
    op.drop_index(op.f("ix_passages_owner_id"), table_name="passages")
    op.drop_index(op.f("ix_passages_edition_id"), table_name="passages")
    op.drop_index(op.f("ix_passages_book_id"), table_name="passages")
    op.drop_table("passages")
    op.drop_index(op.f("ix_source_books_owner_id"), table_name="source_books")
    op.drop_index(op.f("ix_source_books_book_id"), table_name="source_books")
    op.drop_table("source_books")
    op.drop_index(op.f("ix_editions_owner_id"), table_name="editions")
    op.drop_index(op.f("ix_editions_book_id"), table_name="editions")
    op.drop_table("editions")
    op.drop_index(op.f("ix_topics_owner_id"), table_name="topics")
    op.drop_table("topics")
    op.drop_index(op.f("ix_source_tombstones_owner_id"), table_name="source_tombstones")
    op.drop_table("source_tombstones")
    op.drop_index("ix_search_terms_owner_term", table_name="search_terms")
    op.drop_index(op.f("ix_search_terms_owner_id"), table_name="search_terms")
    op.drop_index("ix_search_terms_document", table_name="search_terms")
    op.drop_table("search_terms")
    op.drop_index(op.f("ix_search_embeddings_owner_id"), table_name="search_embeddings")
    op.drop_index("ix_search_embeddings_document", table_name="search_embeddings")
    op.drop_table("search_embeddings")
    op.drop_index(op.f("ix_books_owner_id"), table_name="books")
    op.drop_table("books")
    op.drop_index(op.f("ix_action_receipts_owner_id"), table_name="action_receipts")
    op.drop_table("action_receipts")
    # ### end Alembic commands ###
