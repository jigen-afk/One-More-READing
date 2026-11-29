from backend.app.backup import backup, restore
from backend.app.store import DataStore


def test_restore_preserves_kept_notes_and_merges_permanent_deletion(tmp_path):
    current = tmp_path / "current.db"
    snapshot = tmp_path / "backup.db"
    restored = tmp_path / "restored.db"
    store = DataStore(f"sqlite:///{current.as_posix()}")
    store.initialize()
    payload = [{"source_id": "sample-a", "kind": "note", "text": "待删除的样例笔记。"}]
    try:
        annotation = store.import_annotations("alice", "fixture", payload)["records"][0]
        kept = store.save_note("alice", "保留的样例笔记。", None, "keep-1")
        backup(current, snapshot)
        store.delete_annotation("alice", annotation["id"])
        store.delete_annotation("alice", annotation["id"], permanent=True)
    finally:
        store.close()
    restore(snapshot, restored, current)
    recovered = DataStore(f"sqlite:///{restored.as_posix()}")
    try:
        assert [row["id"] for row in recovered.list_annotations("alice")] == [kept["id"]]
        assert recovered.import_annotations("alice", "fixture", payload)["skipped"] == 1
    finally:
        recovered.close()
