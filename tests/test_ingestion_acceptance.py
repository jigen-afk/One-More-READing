from backend.app.ingestion import locate, parse_book


def passage(text, id="p1", ordinal=0, chapter="第一章"):
    return {"id": id, "text": text, "ordinal": ordinal, "chapter": chapter}


def test_repeated_sentence_is_ambiguous():
    status, anchors = locate("他把信放回口袋", [passage("他把信放回口袋。他把信放回口袋。")])
    assert status == "ambiguous"
    assert anchors == []


def test_wrong_version_does_not_invent_exact_location():
    status, anchors = locate("他因害怕而藏起信件", [passage("他把信放回口袋。")])
    assert status == "unlocated"
    assert anchors == []


def test_normalized_anchor_returns_original_unicode_interval():
    original = "🙂他 说：‘我怕自己的解释变成借口。’"
    status, anchors = locate("他说我怕自己的解释变成借口", [passage(original)])
    assert status == "normalized"
    assert len(anchors) == 1
    anchor = anchors[0]
    assert original[anchor["start"]:anchor["end"]] == "他 说：‘我怕自己的解释变成借口"


def test_cross_paragraph_highlight_keeps_each_original_range():
    rows = [passage("他把信放回口袋。"), passage("他还没有想好怎样解释。", id="p2", ordinal=1)]
    status, anchors = locate("信放回口袋。他还没有想好", rows)
    assert status == "exact"
    assert len(anchors) == 2
    reconstructed = "".join(next(p["text"] for p in rows if p["id"] == a["passage_id"])[a["start"]:a["end"]] for a in anchors)
    assert reconstructed == "信放回口袋。他还没有想好"


def test_same_words_in_other_chapter_do_not_create_ambiguity():
    rows = [passage("他把信放回口袋。"), passage("他把信放回口袋。", id="p2", ordinal=1, chapter="第二章")]
    status, anchors = locate("他把信放回口袋", rows, chapter="第二章")
    assert status == "exact"
    assert anchors[0]["passage_id"] == "p2"


def test_txt_encoding_and_chapter_preserved():
    parsed = parse_book("第一章 犹豫\n\n他把信放回口袋。".encode("utf-16"), "example.txt")
    assert parsed.passages[0].chapter == "第一章 犹豫"
    assert parsed.passages[0].text == "他把信放回口袋。"
