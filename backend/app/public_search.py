"""Public discovery through fixed search endpoints; results are attributed leads."""

import hashlib
import re
from html import unescape
from urllib.parse import urlsplit

import httpx

from .providers import ProviderError


def _text(value, limit=500):
    return unescape(re.sub(r"<[^>]*>", "", value)).strip()[:limit] if isinstance(value, str) else ""


def _web_url(url):
    if not isinstance(url, str) or len(url) > 2048:
        return False
    try:
        parts = urlsplit(url)
        return parts.scheme in {"http", "https"} and bool(parts.hostname) and parts.username is None
    except ValueError:
        return False


class PublicSearch:
    def __init__(self, brave_key="", client=None):
        self.brave_key, self.client = brave_key, client

    def _get(self, client, url, *, params, headers=None):
        try:
            response = client.get(url, params=params, headers=headers)
            if response.status_code == 429:
                raise ProviderError("rate_limited", "公开检索服务正在限流。")
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise TypeError
            return payload
        except httpx.TimeoutException:
            raise ProviderError("timeout", "公开检索请求超时。") from None
        except (httpx.HTTPError, TypeError, ValueError):
            raise ProviderError("unavailable", "公开检索暂时不可用。") from None

    def search(self, query):
        if self.client is None:
            with httpx.Client(timeout=8, follow_redirects=False,
                              headers={"User-Agent": "ReadingAgentLocal/1.0"}) as client:
                return self._search(client, query)
        return self._search(self.client, query)

    def _search(self, client, query):
        if self.brave_key:
            payload = self._get(client, "https://api.search.brave.com/res/v1/web/search",
                                params={"q": query, "count": 5},
                                headers={"X-Subscription-Token": self.brave_key, "Accept": "application/json"})
            rows = payload.get("web") or {}
            return self._web_items(rows.get("results", [])) if isinstance(rows, dict) else []
        payload = self._get(client, "https://openlibrary.org/search.json", params={
            "q": query, "limit": 5, "fields": "key,title,author_name,first_publish_year",
        })
        return self._library_items(payload.get("docs", []))

    @staticmethod
    def _web_items(rows):
        items = []
        for row in rows[:5] if isinstance(rows, list) else ():
            if not isinstance(row, dict):
                continue
            url, title = row.get("url"), _text(row.get("title"), 200)
            if _web_url(url) and title:
                items.append({
                    "source_kind": "external_web", "source_label": "公开网页 · Brave",
                    "source_id": "web:" + hashlib.sha256(url.encode()).hexdigest()[:24],
                    "url": url, "title": title, "author": "",
                    "snippet": _text(row.get("description")), "alignment_status": "snippet_only",
                })
        return items

    @staticmethod
    def _library_items(rows):
        items = []
        for row in rows[:5] if isinstance(rows, list) else ():
            if not isinstance(row, dict):
                continue
            key, title = row.get("key"), _text(row.get("title"), 200)
            if not isinstance(key, str) or not re.fullmatch(r"/works/OL\d+W", key) or not title:
                continue
            authors = row.get("author_name")
            author = "、".join(_text(item, 80) for item in authors[:4]) if isinstance(authors, list) else ""
            year = row.get("first_publish_year")
            items.append({
                "source_kind": "external_catalog", "source_label": "公开书目 · Open Library",
                "source_id": "openlibrary:" + key, "url": "https://openlibrary.org" + key,
                "title": title, "author": author, "alignment_status": "metadata_only",
                "snippet": f"书目记录中的首版年份：{year}" if type(year) is int else "",
            })
        return items
