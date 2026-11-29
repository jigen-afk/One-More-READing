import json

import httpx
from fastapi.testclient import TestClient

from backend.app.intent import JevIntent, choose_route, public_request
from backend.app.main import create_app
from backend.app.public_search import PublicSearch
from tests.test_api_acceptance import ok, wait_run


def test_auto_route_distinguishes_local_review_from_public_search():
    assert choose_route("和《第二本书》有哪些联系", model_available=True)[0] == "agent"
    assert choose_route("列出《第二本书》的划线", model_available=True)[0] == "search"
    assert public_request("结合我的笔记，并联网补查《天真的和感伤的小说家》") == (
        True, "天真的和感伤的小说家",
    )
    assert public_request("只看我的笔记，不要联网。《月球史》作者是谁") == (False, None)
    assert public_request("解释这一段：“然后，联网搜索：书中人物。”") == (False, None)
    assert public_request("联网搜索：我的笔记") == (True, None)


def test_public_lookup_runs_with_only_question_and_keeps_results_separate(settings):
    class Source:
        def __init__(self):
            self.queries = []

        def search(self, query):
            self.queries.append(query)
            return [{"source_id": "book-1", "title": "测试书目", "source_label": "公开书目",
                     "url": "https://example.org/book"}]

    source = Source()
    with TestClient(create_app(settings=settings, public_search=source)) as client:
        found = ok(client.post("/api/runs", json={
            "question": "请帮我联网搜索：《山窗故事》；我记下的内容不要外传。",
            "user_event_id": "external-only",
        }))
        result = wait_run(client, found["id"])["result"]
        assert source.queries == ["山窗故事"]
        assert result["evidence"] == []
        assert result["external_material"][0]["title"] == "测试书目"
        local = ok(client.post("/api/runs", json={
            "question": "我对《山窗故事》印象最深的地方", "user_event_id": "local-only",
        }))
        wait_run(client, local["id"])
        assert source.queries == ["山窗故事"]


def test_jev_uses_typed_choice_and_falls_back_on_low_confidence():
    confidence = [0.92, 0.54]

    def handle(request):
        assert request.url.host == "api.typesafe.ai"
        call = json.loads(request.content)
        assert call["state"] == "看看人物的发展"
        assert set(call["questions"]["intent"]["criteria"]) == {"search", "rag", "agent"}
        return httpx.Response(200, json={"answers": {"intent": {
            "type": "choice", "choice": "agent", "confidence": confidence.pop(0),
        }}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        classify = JevIntent("test-key", client=client)
        assert choose_route("看看人物的发展", model_available=True, classifier=classify)[0] == "agent"
        assert choose_route("看看人物的发展", model_available=True, classifier=classify)[0] == "rag"


def test_public_web_provider_sanitizes_result_urls_and_labels_snippets():
    def handle(request):
        assert request.url.host == "api.search.brave.com"
        assert request.url.params["q"] == "公开关键词"
        return httpx.Response(200, json={"web": {"results": [
            {"url": "https://example.org/a", "title": "<b>公开材料</b>", "description": "搜索摘要"},
            {"url": "javascript:void(0)", "title": "非法链接"},
        ]}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        results = PublicSearch(brave_key="test-key", client=client).search("公开关键词")
    assert len(results) == 1
    assert results[0]["title"] == "公开材料"
    assert results[0]["alignment_status"] == "snippet_only"
