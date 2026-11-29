import json
import re
from dataclasses import dataclass

import httpx


@dataclass
class ProviderError(Exception):
    code: str
    detail: str


def post_json(client, url, token, payload, service):
    try:
        response = client.post(
            url, headers={"Authorization": f"Bearer {token}"}, json=payload
        )
    except httpx.TimeoutException:
        raise ProviderError("timeout", f"{service}响应超时。") from None
    except httpx.HTTPError:
        raise ProviderError("unavailable", f"暂时无法连接{service}。") from None
    if response.status_code == 429:
        raise ProviderError("rate_limited", f"{service}限流，请稍后重试。")
    if response.status_code >= 300:
        raise ProviderError("upstream_error", f"{service}返回错误（HTTP {response.status_code}）。")
    try:
        value = response.json()
        if not isinstance(value, dict):
            raise TypeError
        return value
    except (ValueError, TypeError):
        raise ProviderError("invalid_response", f"{service}响应格式不正确。") from None


class ChatModel:
    def __init__(self, settings):
        self.url = settings.model_base_url.rstrip("/") + "/chat/completions"
        self.token = settings.model_api_key
        self.model = settings.model_name

    def __call__(self, messages):
        with httpx.Client(timeout=12, follow_redirects=False) as client:
            response = post_json(
                client, self.url, self.token,
                {"model": self.model, "messages": messages, "temperature": 0,
                 "response_format": {"type": "json_object"}, "max_tokens": 2200},
                "模型",
            )
        try:
            choice = response["choices"][0]
            if choice.get("finish_reason") in {"length", "content_filter"}:
                raise ValueError
            content = choice["message"]["content"]
            if isinstance(content, list):
                if not all(isinstance(part, dict) and isinstance(part.get("text"), str) for part in content):
                    raise TypeError
                content = "".join(part["text"] for part in content)
            if not isinstance(content, str) or len(content) > 32000:
                raise TypeError
            content = content.strip()
            fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, re.IGNORECASE | re.DOTALL)
            result = json.loads(fence[1] if fence else content)
            if not isinstance(result, dict):
                raise TypeError
            usage = response.get("usage")
            if isinstance(usage, dict) and isinstance(usage.get("total_tokens"), int):
                result["_usage_total_tokens"] = usage["total_tokens"]
            return result
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProviderError("invalid_response", "模型没有返回可验证的结构化结果。") from None


