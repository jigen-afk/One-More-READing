from backend.app.store import DataStore


def test_fuzzy_title_matching_prefers_exact_and_refuses_ambiguous_matches(tmp_path):
    store = DataStore(f"sqlite:///{(tmp_path / 'titles.db').as_posix()}")
    store.initialize()
    try:
        long = store.ensure_source_book("reader", "fixture", "extended", "远方的森林故事：增订版")
        assert store.resolve_named_book("reader", "《远方的森林》") == long["id"]
        exact = store.ensure_source_book("reader", "fixture", "original", "远方的森林故事")
        assert store.resolve_named_book("reader", "《远方的森林故事》") == exact["id"]
        assert store.resolve_named_book("reader", "《远方的森林故亊》") == exact["id"]
        assert store.resolve_named_book("reader", "《远方的森林》") is None
        assert store.resolve_named_book("other", "《远方的森林故事》") is None
    finally:
        store.close()


def test_explicit_personal_book_recall_uses_only_visible_records_for_that_book(tmp_path):
    store = DataStore(f"sqlite:///{(tmp_path / 'book-recall.db').as_posix()}")
    store.initialize()
    try:
        target = store.ensure_source_book("reader", "fixture", "book-1", "山窗故事")
        other = store.ensure_source_book("reader", "fixture", "book-2", "其他故事")
        stored = store.import_annotations("reader", "fixture", [
            {"source_id": "1", "kind": "highlight", "book_id": target["id"], "text": "雨落在空井上。"},
            {"source_id": "2", "kind": "note", "book_id": target["id"], "text": "这一段应该保密。"},
            {"source_id": "3", "kind": "note", "book_id": other["id"], "text": "我对《山窗故事》印象深刻。"},
        ])["records"]
        store.change_annotation("reader", stored[1]["id"], excluded=True)
        matches = store.search("reader", "我对《山窗故事》中哪些地方印象深刻")
        assert [row["annotation_id"] for row in matches] == [stored[0]["id"]]
        assert store.search("reader", "我对《没有导入的书》里哪些地方印象深刻") == []
    finally:
        store.close()
