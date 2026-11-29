"""Run after building the web client: python -m tests.browser_smoke."""

import os
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "reading_sample.txt"
TITLE = "重读样书"
QUESTION = "林舟为什么犹豫？"
NOTE = "我想重读人物犹豫时的处境。"


@contextmanager
def server(directory, port):
    env = os.environ.copy()
    for key in ("MODEL_API_KEY", "WEREAD_API_KEY", "EMBEDDING_MODEL_PATH"):
        env[key] = ""
    base = f"http://127.0.0.1:{port}"
    env["DATABASE_URL"] = f"sqlite:///{(directory / 'browser.db').as_posix()}"
    log = directory / "server.log"
    with log.open("w", encoding="utf-8") as output:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.app.main:app",
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT,
        )
        try:
            with httpx.Client(timeout=0.5, trust_env=False) as client:
                deadline = monotonic() + 15
                while proc.poll() is None and monotonic() < deadline:
                    try:
                        if client.get(f"{base}/api/health").status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    sleep(0.25)
                else:
                    raise RuntimeError(log.read_text(encoding="utf-8", errors="replace"))
            yield base
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=15)


def verify():
    if not (ROOT / "apps/web/dist/index.html").exists():
        raise RuntimeError("Build the client with npm --prefix apps/web run build first.")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with TemporaryDirectory(prefix="reading-browser-") as tmp, sync_playwright() as driver:
        directory = Path(tmp)
        executable = os.getenv("PLAYWRIGHT_BROWSER_EXECUTABLE")
        browser = driver.chromium.launch(executable_path=executable)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            with server(directory, port) as base:
                page.goto(base)
                page.get_by_role("link", name="书库", exact=True).click()
                page.get_by_role("button", name="导入书籍", exact=True).click()
                page.locator('input[type="file"]').set_input_files(str(FIXTURE))
                page.get_by_label("书名").fill(TITLE)
                page.get_by_role("button", name="导入书籍", exact=True).click()
                page.get_by_role("link", name=TITLE, exact=False).click()
                page.get_by_text("导入已有笔记", exact=True).click()
                page.get_by_label("粘贴已有内容").fill("我怕自己的解释变成借口。")
                page.get_by_role("button", name="导入笔记", exact=True).click()
                expect(page.get_by_text("我怕自己的解释变成借口。", exact=True)).to_be_visible()
                page.get_by_role("link", name="回顾", exact=True).click()
                expect(page.locator(".composer select")).to_have_count(0)
                page.get_by_label("回顾问题").fill(QUESTION)
                page.get_by_role("button", name="开始回顾", exact=True).click()
                page.locator(".materials button.material").first.click()
                expect(page.get_by_role("heading", name=TITLE)).to_be_visible()
                expect(page.locator(".context-panel .passage").first).to_be_visible()
                page.get_by_role("button", name="关闭原文侧栏").click()
                page.get_by_text("记下想法", exact=True).click()
                page.get_by_label("我的想法").fill(NOTE)
                page.get_by_role("button", name="保存想法", exact=True).click()
                expect(page.get_by_text("已保存", exact=True)).to_be_visible()
            with server(directory, port) as base:
                page.goto(base + "/#/notes")
                expect(page.get_by_text(NOTE, exact=True)).to_have_count(1)
                book_id = page.request.get(f"{base}/api/books").json()[0]["id"]
                imported = page.request.post(f"{base}/api/annotations/import", data={
                    "provider": "fixture",
                    "records": [{
                        "source_id": "linked-opinion", "book_id": book_id, "kind": "note",
                        "text": "这是一条较早的想法。",
                        "source_metadata": {"createTime": 1700100000, "abstract": "这段话对应的原文。"},
                    }],
                })
                assert imported.ok
                page.reload()
                expect(page.locator(".annotation-original")).to_contain_text("这段话对应的原文。")
                expect(page.get_by_label("时间排序")).to_have_value("desc")
                page.get_by_label("时间排序").select_option("asc")
                expect(page.locator(".annotation-card").first).to_contain_text("这是一条较早的想法。")
                page.get_by_role("link", name="书库", exact=True).click()
                library_search = page.get_by_role("searchbox", name="搜索书籍")
                library_search.fill("不存在的书")
                expect(page.get_by_text("没有符合条件的书籍。")).to_be_visible()
                library_search.fill(f"《{TITLE}》")
                page.get_by_role("link", name=TITLE, exact=False).click()
                expect(page.locator(".annotation-original")).to_contain_text("这段话对应的原文。")
                page.get_by_label("时间排序").select_option("asc")
                expect(page.locator(".annotation-card").first).to_contain_text("这是一条较早的想法。")
                page.locator(".sidebar-topics a").filter(has_text=QUESTION).click()
                page.get_by_role("button", name="删除议题", exact=True).click()
                page.get_by_role("button", name="确认删除议题", exact=True).click()
                page.wait_for_url("**/#/")
                saved = page.request.get(f"{base}/api/annotations").json()
                assert NOTE not in {row["text"] for row in saved}
                assert "这是一条较早的想法。" in {row["text"] for row in saved}
                assert page.request.get(f"{base}/api/runs").json() == []
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert not errors, errors
        finally:
            browser.close()


if __name__ == "__main__":
    verify()
    print("Browser smoke passed: import, review, source, save, restart, sorting, library search, topic deletion, mobile width.")
