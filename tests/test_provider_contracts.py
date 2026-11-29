import json

import httpx
import pytest

from backend.app.providers import ProviderError, WeRead


def adapter(handler):
    return WeRead("test-token-never-live", httpx.Client(transport=httpx.MockTransport(handler)))


def test_version_and_parameters_are_flat_and_upgrade_stops():
    received = []

    def handler(request):
        received.append(json.loads(request.content))
        return httpx.Response(200, json={"upgrade_info": {"version": "next"}})

    with pytest.raises(ProviderError) as error:
        adapter(handler).call("/user/notebooks", count=20)
    assert error.value.code == "upgrade_required"
    assert received == [{"api_name": "/user/notebooks", "skill_version": "1.0.5", "count": 20}]


def test_pagination_advances_and_keeps_all_rows():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if "cursor" not in body:
            return httpx.Response(200, json={"rows": [{"id": "a"}], "hasMore": 1, "next": "page-2"})
        return httpx.Response(200, json={"rows": [{"id": "b"}], "hasMore": 0})

    rows = list(adapter(handler).pages("fixture", "rows", "cursor", lambda p, rows: p.get("next")))
    assert rows == [{"id": "a"}, {"id": "b"}]
    assert calls[1]["cursor"] == "page-2"


def test_stalled_pagination_is_not_successful_empty_result():
    def handler(request):
        return httpx.Response(200, json={"rows": [{"id": "a"}], "hasMore": True, "next": "same"})

    with pytest.raises(ProviderError) as error:
        list(adapter(handler).pages("fixture", "rows", "cursor", lambda p, rows: p.get("next")))
    assert error.value.code == "pagination_stalled"


@pytest.mark.parametrize("status,code", [(429, "rate_limited"), (503, "upstream_error")])
def test_http_failure_is_not_no_results(status, code):
    with pytest.raises(ProviderError) as error:
        adapter(lambda request: httpx.Response(status, json={})).call("fixture")
    assert error.value.code == code


def test_timeout_has_distinct_error():
    def handler(request):
        raise httpx.ReadTimeout("fixture timeout")

    with pytest.raises(ProviderError) as error:
        adapter(handler).call("fixture")
    assert error.value.code == "timeout"


def test_missing_stable_source_id_is_rejected():
    with pytest.raises(ProviderError) as error:
        WeRead.record({"content": "note"}, "note", "reviewId", "content", None, "book")
    assert error.value.code == "invalid_response"


def test_all_notebooks_and_truncated_reviews_are_collected_without_duplicates():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        match body["api_name"]:
            case "/user/notebooks":
                entries = (
                    [{"bookId": "first", "sort": 9}, {"bookId": "second", "sort": 8}]
                    if "lastSort" not in body else [{"bookId": "second", "sort": 8}, {"bookId": "third", "sort": 7}]
                )
                return httpx.Response(200, json={"books": entries, "hasMore": 0, "totalBookCount": 3})
            case "/book/bookmarklist":
                return httpx.Response(200, json={"updated": [{
                    "bookmarkId": body["bookId"] + "-highlight", "markText": "整本笔记测试划线", "chapterUid": 1,
                }], "chapters": [{"chapterUid": "1", "title": "第一章"}]})
            case "/review/list/mine" if body["bookid"] == "first":
                available = [{"review": {"reviewId": str(i), "content": f"笔记 {i}"}} for i in range(28)]
                return httpx.Response(200, json={"reviews": available[:body["count"]], "hasMore": 0,
                                                 "totalCount": 28, "synckey": 90})
            case "/review/list/mine" if body["bookid"] == "second":
                index = 2 if "synckey" in body else 1
                return httpx.Response(200, json={
                    "reviews": [{"review": {"reviewId": str(index), "content": f"分页笔记 {index}"}}],
                    "hasMore": index == 1, "synckey": 95, "totalCount": 2,
                })
            case "/review/list/mine":
                return httpx.Response(200, json={"reviews": [], "hasMore": 0, "totalCount": 0})
        raise AssertionError("unexpected API")

    books = list(adapter(handler).notebooks(book_page_size=2))
    assert [book_id for book_id, _book, _records in books] == ["first", "second", "third"]
    assert [len(records) for _book_id, _book, records in books] == [29, 3, 1]
    assert all(records[0]["chapter"] == "第一章" for _book_id, _book, records in books)
    assert [call["count"] for call in calls if call.get("bookid") == "first"] == [20, 28]
    assert [call["synckey"] for call in calls if call.get("bookid") == "second" and "synckey" in call] == [95]
    assert [call["lastSort"] for call in calls if "lastSort" in call] == [8]


def test_sync_fails_if_gateway_still_returns_an_incomplete_review_set():
    def handler(request):
        return httpx.Response(200, json={"reviews": [{
            "review": {"reviewId": "provided", "content": "一条想法"},
        }], "hasMore": 0, "totalCount": 28})

    with pytest.raises(ProviderError) as error:
        adapter(handler).review_items("fixture")
    assert error.value.code == "incomplete_sync"


def test_catalog_excerpts_are_source_bound_and_cannot_be_mistaken_for_verified_passages():
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body["api_name"])
        if body["api_name"] == "/store/search":
            return httpx.Response(200, json={"results": [{"books": [
                {"bookInfo": {"bookId": "exact", "title": "例书", "readerLink": "https://weread.qq.com/web/reader/example"}},
                {"bookInfo": {"bookId": "catalog", "title": "另一本书", "deepLink": "https://untrusted.example/"}},
            ]}]})
        rows = [
            {"bookId": "other", "bookmarkId": "bad", "markText": "错误来源"},
            {"bookId": "exact", "bookmarkId": "good", "markText": "取" * 130, "chapterUid": "7", "userVid": 123},
        ]
        assert body["bookId"] == "exact"
        return httpx.Response(200, json={"items": rows, "chapters": [{"chapterUid": 7, "title": "第七章"}]})

    exact, catalog = adapter(handler).search_public_books("《例书》")
    assert seen == ["/store/search", "/book/bestbookmarks"]
    assert exact["excerpts"] == [{
        "source_kind": "external_highlight", "source_id": "good", "alignment_status": "snippet_only",
        "chapter": "第七章", "text": "取" * 120, "truncated": True,
    }]
    assert catalog["alignment_status"] == "metadata_only"
    assert catalog["url"] is None
    assert "excerpts" not in catalog
