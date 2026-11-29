from concurrent.futures import ThreadPoolExecutor
from threading import Event

from backend.app.store import DataStore

QUERY = "潮汐"
DUAL = "潮汐改变海湾的水位"
LEXICAL = "潮汐是这个词典的词条"
SEMANTIC = "月球引力使海水周期升降"
NEGATIVE = "图书装订的方法"
OTHER_DIMENSIONS = "已经保存的不同长度向量"


def embedding(text):
    return {
        QUERY: [1, 0],
        DUAL: [1, 0.1],
        LEXICAL: [-1, 0],
        SEMANTIC: [1, 0.2],
        NEGATIVE: [0, 1],
        OTHER_DIMENSIONS: [1, 0, 0],
    }[text]


def check_hybrid_search(store, owner):
    rows = {
        text: store.save_note(owner, text, None, name)
        for name, text in [
            ("dual", DUAL),
            ("lexical", LEXICAL),
            ("semantic", SEMANTIC),
            ("negative", NEGATIVE),
            ("dimension-mismatch", OTHER_DIMENSIONS),
        ]
    }
    store.save_note(owner + "-other", DUAL, None, "dual")
    assert store.index_embeddings(owner) == 5
    assert store.index_embeddings(owner + "-other") == 1
    assert store.index_embeddings(owner) == 0

    result = store.search(owner, QUERY)
    assert result[0]["quote"] == DUAL
    assert {hit["quote"] for hit in result} == {DUAL, LEXICAL, SEMANTIC}
    assert all(hit["source_id"] == rows[hit["quote"]]["id"] for hit in result)
    assert all(store.validate_evidence(owner, hit) for hit in result)

    hit = result[0]
    ref = {
        key: hit[key]
        for key in (
            "evidence_id",
            "source_kind",
            "source_id",
            "source_version",
            "content_hash",
        )
    }
    assert store.resolve_evidence(owner, ref)["quote"] == DUAL
    assert store.resolve_evidence(owner + "-other", ref) is None
    assert store.resolve_evidence(owner, {**ref, "content_hash": "wrong"}) is None
    assert not store.validate_evidence(owner, {**hit, "quote": "wrong"})
    store.change_annotation(owner, hit["source_id"], excluded=True)
    assert store.resolve_evidence(owner, ref) is None
    assert DUAL not in {item["quote"] for item in store.search(owner, QUERY)}


def test_hybrid_search_preserves_lexical_and_semantic_hits(tmp_path):
    store = DataStore(
        f"sqlite:///{(tmp_path / 'hybrid.db').as_posix()}",
        embedding=embedding,
        embedding_version="synthetic-v1",
    )
    try:
        store.initialize()
        check_hybrid_search(store, "owner")
    finally:
        store.close()


def test_embedding_unavailable_uses_keyword_results(tmp_path):
    def missing_model(_text):
        raise OSError("model files unavailable")

    store = DataStore(
        f"sqlite:///{(tmp_path / 'hybrid.db').as_posix()}",
        embedding=missing_model,
        embedding_version="synthetic-v1",
    )
    try:
        store.initialize()
        saved = store.save_note("owner", DUAL, None, "dual")
        assert store.search("owner", QUERY)[0]["source_id"] == saved["id"]
    finally:
        store.close()


def test_long_keyword_search_rejects_single_overlap_but_honors_named_work(tmp_path):
    store = DataStore(f"sqlite:///{(tmp_path / 'keywords.db').as_posix()}")
    try:
        store.initialize()
        store.save_note("owner", "菜谱没有提到室内温度。", None, "recipe")
        store.save_note("owner", "第二次灯灭时演员已经退场。", None, "play")
        novel = store.save_note(
            "owner", "《镜井》的两版在抬头和低头上不同。", None, "novel"
        )
        assert not store.search("owner", "海王星温泉的出水温度是多少摄氏度？")
        assert not store.search("owner", "第二代木星探测器的着陆质量是多少？")
        assert (
            store.search("owner", "《镜井》的等待动作各是什么？")[0]["source_id"]
            == novel["id"]
        )
        assert store.search("owner", "温度")
    finally:
        store.close()


def test_concurrent_exclusion_does_not_reinsert_an_embedding(tmp_path):
    started = Event()
    resume = Event()

    def slow_embedding(text):
        started.set()
        if not resume.wait(5):
            raise TimeoutError("Indexing test did not resume")
        return embedding(text)

    store = DataStore(
        f"sqlite:///{(tmp_path / 'hybrid.db').as_posix()}",
        embedding=slow_embedding,
        embedding_version="synthetic-v1",
    )
    try:
        store.initialize()
        saved = store.save_note("owner", DUAL, None, "dual")
        with ThreadPoolExecutor(max_workers=1) as pool:
            indexed = pool.submit(store.index_embeddings, "owner")
            try:
                assert started.wait(5)
                candidate = store.resolve_evidence(
                    "owner",
                    {
                        "source_kind": "annotation",
                        "source_id": saved["id"],
                    },
                )
                assert (
                    candidate is None
                )  # A source ID by itself never resolves a checkpoint.
                store.change_annotation("owner", saved["id"], excluded=True)
            finally:
                resume.set()
            assert indexed.result() == 0
        assert not store.search("owner", QUERY)
    finally:
        store.close()