class WeRead:
    url = "https://i.weread.qq.com/api/agent/gateway"
    skill_version = "1.0.5"
    max_review_page_size = 500

    def __init__(self, token, client=None):
        self.token = token
        self.client = client

    def call(self, endpoint, **parameters):
        payload = {"api_name": endpoint, "skill_version": self.skill_version, **parameters}
        if self.client is None:
            with httpx.Client(timeout=8, follow_redirects=False) as client:
                result = post_json(client, self.url, self.token, payload, "微信读书")
        else:
            result = post_json(self.client, self.url, self.token, payload, "微信读书")
        if "upgrade_info" in result:
            raise ProviderError("upgrade_required", "微信读书要求更新接口版本，同步已暂停。")
        if result.get("errcode", 0) not in (0, "0"):
            raise ProviderError("upstream_error", "微信读书接口返回业务错误。")
        return result

    @staticmethod
    def _rows(page, key):
        items = page.get(key)
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise ProviderError("invalid_response", "微信读书列表格式不正确。")
        return items

    @staticmethod
    def _count(value):
        if type(value) is int:
            return max(0, value)
        if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 16:
            return int(value)
        return None

    @staticmethod
    def _more(page):
        return page.get("hasMore") in (True, 1, "1")

    @staticmethod
    def _advance(cursor, seen):
        if type(cursor) not in (int, str) or cursor == "" or str(cursor) in seen:
            raise ProviderError("pagination_stalled", "微信读书分页游标没有推进。")
        seen.add(str(cursor))

    def pages(self, endpoint, items_key, cursor_key, cursor_from, **parameters):
        seen = {str(parameters[cursor_key])} if cursor_key in parameters else set()
        for _ in range(100):
            page = self.call(endpoint, **parameters)
            items = self._rows(page, items_key)
            yield from items
            if not self._more(page):
                return
            cursor = cursor_from(page, items)
            self._advance(cursor, seen)
            parameters[cursor_key] = cursor
        raise ProviderError("page_limit", "微信读书分页达到本次同步上限。")

    def review_items(self, book_id, *, count=20):
        """Fetch a complete review set for one book, using IDs to check completeness."""
        endpoint = "/review/list/mine"
        page = self.call(endpoint, bookid=book_id, count=count)
        expected = self._count(page.get("totalCount"))
        # Some gateway responses set hasMore=0 for a truncated result. Their
        # synckey is an incremental snapshot token and can return no older rows.
        # Ask for a larger fresh snapshot instead of guessing an offset.
        if not self._more(page) and expected is not None and expected > len(self._rows(page, "reviews")):
            desired = min(expected, self.max_review_page_size)
            if desired > count:
                count = desired
                page = self.call(endpoint, bookid=book_id, count=count)
                latest_total = self._count(page.get("totalCount"))
                if latest_total is not None:
                    expected = latest_total
        seen_cursors = {"0"}
        reviews = {}
        for _ in range(100):
            for wrapper in self._rows(page, "reviews"):
                item = wrapper.get("review")
                if not isinstance(item, dict) or not item.get("reviewId"):
                    raise ProviderError("invalid_response", "微信读书想法缺少稳定来源 ID。")
                reviews.setdefault(str(item["reviewId"]), item)
            if not self._more(page):
                if expected is not None and len(reviews) < expected:
                    raise ProviderError("incomplete_sync", "微信读书返回的想法少于报告的总数，本书同步未完成。")
                return list(reviews.values())
            cursor = page.get("synckey")
            self._advance(cursor, seen_cursors)
            page = self.call(endpoint, bookid=book_id, count=count, synckey=cursor)
        raise ProviderError("page_limit", "微信读书想法达到本次同步上限。")

    def notebook_entries(self, *, count=100):
        seen_books = set()
        seen_cursors = set()
        expected = None
        parameters = {"count": count}
        for _ in range(100):
            page = self.call("/user/notebooks", **parameters)
            if expected is None:
                expected = self._count(page.get("totalBookCount"))
            entries = self._rows(page, "books")
            for entry in entries:
                book_id = str(entry.get("bookId") or "")
                if not book_id:
                    raise ProviderError("invalid_response", "微信读书笔记本缺少书籍 ID。")
                if book_id not in seen_books:
                    seen_books.add(book_id)
                    yield entry
            if not self._more(page) and (expected is None or len(seen_books) >= expected):
                return
            cursor = entries[-1].get("sort") if entries else None
            self._advance(cursor, seen_cursors)
            parameters["lastSort"] = cursor
        raise ProviderError("page_limit", "微信读书笔记本达到本次同步上限。")

    def notebooks(self, *, book_page_size=100, review_page_size=20):
        for entry in self.notebook_entries(count=book_page_size):
            remote_id = str(entry["bookId"])
            book = entry.get("book") or {}
            if not isinstance(book, dict):
                raise ProviderError("invalid_response", "微信读书书籍信息格式不正确。")
            page = self.call("/book/bookmarklist", bookId=remote_id)
            highlights = self._rows(page, "updated")
            chapters = self._chapter_titles(page)
            records = []
            for item in highlights:
                if item.get("type", 1) in (1, "1") and item.get("markText"):
                    records.append(self.record(item, "highlight", "bookmarkId", "markText",
                                               chapters.get(str(item.get("chapterUid"))), remote_id))
            for item in self.review_items(remote_id, count=review_page_size):
                if item.get("content"):
                    records.append(self.record(item, "note", "reviewId", "content",
                                               item.get("chapterName") or chapters.get(str(item.get("chapterUid"))),
                                               remote_id))
            yield remote_id, book, records

    @staticmethod
    def _chapter_titles(page):
        return {
            str(item["chapterUid"]): item["title"] for item in page.get("chapters") or []
            if isinstance(item, dict) and item.get("chapterUid") is not None and isinstance(item.get("title"), str)
        }

    @staticmethod
    def record(item, kind, id_field, text_field, chapter, book_id):
        if not item.get(id_field):
            raise ProviderError("invalid_response", "微信读书记录缺少稳定来源 ID。")
        return {
            "source_id": str(item[id_field]), "kind": kind, "text": item[text_field],
            "chapter": chapter,
            "source_metadata": {
                **{key: item[key] for key in ("chapterUid", "range", "createTime", "abstract", "deepLink")
                   if key in item},
                "bookId": book_id,
            },
        }

    @staticmethod
    def _book_link(info):
        for name in ("readerLink", "deepLink"):
            url = info.get(name)
            if isinstance(url, str) and url.startswith(("https://weread.qq.com/", "weread://")):
                return url
        return None

    def public_highlights(self, book_id):
        result = self.call("/book/bestbookmarks", bookId=book_id)
        chapters = self._chapter_titles(result)
        highlights = []
        for row in self._rows(result, "items"):
            if str(row.get("bookId")) != book_id:
                continue
            passage = row.get("markText")
            if not isinstance(passage, str) or not passage.strip() or not row.get("bookmarkId"):
                continue
            highlights.append({
                "source_kind": "external_highlight",
                "source_id": str(row["bookmarkId"]),
                "alignment_status": "snippet_only",
                "chapter": chapters.get(str(row.get("chapterUid"))),
                "text": passage[:120],
                "truncated": len(passage) > 120,
            })
            if len(highlights) == 3:
                break
        return highlights

    def search_public_books(self, keywords):
        result = self.call("/store/search", keyword=keywords, scope=10)
        candidates = []
        seen_books = set()
        for group in self._rows(result, "results"):
            for entry in self._rows(group, "books") if "books" in group else ():
                info = entry.get("bookInfo") or {}
                if not isinstance(info, dict):
                    continue
                book_id = str(info.get("bookId") or "")
                title = info.get("title")
                if book_id and isinstance(title, str) and title.strip() and book_id not in seen_books:
                    seen_books.add(book_id)
                    candidates.append({
                        "source_kind": "external_catalog",
                        "source_id": book_id,
                        "title": title[:300],
                        "author": str(info.get("author", ""))[:200],
                        "url": self._book_link(info),
                        "alignment_status": "metadata_only",
                    })
                if len(candidates) == 8:
                    break
            if len(candidates) == 8:
                break

        query = keywords.strip().strip("《》").casefold()
        book = next((entry for entry in candidates if entry["title"].strip().casefold() == query), None)
        if book is not None:
            try:
                book["excerpts"] = self.public_highlights(book["source_id"])
            except ProviderError as error:
                if error.code == "upgrade_required":
                    raise
                book["excerpts_unavailable"] = True
        return candidates
