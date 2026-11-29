"""Opt-in, paced acceptance through the actual sync API and a temporary database."""

import argparse
import json
import tempfile
from dataclasses import replace
from pathlib import Path
from time import monotonic, sleep

import httpx
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.providers import ProviderError, WeRead
from backend.app.settings import Settings


class BoundedWeRead(WeRead):
    read_endpoints = frozenset({"/user/notebooks", "/book/bookmarklist", "/review/list/mine"})

    def __init__(self, token, client, max_requests, deadline_seconds):
        super().__init__(token, client)
        self.max_requests = max_requests
        self.deadline = monotonic() + deadline_seconds
        self.next_call = monotonic()
        self.calls = 0

    def call(self, endpoint, **parameters):
        if endpoint not in self.read_endpoints:
            raise ProviderError("unsupported_endpoint", "全量验收仅允许读取个人笔记。")
        if self.calls >= self.max_requests or max(self.next_call, monotonic()) >= self.deadline:
            raise ProviderError("acceptance_limit", "全量验收达到请求数或时长上限。")
        remaining = self.next_call - monotonic()
        if remaining > 0:
            sleep(remaining)
        self.next_call = monotonic() + 0.65
        self.calls += 1
        return super().call(endpoint, **parameters)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-read-all", action="store_true", required=True)
    parser.add_argument("--max-requests", type=int, default=250, choices=range(1, 251), metavar="1..250")
    parser.add_argument("--deadline", type=int, default=360, choices=range(1, 601), metavar="1..600")
    args = parser.parse_args()
    settings = Settings.from_env()
    if not settings.weread_api_key:
        print(json.dumps({"status": "not_configured"}))
        return 2
    with tempfile.TemporaryDirectory(prefix="weread-full-acceptance-") as directory, httpx.Client(timeout=8) as transport:
        adapter = BoundedWeRead(settings.weread_api_key, transport, args.max_requests, args.deadline)
        settings = replace(
            settings, database_url=f"sqlite:///{(Path(directory) / 'isolated.sqlite').as_posix()}",
            owner_id="full-weread-acceptance", model_api_key="", external_search=False, embedding_model_path="",
        )
        start = monotonic()
        with TestClient(create_app(settings=settings, weread=adapter), raise_server_exceptions=False) as client:
            response = client.post("/api/integrations/weread/sync")
        report = {"http": response.status_code, "requests": adapter.calls, "seconds": round(monotonic() - start, 2)}
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.is_success:
            report.update({key: payload.get(key) for key in ("status", "books", "created", "updated", "unchanged", "skipped")})
        else:
            detail = payload.get("detail")
            progress = detail.get("progress") if isinstance(detail, dict) else {}
            report["status"] = detail.get("code", "failed") if isinstance(detail, dict) else "failed"
            if isinstance(progress, dict):
                report["books"] = progress.get("books")
                report["created"] = progress.get("created")
        print(json.dumps(report, ensure_ascii=True))
        return 0 if response.is_success else 2


if __name__ == "__main__":
    raise SystemExit(main())
