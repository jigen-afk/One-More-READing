import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from backend.app.run_store import RunStore
from backend.app.store import DataStore
from tests.test_hybrid_retrieval_acceptance import check_hybrid_search, embedding


def test_postgres_concurrent_receipts_scope_and_vector():
    url = os.getenv("READING_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Requires an isolated PostgreSQL database with pgvector.")
    if not url.startswith(("postgresql://", "postgresql+psycopg://")):
        pytest.fail("This acceptance test requires PostgreSQL.")
    owner = f"qa-{uuid4().hex}"
    store = DataStore(
        url, embedding=lambda _text: [1.0, 0.1], embedding_version="qa-vector-v1"
    )
    try:
        store.initialize()
        runtime = RunStore(store.engine, store._write)
        runtime.initialize()
        topic = store.create_topic(owner, "验收议题")
        payload = "PostgreSQL acceptance fixture"
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(store.save_note, owner, payload, topic["id"], "event-1")
                for _ in range(6)
            ]
        rows = [task.result() for task in futures]
        assert len({row["id"] for row in rows}) == 1
        assert store.index_embeddings(owner) == 1
        assert store.search(owner, "acceptance")[0]["quote"] == payload
        assert not store.search("different-owner", "acceptance")
        row_id = rows[0]["id"]
        store.delete_annotation(owner, row_id)
        assert not store.search(owner, "acceptance")
        store.change_annotation(owner, row_id, deleted=False)
        assert store.index_embeddings(owner) == 1
        assert store.search(owner, "acceptance")[0]["source_id"] == row_id
        store.change_annotation(owner, row_id, excluded=True)
        assert not store.search(owner, "acceptance")
    finally:
        store.close()


def test_postgres_native_cosine_and_hybrid_search():
    url = os.getenv("READING_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Requires an isolated PostgreSQL database with pgvector.")
    if not url.startswith(("postgresql://", "postgresql+psycopg://")):
        pytest.fail("This acceptance test requires PostgreSQL.")
    store = DataStore(url, embedding=embedding, embedding_version="qa-hybrid-v1")
    try:
        store.initialize()
        check_hybrid_search(store, f"qa-{uuid4().hex}")
    finally:
        store.close()
