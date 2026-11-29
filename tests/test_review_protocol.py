from backend.app.review_protocol import normalize


def test_citations_resolve_only_against_the_evidence_in_this_call():
    current = [{"evidence_id": "versioned-source", "passage_id": "passage-1"}]
    assert normalize({"answer": "回答", "sources": [1, "[1]"]}, current)["citations"] == [
        {"evidence_id": "versioned-source"},
        {"evidence_id": "versioned-source"},
    ]
    for out_of_range in ("[1", 2, True, "other-source"):
        assert normalize({"answer": "回答", "sources": [out_of_range]}, current)["citations"] == [out_of_range]
    assert normalize({"action": "read", "source": "1"}, current)["passage_id"] == "passage-1"
    assert normalize({"action": "read", "source": 2}, current)["passage_id"] is None
